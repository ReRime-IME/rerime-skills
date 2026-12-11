---
name: rerime-habits
description: Bring a person's typing habits from desktop Rime - 小狼毫 Weasel on Windows, 鼠须管 Squirrel on macOS, fcitx5-rime or ibus-rime on Linux, with rime-ice (雾凇), Wanxiang (万象), Luna (朙月) or any other schema - to ReRime on iPhone. Runs the front end's own sync, then packs the learned words, the person's own phrase tables and dictionaries, and the schema settings into one 输入习惯.rerimehabits file on the desktop, which the person sends to the iPhone and opens with ReRime (从电脑导入). Use when the user wants to move, import, migrate or keep their Rime, 小狼毫, 鼠须管, 雾凇 or 万象 habits, learned words, user dictionary or custom phrases on ReRime or their iPhone, or mentions .rerimehabits.
---

# Desktop Rime habits for ReRime (从电脑导入)

One script does the work. It finds the person's Rime user folder, asks the front end to
write its learned words out (Rime's own sync), reads what the deployed schemas use, leaves
out the public dictionaries everyone has, and writes `输入习惯.rerimehabits` on the desktop.
The person sends that file to their iPhone and opens it with ReRime, which shows a preview
before it changes anything.

## Rules

- **Never read the words.** Do not open, print, search, summarise or copy any file in the
  Rime user folder, its `sync` folder or the habits file, and do not unzip the habits file.
  They hold what the person typed. Run the script; it prints counts and dictionary names
  only. Repeat those, nothing else.
- Change nothing in the Rime folder yourself. The script only reads it; the front end's sync
  is the one write, and it is the same as the front end's own menu item.
- Nothing goes over the network. Do not upload, paste or send the file anywhere; the person
  sends it to their own iPhone.
- Dictionaries made by other people stay theirs: the habits file is for the person's own
  phone. Say so if they plan to share it.

## Steps

1. **Python.** The script needs Python 3.8 or later and nothing else
   (`python3 --version`; on Windows `py -3 --version`). If there is none, help the person
   install it from python.org or their system's package manager, or use the manual route
   at the end.
2. **Run it** (on Windows use `py -3` for `python3`):
   ```bash
   python3 "<this skill's directory>/scripts/make_habits.py"
   ```
   It picks the front end of this system (Weasel on Windows, Squirrel on macOS, fcitx5-rime
   and ibus-rime on Linux), runs its sync and waits for it. Exit codes:
   - **0**: written. Go to step 3.
   - **3**: the front end has to sync from its own menu. The script prints which menu item
     (鼠须管 → 同步用户数据, 小狼毫 → 用户资料同步, fcitx5 → 同步, ibus → 同步). Ask the
     person to click it, wait until they say it is done, then run again with `--no-sync`.
     On Linux this is normal while the input method is running, because only one program
     can open Rime's databases at a time.
   - **2**: no Rime user folder was found where the front end keeps it. Ask the person where
     it is (小狼毫 lets them choose another folder) and run with `--user-folder "<folder>"`.
   - **4**: nothing to pack: no learned words, own phrases or own dictionaries.
3. **Ask about unrecognised dictionaries.** The report lists every packed dictionary by
   name with its row count, marked `user` or `unrecognised`. A dictionary the script does
   not know is packed and marked `unrecognised`; ReRime lists those one by one so the
   person can tick what to add. Show the person the names and counts and ask which, if any,
   they made themselves. For each one they name, run again with `--own NAME` and
   `--no-sync` (the sync already ran). Do not guess from a name.
4. **Report** in the person's language: the learned-word rows, phrase tables and
   dictionaries packed, what was left out as public or shared with the front end, the
   script's notes, and the file's place and size.
5. **Send it to the iPhone.**
   - **On a Mac:** `open -R "<file>"` shows it in Finder; Share → AirDrop → their iPhone.
   - **On Windows or Linux:** send it to themselves by a messenger, mail or a cloud drive
     they use, or copy it into iCloud Drive.
   - **On the iPhone:** open the file with ReRime (tap it in AirDrop, Files, mail or the
     messenger and choose ReRime). ReRime shows what it will bring and writes nothing until
     the person confirms. This needs a ReRime version with 从电脑导入.

## Options

| Option | Use |
| --- | --- |
| `--front-end weasel\|squirrel\|fcitx5-rime\|ibus-rime` | Only this front end (Linux with both installed: both are packed by default) |
| `--user-folder DIR` | A Rime user folder somewhere else; the front end is read from its `installation.yaml` |
| `--no-sync` | Use the snapshots as they are (after a menu sync, or when the sync cannot run) |
| `--own NAME` | A packed dictionary the person made themselves (repeat for several) |
| `--output FILE` | Write somewhere other than the desktop |
| `--dry-run` | Count only; write nothing |
| `--json` | The report as JSON, for reading the counts exactly |
| `--wait SECONDS` | How long to wait for Squirrel's sync (default 120) |

## What the file carries

- **Learned words**: every learned-word snapshot Rime's sync wrote for this computer
  (`sync/<installation_id>/*.userdb.txt`), deleted words included as Rime marks them.
  ReRime converts them to its own spelling and caps their weight, so the phone's own
  habits stay ahead; one import reaches 全拼, 九宫格 and 小鹤双拼.
- **Own phrases**: the phrase tables the schemas in use read (`custom_phrase.txt` and the
  like), unless the file is a project's unchanged sample. They go to 我的词条.
- **Own dictionaries**: dictionaries the schemas in use load that are not public. They are
  offered in 我的词条, ticked one by one.
- **Settings**: per schema, the double Pinyin type, fuzzy pairs and the
  simplified/traditional switch. ReRime offers 小鹤双拼 only when the desktop used it.

Left out: public dictionaries (recognised by content or by the path their project ships
them at; the list is `scripts/public_dictionaries.json` and covers rime-ice, Wanxiang and
its data repository, rime-frost, Luna and the other official Rime packages), dictionaries
in the front end's own data folder, themes, Lua, key bindings and other front-end settings.

## Without an agent or Python

In the front end's menu choose its sync item (above), then zip the folder
`sync/<installation_id>` inside the Rime user folder (or the sync folder set in
`installation.yaml`) and send the zip to the iPhone the same way. ReRime reads every learned
word and the top-level phrase tables from it, but not the schemas' settings or dictionaries
kept in sub-folders.
