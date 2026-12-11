"""Tests for the rerime-habits Skill's script. Run from the repository root:

    python3 -m unittest discover -s tests -v

Each front end gets a synthetic Rime user folder (tests/habits/rime_folders.py) under a
temporary home; the script runs against it and its habits file is checked against the
App's v1 manifest schema and fixtures (tests/habits/rerime/, copied from the App by
tests/habits/copy_from_rerime.py). No real dictionary text is used.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins/rerime-habits/skills/rerime-habits"
HABITS = ROOT / "tests/habits"
sys.path.insert(0, str(HABITS))

import rime_folders  # noqa: E402
import schema_check  # noqa: E402

spec = importlib.util.spec_from_file_location("make_habits", SKILL / "scripts/make_habits.py")
habits = importlib.util.module_from_spec(spec)
spec.loader.exec_module(habits)

SYSTEMS = {"weasel": "windows", "squirrel": "macos", "fcitx5-rime": "linux", "ibus-rime": "linux"}
SAMPLE = HABITS / "rerime" / "habits-sample.rerimehabits"


def blob(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Home:
    """A temporary home with one front end's synthetic Rime folders, and a run of the script in it."""

    def __init__(self, front_end: str):
        self.front_end = front_end
        self.folder = tempfile.TemporaryDirectory()
        self.home = Path(self.folder.name)
        self.env = rime_folders.build(front_end, self.home)
        (self.home / "Desktop").mkdir()
        self.output = self.home / "Desktop" / habits.OUTPUT_NAME
        # A test fingerprint list: the real one plus a synthetic "vendor" dictionary by content.
        document = json.loads(habits.FINGERPRINTS.read_text(encoding="utf-8"))
        vendor = rime_folders.dictionary("vendor_terms", ["示例\tshì lì\t1"]).encode("utf-8")
        document["files"][blob(vendor)] = {"size": len(vendor), "source": "test", "path": "dicts/vendor_terms.dict.yaml",
                                           "releases": ["test"]}
        self.fingerprints = self.home / "fingerprints.json"
        self.fingerprints.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    def user_folder(self) -> Path:
        return {"weasel": self.home / "AppData/Roaming/Rime", "squirrel": self.home / "Library/Rime",
                "fcitx5-rime": self.home / ".local/share/fcitx5/rime",
                "ibus-rime": self.home / ".config/ibus/rime"}[self.front_end]

    def run(self, *arguments, env=None):
        saved = habits.SQUIRREL_APPS, habits.LINUX_SHARED
        habits.SQUIRREL_APPS = [str(self.home / "Squirrel.app")]
        habits.LINUX_SHARED = [str(self.home / "rime-data")]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = habits.main(["--json", "--fingerprints", str(self.fingerprints), *arguments],
                                   env=env or self.env, system=SYSTEMS[self.front_end])
        finally:
            habits.SQUIRREL_APPS, habits.LINUX_SHARED = saved
        return code, json.loads(out.getvalue())

    def close(self):
        self.folder.cleanup()


