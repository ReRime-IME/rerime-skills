#!/usr/bin/env python3
"""Packs a desktop Rime installation's typing habits into one ReRime habits file.

    python3 make_habits.py [--front-end auto|weasel|squirrel|fcitx5-rime|ibus-rime]
                           [--user-folder DIR] [--no-sync] [--own NAME ...] [--output FILE]
                           [--dry-run] [--json]

What it does, in order:

1. Finds the Rime user folder of each front end on this computer: Weasel (小狼毫)
   `%APPDATA%\\Rime` or the folder set in its settings, Squirrel (鼠须管) `~/Library/Rime`,
   fcitx5-rime `~/.local/share/fcitx5/rime`, ibus-rime `~/.config/ibus/rime`.
2. Runs the front end's own sync, so Rime itself writes every learned-word database as a
   snapshot (`sync/<installation_id>/<name>.userdb.txt`): Weasel `WeaselDeployer.exe /sync`,
   Squirrel `Squirrel --sync`, and on Linux `rime_dict_manager --sync` when it is installed.
   When the front end has to do it from its own menu, it says so and stops (exit code 3).
3. Reads the deployed schemas (`build/*.schema.yaml`) to learn what is in use: schemas,
   their dictionaries and phrase tables, double Pinyin type, fuzzy pairs and the
   simplified/traditional switch.
4. Leaves out dictionaries and phrase tables published by known projects (rime-ice,
   Wanxiang, Luna and the other official Rime packages), recognised by content or by the
   path they ship at (public_dictionaries.json beside this script). The rest is packed.
5. Writes `输入习惯.rerimehabits` on the desktop: a ZIP with `manifest.json` (format version 1)
   then `userdb/`, `phrases/` and `dicts/`.

It prints counts and dictionary names only, never a word of the dictionaries. Standard
library only; Python 3.8 or later. Exit codes: 0 written (or counted with --dry-run),
2 no Rime user folder or a usage error, 3 the person must sync from the front end's menu,
4 nothing to pack.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

PRODUCER = {"name": "rerime-habits", "version": "1.0.0"}
OUTPUT_NAME = "输入习惯.rerimehabits"
FINGERPRINTS = Path(__file__).resolve().parent / "public_dictionaries.json"
FRONT_ENDS = ("weasel", "squirrel", "fcitx5-rime", "ibus-rime")

# Limits of format version 1 (rerime-habits-manifest-v1.schema.json).
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_FILES = 512
MAX_INSTALLATIONS = 16
MAX_SCHEMAS = 64
MAX_TRANSLATORS = 16
MAX_PHRASE_TABLES = 16
RIME_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
INSTALLATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RIME_VERSION = re.compile(r"^[0-9]+\.[0-9]+(\.[0-9]+)?$")

# Where Squirrel is installed (its executable takes --sync, see sources/Main.swift).
SQUIRREL_APPS = ["/Library/Input Methods/Squirrel.app", "~/Library/Input Methods/Squirrel.app"]
LINUX_SHARED = ["/usr/share/rime-data", "/usr/local/share/rime-data"]

DISTRIBUTIONS = {
    "weasel": ("小狼毫", "Weasel"),
    "squirrel": ("鼠鬚管", "Squirrel"),
    "fcitx5-rime": ("fcitx5-rime", "fcitx-rime"),
    "ibus-rime": ("ibus-rime", "ibus-rime"),
}
CODE_NAMES = {"weasel": "weasel", "squirrel": "squirrel", "fcitx-rime": "fcitx5-rime",
              "fcitx5-rime": "fcitx5-rime", "ibus-rime": "ibus-rime"}
MENU_SYNC = {
    "weasel": "小狼毫 menu → 用户资料同步 (Sync user data)",
    "squirrel": "鼠须管 menu in the menu bar → 同步用户数据 (Sync user data)",
    "fcitx5-rime": "fcitx5 tray menu, while Rime is the input method → 同步 (Synchronize)",
    "ibus-rime": "ibus panel, while Rime is the input method → 同步 (Sync data)",
}


class Stop(Exception):
    """Ends the run with an exit code and a message."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------------------------
# A small YAML reader: the subset Rime's files use (block maps and lists, flow lists and maps,
# quoted and plain scalars, block scalars, comments). Unknown syntax raises YamlError.


class YamlError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    quote = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote == "'":
            if ch == "'":
                if line[i + 1:i + 2] == "'":
                    i += 2
                    continue
                quote = None
        elif quote == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = None
        elif ch in "'\"" and (i == 0 or line[i - 1] in " \t[{,"):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
        i += 1
    return line


def _unquote(text: str) -> tuple[str, int]:
    """Reads a quoted scalar at the start of text; returns (value, characters used)."""
    quote = text[0]
    out = []
    i = 1
    while i < len(text):
        ch = text[i]
        if quote == "'" and ch == "'":
            if text[i + 1:i + 2] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), i + 1
        if quote == '"':
            if ch == '"':
                return "".join(out), i + 1
            if ch == "\\":
                code = text[i + 1:i + 2]
                simple = {"n": "\n", "t": "\t", "\\": "\\", '"': '"', "/": "/", "0": "\0", " ": " ", "r": "\r"}
                if code in simple:
                    out.append(simple[code])
                    i += 2
                    continue
                if code in ("x", "u", "U"):
                    width = {"x": 2, "u": 4, "U": 8}[code]
                    out.append(chr(int(text[i + 2:i + 2 + width], 16)))
                    i += 2 + width
                    continue
                out.append(code)
                i += 2
                continue
        out.append(ch)
        i += 1
    raise YamlError("unterminated quoted scalar")


def _plain(text: str):
    text = text.strip()
    if text in ("", "~", "null", "Null", "NULL"):
        return None
    if text in ("true", "True", "TRUE", "yes", "on"):
        return True
    if text in ("false", "False", "FALSE", "no", "off"):
        return False
    if re.fullmatch(r"[-+]?[0-9]+", text):
        return int(text)
    return text


def _scalar(text: str):
    text = re.sub(r"^(&\S+|!!?\w+)\s+", "", text.strip())
    if text[:1] in ("'", '"'):
        value, used = _unquote(text)
        if text[used:].strip():
            raise YamlError("text after a quoted scalar")
        return value
    if text.startswith("*"):
        return None  # aliases are not used in Rime's deployed files
    return _plain(text)


def _split_key(text: str):
    """(key, rest) when text is `key: value` or `key:`, else (None, None)."""
    if text[:1] in ("'", '"'):
        try:
            key, used = _unquote(text)
        except (YamlError, ValueError):
            return None, None
        rest = text[used:].lstrip(" ")
        if rest == ":" or rest.startswith(": "):
            return key, rest[1:].strip()
        return None, None
    if text[:1] in "[{":
        return None, None
    for match in re.finditer(r":(?= |$)", text):
        key = text[:match.start()].strip()
        if key:
            return key, text[match.end():].strip()
    return None, None


