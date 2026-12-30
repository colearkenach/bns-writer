"""Character Editor (Dec 2026): reads and writes the game's character assets (Assets/Resources/Characters) directly.

Leaders live in Characters/Leaders/<ISO>/<asset>.asset, other characters (ministers, generals, reporters) in
Characters/Non-Leaders. Both are BaseCharacter assets. Saving changes only the lines of the fields that changed and
keeps the previous file in WriterDrafts/.history/project, like Put in the game does for pictures. A new character is a
new .asset and .meta (a fresh guid) in the right folder; Unity imports both.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from pathlib import Path

import unity_yaml as uy

SCRIPT_GUID = "4f8c118730b02504ab6455b5611e431a"          # BaseCharacter.cs
# BaseCharacter's fields in the order the script declares them (missing ones are added in this order).
ORDER = ["characterName", "countryNewName", "countryMapLabel", "countryISO", "characterIdeologyName", "characterIdeology",
         "subIdeologyFlavor", "extremity", "characterDescription", "characterIcon", "characterFlag", "breakawayFlag",
         "characterPathList", "breakawayLeader", "hesitanceModifier", "alwaysInFaction", "alwaysInFactionAs", "pulp",
         "filler", "goneFlags", "notAPerson"]
TEXT_FIELDS = {"name": "characterName", "country_name": "countryNewName", "map_label": "countryMapLabel", "iso": "countryISO",
               "ideology_name": "characterIdeologyName", "sub_ideology": "subIdeologyFlavor",
               "description": "characterDescription"}
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,63}$")
FLAG_RE = re.compile(r"^[A-Za-z0-9_]{1,120}$")
ISO_RE = re.compile(r"^[A-Z][A-Z0-9]{1,3}(?:_[A-Za-z0-9]+)?$")
_GUID = re.compile(r"^guid:\s*([0-9a-f]{32})", re.M)
_REF = re.compile(r"\{fileID:\s*(-?\d+)(?:,\s*guid:\s*([0-9a-f]{32}))?")
PLACEHOLDER = "Art/CountryLeaders/ZZ_Unknown.png"
RANK_DEFAULT = 3            # BaseCountry.FactionMembershipType: None, Leader, Partner, Dependent, Slave
PORTRAIT_DIRS = ("CountryLeaders", "CountryCharacters")


REAL_VALUES = ("real", "fictional", "unsure")
_REAL_CACHE: dict = {}


def real_file(ws) -> Path:
    return Path(ws.drafts_dir) / "real_people.json"


def real_people(ws) -> dict:
    """{asset name: {"is": "real" / "fictional" / "unsure", "guess": True while nobody has checked it}} from
    WriterDrafts/real_people.json (Dec 2026): whether a character was a real person, so the designer knows whether
    there are photos of them to look up. First filled in by Claude from names and descriptions; the Characters tab
    corrects it. {} when there is no file (the hosted page doesn't load it)."""
    f = real_file(ws)
    try:
        st = f.stat()
    except OSError:
        return {}
    stamp = (str(f), st.st_mtime_ns, st.st_size)
    if _REAL_CACHE.get("stamp") != stamp:
        try:
            people = json.loads(f.read_text(encoding="utf-8")).get("people") or {}
        except (OSError, ValueError, AttributeError):
            people = {}
        _REAL_CACHE.update(stamp=stamp, people=people)
    return _REAL_CACHE["people"]


def real_of(ws, asset: str) -> dict:
    return real_people(ws).get(asset) or {}


def set_real(ws, asset: str, value: str) -> dict:
    """Marks a character (by asset name) as a real person, not one, or not sure ("" removes the mark)."""
    if value not in REAL_VALUES and value != "":
        raise CharacterError(f"unknown mark {value!r}")
    if not NAME_RE.match(asset or ""):
        raise CharacterError(f"'{asset}' isn't an asset name")
    f = real_file(ws)
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    people = dict(doc.get("people") or {})
    if value:
        people[asset] = {"is": value, "guess": False}
    else:
        people.pop(asset, None)
    doc = {"about": REAL_ABOUT, "people": dict(sorted(people.items(), key=lambda kv: kv[0].lower()))}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    _REAL_CACHE.clear()
    return people.get(asset) or {}


REAL_ABOUT = ("Whether each character (by asset name) was a real person: real, fictional (invented for the game or "
              "borrowed from other fiction) or unsure. guess: true is Claude's guess from the name and description; the "
              "B&S Writer's Characters tab sets guess: false when you mark one.")


class CharacterError(ValueError):
    pass


# ---- YAML values --------------------------------------------------------------------------------
_RESERVED = re.compile(r"^(?:~|null|true|false|yes|no|on|off|y|n|[-+]?(?:\d[\d_]*)?\.?\d+(?:[eE][-+]?\d+)?|0x[0-9a-fA-F]+)$", re.I)


def yaml_str(s: str) -> str:
    """A string as Unity writes it: plain when that is safe, else single-quoted, else double-quoted with escapes
    (Unity escapes every non-ASCII character, e.g. "S\\xE9tif")."""
    s = (s or "").replace("\r\n", "\n")
    if s == "":
        return ""
    ascii_ok = all(32 <= ord(c) < 127 for c in s)
    plain = (ascii_ok and s == s.strip() and s[0] not in "-?:,[]{}#&*!|>'\"%@`" and ": " not in s and " #" not in s
             and not s.endswith(":") and not _RESERVED.match(s))
    if plain:
        return s
    if ascii_ok:
        return "'" + s.replace("'", "''") + "'"
    out = []
    for c in s:
        o = ord(c)
        if c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif c == "\n":
            out.append("\\n")
        elif c == "\t":
            out.append("\\t")
        elif 32 <= o < 127:
            out.append(c)
        elif o < 0x100:
            out.append(f"\\x{o:02X}")
        elif o < 0x10000:
            out.append(f"\\u{o:04X}")
        else:
            out.append(f"\\U{o:08X}")
    return '"' + "".join(out) + '"'


def _value_range(lines: list[str], i: int) -> int:
    """The end (exclusive) of the value that starts on line i: a folded scalar continues on deeper-indented lines
    (and the blank lines between them) until the next top-level field."""
    j = i + 1
    while j < len(lines):
        ln = lines[j]
        if re.match(r"^  [A-Za-z_][A-Za-z0-9_]*:", ln) or ln.startswith("--- ") or (ln and not ln.startswith(" ")):
            break
        j += 1
    while j > i + 1 and not lines[j - 1].strip():      # trailing blank lines belong to the file, not the value
        j -= 1
    return j


def set_field(text: str, key: str, value: str, order: list[str] | None = None) -> str:
    """Replaces a top-level field's value (all the lines it spans) or adds the field in the script's order (order: the
    script's fields, BaseCharacter's by default). A value of several lines (a list) is written as given."""
    order = order or ORDER
    lines = text.split("\n")
    line = f"  {key}:{value}" if value.startswith("\n") else f"  {key}: {value}" if value != "" else f"  {key}: "
    rx = re.compile(rf"^  {re.escape(key)}:(?: |$)")
    for i, ln in enumerate(lines):
        if rx.match(ln):
            lines[i:_value_range(lines, i)] = line.split("\n")
            return "\n".join(lines)
    # Not there (an older asset): after the nearest field before it in the script, else at the end of the document.
    before = order[:order.index(key)] if key in order else order
    for prev in reversed(before):
        prx = re.compile(rf"^  {re.escape(prev)}:(?: |$)")
        for i, ln in enumerate(lines):
            if prx.match(ln):
                lines.insert(_value_range(lines, i), line)
                return "\n".join(lines)
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    lines.insert(end, line)
    return "\n".join(lines)


def _ref(guid: str, file_id: int, type_: int) -> str:
    return f"{{fileID: {file_id}, guid: {guid}, type: {type_}}}" if guid else "{fileID: 0}"


# ---- the project's characters, ideologies and pictures ------------------------------------------
def _chars_root(res: Path) -> Path:
    return Path(res) / "Characters"


def _meta_guid(path: Path) -> str:
    try:
        m = _GUID.search(Path(str(path) + ".meta").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""
    return m.group(1) if m else ""


def ideologies(res: Path) -> list[dict]:
    out = []
    d = Path(res) / "Ideologies"
    for f in sorted(d.glob("*.asset")):
        guid = _meta_guid(f)
        if not guid:
            continue
        try:
            data = uy.load_file(f)
        except Exception:  # noqa: BLE001
            data = {}
        out.append({"guid": guid, "file": f.stem, "name": str(data.get("ideologyName") or f.stem)})
    return out


def factions(res: Path) -> list[list[str]]:
    """[[tag, name], ...], what a leader can always keep the country in (alwaysInFaction)."""
    out = []
    for f in sorted((Path(res) / "Factions").glob("*.asset")):
        try:
            d = uy.load_file(f)
        except Exception:  # noqa: BLE001
            continue
        if d.get("factionTag"):
            out.append([str(d["factionTag"]), str(d.get("factionName") or f.stem)])
    return sorted(out, key=lambda x: x[1].lower())


def _asset_path(res: Path, key: str) -> Path:
    """'Leaders/DE/DE_Bormann' or 'Non-Leaders/AG_BenBella' -> the .asset file (never outside Characters)."""
    root = _chars_root(res).resolve()
    p = (root / (key + ".asset")).resolve()
    if root not in p.parents or not p.exists():
        raise CharacterError(f"no character {key}")
    return p


def _sprite_rel(sprites: dict, value) -> str:
    g = uy.guid_of(value) if value is not None else ""
    if not g or g == "0" * 32:
        return ""
    return sprites.get(g, f"?missing {g[:8]}")


def list_all(res: Path, sprites: dict) -> list[dict]:
    root = _chars_root(res)
    out = []
    for f in sorted(root.rglob("*.asset")):
        key = f.relative_to(root).with_suffix("").as_posix()
        text = f.read_text(encoding="utf-8", errors="replace")
        if SCRIPT_GUID not in text:
            continue
        try:
            d = uy.load(text)
        except Exception:  # noqa: BLE001
            d = {}
        parts = key.split("/")
        out.append({"key": key, "asset": f.stem, "leader": parts[0] == "Leaders",
                    "folder": parts[1] if parts[0] == "Leaders" and len(parts) > 2 else "",
                    "iso": str(d.get("countryISO") or ""), "name": str(d.get("characterName") or f.stem),
                    "ideology_name": str(d.get("characterIdeologyName") or ""),
                    "ideology": (uy.guid_of(d["characterIdeology"]) or "") if d.get("characterIdeology") is not None else "",
                    "country_name": str(d.get("countryNewName") or ""),
                    "breakaway": str(d.get("breakawayLeader") or "0") == "1",
                    "pulp": str(d.get("pulp") or "0") == "1", "filler": str(d.get("filler") or "0") == "1",
                    "icon": _sprite_rel(sprites, d.get("characterIcon")),
                    "flag": _sprite_rel(sprites, d.get("characterFlag"))})
    return out


def read(res: Path, key: str, sprites: dict) -> dict:
    f = _asset_path(res, key)
    text = f.read_text(encoding="utf-8", errors="replace")
    d = uy.load(text)
    parts = key.split("/")
    ideo = uy.guid_of(d.get("characterIdeology")) if d.get("characterIdeology") is not None else ""
    try:
        hes = int(str(d.get("hesitanceModifier") or "0"))
    except ValueError:
        hes = 0
    try:
        extremity = int(str(d.get("extremity") or "0"))
    except ValueError:
        extremity = 0
    try:
        always_as = int(str(d.get("alwaysInFactionAs") or RANK_DEFAULT))
    except ValueError:
        always_as = RANK_DEFAULT
    return {"key": key, "asset": f.stem, "leader": parts[0] == "Leaders",
            "folder": parts[1] if parts[0] == "Leaders" and len(parts) > 2 else "",
            "file": f.relative_to(Path(res).parent.parent).as_posix(),
            "name": str(d.get("characterName") or ""), "country_name": str(d.get("countryNewName") or ""),
            "iso": str(d.get("countryISO") or ""), "ideology_name": str(d.get("characterIdeologyName") or ""),
            "ideology": ideo if ideo and ideo != "0" * 32 else "", "sub_ideology": str(d.get("subIdeologyFlavor") or ""),
            "description": str(d.get("characterDescription") or ""),
            "icon": _sprite_rel(sprites, d.get("characterIcon")), "flag": _sprite_rel(sprites, d.get("characterFlag")),
            "has_paths": bool(uy.guid_of(d.get("characterPathList")) if d.get("characterPathList") is not None else ""),
            "breakaway": str(d.get("breakawayLeader") or "0") == "1", "hesitance": hes,
            "map_label": str(d.get("countryMapLabel") or ""), "extremity": extremity,
            "pulp": str(d.get("pulp") or "0") == "1", "filler": str(d.get("filler") or "0") == "1",
            "not_person": str(d.get("notAPerson") or "0") == "1",
            "always_in": str(d.get("alwaysInFaction") or ""), "always_as": always_as,
            "breakaway_flag": _sprite_rel(sprites, d.get("breakawayFlag")),
            "gone_flags": [str(x) for x in d.get("goneFlags") or [] if x]}


def _sprite_guid(res: Path, rel: str) -> str:
    """'Art/CountryLeaders/X.png' -> its guid, if it is a single sprite (fileID 21300000) in Resources/Art."""
    art = (Path(res) / "Art").resolve()
    f = (Path(res) / rel).resolve()
    if art not in f.parents or not f.exists():
        raise CharacterError(f"no picture {rel}")
    meta = Path(str(f) + ".meta")
    if not meta.exists():
        raise CharacterError(f"{rel} has no .meta yet (open Unity once so it imports the picture)")
    mt = meta.read_text(encoding="utf-8", errors="replace")
    if "textureType: 8" not in mt or not re.search(r"^\s*spriteMode: 1\s*$", mt, re.M):
        raise CharacterError(f"{rel} isn't imported as a single sprite in Unity")
    return _GUID.search(mt).group(1)


def apply(res: Path, text: str, values: dict, ideology_guids: set) -> str:
    """The asset's text with the given values set (keys as read() returns them)."""
    for k, field in TEXT_FIELDS.items():
        if k in values:
            v = str(values[k] or "")
            if k in ("name", "iso", "ideology_name", "country_name", "map_label"):
                v = re.sub(r"\s+", " ", v).strip()
            else:
                v = v.replace("\r\n", "\n").strip()
            if k == "name" and not v:
                raise CharacterError("the name can't be empty")
            if k == "iso" and v and not ISO_RE.match(v):
                raise CharacterError(f"'{v}' isn't a country code (e.g. DE, or AT_Kurds for a breakaway)")
            if k == "map_label" and not v and not _has(text, field):
                continue                # an older asset without the line: empty already
            text = set_field(text, field, yaml_str(v))
    if "ideology" in values:
        g = str(values["ideology"] or "")
        if g and g not in ideology_guids:
            raise CharacterError("unknown ideology")
        text = set_field(text, "characterIdeology", _ref(g, 11400000, 2))
    for k, field in (("icon", "characterIcon"), ("flag", "characterFlag")):
        if k in values:
            rel = str(values[k] or "")
            text = set_field(text, field, _ref(_sprite_guid(res, rel), 21300000, 3) if rel else "{fileID: 0}")
    if "breakaway_flag" in values:
        rel = str(values["breakaway_flag"] or "")
        if rel or _has(text, "breakawayFlag"):
            text = set_field(text, "breakawayFlag", _ref(_sprite_guid(res, rel), 21300000, 3) if rel else "{fileID: 0}")
    if "always_in" in values:
        tag = str(values["always_in"] or "").strip()
        if tag and tag not in {t for t, _n in factions(res)}:
            raise CharacterError(f"no faction {tag}")
        if tag or _has(text, "alwaysInFaction"):
            text = set_field(text, "alwaysInFaction", yaml_str(tag))
    if "always_as" in values:
        try:
            n = int(values["always_as"])
        except (TypeError, ValueError):
            n = -1
        if not 0 <= n <= 4:
            raise CharacterError("the rank in the faction is 0 (none) to 4 (slave)")
        if n != RANK_DEFAULT or _has(text, "alwaysInFactionAs"):
            text = set_field(text, "alwaysInFactionAs", str(n))
    if "gone_flags" in values:
        flags = list(dict.fromkeys(str(x).strip() for x in values["gone_flags"] or [] if str(x).strip()))
        for x in flags:
            if not FLAG_RE.match(x):
                raise CharacterError(f"'{x}' isn't a flag (letters, digits and _ only)")
        if flags or _has(text, "goneFlags"):
            text = set_field(text, "goneFlags", "\n" + "\n".join(f"  - {yaml_str(x)}" for x in flags) if flags else "[]")
    if "hesitance" in values:
        try:
            n = int(values["hesitance"])
        except (TypeError, ValueError):
            raise CharacterError("hesitance must be a whole number from -3 to 3") from None
        if not -3 <= n <= 3:
            raise CharacterError("hesitance must be from -3 to 3")
        if n or _has(text, "hesitanceModifier"):
            text = set_field(text, "hesitanceModifier", str(n))
    if "extremity" in values:
        try:
            n = int(values["extremity"])
        except (TypeError, ValueError):
            n = -1
        if not 0 <= n <= 3:
            raise CharacterError("extremity is 0 (as their ideology), 1 lenient, 2 moderate or 3 extreme")
        if n or _has(text, "extremity"):
            text = set_field(text, "extremity", str(n))
    # Ticks. pulp: pulp mode only (outside it no regime change installs them and the Leaders panel doesn't list them).
    # filler: put in power only when nobody else fits as well. notAPerson: a council or an empty chair, never dead or jailed.
    for k, field in (("pulp", "pulp"), ("filler", "filler"), ("not_person", "notAPerson")):
        if k in values:
            v = values[k]
            on = v is True or str(v).strip().lower() in ("1", "true", "yes", "on")
            if on or _has(text, field):
                text = set_field(text, field, "1" if on else "0")
    return text


def _has(text: str, key: str) -> bool:
    """Whether the asset has the field; an older asset without it gets the default (0) in Unity, so a 0 isn't added."""
    return re.search(rf"^  {re.escape(key)}:(?: |$)", text, re.M) is not None


def _backup(ws, f: Path, stamp: str) -> str:
    b = Path(ws.drafts_dir) / ".history" / "project" / f.relative_to(Path(ws.repo)).as_posix()
    b = b.with_name(f"{b.name}.{stamp}")
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_bytes(f.read_bytes())
    return str(b)


def save(ws, key: str, values: dict) -> dict:
    res = Path(ws.ix.res)
    f = _asset_path(res, key)
    old = f.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in old else "\n"
    text = old.replace("\r\n", "\n")
    new = apply(res, text, values, {i["guid"] for i in ideologies(res)})
    uy.load(new)            # still readable
    if new == text:
        return {"changed": False, "file": f.relative_to(Path(ws.repo)).as_posix(), "backup": ""}
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = _backup(ws, f, stamp)
    f.write_bytes(new.replace("\n", nl).encode("utf-8"))
    return {"changed": True, "file": f.relative_to(Path(ws.repo)).as_posix(), "backup": backup}


TEMPLATE = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!114 &11400000
MonoBehaviour:
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {{fileID: 0}}
  m_PrefabInstance: {{fileID: 0}}
  m_PrefabAsset: {{fileID: 0}}
  m_GameObject: {{fileID: 0}}
  m_Enabled: 1
  m_EditorHideFlags: 0
  m_Script: {{fileID: 11500000, guid: {script}, type: 3}}
  m_Name: {name}
  m_EditorClassIdentifier: Assembly-CSharp::BaseCharacter
  characterName:
  countryNewName:
  countryISO:
  characterIdeologyName:
  characterIdeology: {{fileID: 0}}
  subIdeologyFlavor:
  characterDescription:
  characterIcon: {{fileID: 0}}
  characterFlag: {{fileID: 0}}
  characterPathList: {{fileID: 0}}
  breakawayLeader: 0
  hesitanceModifier: 0
  pulp: 0
"""

ASSET_META = """fileFormatVersion: 2
guid: {guid}
NativeFormatImporter:
  externalObjects: {{}}
  mainObjectFileID: 11400000
  userData:
  assetBundleName:
  assetBundleVariant:
"""

FOLDER_META = """fileFormatVersion: 2
guid: {guid}
folderAsset: yes
DefaultImporter:
  externalObjects: {{}}
  userData:
  assetBundleName:
  assetBundleVariant:
"""


def create(ws, body: dict) -> dict:
    """A new character: body = {leader: bool, iso, asset, ...values}. Leaders go in Characters/Leaders/<ISO>."""
    res = Path(ws.ix.res)
    root = _chars_root(res)
    asset = str(body.get("asset") or "").strip()
    iso = str(body.get("iso") or "").strip()
    leader = bool(body.get("leader"))
    if not NAME_RE.match(asset):
        raise CharacterError("the asset name is letters, digits and _ only, e.g. DE_Speer")
    if not iso or not ISO_RE.match(iso):
        raise CharacterError("pick the character's country")
    for f in root.rglob("*.asset"):
        if f.stem.lower() == asset.lower():
            raise CharacterError(f"there is already a character called {asset} ({f.relative_to(root).as_posix()})")
    # A breakaway state's leader (ISO "AT_Kurds") is filed under the country it breaks away from.
    folder = root / "Leaders" / iso.split("_")[0] if leader else root / "Non-Leaders"
    created = []
    if not folder.exists():
        folder.mkdir(parents=True)
        Path(str(folder) + ".meta").write_text(FOLDER_META.format(guid=uuid.uuid4().hex), encoding="utf-8", newline="\n")
        created.append(Path(str(folder) + ".meta"))
    values = {k: body[k] for k in ("name", "country_name", "ideology_name", "sub_ideology", "description", "ideology",
                                   "icon", "flag", "hesitance", "pulp", "map_label", "extremity", "filler", "not_person",
                                   "always_in", "always_as", "breakaway_flag", "gone_flags")
              if k in body}
    values["iso"] = iso
    if not values.get("name"):
        raise CharacterError("give the character a name")
    if "icon" not in values and (res / PLACEHOLDER).exists():
        values["icon"] = PLACEHOLDER
    text = apply(res, TEMPLATE.format(script=SCRIPT_GUID, name=asset), values, {i["guid"] for i in ideologies(res)})
    uy.load(text)
    f = folder / f"{asset}.asset"
    f.write_bytes(text.encode("utf-8"))
    Path(str(f) + ".meta").write_text(ASSET_META.format(guid=uuid.uuid4().hex), encoding="utf-8", newline="\n")
    created += [f, Path(str(f) + ".meta")]
    key = f.relative_to(root).with_suffix("").as_posix()
    return {"key": key, "file": f.relative_to(Path(ws.repo)).as_posix(),
            "created": [p.relative_to(Path(ws.repo)).as_posix() for p in created]}


def pictures(res: Path, what: str) -> list[dict]:
    """The game's portraits (CountryLeaders + CountryCharacters) or flags (CountryFlags), for the pickers."""
    dirs = PORTRAIT_DIRS if what == "portrait" else ("CountryFlags",)
    out = []
    for d in dirs:
        p = Path(res) / "Art" / d
        if not p.is_dir():
            continue
        for f in sorted(p.iterdir()):
            if f.suffix.lower() in (".png", ".jpg", ".jpeg"):
                out.append({"value": f"Art/{d}/{f.name}", "text": f.stem + ("" if d != "CountryCharacters" else " (character)")})
    return out