def executable(path: Path, script: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{script}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


# A stand-in for a front end's sync: rewrites every snapshot of the folder's installation
# (the folder is the working directory or argv[2]), after an optional delay.
FAKE_SYNC = """
import os, sys, time, pathlib, re
folder = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else os.getcwd())
delay = float(os.environ.get("FAKE_SYNC_DELAY", "0"))
if delay and os.fork():
    sys.exit(0)
time.sleep(delay)
identifier = re.search(r'installation_id: "([^"]+)"', (folder / "installation.yaml").read_text(encoding="utf-8")).group(1)
for path in (folder / "sync" / identifier).glob("*.userdb.txt"):
    path.write_bytes(path.read_bytes())
sys.exit(int(os.environ.get("FAKE_SYNC_EXIT", "0")))
"""


class FrontEnds(unittest.TestCase):
    def check(self, front_end: str, *arguments):
        home = Home(front_end)
        self.addCleanup(home.close)
        code, result = home.run("--no-sync", *arguments)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "written")
        self.assertEqual(result["output"], str(home.output))
        manifest, payload, problems = schema_check.check_habits_file(home.output.read_bytes())
        self.assertEqual(problems, [])
        return home, result, manifest, payload

    def test_weasel_writes_the_apps_sample(self):
        _, result, manifest, payload = self.check("weasel", "--own", "my_words")
        sample, sample_payload, problems = schema_check.check_habits_file(SAMPLE.read_bytes())
        self.assertEqual(problems, [])
        self.assertEqual(manifest["installations"][0]["schemas"], sample["installations"][0]["schemas"])
        for key in ("installation_id", "front_end", "distribution", "rime_version"):
            self.assertEqual(manifest["installations"][0][key], sample["installations"][0][key])
        by_path = lambda files: sorted(files, key=lambda entry: entry["path"])  # noqa: E731
        self.assertEqual(by_path(manifest["files"]), by_path(sample["files"]))
        self.assertEqual(payload, sample_payload)
        counts = result["counts"]
        self.assertEqual((counts["snapshots"], counts["snapshot_rows"], counts["deleted_rows"]), (2, 44, 3))
        self.assertEqual((counts["phrase_tables"], counts["dictionaries"], counts["own"], counts["unrecognised"]), (1, 2, 1, 1))
        self.assertEqual((counts["public_by_layout"], counts["public_by_content"], counts["shared"]), (4, 0, 0))
        self.assertEqual(manifest["producer"], {"name": "rerime-habits", "version": habits.PRODUCER["version"]})

    def test_weasel_without_own_marks_every_dictionary_unrecognised(self):
        _, result, manifest, _ = self.check("weasel")
        origins = {entry["name"]: entry.get("origin") for entry in manifest["files"] if entry["role"] == "dictionary"}
        self.assertEqual(origins, {"my_words": "unrecognised", "industry_terms": "unrecognised"})

    def test_squirrel(self):
        _, result, manifest, payload = self.check("squirrel")
        installation = manifest["installations"][0]
        self.assertEqual(installation["front_end"], "squirrel")
        self.assertEqual(installation["distribution"], {"name": "鼠鬚管", "code_name": "Squirrel", "version": "1.0.2"})
        self.assertEqual(installation["rime_version"], "1.12.0")
        schemas = {schema["schema_id"]: schema for schema in installation["schemas"]}
        self.assertEqual(list(schemas), ["luna_pinyin", "terra_pinyin", "wanxiang_pro", "wubi86"])
        self.assertEqual(schemas["luna_pinyin"]["speller"], {"kind": "full-pinyin", "double_pinyin": None,
                                                             "fuzzy_pairs": [["z", "zh"], ["c", "ch"], ["s", "sh"],
                                                                             ["an", "ang"], ["en", "eng"]]})
        self.assertTrue(schemas["luna_pinyin"]["traditional"])
        self.assertEqual(schemas["terra_pinyin"]["speller"]["kind"], "full-pinyin")
        self.assertFalse(schemas["terra_pinyin"]["traditional"])
        self.assertEqual(schemas["wanxiang_pro"]["speller"]["double_pinyin"], "xiaohe")
        self.assertEqual(schemas["wanxiang_pro"]["translators"],
                         [{"type": "script_translator", "dictionary": "wanxiang_pro", "user_dictionary": "wanxiang_pro"},
                          {"type": "table_translator", "dictionary": "custom_phrase", "user_dictionary": None}])
        self.assertEqual(schemas["wubi86"]["speller"], {"kind": "shape", "double_pinyin": None, "fuzzy_pairs": []})
        self.assertEqual(schemas["wubi86"]["translators"],
                         [{"type": "other", "dictionary": "pinyin_simp", "user_dictionary": None},
                          {"type": "table_translator", "dictionary": "wubi86", "user_dictionary": "wubi86"}])
        counts = result["counts"]
        self.assertEqual((counts["snapshots"], counts["snapshot_rows"], counts["deleted_rows"]), (4, 111, 7))
        self.assertEqual((counts["shared"], counts["public_by_layout"], counts["public_by_content"], counts["missing"]),
                         (2, 3, 1, 1))
        self.assertEqual(counts["skipped"]["empty"], 1)
        origins = {entry["name"]: entry.get("origin") for entry in manifest["files"] if entry["role"] == "dictionary"}
        self.assertEqual(origins, {"custom_phrase": "user", "team_words": "unrecognised"})
        for name in ("luna_pinyin", "terra_pinyin", "wanxiang_pro", "wubi86"):
            fixture = HABITS / "rerime" / "snapshots" / (name.replace("_", "-") + ".userdb.txt")
            self.assertEqual(payload[f"userdb/{name}.userdb.txt"], fixture.read_bytes())

    def test_fcitx5(self):
        _, result, manifest, _ = self.check("fcitx5-rime")
        installation = manifest["installations"][0]
        self.assertEqual((installation["front_end"], installation["installation_id"]), ("fcitx5-rime", rime_folders.FCITX5_ID))
        self.assertEqual(result["counts"]["snapshots"], 2)
        self.assertEqual([entry["role"] for entry in manifest["files"]], ["userdb", "userdb", "phrases"])

    def test_ibus_normalises_line_ends_and_byte_order_mark(self):
        _, result, manifest, payload = self.check("ibus-rime")
        self.assertEqual(manifest["installations"][0]["front_end"], "ibus-rime")
        self.assertEqual(payload["userdb/rime_ice.userdb.txt"],
                         (HABITS / "rerime/snapshots/rime-ice.userdb.txt").read_bytes())

    def test_output_never_carries_dictionary_text(self):
        home = Home("weasel")
        self.addCleanup(home.close)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = habits.main(["--no-sync", "--own", "my_words", "--fingerprints", str(home.fingerprints)],
                               env=home.env, system="windows")
        self.assertEqual(code, 0)
        printed = out.getvalue()
        words = set()
        for path in (HABITS / "rerime" / "snapshots").glob("*.userdb.txt"):
            words |= {line.split("\t")[1] for line in path.read_text(encoding="utf-8").splitlines() if "\t" in line
                      and not line.startswith("#") and not line.split("\t")[1].isascii()}
        words |= {"张小明"}
        self.assertTrue(words)
        for word in words:
            self.assertNotIn(word, printed)
        self.assertNotIn("\t", printed)
        self.assertRegex(printed, r"Learned words: 2 snapshots, 44 rows")

    def test_dry_run_writes_nothing(self):
        home = Home("squirrel")
        self.addCleanup(home.close)
        code, result = home.run("--no-sync", "--dry-run")
        self.assertEqual((code, result["status"]), (0, "dry-run"))
        self.assertFalse(home.output.exists())