def _flow(text: str, i: int):
    """Reads a flow node at text[i]; returns (value, next index)."""
    def skip(j):
        while j < len(text) and text[j] in " \t\n":
            j += 1
        return j

    i = skip(i)
    if text[i] in "[{":
        closing = "]" if text[i] == "[" else "}"
        is_map = text[i] == "{"
        items = {} if is_map else []
        i = skip(i + 1)
        while True:
            if i >= len(text):
                raise YamlError("unterminated flow collection")
            if text[i] == closing:
                return items, i + 1
            if is_map:
                key, i = _flow_scalar(text, i, key=True)
                i = skip(i)
                if text[i:i + 1] == ":":
                    value, i = _flow(text, i + 1)
                else:
                    value = None
                items[key] = value
            else:
                value, i = _flow(text, i)
                items.append(value)
            i = skip(i)
            if text[i:i + 1] == ",":
                i = skip(i + 1)
            elif text[i:i + 1] != closing:
                raise YamlError("bad flow collection")
    return _flow_scalar(text, i)


def _flow_scalar(text: str, i: int, key: bool = False):
    if text[i] in "'\"":
        value, used = _unquote(text[i:])
        return value, i + used
    j = i
    while j < len(text) and text[j] not in ",]}":
        if text[j] == ":" and (key or text[j + 1:j + 2] in (" ", ",", "]", "}", "")):
            break
        j += 1
    value = text[i:j].strip()
    return (value if key else _plain(value)), j


class _Reader:
    def __init__(self, text: str):
        self.raw = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").split("\n")
        self.i = 0

    def peek(self):
        while self.i < len(self.raw):
            content = _strip_comment(self.raw[self.i]).rstrip()
            stripped = content.strip()
            if not stripped or (stripped.startswith("%") and content == stripped):
                self.i += 1
                continue
            if content in ("---", "--- "):
                self.i += 1
                continue
            if content == "...":
                return None
            if "\t" in content[:len(content) - len(content.lstrip())]:
                raise YamlError(f"tab indentation on line {self.i + 1}")
            return len(content) - len(content.lstrip(" ")), stripped
        return None

    def document(self):
        first = self.peek()
        if first is None:
            return None
        node = self.block(first[0])
        if self.peek() is not None:
            raise YamlError(f"unexpected indentation on line {self.i + 1}")
        return node

    def block(self, indent: int):
        indent_text = self.peek()
        if indent_text is None:
            return None
        if indent_text[1] == "-" or indent_text[1].startswith("- "):
            return self.sequence(indent)
        if _split_key(indent_text[1])[0] is None:
            self.i += 1
            return self.value(indent_text[1], indent - 1)
        return self.mapping(indent)

    def sequence(self, indent: int):
        items = []
        while True:
            line = self.peek()
            if not line or line[0] != indent or not (line[1] == "-" or line[1].startswith("- ")):
                return items
            rest = line[1][1:].lstrip(" ")
            offset = indent + len(line[1]) - len(rest)
            if not rest:
                self.i += 1
                nxt = self.peek()
                items.append(self.block(nxt[0]) if nxt and nxt[0] > indent else None)
            elif rest == "-" or rest.startswith("- ") or (rest[:1] not in "[{" and _split_key(rest)[0] is not None):
                self.raw[self.i] = " " * offset + rest
                items.append(self.block(offset))
            else:
                self.i += 1
                items.append(self.value(rest, indent))

    def mapping(self, indent: int):
        result = {}
        while True:
            line = self.peek()
            if not line or line[0] != indent or line[1] == "-" or line[1].startswith("- "):
                return result
            key, rest = _split_key(line[1])
            if key is None:
                raise YamlError(f"expected `key: value` on line {self.i + 1}")
            self.i += 1
            if rest:
                result[key] = self.value(rest, indent)
                continue
            nxt = self.peek()
            if nxt and (nxt[0] > indent or (nxt[0] == indent and (nxt[1] == "-" or nxt[1].startswith("- ")))):
                result[key] = self.block(nxt[0])
            else:
                result[key] = None

    def value(self, rest: str, indent: int):
        rest = re.sub(r"^(&\S+|!!?\w+)(\s+|$)", "", rest)
        if not rest:
            nxt = self.peek()
            return self.block(nxt[0]) if nxt and nxt[0] > indent else None
        if rest[0] in "|>":
            lines = []
            while self.i < len(self.raw):
                raw = self.raw[self.i]
                if raw.strip() and len(raw) - len(raw.lstrip(" ")) <= indent:
                    break
                lines.append(raw.strip())
                self.i += 1
            return ("\n" if rest[0] == "|" else " ").join(lines).strip()
        if rest[0] in "[{":
            text = rest
            while True:
                try:
                    value, used = _flow(text, 0)
                    if text[used:].strip():
                        raise YamlError("text after a flow collection")
                    return value
                except (YamlError, IndexError):
                    if self.i >= len(self.raw) or self.raw[self.i].strip() == "...":
                        raise YamlError("unterminated flow collection")
                    text += " " + _strip_comment(self.raw[self.i]).strip()
                    self.i += 1
        if rest[:1] in ("'", '"'):
            text = rest
            while True:
                try:
                    return _scalar(text)
                except YamlError:
                    if self.i >= len(self.raw):
                        raise
                    text += " " + self.raw[self.i].strip()
                    self.i += 1
        return _scalar(rest)


def load_yaml(text: str):
    return _Reader(text).document()


def get(node, path: str, default=None):
    for part in path.split("/"):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


# ---------------------------------------------------------------------------------------------
# Where things are.


def home_of(env: dict) -> Path:
    return Path(env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~"))


def _registry(root: str, key: str, value: str):
    try:
        import winreg  # type: ignore
    except ImportError:
        return None
    hive = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}[root]
    for view in (0, getattr(winreg, "KEY_WOW64_32KEY", 0), getattr(winreg, "KEY_WOW64_64KEY", 0)):
        try:
            with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as handle:
                data, _ = winreg.QueryValueEx(handle, value)
                if isinstance(data, str) and data:
                    return os.path.expandvars(data)
        except OSError:
            continue
    return None


def candidate_folders(front_end: str, env: dict) -> list[Path]:
    """The user folders a front end may use, most likely first (each from the front end's source)."""
    home = home_of(env)
    if front_end == "weasel":
        found = []
        custom = _registry("HKCU", r"Software\Rime\Weasel", "RimeUserDir")  # RimeWithWeasel/WeaselUtility.cpp
        if custom:
            found.append(Path(custom))
        appdata = env.get("APPDATA") or str(home / "AppData" / "Roaming")
        found.append(Path(appdata) / "Rime")
        return found
    if front_end == "squirrel":
        return [home / "Library" / "Rime"]
    if front_end == "fcitx5-rime":
        data = Path(env["XDG_DATA_HOME"]) if env.get("XDG_DATA_HOME") else home / ".local" / "share"
        return [data / "fcitx5" / "rime", home / ".var" / "app" / "org.fcitx.Fcitx5" / "data" / "fcitx5" / "rime"]
    if front_end == "ibus-rime":
        return [home / ".config" / "ibus" / "rime"]  # rime_main.c: $HOME/.config/ibus/rime
    return []


