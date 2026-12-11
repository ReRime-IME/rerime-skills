"""Synthetic desktop Rime user folders for the four front ends.

Every dictionary, phrase and schema here is invented for the tests; the learned-word
snapshots and the two user dictionaries come from the App's synthetic fixtures
(tests/habits/rerime/, copied by copy_from_rerime.py). No real dictionary text.

The Weasel folder is built so that the Skill must write the manifest of the App's sample
habits file (habits-sample.rerimehabits): same installation, schemas and payload.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

RERIME = Path(__file__).resolve().parent / "rerime"
WEASEL_ID = "7c1e0b52-4f3a-4d8e-9a61-2b5d8c0f3e17"
SQUIRREL_ID = "e4a9d7c3-1b26-4f50-8e3d-6a0c9b2f7d48"
FCITX5_ID = "5b0f6d1e-2c3a-4e4b-8f5a-9d7c6b5a4e3f"
IBUS_ID = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"

FUZZY = """\
    - derive/^([zcs])h/$1/
    - derive/^([zcs])([^h])/$1h$2/
    - derive/([^iu])an$/$1ang/
    - derive/([^iu])ang$/$1an/
    - derive/en$/eng/
    - derive/eng$/en/
"""
FULL_PINYIN = FUZZY + """\
    - abbrev/^([a-z]).+$/$1/
    - abbrev/^([zcs]h).+$/$1/
"""
# 小鹤双拼, written out from the published key map.
XIAOHE = FUZZY + """\
    - erase/^xx$/
    - xform/^([aoe])(ng)?$/$1$1$2/
    - xform/iu$/Q/
    - xform/(.)ei$/$1W/
    - xform/uan$/R/
    - xform/[uv]e$/T/
    - xform/un$/Y/
    - xform/^sh/U/
    - xform/^ch/I/
    - xform/^zh/V/
    - xform/uo$/O/
    - xform/ie$/P/
    - xform/i?ong$/S/
    - xform/ing$|uai$/K/
    - xform/(.)ai$/$1D/
    - xform/(.)en$/$1F/
    - xform/(.)eng$/$1G/
    - xform/[iu]ang$/L/
    - xform/(.)ang$/$1H/
    - xform/ian$/M/
    - xform/(.)an$/$1J/
    - xform/(.)ou$/$1Z/
    - xform/[iu]a$/X/
    - xform/iao$/N/
    - xform/(.)ao$/$1C/
    - xform/ui$/V/
    - xform/in$/B/
    - xlit/QWRTYUIOPSDFGHJKLZXCVBNM/qwrtyuiopsdfghjklzxcvbnm/
"""

ICE_TRANSLATORS = """\
engine:
  processors:
    - ascii_composer
    - speller
    - selector
  translators:
    - punct_translator
    - script_translator
    - lua_translator@*date_translator
    - table_translator@custom_phrase
    - table_translator@melt_eng
    - table_translator@my_words
    - table_translator@industry_terms
  filters:
    - simplifier@traditionalize
    - uniquifier
translator:
  dictionary: rime_ice
  enable_user_dict: true
custom_phrase:
  dictionary: ""
  user_dict: custom_phrase
  db_class: stabledb
melt_eng:
  dictionary: melt_eng
my_words:
  dictionary: my_words
  enable_user_dict: false
industry_terms:
  dictionary: industry_terms
  enable_user_dict: false
traditionalize:
  option_name: traditionalization
  opencc_config: s2t.json
switches:
  - name: ascii_mode
    states: [中, Ａ]
  - name: traditionalization
    states: [简, 繁]