class Sync(unittest.TestCase):
    def home(self, front_end):
        home = Home(front_end)
        self.addCleanup(home.close)
        snapshots = home.user_folder() / "sync"
        old = time.time() - 3600
        for path in snapshots.rglob("*.userdb.txt"):
            os.utime(path, (old, old))
        return home

    def test_linux_runs_rime_dict_manager_in_the_user_folder(self):
        for front_end in ("fcitx5-rime", "ibus-rime"):
            with self.subTest(front_end=front_end):
                home = self.home(front_end)
                executable(home.home / "bin" / "rime_dict_manager", FAKE_SYNC)
                env = dict(home.env, PATH=str(home.home / "bin"))
                code, result = home.run("--wait", "5", env=env)
                self.assertEqual(code, 0, result)
                self.assertEqual(result["installations"][0]["sync"], "synced")
                self.assertEqual(result["installations"][0]["snapshot_age_minutes"], 0)

    def test_linux_without_a_command_asks_for_the_menu(self):
        home = self.home("fcitx5-rime")
        code, result = home.run()
        self.assertEqual((code, result["status"]), (3, "sync-needed"))
        self.assertIn("Synchronize", result["sync_menu"]["fcitx5-rime"])
        self.assertFalse(home.output.exists())

    def test_linux_command_failure_asks_for_the_menu(self):
        home = self.home("ibus-rime")
        executable(home.home / "bin" / "rime_dict_manager", FAKE_SYNC)
        env = dict(home.env, PATH=str(home.home / "bin"), FAKE_SYNC_EXIT="1")
        code, result = home.run(env=env)
        self.assertEqual((code, result["installations"][0]["sync"]), (3, "failed"))

    def test_squirrel_sync_is_waited_for(self):
        home = self.home("squirrel")
        executable(home.home / "Squirrel.app/Contents/MacOS/Squirrel",
                   FAKE_SYNC.replace("sys.argv[2] if len(sys.argv) > 2 else os.getcwd()", f"{str(home.user_folder())!r}"))
        env = dict(home.env, FAKE_SYNC_DELAY="1.5")
        code, result = home.run("--wait", "15", env=env)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["installations"][0]["sync"], "synced")

    def test_squirrel_sync_that_skips_a_database(self):
        home = self.home("squirrel")
        script = FAKE_SYNC.replace("sys.argv[2] if len(sys.argv) > 2 else os.getcwd()", f"{str(home.user_folder())!r}")
        executable(home.home / "Squirrel.app/Contents/MacOS/Squirrel",
                   script.replace('glob("*.userdb.txt")', 'glob("wanxiang*.userdb.txt")'))
        code, result = home.run("--wait", "20")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["installations"][0]["sync"], "synced (1 of 4 snapshots rewritten)")
        self.assertEqual(result["counts"]["snapshots"], 4)

    def test_squirrel_not_running_times_out(self):
        home = self.home("squirrel")
        executable(home.home / "Squirrel.app/Contents/MacOS/Squirrel", "import sys\nsys.exit(0)\n")
        code, result = home.run("--wait", "2")
        self.assertEqual(code, 3)
        self.assertTrue(result["installations"][0]["sync"].startswith("incomplete (0 of 4"))

    def test_weasel_runs_its_deployer(self):
        home = self.home("weasel")
        deployer = home.home / "Program Files" / "Rime" / "weasel-0.16.3" / "WeaselDeployer.exe"
        executable(deployer, FAKE_SYNC.replace("sys.argv[2] if len(sys.argv) > 2 else os.getcwd()",
                                               f"{str(home.user_folder())!r}"))
        env = dict(home.env, ProgramFiles=str(home.home / "Program Files"))
        self.assertEqual(habits.sync_command(habits.Installation("weasel", home.user_folder(), env), env)[0],
                         [str(deployer), "/sync"])
        code, result = home.run("--wait", "5", env=env)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["installations"][0]["sync"], "synced")