def shared_folders(front_end: str, env: dict) -> list[Path]:
    if front_end == "squirrel":
        return [Path(os.path.expanduser(app)) / "Contents" / "SharedSupport" for app in SQUIRREL_APPS]
    if front_end == "weasel":
        root = weasel_root(env)
        return [root / "data"] if root else []
    return [Path(path) for path in LINUX_SHARED]


def weasel_root(env: dict):
    """Weasel's install folder: HKLM Software\\Rime\\Weasel InstallDir (output/install.nsi)."""
    found = _registry("HKLM", r"Software\Rime\Weasel", "InstallDir")
    if found and Path(found, "WeaselDeployer.exe").exists():
        return Path(found)
    for base in (env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("ProgramW6432")):
        if base:
            for path in sorted(glob.glob(os.path.join(base, "Rime", "weasel-*", "WeaselDeployer.exe")), reverse=True):
                return Path(path).parent
    return None


def is_rime_folder(path: Path) -> bool:
    return path.is_dir() and ((path / "installation.yaml").is_file() or (path / "build").is_dir())


def desktop_folder(env: dict, system: str) -> Path:
    home = home_of(env)
    if system == "windows":
        found = _registry("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders", "Desktop")
        if found and Path(found).is_dir():
            return Path(found)
        return home / "Desktop"
    if system == "linux":
        config = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else home / ".config"
        try:
            for line in (config / "user-dirs.dirs").read_text(encoding="utf-8").splitlines():
                match = re.match(r'\s*XDG_DESKTOP_DIR="(.*)"', line)
                if match:
                    path = Path(match.group(1).replace("$HOME", str(home)))
                    if path.is_dir():
                        return path
        except OSError:
            pass
    desktop = home / "Desktop"
    return desktop if desktop.is_dir() or system != "linux" else home


def system_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


# ---------------------------------------------------------------------------------------------
# One installation: its installation.yaml, sync folder and snapshots.


class Installation:
    def __init__(self, front_end: str, folder: Path, env: dict):
        self.front_end = front_end
        self.folder = folder
        self.shared = [path for path in shared_folders(front_end, env) if path.is_dir()]
        info = {}
        if (folder / "installation.yaml").is_file():
            try:
                info = load_yaml(read_text(folder / "installation.yaml")) or {}
            except (YamlError, UnicodeDecodeError):
                info = {}
        self.info = info if isinstance(info, dict) else {}
        identifier = str(self.info.get("installation_id") or "")
        if not INSTALLATION_ID.match(identifier):
            raise Stop(2, f"{front_end}: {folder} has no usable installation_id in installation.yaml; "
                          "deploy Rime once (重新部署) and run again")
        self.installation_id = identifier
        sync_dir = self.info.get("sync_dir")
        base = Path(str(sync_dir)).expanduser() if sync_dir else folder / "sync"
        self.sync_root = base if base.is_absolute() else folder / base
        self.snapshot_folder = self.sync_root / identifier
        self.synced_at = None
        self.sync_state = "skipped"

    def databases(self) -> list[str]:
        """Names of the learned-word databases (`<name>.userdb` folders) Rime keeps here."""
        return sorted(path.name[:-len(".userdb")] for path in self.folder.glob("*.userdb") if path.is_dir())

    def snapshots(self) -> list[Path]:
        return sorted(self.snapshot_folder.glob("*.userdb.txt")) if self.snapshot_folder.is_dir() else []

    def fresh(self, since: float) -> tuple[int, int]:
        """(fresh snapshots, databases) for snapshots written at or after `since`."""
        names = self.databases()
        fresh = 0
        for name in names:
            path = self.snapshot_folder / f"{name}.userdb.txt"
            if path.is_file() and path.stat().st_mtime >= since:
                fresh += 1
        return fresh, len(names)

    def distribution(self) -> dict:
        name, code = DISTRIBUTIONS[self.front_end] if self.front_end in DISTRIBUTIONS else ("Rime", "rime")
        return {"name": clip(str(self.info.get("distribution_name") or name), 64),
                "code_name": clip(str(self.info.get("distribution_code_name") or code), 64),
                "version": clip(str(self.info.get("distribution_version") or "unknown"), 32)}


def clip(text: str, length: int) -> str:
    text = text.strip() or "unknown"
    return text[:length]


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig")


def front_end_of(folder: Path) -> str:
    try:
        info = load_yaml(read_text(folder / "installation.yaml")) or {}
        return CODE_NAMES.get(str(info.get("distribution_code_name", "")).lower(), "other")
    except (OSError, YamlError, UnicodeDecodeError, AttributeError):
        return "other"


def find_installations(options, env: dict, system: str) -> tuple[list[Installation], list[str]]:
    if options.user_folder:
        folder = Path(options.user_folder).expanduser()
        if not is_rime_folder(folder):
            raise Stop(2, f"{folder} is not a Rime user folder (no installation.yaml and no build/)")
        front_end = options.front_end if options.front_end != "auto" else front_end_of(folder)
        return [Installation(front_end, folder, env)], [str(folder)]
    if options.front_end != "auto":
        wanted = [options.front_end]
    else:
        wanted = {"windows": ["weasel"], "macos": ["squirrel"]}.get(system, ["fcitx5-rime", "ibus-rime"])
    found, checked = [], []
    for front_end in wanted:
        for folder in candidate_folders(front_end, env):
            checked.append(str(folder))
            if is_rime_folder(folder):
                found.append(Installation(front_end, folder, env))
                break
    return found[:MAX_INSTALLATIONS], checked


# ---------------------------------------------------------------------------------------------
# Running the front end's sync.


def sync_command(installation: Installation, env: dict):
    """(command, working folder, finishes before it returns) for the front end, or None."""
    front_end = installation.front_end
    if front_end == "weasel":
        root = weasel_root(env)
        if root:  # WeaselDeployer/WeaselDeployer.cpp: `/sync` runs the sync and waits for it
            return [str(root / "WeaselDeployer.exe"), "/sync"], None, True
        return None
    if front_end == "squirrel":
        for app in SQUIRREL_APPS:
            binary = Path(os.path.expanduser(app)) / "Contents" / "MacOS" / "Squirrel"
            if binary.is_file():  # sources/Main.swift: `--sync` asks the running Squirrel to sync
                return [str(binary), "--sync"], None, False
        return None
    tool = shutil.which("rime_dict_manager", path=env.get("PATH"))
    if tool:  # librime tools/rime_dict_manager.cc: syncs the user folder it runs in
        return [tool, "--sync"], str(installation.folder), True
    return None