"""


def schema(schema_id: str, name: str, body: str, algebra: str) -> str:
    return (f"# Rime schema\n# encoding: utf-8\n\nschema:\n  schema_id: {schema_id}\n  name: \"{name}\"\n"
            f"  version: \"1\"\n{body}speller:\n  alphabet: zyxwvutsrqponmlkjihgfedcba\n  algebra:\n{algebra}")


def dictionary(name: str, rows: list[str], imports: list[str] | None = None) -> str:
    head = f"# Rime dictionary\n# encoding: utf-8\n---\nname: {name}\nversion: \"1\"\nsort: by_weight\n"
    if imports:
        head += "import_tables:\n" + "".join(f"  - {item}  # synthetic\n" for item in imports)
    return head + "...\n" + "".join(row + "\n" for row in rows)


def write(path: Path, text: str | bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


def from_zip(archive: Path, prefix: str, target: Path):
    with zipfile.ZipFile(archive) as source:
        for info in source.infolist():
            if info.filename.startswith(prefix) and not info.is_dir():
                write(target / info.filename[len(prefix):], source.read(info))


def zip_member(archive: Path, name: str) -> bytes:
    with zipfile.ZipFile(archive) as source:
        return source.read(name)


def deployed(folder: Path, schemas: dict[str, str], listed: list[str]):
    write(folder / "build" / "default.yaml",
          "config_version: \"1\"\nschema_list:\n" + "".join(f"  - schema: {item}\n" for item in listed)
          + "menu:\n  page_size: 6\n")
    for schema_id, text in schemas.items():
        write(folder / "build" / f"{schema_id}.schema.yaml", text)


def databases(folder: Path, names: list[str]):
    for name in names:
        (folder / f"{name}.userdb").mkdir(parents=True, exist_ok=True)
        write(folder / f"{name}.userdb" / "CURRENT", "MANIFEST-000001\n")


def weasel(folder: Path):
    """The App's sample installation: rime-ice with 小鹤双拼, own and unrecognised dictionaries."""
    sync = RERIME / "sync-two-installations.zip"
    from_zip(sync, f"sync/{WEASEL_ID}/", folder / "sync" / WEASEL_ID)
    write(folder / "installation.yaml", zip_member(sync, f"sync/{WEASEL_ID}/installation.yaml"))
    write(folder / "custom_phrase.txt", zip_member(sync, f"sync/{WEASEL_ID}/custom_phrase.txt"))
    sample = RERIME / "habits-sample.rerimehabits"
    write(folder / "my_words.dict.yaml", zip_member(sample, "dicts/my_words.dict.yaml"))
    write(folder / "industry_terms.dict.yaml", zip_member(sample, "dicts/industry_terms.dict.yaml"))
    # Shipped by rime-ice at these paths: left out by layout although the words are invented.
    write(folder / "rime_ice.dict.yaml", dictionary("rime_ice", [], ["cn_dicts/base", "cn_dicts/8105"]))
    write(folder / "cn_dicts" / "base.dict.yaml", dictionary("base", ["测试\tce shi\t10"]))
    write(folder / "cn_dicts" / "8105.dict.yaml", dictionary("8105", ["测\tce\t10"]))
    write(folder / "melt_eng.dict.yaml", dictionary("melt_eng", ["example\texample\t1"]))
    deployed(folder, {
        "rime_ice": schema("rime_ice", "雾凇拼音", ICE_TRANSLATORS, FULL_PINYIN),
        "double_pinyin_flypy": schema("double_pinyin_flypy", "小鹤双拼", ICE_TRANSLATORS, XIAOHE),
        "melt_eng": schema("melt_eng", "Easy English", "translator:\n  dictionary: melt_eng\n", "    - xlit/A/a/\n"),
    }, ["rime_ice", "double_pinyin_flypy"])
    databases(folder, ["rime_ice", "melt_eng"])


