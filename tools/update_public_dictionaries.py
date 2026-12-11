#!/usr/bin/env python3
"""Rebuilds the rerime-habits Skill's list of public Rime dictionaries.

    GITHUB_TOKEN=$(gh auth token) python3 tools/update_public_dictionaries.py [--keep-downloads DIR]

The Skill leaves out a dictionary or phrase table it recognises as published by a known
project, so the habits file carries only the person's own words. It recognises a file in two
ways (see SOURCES below):

- by content: the file's git blob SHA-1 (`git hash-object`) equals one of a release's files;
- by layout: the file sits at a path a project ships (for example `cn_dicts/base.dict.yaml`)
  and its `name:` is that file's name. This covers releases the list does not hold yet.
  Paths a project ships as a template for the person's own words (`custom_phrase.*`) are
  never recognised by layout, only by content (that is, unchanged).

Release trees are read through the GitHub API (no download). Release packages (zips) of the
latest release are downloaded into a temporary folder, hashed and deleted. Only file names,
sizes and hashes are written; no dictionary text. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "plugins/rerime-habits/skills/rerime-habits/scripts/public_dictionaries.json"

# id, repository, how many tags or file versions, which release packages to hash, the paths
# that are templates for the person's own words.
SOURCES = [
    {"id": "rime-ice", "name": "雾凇拼音 rime-ice", "repository": "iDvel/rime-ice", "tags": 8,
     "tag_filter": lambda tag: tag[:2] == "20", "packages": ["full.zip", "all_dicts.zip"],
     "own": ["custom_phrase.txt", "custom_phrase_double.txt"]},
    {"id": "wanxiang", "name": "万象拼音 rime_wanxiang", "repository": "amzxyz/rime_wanxiang", "tags": 12,
     "tag_filter": lambda tag: tag.startswith("v"), "packages": "rime-wanxiang-*.zip",
     "own": ["custom_phrase.txt", "custom_phrase.dict.yaml"]},
    {"id": "wanxiang-data", "name": "万象拼音数据 rime-wanxiang-data (optional and traditional dictionaries)",
     "repository": "amzxyz/rime-wanxiang-data", "history": 4, "paths": r"^dicts(_hant)?/[^/]+\.dict\.yaml$"},
    {"id": "rime-frost", "name": "白霜拼音 rime-frost", "repository": "gaboolic/rime-frost", "tags": 4,
     "tag_filter": lambda tag: tag[:1].isdigit(), "packages": ["rime-frost-schemas.zip"],
     "own": ["custom_phrase.txt", "cn_dicts_common/user.dict.yaml"]},
    {"id": "luna-pinyin", "name": "朙月拼音 rime-luna-pinyin", "repository": "rime/rime-luna-pinyin", "history": 6},
    {"id": "terra-pinyin", "name": "地球拼音 rime-terra-pinyin", "repository": "rime/rime-terra-pinyin", "history": 4},
    {"id": "pinyin-simp", "name": "袖珍简化字拼音 rime-pinyin-simp", "repository": "rime/rime-pinyin-simp", "history": 4},
    {"id": "cangjie", "name": "倉頡 rime-cangjie", "repository": "rime/rime-cangjie", "history": 4},
    {"id": "stroke", "name": "五筆畫 rime-stroke", "repository": "rime/rime-stroke", "history": 4},
    {"id": "wubi", "name": "五笔86 rime-wubi", "repository": "rime/rime-wubi", "history": 4},
]
SKIPPED_FOLDERS = ("opencc/", "lua/", "others/script/", ".github/")


def wanted(path: str) -> bool:
    if any(path.startswith(folder) or f"/{folder}" in path for folder in SKIPPED_FOLDERS):
        return False
    return path.endswith(".dict.yaml") or (path.endswith(".txt") and path not in ("version.txt", "LICENSE.txt"))


def api(path: str):
    request = urllib.request.Request(f"https://api.github.com/{path}", headers={"Accept": "application/vnd.github+json"})
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def tree(repository: str, ref: str) -> list[tuple[str, int, str]]:
    found = api(f"repos/{repository}/git/trees/{ref}?recursive=1")
    if found.get("truncated"):
        raise SystemExit(f"tree of {repository}@{ref} is truncated")
    return [(item["path"], item["size"], item["sha"]) for item in found["tree"]
            if item["type"] == "blob" and wanted(item["path"])]


def package_files(url: str, folder: Path) -> list[tuple[str, int, str]]:
    """(path, size, blob sha1) of the wanted members of a release zip, its top folder removed."""
    target = folder / "package.zip"
    request = urllib.request.Request(url, headers={"Accept": "application/octet-stream"})
    with urllib.request.urlopen(request, timeout=600) as response, open(target, "wb") as out:
        shutil.copyfileobj(response, out, 1 << 20)
    found = []
    with zipfile.ZipFile(target) as archive:
        names = [info.filename for info in archive.infolist() if not info.is_dir()]
        tops = {name.split("/", 1)[0] for name in names}
        strip = len(tops) == 1 and all("/" in name for name in names)
        for info in archive.infolist():
            path = info.filename.split("/", 1)[1] if strip else info.filename
            if info.is_dir() or not wanted(path):
                continue
            data = archive.read(info)
            found.append((path, len(data), blob_sha1(data)))
    target.unlink()
    return found


def matches(name: str, pattern) -> bool:
    if isinstance(pattern, list):
        return name in pattern
    prefix, suffix = pattern.split("*")
    return name.startswith(prefix) and name.endswith(suffix)


def collect(source: dict, folder: Path) -> tuple[dict, list[dict]]:
    repository = source["repository"]
    files: list[dict] = []
    covers: list[str] = []
    layout: set[str] = set()

    def add(entries, label):
        for path, size, sha in entries:
            files.append({"blob": sha, "size": size, "source": source["id"], "path": path, "release": label})
            layout.add(path)

    if "tags" in source:
        releases = [release for release in api(f"repos/{repository}/releases?per_page=30")
                    if source["tag_filter"](release["tag_name"]) and not release["draft"]]
        releases = releases[: source["tags"]]
        for release in releases:
            add(tree(repository, release["tag_name"]), release["tag_name"])
            covers.append(release["tag_name"])
        latest = releases[0]
        for asset in latest["assets"]:
            if matches(asset["name"], source["packages"]):
                print(f"  {repository} {latest['tag_name']} {asset['name']} ({asset['size'] // 1048576} MB)", file=sys.stderr)
                add(package_files(asset["browser_download_url"], folder), f"{latest['tag_name']}/{asset['name']}")
                covers.append(f"{latest['tag_name']}/{asset['name']}")
    else:
        head = api(f"repos/{repository}/commits?per_page=1")[0]["sha"]
        pattern = re.compile(source.get("paths", r"."))
        paths = [path for path, _, _ in tree(repository, head) if pattern.search(path)]
        commits: dict[str, str] = {}
        for path in paths:
            for commit in api(f"repos/{repository}/commits?path={path}&per_page={source['history']}"):
                commits.setdefault(commit["sha"], commit["commit"]["committer"]["date"][:10])
        for sha, date in sorted(commits.items(), key=lambda item: item[1], reverse=True):
            add([entry for entry in tree(repository, sha) if entry[0] in paths], f"{sha[:10]} ({date})")
            covers.append(f"{sha[:10]} ({date})")
    own = set(source.get("own", []))
    summary = {"name": source["name"], "repository": repository, "covers": covers,
               "layout": sorted(path for path in layout if path not in own), "own": sorted(own)}
    return summary, files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    options = parser.parse_args()
    sources: dict[str, dict] = {}
    files: dict[str, dict] = {}
    with tempfile.TemporaryDirectory() as folder:
        for source in SOURCES:
            print(f"{source['repository']}", file=sys.stderr)
            summary, found = collect(source, Path(folder))
            sources[source["id"]] = summary
            for entry in found:
                known = files.setdefault(entry["blob"], {"size": entry["size"], "source": entry["source"],
                                                         "path": entry["path"], "releases": []})
                if entry["release"] not in known["releases"]:
                    known["releases"].append(entry["release"])
    document = {
        "schema": "rerime-habits.public-dictionaries",
        "version": 1,
        "updated": datetime.date.today().isoformat(),
        "hash": "git blob SHA-1 of the file's bytes, as `git hash-object` prints it",
        "sources": sources,
        "files": dict(sorted(files.items())),
    }
    options.output.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(files)} files from {len(sources)} sources -> {options.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