def run_sync(installations: list[Installation], env: dict, wait: float) -> list[str]:
    """Runs each front end's sync and waits for fresh snapshots; returns what needs the person."""
    needs_menu = []
    for installation in installations:
        command = sync_command(installation, env)
        start = time.time() - 2
        if command is None:
            installation.sync_state = "no-command"
            needs_menu.append(installation.front_end)
            continue
        argv, cwd, waits = command
        try:
            done = subprocess.run(argv, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=max(wait, 30) if waits else 30)
            failed = done.returncode != 0
        except (OSError, subprocess.SubprocessError):
            failed = True
        if failed:
            installation.sync_state = "failed"
            needs_menu.append(installation.front_end)
            continue
        # Rime writes the snapshots one database at a time and may leave out one it does not
        # back up. Done: every snapshot rewritten, or at least one and nothing changed for 5 s.
        deadline = time.time() + (15 if waits else wait)
        last, steady_since = None, time.time()
        while True:
            fresh, total = installation.fresh(start)
            state = [(path.name, path.stat().st_size, path.stat().st_mtime) for path in installation.snapshots()]
            if state != last:
                last, steady_since = state, time.time()
            steady = time.time() - steady_since
            if total == 0 or (fresh == total and steady >= 1) or (fresh and steady >= 5):
                installation.sync_state = "synced" if fresh == total else f"synced ({fresh} of {total} snapshots rewritten)"
                installation.synced_at = time.time()
                break
            if time.time() > deadline:
                installation.sync_state = f"incomplete ({fresh} of {total} snapshots written)"
                needs_menu.append(installation.front_end)
                break
            time.sleep(0.5)
    return needs_menu


# ---------------------------------------------------------------------------------------------
# Deployed schemas.

PINYIN = (
    "a ai an ang ao e ei en eng er o ou "
    "ba bai ban bang bao bei ben beng bi bian biao bie bin bing bo bu "
    "pa pai pan pang pao pei pen peng pi pian piao pie pin ping po pou pu "
    "ma mai man mang mao me mei men meng mi mian miao mie min ming miu mo mou mu "
    "fa fan fang fei fen feng fo fou fu "
    "da dai dan dang dao de dei den deng di dia dian diao die ding diu dong dou du duan dui dun duo "
    "ta tai tan tang tao te teng ti tian tiao tie ting tong tou tu tuan tui tun tuo "
    "na nai nan nang nao ne nei nen neng ni nian niang niao nie nin ning niu nong nou nu nuan nun nuo "
    "la lai lan lang lao le lei leng li lia lian liang liao lie lin ling liu lo long lou lu luan lun luo "
    "ga gai gan gang gao ge gei gen geng gong gou gu gua guai guan guang gui gun guo "
    "ka kai kan kang kao ke kei ken keng kong kou ku kua kuai kuan kuang kui kun kuo "
    "ha hai han hang hao he hei hen heng hong hou hu hua huai huan huang hui hun huo "
    "ji jia jian jiang jiao jie jin jing jiong jiu ju juan jue jun "
    "qi qia qian qiang qiao qie qin qing qiong qiu qu quan que qun "
    "xi xia xian xiang xiao xie xin xing xiong xiu xu xuan xue xun "
    "zha zhai zhan zhang zhao zhe zhei zhen zheng zhi zhong zhou zhu zhua zhuai zhuan zhuang zhui zhun zhuo "
    "cha chai chan chang chao che chen cheng chi chong chou chu chua chuai chuan chuang chui chun chuo "
    "sha shai shan shang shao she shei shen sheng shi shou shu shua shuai shuan shuang shui shun shuo "
    "ran rang rao re ren reng ri rong rou ru rua ruan rui run ruo "
    "za zai zan zang zao ze zei zen zeng zi zong zou zu zuan zui zun zuo "
    "ca cai can cang cao ce cen ceng ci cong cou cu cuan cui cun cuo "
    "sa sai san sang sao se sen seng si song sou su suan sui sun suo "
    "ya yan yang yao ye yi yin ying yo yong you yu yuan yue yun "
    "wa wai wan wang wei wen weng wo wu"
).split()
INITIALS = ("zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h", "j", "q", "x", "r", "z", "c", "s", "y", "w")
# 小鹤双拼: the two keys of syllables that tell it apart from every other double Pinyin type.
XIAOHE = {
    "bai": "bd", "bei": "bw", "bao": "bc", "dou": "dz", "ban": "bj", "ben": "bf", "bang": "bh", "beng": "bg",
    "dong": "ds", "jia": "jx", "bie": "bp", "biao": "bn", "diu": "dq", "bian": "bm", "bin": "bb", "liang": "ll",
    "bing": "bk", "jiong": "js", "gua": "gx", "duo": "do", "kuai": "kk", "dui": "dv", "duan": "dr", "dun": "dy",
    "guang": "gl", "jue": "jt", "zhuang": "vl", "chi": "ii", "shi": "ui", "zhong": "vs", "chuan": "ir",
    "shui": "uv", "da": "da", "ge": "ge", "mo": "mo", "du": "du", "ji": "ji",
}
DOUBLE_PINYIN_HINTS = [("mspy", "microsoft"), ("microsoft", "microsoft"), ("sogou", "sogou"), ("sougou", "sogou"),
                       ("abc", "abc"), ("ziguang", "ziguang"), ("jiajia", "jiajia"), ("zrm", "ziranma"),
                       ("ziranma", "ziranma"), ("natural", "ziranma")]
FUZZY = {("c", "ch"), ("s", "sh"), ("z", "zh"), ("l", "n"), ("f", "h"), ("l", "r"), ("an", "ang"), ("en", "eng"),
         ("in", "ing"), ("ian", "iang"), ("uan", "uang")}
ENGLISH = re.compile(r"(^|_)(en|eng|english|easy_en)($|_)|melt_eng")
PINYIN_NAMES = re.compile(r"pinyin|quanpin|rime_ice|wanxiang|luna|terra|flypy|double|shuangpin|ice")
TRADITIONAL_DICTIONARIES = re.compile(r"^(luna_pinyin|terra_pinyin|bopomofo|cangjie|stroke|jyut6ping3|zyenpheng)")