class Locations(unittest.TestCase):
    def test_user_folders(self):
        env = {"HOME": "/h", "APPDATA": "C:/Users/p/AppData/Roaming"}
        self.assertEqual(habits.candidate_folders("weasel", env)[-1], Path("C:/Users/p/AppData/Roaming/Rime"))
        self.assertEqual(habits.candidate_folders("squirrel", env), [Path("/h/Library/Rime")])
        self.assertEqual(habits.candidate_folders("fcitx5-rime", env)[0], Path("/h/.local/share/fcitx5/rime"))
        self.assertEqual(habits.candidate_folders("fcitx5-rime", dict(env, XDG_DATA_HOME="/x"))[0], Path("/x/fcitx5/rime"))
        self.assertEqual(habits.candidate_folders("ibus-rime", env), [Path("/h/.config/ibus/rime")])

    def test_no_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = habits.main(["--json"], env={"HOME": folder}, system="linux")
            self.assertEqual(code, 2)
            self.assertIn("no Rime user folder", json.loads(out.getvalue())["message"])

    def test_user_folder_option_reads_the_front_end_from_installation_yaml(self):
        home = Home("ibus-rime")
        self.addCleanup(home.close)
        code, result = home.run("--no-sync", "--user-folder", str(home.user_folder()), "--dry-run",
                                env={"HOME": str(home.home / "elsewhere")})
        self.assertEqual(code, 0, result)
        self.assertEqual(result["installations"][0]["front_end"], "ibus-rime")


class Yaml(unittest.TestCase):
    def test_block_flow_and_scalars(self):
        text = """\
# comment
a: 1
b: "x # not a comment"   # comment
c: 'it''s'
d: [one, "two", {k: v}]
e:
  - f: 1
    g: [1, 2]
  - plain text
  -
    h: yes
i: |
  line one
  line two
j: {dictionary: x, enable_user_dict: false}
k:
- p
- q
"l/m": "\\u6d4b"
...
ignored: after document end
"""
        self.assertEqual(habits.load_yaml(text), {
            "a": 1, "b": "x # not a comment", "c": "it's", "d": ["one", "two", {"k": "v"}],
            "e": [{"f": 1, "g": [1, 2]}, "plain text", {"h": True}], "i": "line one\nline two",
            "j": {"dictionary": "x", "enable_user_dict": False}, "k": ["p", "q"], "l/m": "测"})

    def test_algebra_rules_keep_regex_text(self):
        node = habits.load_yaml("algebra:\n  - xform/^([aoe])(ng)?$/$1$1$2/\n  - derive/ing$|uai$/K/\n")
        self.assertEqual(node["algebra"], ["xform/^([aoe])(ng)?$/$1$1$2/", "derive/ing$|uai$/K/"])


