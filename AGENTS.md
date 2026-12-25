# Working on this repository

Rules for people and agents who change these skills. To *use* a skill, read its `SKILL.md`.

## Always apply

- This repository is public. Commit no real user's words, dictionary, code table or path, and
  no source code of the ReRime App. Every fixture is synthetic.
- A script never uploads anything and never prints a word the user typed: counts only.
- Scripts need Python 3.8 or later and the standard library, nothing else.
- Do not change a user's input files; write a new file beside them or on the desktop.

## Layout

| Path | Holds |
| --- | --- |
| `plugins/<name>/skills/<name>/` | One skill: `SKILL.md` and its scripts |
| `.claude-plugin/marketplace.json` | The list of plugins |
| `tests/` | Tests; `habits/rerime/` and `parity/expected.json` are copies of what the App decides |
| `tools/` | Maintenance scripts |

## Goes with

- **The App decides.** The checkers say what ReRime's importer would do. When the App's rule
  changes, refresh the copies with `tests/habits/copy_from_rerime.py` and
  `tests/parity/compare.py`, then change the script; never edit a copy by hand.
- **A limit or format** is stated in the script, the `SKILL.md` and the README. Change all three.
- **Other projects pin a commit** of this repository for its checker, so keep the command line
  and the exit codes compatible.

## Check

`python3 -m unittest discover -s tests -v`