class Rule:
    """One rule of Rime's spelling algebra (xform, derive, fuzz, abbrev, erase, xlit)."""

    def __init__(self, text: str):
        match = re.match(r"^(xform|derive|fuzz|abbrev|erase|xlit)(.)(.*)$", text)
        if not match:
            raise ValueError("unknown rule")
        self.kind, separator, body = match.groups()
        parts = body.split(separator)
        if self.kind == "xlit":
            source, target = parts[0], parts[1]
            if len(source) != len(target):
                raise ValueError("xlit lengths differ")
            self.table = str.maketrans(source, target)
            return
        self.pattern = re.compile(parts[0])
        if self.kind != "erase":
            self.replacement = re.sub(r"\$(\d)", r"\\g<\1>", parts[1].replace("\\", "\\\\")).replace("$&", r"\g<0>")

    def apply(self, spellings: list[str]) -> list[str]:
        out: list[str] = []
        for spelling in spellings:
            if self.kind == "xlit":
                out.append(spelling.translate(self.table))
            elif self.kind == "erase":
                if not self.pattern.fullmatch(spelling):
                    out.append(spelling)
            elif self.pattern.search(spelling):
                changed = self.pattern.sub(self.replacement, spelling)
                if self.kind != "xform":
                    out.append(spelling)
                out.append(changed)
            else:
                out.append(spelling)
        return list(dict.fromkeys(out))


def algebra_rules(schema: dict) -> list[Rule]:
    rules = []
    for text in get(schema, "speller/algebra") or []:
        if isinstance(text, str):
            try:
                rules.append(Rule(text.strip()))
            except (ValueError, re.error, IndexError):
                continue
    return rules


def spell(rules: list[Rule], syllable: str) -> set[str]:
    spellings = [syllable]
    for rule in rules:
        try:
            spellings = rule.apply(spellings)
        except (re.error, IndexError):
            continue
    return {spelling.lower() for spelling in spellings}


def split_syllable(syllable: str) -> tuple[str, str]:
    for initial in INITIALS:
        if syllable.startswith(initial) and len(syllable) > len(initial):
            return initial, syllable[len(initial):]
    return "", syllable


def fuzzy_pairs(rules: list[Rule]) -> list[list[str]]:
    pairs: set[tuple[str, str]] = set()
    for rule in rules:
        if rule.kind not in ("derive", "fuzz"):
            continue
        for syllable in PINYIN:
            try:
                produced = rule.apply([syllable])
            except (re.error, IndexError):
                break
            for spelling in produced:
                if spelling == syllable:
                    continue
                (a_initial, a_final), (b_initial, b_final) = split_syllable(syllable), split_syllable(spelling)
                if a_final == b_final and a_initial != b_initial:
                    pair = tuple(sorted((a_initial, b_initial)))
                elif a_initial == b_initial and a_final != b_final:
                    pair = tuple(sorted((a_final, b_final)))
                else:
                    continue
                if pair in FUZZY:
                    pairs.add(pair)
    order = sorted(FUZZY, key=lambda pair: ["z", "c", "s", "l", "f", "an", "en", "in", "ian", "uan"].index(pair[0])
                   if pair[0] in ["z", "c", "s", "l", "f", "an", "en", "in", "ian", "uan"] else 99)
    return [list(pair) for pair in order if pair in pairs]


def speller(schema: dict, schema_id: str, main: dict | None) -> dict:
    rules = algebra_rules(schema)
    long_syllables = [s for s in XIAOHE if len(s) >= 3]
    spelled = {syllable: spell(rules, syllable) for syllable in XIAOHE}
    kept = sum(1 for s in long_syllables if s in spelled[s])
    two_letter = sum(1 for s in long_syllables if s not in spelled[s]
                     and any(re.fullmatch(r"[a-z;]{2}", code) for code in spelled[s]))
    dictionary = (main or {}).get("dictionary", "") or ""
    kind, double = "other", None
    if rules and two_letter >= 0.8 * len(long_syllables):
        kind = "double-pinyin"
        if all(code in spelled[s] for s, code in XIAOHE.items()):
            double = "xiaohe"
        else:
            identifier = schema_id.lower()
            double = next((value for hint, value in DOUBLE_PINYIN_HINTS if hint in identifier), None)
            if double is None:
                double = "ziranma" if identifier == "double_pinyin" else "other"
    elif ENGLISH.search(schema_id.lower()) or ENGLISH.search(dictionary.lower()):
        kind = "english"
    elif kept >= 0.8 * len(long_syllables) and (
            (main or {}).get("type") == "script_translator" or PINYIN_NAMES.search(f"{schema_id} {dictionary}".lower())):
        kind = "full-pinyin"
    elif (main or {}).get("type") == "table_translator":
        kind = "shape"
    pairs = fuzzy_pairs(rules) if kind in ("full-pinyin", "double-pinyin") else []
    return {"kind": kind, "double_pinyin": double, "fuzzy_pairs": pairs}


def traditional(schema: dict, dictionary: str, user_options: dict) -> bool:
    filters = get(schema, "engine/filters") or []
    native = bool(TRADITIONAL_DICTIONARIES.match(dictionary or ""))
    switches = get(schema, "switches") or []

    def option_on(name: str) -> bool:
        if isinstance(user_options.get(name), bool):
            return user_options[name]
        for switch in switches:
            if not isinstance(switch, dict):
                continue
            if switch.get("name") == name:
                return switch.get("reset") == 1 or switch.get("reset") is True
            options = switch.get("options")
            if isinstance(options, list) and name in options:
                reset = switch.get("reset")
                return isinstance(reset, int) and not isinstance(reset, bool) and 0 <= reset < len(options) \
                    and options[reset] == name
        return False

    for item in filters:
        if not isinstance(item, str) or not item.startswith("simplifier"):
            continue
        space = item.split("@", 1)[1] if "@" in item else "simplifier"
        config = get(schema, space) or {}
        opencc = str((config.get("opencc_config") if isinstance(config, dict) else None) or "t2s.json").lower()
        name = str((config.get("option_name") if isinstance(config, dict) else None) or "simplification")
        if option_on(name):
            return opencc.startswith("s2t") or opencc.startswith("s2hk") or opencc.startswith("s2tw") or \
                (not opencc.startswith("t2s") and "2t" in opencc)
    return native


NO_DICTIONARY_TRANSLATORS = {"lua_translator", "punct_translator", "echo_translator", "history_translator",
                             "switch_translator", "schema_list_translator", "trivial_translator"}