def squirrel(folder: Path, shared: Path):
    """Luna and terra from the front end's own data, Wanxiang Pro (小鹤), Wubi in flow style."""
    sync = RERIME / "sync-two-installations.zip"
    from_zip(sync, f"sync/{SQUIRREL_ID}/", folder / "sync" / SQUIRREL_ID)
    write(folder / "installation.yaml", zip_member(sync, f"sync/{SQUIRREL_ID}/installation.yaml"))
    write(shared / "luna_pinyin.dict.yaml", dictionary("luna_pinyin", ["測\tce\t1"]))
    write(shared / "wubi86.dict.yaml", dictionary("wubi86", ["测\tiaaa\t1"]))
    write(folder / "terra_pinyin.dict.yaml", dictionary("terra_pinyin", ["測\tce4\t1"]))
    write(folder / "wanxiang_pro.dict.yaml",
          dictionary("wanxiang_pro", [], ["dicts/jichu", "dicts/vendor_terms", "dicts/team_all"]))
    write(folder / "dicts" / "team_all.dict.yaml", dictionary("team_all", [], ["dicts/team_words"]))
    write(folder / "dicts" / "jichu.dict.yaml", dictionary("jichu", ["测试\tcè shì\t1"]))
    write(folder / "dicts" / "vendor_terms.dict.yaml", dictionary("vendor_terms", ["示例\tshì lì\t1"]))
    write(folder / "dicts" / "team_words.dict.yaml",
          dictionary("team_words", ["样例甲\tyàng lì jiǎ\t1", "样例乙\tyàng lì yǐ\t1"]))
    write(folder / "custom_phrase.dict.yaml", dictionary("custom_phrase", ["示例短语\tslh\t1"]))
    luna = """\
engine:
  translators:
    - punct_translator
    - script_translator
  filters:
    - simplifier
translator:
  dictionary: luna_pinyin
switches:
  - name: simplification
    states: [ 漢字, 汉字 ]
"""
    terra = """\
engine:
  translators: [punct_translator, script_translator]
  filters: [simplifier, uniquifier]
translator: {dictionary: terra_pinyin, enable_user_dict: true}
switches:
  - {name: simplification, reset: 1, states: [漢字, 汉字]}
"""
    wanxiang = """\
engine:
  translators:
    - plugin_script_translator@translator
    - table_translator@custom_phrase
translator:
  dictionary: wanxiang_pro
  "user_dict": 'wanxiang_pro'
custom_phrase:
  dictionary: custom_phrase
  enable_user_dict: false
switches:
  - options: [s2s, s2t, s2hk]
    reset: 0
"""
    wubi = """\
engine:
  translators: [punct_translator, reverse_lookup_translator, table_translator]
  filters: [uniquifier]
translator: {dictionary: wubi86, enable_sentence: true, enable_user_dict: true}
reverse_lookup:
  dictionary: pinyin_simp
  prefix: "`"
  tips: |
    〔拼音〕
"""
    deployed(folder, {
        "luna_pinyin": schema("luna_pinyin", "朙月拼音", luna, FULL_PINYIN),
        "terra_pinyin": schema("terra_pinyin", "地球拼音", terra,
                               "    - xform/([aeiou])(ng?|r)([1234])/$1$3$2/\n    - derive/[1-5]//\n"),
        "wanxiang_pro": schema("wanxiang_pro", "万象拼音Pro", wanxiang, XIAOHE),
        "wubi86": schema("wubi86", "五笔86", wubi, "    - xlit/A/a/\n"),
    }, ["luna_pinyin", "terra_pinyin", "wanxiang_pro", "wubi86"])
    databases(folder, ["luna_pinyin", "terra_pinyin", "wanxiang_pro", "wubi86"])


def linux(folder: Path, code_name: str, installation_id: str, crlf: bool = False):
    """fcitx5-rime or ibus-rime: rime-ice full Pinyin with its English dictionary."""
    write(folder / "installation.yaml",
          f"distribution_code_name: {code_name}\ndistribution_name: {code_name}\ndistribution_version: 5.1.0\n"
          f"installation_id: \"{installation_id}\"\nrime_version: 1.11.2\nsync_dir: sync\n")
    for source, name in (("rime-ice.userdb.txt", "rime_ice"), ("melt-eng.userdb.txt", "melt_eng")):
        data = (RERIME / "snapshots" / source).read_bytes()
        if crlf:
            data = b"\xef\xbb\xbf" + data.replace(b"\n", b"\r\n")
        write(folder / "sync" / installation_id / f"{name}.userdb.txt", data)
    write(folder / "custom_phrase.txt", zip_member(RERIME / "sync-two-installations.zip",
                                                   f"sync/{WEASEL_ID}/custom_phrase.txt"))
    write(folder / "rime_ice.dict.yaml", dictionary("rime_ice", [], ["cn_dicts/base"]))
    write(folder / "cn_dicts" / "base.dict.yaml", dictionary("base", ["测试\tce shi\t10"]))
    write(folder / "melt_eng.dict.yaml", dictionary("melt_eng", ["example\texample\t1"]))
    body = ICE_TRANSLATORS.replace("    - table_translator@my_words\n    - table_translator@industry_terms\n", "")
    deployed(folder, {"rime_ice": schema("rime_ice", "雾凇拼音", body, FULL_PINYIN)}, ["rime_ice"])
    databases(folder, ["rime_ice", "melt_eng"])


def build(front_end: str, home: Path) -> dict:
    """Builds the front end's folders under `home`; returns the environment that finds them."""
    env = {"HOME": str(home), "PATH": ""}
    if front_end == "weasel":
        appdata = home / "AppData" / "Roaming"
        weasel(appdata / "Rime")
        env.update({"APPDATA": str(appdata), "USERPROFILE": str(home)})
    elif front_end == "squirrel":
        squirrel(home / "Library" / "Rime", home / "Squirrel.app" / "Contents" / "SharedSupport")
    elif front_end == "fcitx5-rime":
        linux(home / ".local" / "share" / "fcitx5" / "rime", "fcitx-rime", FCITX5_ID)
    elif front_end == "ibus-rime":
        linux(home / ".config" / "ibus" / "rime", "ibus-rime", IBUS_ID, crlf=True)
    return env


def read_zip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}
