#!/usr/bin/env python3
"""Copies the habits file's schema and synthetic fixtures from a ReRime App checkout.

    python3 tests/habits/copy_from_rerime.py /path/to/re_rime           # copy and record
    python3 tests/habits/copy_from_rerime.py /path/to/re_rime --check   # compare only

The format of `*.rerimehabits` is owned by the ReRime App repository (format note
docs/architecture/keyboard/rerime-habits-format.md, IME-805). Its JSON Schema and the synthetic
fixtures (testdata/desktop-habits/, made by scripts/desktop-habits/make_fixtures.py, no
real dictionary text) are copied here so that tests/test_habits.py can check the Skill's
output against them without the App repository. SOURCE.json records the App commit and
every copied file's SHA-256; the tests require the copies to match it. Run this again
after the App changes the format or its fixtures, then make the tests pass.

--check exits 1 when the checkout's files differ from the copies (the App moved on).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COPIES = HERE / "rerime"
SOURCE = HERE / "SOURCE.json"
# App path -> path under tests/habits/rerime/
FILES = {
    "docs/architecture/keyboard/rerime-habits-manifest-v1.schema.json": "rerime-habits-manifest-v1.schema.json",
    "testdata/desktop-habits/expected.json": "expected.json",
    "testdata/desktop-habits/habits-sample.rerimehabits": "habits-sample.rerimehabits",
    "testdata/desktop-habits/habits-future-version.rerimehabits": "habits-future-version.rerimehabits",
    "testdata/desktop-habits/sync-two-installations.zip": "sync-two-installations.zip",
}
FOLDERS = {
    "testdata/desktop-habits/snapshots": "snapshots",
    "testdata/desktop-habits/manifests": "manifests",
}


def wanted(app: Path) -> dict[str, Path]:
    found = {target: app / source for source, target in FILES.items()}
    for source, target in FOLDERS.items():
        for path in sorted((app / source).iterdir()):
            if path.is_file():
                found[f"{target}/{path.name}"] = path
    return found


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("app", type=Path, help="a checkout of the ReRime App repository (re_rime)")
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()
    files = wanted(options.app)
    missing = [str(path) for path in files.values() if not path.is_file()]
    if missing:
        print("missing in the checkout: " + ", ".join(missing), file=sys.stderr)
        return 2
    recorded = json.loads(SOURCE.read_text(encoding="utf-8"))["files"] if SOURCE.exists() else {}
    if options.check:
        differences = sorted(set(recorded) ^ set(files))
        differences += sorted(name for name in files if name in recorded and digest(files[name]) != recorded[name])
        for name in differences:
            print(f"DIFFERENT {name}")
        print("EQUAL" if not differences else "DIFFERENT")
        return 0 if not differences else 1
    if COPIES.exists():
        shutil.rmtree(COPIES)
    for name, path in files.items():
        target = COPIES / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    commit = subprocess.run(["git", "-C", str(options.app), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    document = {"repository": "ReRime-IME/re_rime", "commit": commit,
                "note": "Copied by tests/habits/copy_from_rerime.py; do not edit by hand.",
                "files": {name: digest(COPIES / name) for name in sorted(files)}}
    SOURCE.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    print(f"copied {len(files)} files from {options.app} at {commit[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