def translators(schema: dict) -> tuple[list[dict], list[str], list[str]]:
    """(translators with a dictionary, phrase table paths, dictionary names incl. packs)."""
    found, phrases, dictionaries = [], [], []
    for item in get(schema, "engine/translators") or []:
        if not isinstance(item, str):
            continue
        component, _, space = item.partition("@")
        if space.startswith("*"):
            continue  # a Lua translator
        if not component.endswith("translator") or component in NO_DICTIONARY_TRANSLATORS:
            continue
        # Plugins name their own translators (`my_script_translator@translator`): judge by the suffix.
        kind = next((name for name in ("script_translator", "table_translator") if component.endswith(name)), "other")
        space = space or ("reverse_lookup" if component == "reverse_lookup_translator" else "translator")
        config = get(schema, space)
        if not isinstance(config, dict):
            continue
        dictionary = config.get("dictionary")
        db_class = str(config.get("db_class") or "")
        user_dict = config.get("user_dict")
        if db_class in ("stabledb", "tabledb"):
            if isinstance(user_dict, str) and user_dict:
                phrases.append(user_dict)
            continue
        if not isinstance(dictionary, str) or not dictionary:
            continue
        dictionaries.append(dictionary)
        for pack in config.get("packs") or []:
            if isinstance(pack, str) and pack:
                dictionaries.append(pack)
        if component == "reverse_lookup_translator" or config.get("enable_user_dict") is False:
            user = None
        else:
            user = user_dict if isinstance(user_dict, str) and user_dict else dictionary
        found.append({"type": kind,
                      "dictionary": dictionary, "user_dictionary": user, "space": space})
    return found, phrases, dictionaries