class Speller(unittest.TestCase):
    def schema(self, algebra: str, schema_id="s", translator="script_translator", dictionary="x"):
        return habits.speller(habits.load_yaml(f"speller:\n  algebra:\n{algebra}"), schema_id,
                              {"type": translator, "dictionary": dictionary})

    def test_xiaohe_and_other_double_pinyin(self):
        self.assertEqual(self.schema(rime_folders.XIAOHE)["double_pinyin"], "xiaohe")
        ziranma = rime_folders.XIAOHE.replace("xform/(.)ai$/$1D/", "xform/(.)ai$/$1L/")
        self.assertEqual(self.schema(ziranma, "double_pinyin")["double_pinyin"], "ziranma")
        self.assertEqual(self.schema(ziranma, "double_pinyin_mspy")["double_pinyin"], "microsoft")
        self.assertEqual(self.schema(ziranma, "my_scheme")["double_pinyin"], "other")

    def test_kinds(self):
        self.assertEqual(self.schema(rime_folders.FULL_PINYIN)["kind"], "full-pinyin")
        self.assertEqual(self.schema("    - xlit/A/a/\n", "melt_eng", "table_translator", "melt_eng")["kind"], "english")
        self.assertEqual(self.schema("    - xlit/A/a/\n", "cangjie5", "table_translator", "cangjie5")["kind"], "shape")
        bopomofo = "    - xform/^zh/ㄓ/\n    - xform/^ch/ㄔ/\n    - xform/uang$/ㄨㄤ/\n    - xform/[a-z]+/ㄅ/\n"
        self.assertEqual(self.schema(bopomofo, "bopomofo")["kind"], "other")

    def test_fuzzy_pairs(self):
        algebra = ("    - derive/^n/l/\n    - derive/^l/n/\n    - derive/([ei])n$/$1ng/\n    - derive/^f/h/\n"
                   "    - derive/^([nl])ve$/$1ue/\n")
        self.assertEqual(self.schema(algebra)["fuzzy_pairs"], [["l", "n"], ["f", "h"], ["en", "eng"], ["in", "ing"]])

    def test_traditional_from_user_options(self):
        schema = habits.load_yaml("engine:\n  filters: [simplifier]\nswitches:\n  - name: simplification\n    states: [a, b]\n")
        self.assertTrue(habits.traditional(schema, "luna_pinyin", {}))
        self.assertFalse(habits.traditional(schema, "luna_pinyin", {"simplification": True}))
        schema = habits.load_yaml("engine:\n  filters: [simplifier@t]\nt: {option_name: trad, opencc_config: s2tw.json}\n")
        self.assertTrue(habits.traditional(schema, "rime_ice", {"trad": True}))
        self.assertFalse(habits.traditional(schema, "rime_ice", {}))


class Fingerprints(unittest.TestCase):
    def test_list_covers_current_releases(self):
        document = json.loads(habits.FINGERPRINTS.read_text(encoding="utf-8"))
        self.assertEqual((document["schema"], document["version"]), ("rerime-habits.public-dictionaries", 1))
        sources = document["sources"]
        for source in ("rime-ice", "wanxiang", "wanxiang-data", "rime-frost", "luna-pinyin", "terra-pinyin",
                       "cangjie", "stroke", "wubi", "pinyin-simp"):
            self.assertIn(source, sources)
            self.assertTrue(sources[source]["covers"])
        self.assertIn("2026.06.30", sources["rime-ice"]["covers"])
        self.assertIn("v18.2.4", sources["wanxiang"]["covers"])
        self.assertTrue(any(item.startswith("v18.2.4/rime-wanxiang-") for item in sources["wanxiang"]["covers"]))
        for sha, entry in document["files"].items():
            self.assertRegex(sha, r"^[0-9a-f]{40}$")
            self.assertIn(entry["source"], sources)
        for source in sources.values():
            self.assertFalse(set(source["layout"]) & set(source["own"]))

    def test_templates_are_recognised_only_unchanged(self):
        prints = habits.Fingerprints(habits.FINGERPRINTS)
        self.assertEqual(prints.recognise("cn_dicts/base.dict.yaml", "0" * 40, "base"), "layout")
        self.assertIsNone(prints.recognise("cn_dicts/base.dict.yaml", "0" * 40, "mine"))
        self.assertIsNone(prints.recognise("custom_phrase.txt", "0" * 40, None))
        self.assertIsNone(prints.recognise("custom_phrase.dict.yaml", "0" * 40, "custom_phrase"))


class AppFixtures(unittest.TestCase):
    """The copies of the App's schema and fixtures, and this repository's check of them."""

    def test_copies_match_source_json(self):
        recorded = json.loads((HABITS / "SOURCE.json").read_text(encoding="utf-8"))["files"]
        found = {path.relative_to(HABITS / "rerime").as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in (HABITS / "rerime").rglob("*") if path.is_file()}
        self.assertEqual(found, recorded)

    def test_schema_check_agrees_with_the_apps_manifests(self):
        schema = schema_check.load_schema()
        manifests = HABITS / "rerime" / "manifests"
        self.assertEqual(schema_check.errors(json.loads((manifests / "sample.json").read_text(encoding="utf-8")), schema), [])
        invalid = sorted(manifests.glob("invalid-*.json"))
        self.assertGreaterEqual(len(invalid), 8)
        for path in invalid:
            with self.subTest(path=path.name):
                self.assertNotEqual(schema_check.errors(json.loads(path.read_text(encoding="utf-8")), schema), [])
        _, _, problems = schema_check.check_habits_file((HABITS / "rerime" / "habits-future-version.rerimehabits").read_bytes())
        self.assertNotEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