def rime_name(name: str):
    """A Rime name as the manifest allows it: the last path part, when it fits."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    return name if RIME_NAME.match(name) else None


def read_schemas(installation: Installation, counts: dict) -> list[dict]:
    build = installation.folder / "build"
    if not build.is_dir():
        counts["notes"].append(f"{installation.front_end}: not deployed (no build folder); schemas are not described")
        return []
    in_use = None
    try:
        default = load_yaml(read_text(build / "default.yaml")) if (build / "default.yaml").is_file() else None
        listed = get(default, "schema_list") if isinstance(default, dict) else None
        if isinstance(listed, list):
            in_use = [entry.get("schema") for entry in listed if isinstance(entry, dict) and entry.get("schema")]
    except (YamlError, UnicodeDecodeError):
        in_use = None
    user_options = {}
    try:
        if (installation.folder / "user.yaml").is_file():
            options = get(load_yaml(read_text(installation.folder / "user.yaml")), "var/option")
            user_options = options if isinstance(options, dict) else {}
    except (YamlError, UnicodeDecodeError):
        pass
    schemas = []
    for path in sorted(build.glob("*.schema.yaml")):
        try:
            schema = load_yaml(read_text(path))
        except (YamlError, UnicodeDecodeError, OSError):
            counts["schemas_unreadable"] += 1
            continue
        if not isinstance(schema, dict):
            counts["schemas_unreadable"] += 1
            continue
        schema_id = str(get(schema, "schema/schema_id") or path.name[:-len(".schema.yaml")])
        if in_use is not None and schema_id not in in_use:
            continue
        schemas.append((in_use.index(schema_id) if in_use else 0, schema_id, schema))
    schemas.sort(key=lambda item: (item[0], item[1]))
    result = []
    for _, schema_id, schema in schemas:
        if not RIME_NAME.match(schema_id):
            counts["schemas_unreadable"] += 1
            continue
        found, phrases, dictionaries = translators(schema)
        main = next((t for t in found if t["space"] == "translator"), found[0] if found else None)
        entry = {
            "schema_id": schema_id,
            "name": clip(str(get(schema, "schema/name") or schema_id), 64),
            "translators": [],
            "phrase_tables": [],
            "speller": speller(schema, schema_id, main),
            "traditional": traditional(schema, (main or {}).get("dictionary", ""), user_options),
            "_dictionaries": dictionaries,
            "_phrases": phrases,
        }
        for translator in found:
            dictionary = rime_name(translator["dictionary"])
            user = translator["user_dictionary"]
            user = rime_name(user) if user else None
            if dictionary and len(entry["translators"]) < MAX_TRANSLATORS:
                entry["translators"].append({"type": translator["type"], "dictionary": dictionary, "user_dictionary": user})
        for phrase in phrases:
            name = rime_name(phrase)
            if name and name not in entry["phrase_tables"] and len(entry["phrase_tables"]) < MAX_PHRASE_TABLES:
                entry["phrase_tables"].append(name)
        result.append(entry)
    if len(result) > MAX_SCHEMAS:
        counts["notes"].append(f"{installation.front_end}: {len(result)} schemas in use, the first {MAX_SCHEMAS} are described")
    return result[:MAX_SCHEMAS]


# ---------------------------------------------------------------------------------------------
# Dictionaries and phrase tables: find, recognise, count.


class Fingerprints:
    def __init__(self, path: Path):
        document = json.loads(path.read_text(encoding="utf-8"))
        self.files = document["files"]
        self.layout = {}
        self.own = set()
        for source, summary in document["sources"].items():
            for item in summary.get("layout", []):
                self.layout.setdefault(item, source)
            self.own.update(summary.get("own", []))
        self.sources = document["sources"]

    def recognise(self, relative: str, blob: str, name) -> str | None:
        """'content', 'layout' or None."""
        if blob in self.files:
            return "content"
        base = relative.rsplit("/", 1)[-1]
        base = base[:-len(".dict.yaml")] if base.endswith(".dict.yaml") else base.rsplit(".", 1)[0]
        if relative in self.layout and relative not in self.own and (name is None or str(name) in (base, base.split(".")[0])):
            return "layout"
        return None


def blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def normalise(data: bytes) -> bytes:
    """UTF-8 without a byte-order mark, lines ending in \\n (raises UnicodeDecodeError)."""
    text = data.decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text and not text.endswith("\n"):
        text += "\n"
    return text.encode("utf-8")


def dictionary_header(text: str):
    """(header node, rows) of a *.dict.yaml text."""
    lines = text.split("\n")
    end = next((i for i, line in enumerate(lines) if line.rstrip() == "..."), None)
    if end is None:
        return None, 0
    try:
        header = load_yaml("\n".join(lines[:end]))
    except YamlError:
        header = None
    rows = sum(1 for line in lines[end + 1:] if line.strip() and not line.startswith("#"))
    return (header if isinstance(header, dict) else None), rows


def locate(installation: Installation, relative: str):
    """(path, 'user' or 'shared') of a file Rime resolves by relative name."""
    for folder, where in [(installation.folder, "user")] + [(path, "shared") for path in installation.shared]:
        path = folder / relative
        if path.is_file():
            return path, where
    return None, None


class Collector:
    def __init__(self, fingerprints: Fingerprints, own: set[str], counts: dict):
        self.fingerprints = fingerprints
        self.own_names = own
        self.counts = counts
        self.payload: list[dict] = []
        self.paths: set[str] = set()
        self.packed: list[dict] = []

    def member_path(self, folder: str, name: str, suffix: str) -> str:
        path = f"{folder}/{name}{suffix}"
        number = 2
        while path in self.paths:
            path = f"{folder}/{name}-{number}{suffix}"
            number += 1
        self.paths.add(path)
        return path

    def add(self, installation: Installation, role: str, name: str, data: bytes, rows: int, origin=None):
        folder, suffix = {"userdb": ("userdb", ".userdb.txt"), "phrases": ("phrases", ".txt"),
                          "dictionary": ("dicts", ".dict.yaml")}[role]
        entry = {"path": self.member_path(folder, name, suffix), "role": role,
                 "installation_id": installation.installation_id, "name": name, "size": len(data),
                 "sha256": hashlib.sha256(data).hexdigest()}
        if origin:
            entry["origin"] = origin
        self.payload.append({"entry": entry, "data": data})
        if role != "userdb":
            self.packed.append({"role": role, "name": name, "origin": origin, "rows": rows})

    def readable(self, path: Path):
        if path.stat().st_size > MAX_FILE_BYTES:
            self.counts["skipped"]["too-large"] += 1
            return None
        raw = path.read_bytes()
        try:
            data = normalise(raw)
        except UnicodeDecodeError:
            self.counts["skipped"]["not-utf8"] += 1
            return None
        if len(data) > MAX_FILE_BYTES:
            self.counts["skipped"]["too-large"] += 1
            return None
        return raw, data

    def snapshots(self, installation: Installation):
        newest = None
        for path in installation.snapshots():
            found = self.readable(path)
            if not found:
                continue
            _, data = found
            text = data.decode("utf-8")
            header = dict(re.findall(r"^#@/(\w+)\t(.*)$", text[:4096], flags=re.M))
            body = [line for line in text.split("\n") if line and not line.startswith("#")]
            rows = [line for line in body if re.search(r"\tc=-?\d+ d=", line)]
            if header.get("db_type") != "userdb" or (body and len(rows) != len(body)):
                self.counts["skipped"]["not-a-snapshot"] += 1
                continue
            name = rime_name(header.get("db_name") or path.name[:-len(".userdb.txt")])
            if not name:
                self.counts["skipped"]["bad-name"] += 1
                continue
            self.add(installation, "userdb", name, data, len(rows))
            self.counts["snapshots"] += 1
            self.counts["snapshot_rows"] += len(rows)
            self.counts["deleted_rows"] += sum(1 for line in rows if re.search(r"\tc=-\d", line))
            version = header.get("rime_version", "")
            if RIME_VERSION.match(version) and not installation.info.get("_snapshot_rime_version"):
                installation.info["_snapshot_rime_version"] = version
            mtime = path.stat().st_mtime
            newest = mtime if newest is None or mtime > newest else newest
        if installation.synced_at is None:
            installation.synced_at = newest

    def phrase_tables(self, installation: Installation, phrases: list[str], seen: set[str]):
        for phrase in phrases:
            relative = f"{phrase}.txt"
            if relative in seen:
                continue
            seen.add(relative)
            path, where = locate(installation, relative)
            if path is None:
                self.counts["missing"] += 1
                continue
            if where == "shared":
                self.counts["shared"] += 1
                continue
            found = self.readable(path)
            if not found:
                continue
            raw, data = found
            recognised = self.fingerprints.recognise(relative, blob_sha1(raw), None)
            if recognised:
                self.counts[f"public_by_{recognised}"] += 1
                continue
            name = rime_name(phrase)
            if not name:
                self.counts["skipped"]["bad-name"] += 1
                continue
            rows = sum(1 for line in data.decode("utf-8").split("\n") if line.strip() and not line.startswith("#"))
            self.add(installation, "phrases", name, data, rows, origin="user")
            self.counts["phrase_tables"] += 1
            self.counts["phrase_rows"] += rows

    def dictionaries(self, installation: Installation, names: list[str], seen: set[str]):
        queue = list(names)
        while queue:
            name = queue.pop(0)
            relative = f"{name}.dict.yaml"
            if relative in seen:
                continue
            seen.add(relative)
            path, where = locate(installation, relative)
            if path is None:
                self.counts["missing"] += 1
                continue
            if where == "shared":
                self.counts["shared"] += 1
                queue.extend(self.imports(path))
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                # Too large to pack; still follow its imports, which may be the person's own.
                queue.extend(self.imports(path))
                if self.fingerprints.recognise(relative, blob_sha1_file(path), None) is None:
                    self.counts["skipped"]["too-large"] += 1
                else:
                    self.counts["public_by_content"] += 1
                continue
            found = self.readable(path)
            if not found:
                continue
            raw, data = found
            header, rows = dictionary_header(data.decode("utf-8"))
            if header is None:
                self.counts["skipped"]["not-a-dictionary"] += 1
                continue
            imports = header.get("import_tables")
            if isinstance(imports, list):
                queue.extend(item for item in imports if isinstance(item, str) and item)
            recognised = self.fingerprints.recognise(relative, blob_sha1(raw), header.get("name"))
            if recognised:
                self.counts[f"public_by_{recognised}"] += 1
                continue
            if rows == 0:
                self.counts["skipped"]["empty"] += 1  # only imports other dictionaries
                continue
            short = rime_name(name)
            if not short:
                self.counts["skipped"]["bad-name"] += 1
                continue
            own = short in self.own_names or relative in self.fingerprints.own
            self.add(installation, "dictionary", short, data, rows, origin="user" if own else "unrecognised")
            self.counts["dictionaries"] += 1
            self.counts["dictionary_rows"] += rows
            self.counts["own" if own else "unrecognised"] += 1

    @staticmethod
    def imports(path: Path) -> list[str]:
        head = []
        with open(path, "rb") as handle:
            for raw in handle:
                line = raw.decode("utf-8", "replace")
                if line.rstrip() == "...":
                    break
                head.append(line)
                if len(head) > 2000:
                    return []
        try:
            header = load_yaml("".join(head))
        except YamlError:
            return []
        imports = get(header, "import_tables") or []
        return [item for item in imports if isinstance(item, str) and item] if isinstance(imports, list) else []


def blob_sha1_file(path: Path) -> str:
    digest = hashlib.sha1(b"blob %d\0" % path.stat().st_size)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------------------------
# The habits file.


def utc(seconds: float) -> str:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rime_version(installation: Installation) -> str:
    for value in (installation.info.get("rime_version"), installation.info.get("_snapshot_rime_version")):
        if value is not None and RIME_VERSION.match(str(value)):
            return str(value)
    return "0.0"


def build_manifest(installations: list[Installation], schemas: dict, collector: Collector, now: float) -> dict:
    entries = []
    for installation in installations:
        described = [{key: value for key, value in schema.items() if not key.startswith("_")}
                     for schema in schemas[installation.installation_id]]
        entries.append({
            "installation_id": installation.installation_id,
            "front_end": installation.front_end if installation.front_end in FRONT_ENDS else "other",
            "distribution": installation.distribution(),
            "rime_version": rime_version(installation),
            "synced_at": utc(installation.synced_at or now),
            "schemas": described,
        })
    return {"format": "rerime-habits", "format_version": 1, "producer": dict(PRODUCER), "created": utc(now),
            "installations": entries, "files": [item["entry"] for item in collector.payload]}


def write_habits(path: Path, manifest: dict, payload: list[dict], now: float) -> int:
    stamp = time.gmtime(now)[:6]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, allowZip64=False) as archive:
        members = [("manifest.json", (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))]
        members += [(item["entry"]["path"], item["data"]) for item in payload]
        for name, data in members:
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(buffer.getvalue())
    os.replace(partial, path)
    return len(buffer.getvalue())


# ---------------------------------------------------------------------------------------------


def new_counts() -> dict:
    return {"snapshots": 0, "snapshot_rows": 0, "deleted_rows": 0, "phrase_tables": 0, "phrase_rows": 0,
            "dictionaries": 0, "dictionary_rows": 0, "own": 0, "unrecognised": 0, "public_by_content": 0,
            "public_by_layout": 0, "shared": 0, "missing": 0, "schemas_unreadable": 0,
            "skipped": {"too-large": 0, "not-utf8": 0, "not-a-snapshot": 0, "not-a-dictionary": 0, "bad-name": 0,
                        "empty": 0},
            "notes": []}


def report_text(result: dict) -> str:
    counts = result["counts"]
    lines = []
    for item in result["installations"]:
        lines.append(f"{item['front_end']}: user folder found, sync {item['sync']}, "
                     f"{item['schemas']} schemas in use, {item['snapshots']} snapshots")
    lines.append(f"Learned words: {counts['snapshots']} snapshots, {counts['snapshot_rows']:,} rows "
                 f"({counts['deleted_rows']:,} marked deleted)")
    lines.append(f"Phrase tables packed: {counts['phrase_tables']} ({counts['phrase_rows']:,} rows)")
    lines.append(f"Dictionaries packed: {counts['dictionaries']} ({counts['dictionary_rows']:,} rows; "
                 f"{counts['own']} the person's own, {counts['unrecognised']} unrecognised)")
    lines.append(f"Left out: {counts['public_by_content']} public by content, {counts['public_by_layout']} public by "
                 f"layout, {counts['shared']} shared with the front end, {counts['missing']} not found")
    skipped = {key: value for key, value in counts["skipped"].items() if value}
    if skipped:
        lines.append("Skipped: " + ", ".join(f"{value} {key}" for key, value in skipped.items()))
    for item in result["packed"]:
        lines.append(f"  {item['role']} {item['name']}: {item['rows']:,} rows, {item['origin']}")
    for note in counts["notes"]:
        lines.append(f"Note: {note}")
    if result.get("output"):
        lines.append(f"Wrote {result['output']} ({result['size']:,} bytes)")
    elif result["status"] == "dry-run":
        lines.append("Dry run: nothing written")
    return "\n".join(lines)


def main(argv=None, env=None, system=None) -> int:
    env = dict(os.environ if env is None else env)
    system = system or system_name()
    for stream in (sys.stdout, sys.stderr):  # a Windows pipe may default to a code page without 输入习惯
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--front-end", choices=("auto",) + FRONT_ENDS, default="auto")
    parser.add_argument("--user-folder", help="a Rime user folder to read instead of the front end's own")
    parser.add_argument("--no-sync", action="store_true", help="use the snapshots as they are; do not run a sync")
    parser.add_argument("--wait", type=float, default=120, help="seconds to wait for the sync's snapshots")
    parser.add_argument("--own", action="append", default=[], metavar="NAME",
                        help="a dictionary name the person made themselves (repeatable)")
    parser.add_argument("--output", help=f"where to write (default: the desktop, {OUTPUT_NAME})")
    parser.add_argument("--fingerprints", default=str(FINGERPRINTS), help=argparse.SUPPRESS)
    parser.add_argument("--dry-run", action="store_true", help="count only; write nothing")
    parser.add_argument("--json", action="store_true", help="print the counts as JSON")
    options = parser.parse_args(argv)
    now = time.time()
    result = {"status": "", "installations": [], "counts": new_counts(), "packed": [], "output": None, "size": 0}
    try:
        installations, checked = find_installations(options, env, system)
        if not installations:
            raise Stop(2, "no Rime user folder found; looked in: " + "; ".join(checked))
        if not options.no_sync:
            needs_menu = run_sync(installations, env, options.wait)
            if needs_menu:
                result["status"] = "sync-needed"
                result["installations"] = [{"front_end": i.front_end, "sync": i.sync_state} for i in installations]
                result["sync_menu"] = {front_end: MENU_SYNC.get(front_end, "") for front_end in needs_menu}
                message = ["The front end must sync from its own menu, then run again with --no-sync:"]
                message += [f"  {front_end}: {MENU_SYNC.get(front_end, 'its sync command')}" for front_end in needs_menu]
                raise Stop(3, "\n".join(message))
        fingerprints = Fingerprints(Path(options.fingerprints))
        collector = Collector(fingerprints, set(options.own), result["counts"])
        schemas = {}
        for installation in installations:
            before = result["counts"]["snapshots"]
            collector.snapshots(installation)
            described = read_schemas(installation, result["counts"])
            schemas[installation.installation_id] = described
            seen_phrases: set[str] = set()
            seen_dicts: set[str] = set()
            for schema in described:
                collector.phrase_tables(installation, schema["_phrases"], seen_phrases)
                collector.dictionaries(installation, schema["_dictionaries"], seen_dicts)
            fresh, total = installation.fresh(0)
            result["installations"].append({
                "front_end": installation.front_end, "sync": installation.sync_state, "schemas": len(described),
                "snapshots": result["counts"]["snapshots"] - before, "databases": total,
                "databases_without_snapshot": total - fresh,
                "snapshot_age_minutes": None if installation.synced_at is None
                else max(0, int((now - installation.synced_at) // 60))})
            if total - fresh:
                result["counts"]["notes"].append(
                    f"{installation.front_end}: {total - fresh} of {total} learned-word databases have no snapshot")
        result["packed"] = collector.packed
        if not collector.payload:
            raise Stop(4, "nothing to pack: no snapshot, own phrase table or own dictionary was found")
        if len(collector.payload) > MAX_FILES:
            raise Stop(4, f"{len(collector.payload)} files are more than a habits file holds ({MAX_FILES})")
        manifest = build_manifest(installations, schemas, collector, now)
        if options.dry_run:
            result["status"] = "dry-run"
        else:
            target = Path(options.output).expanduser() if options.output else desktop_folder(env, system) / OUTPUT_NAME
            result["size"] = write_habits(target, manifest, collector.payload, now)
            result["output"] = str(target)
            result["status"] = "written"
        code = 0
    except Stop as stop:
        code = stop.code
        result["status"] = result["status"] or "stopped"
        result["message"] = str(stop)
    if options.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        if result.get("message"):
            print(result["message"], file=sys.stderr)
        if result["status"] in ("written", "dry-run"):
            print(report_text(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
