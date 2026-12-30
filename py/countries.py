"""Countries tab (Dec 2026): reads and writes the game's country assets and Unified Names assets directly.

A country is Resources/Countries/<ISO>.asset (BaseCountryInfo): its name in that file, the leader it starts with, whether
the player can pick it, and its Yarn tag. Its flag and leader's name come from the starting leader's asset.

A Unified Names asset (Resources/UnifiedNames/<Name>.asset, UnifiedNames) is the name and flag a whole country takes once
one of its parts has unified it: Russia when a warlord reunifies it, the United States when a faction wins its civil
war. It names its own country (countryISO) whoever leads it, and any of its unifiers once one has unified it (won one of
its unifying wars, has its unified flag set, or an event's "unify country" effect named it).

Saving changes only the lines of the fields that changed and keeps the previous file in WriterDrafts/.history/project,
like the Character Editor.
"""
from __future__ import annotations

import datetime as _dt
import re
import uuid
from pathlib import Path

import characters as CH
import unity_yaml as uy

COUNTRY_SCRIPT = "4c158f44431d2fd42a7ac029736a73a4"     # BaseCountryInfo.cs
UNIFIED_SCRIPT = "6210ee47e476fd74ba8a5196a4d274fb"     # UnifiedNames.cs
COUNTRY_ORDER = ["defaultName", "startingLeader", "restoredLeader", "playable", "yarnTag"]
UNIFIED_ORDER = ["wholeCountry", "countryISO", "unifiers", "unifyingWars", "unifiedFlag", "priority", "capital", "defaultName",
                 "defaultFlag", "useLeaderNames", "governments", "ideologies", "designNotes"]
TAG_RE = re.compile(r"^[A-Z][A-Z0-9]{1,5}$")
FLAG_KEY_RE = re.compile(r"^[A-Za-z0-9_{}]+$")


class CountryError(ValueError):
    pass


# ---- guids ---------------------------------------------------------------------------------------
def _guids(root: Path, key_of) -> tuple[dict, dict]:
    """({guid: key}, {key: guid}) for the .asset files under root."""
    by_guid, by_key = {}, {}
    for f in sorted(Path(root).rglob("*.asset")):
        g = CH._meta_guid(f)
        if g:
            k = key_of(f)
            by_guid[g] = k
            by_key[k] = g
    return by_guid, by_key


class Refs:
    """The guids the two kinds of asset point at: characters (by Character Editor key), wars (by id), ideologies (by
    guid) and pictures (by path under Resources, from the Images tab's sprite list)."""

    def __init__(self, res: Path, sprites: dict):
        self.res = Path(res)
        chars = self.res / "Characters"
        self.char_by_guid, self.char_guid = _guids(chars, lambda f: f.relative_to(chars).with_suffix("").as_posix())
        wars = self.res / "Wars"
        self.war_by_guid, self.war_guid = _guids(wars, lambda f: f.stem)
        self.ideology_guids = {i["guid"] for i in CH.ideologies(self.res)}
        self.sprites = sprites

    def char(self, value) -> str:
        g = uy.guid_of(value) if value is not None else ""
        if not g or g == "0" * 32:
            return ""
        return self.char_by_guid.get(g, f"?missing {g[:8]}")

    def war(self, value) -> str:
        g = uy.guid_of(value) if value is not None else ""
        return self.war_by_guid.get(g, f"?missing {g[:8]}") if g and g != "0" * 32 else ""

    def ideology(self, value) -> str:
        g = uy.guid_of(value) if value is not None else ""
        return g if g and g != "0" * 32 else ""

    def sprite(self, value) -> str:
        return CH._sprite_rel(self.sprites, value)

    # Writing them back
    def char_ref(self, key: str, what: str) -> str:
        if not key:
            return "{fileID: 0}"
        g = self.char_guid.get(key)
        if not g:
            raise CountryError(f"{what}: no character {key}")
        return f"{{fileID: 11400000, guid: {g}, type: 2}}"

    def war_ref(self, war_id: str) -> str:
        g = self.war_guid.get(war_id)
        if not g:
            raise CountryError(f"no war {war_id}")
        return f"{{fileID: 11400000, guid: {g}, type: 2}}"

    def ideology_ref(self, guid: str) -> str:
        if not guid:
            return "{fileID: 0}"
        if guid not in self.ideology_guids:
            raise CountryError("unknown ideology")
        return f"{{fileID: 11400000, guid: {guid}, type: 2}}"

    def sprite_ref(self, rel: str) -> str:
        if not rel:
            return "{fileID: 0}"
        try:
            return f"{{fileID: 21300000, guid: {CH._sprite_guid(self.res, rel)}, type: 3}}"
        except CH.CharacterError as e:
            raise CountryError(str(e)) from None


def _yes(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on")


def _int(v, what: str) -> int:
    try:
        return int(str(v).strip() or "0")
    except ValueError:
        raise CountryError(f"{what} must be a whole number") from None


def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _norm(key: str, v):
    """A value as compared for 'did it change' (so an unchanged field isn't written again in another quoting style)."""
    if key in ("playable", "use_leader_names"):
        return _yes(v)
    if key == "notes":
        return str(v or "").replace("\r\n", "\n").strip()
    if isinstance(v, list):
        return [_norm(key, x) for x in v]
    if isinstance(v, dict):
        return {k: _norm(k, x) for k, x in v.items()}
    return _clean(v)


def _changed(values: dict, current: dict) -> dict:
    return {k: v for k, v in values.items() if k not in current or _norm(k, v) != _norm(k, current[k])}


def _backup(ws, f: Path) -> str:
    return CH._backup(ws, f, _dt.datetime.now().strftime("%Y%m%d-%H%M%S"))


def _write(ws, f: Path, old: str, new: str) -> dict:
    """Writes an asset whose text changed (keeping its line endings), after a backup."""
    rel = f.relative_to(Path(ws.repo)).as_posix()
    if new == old.replace("\r\n", "\n"):
        return {"changed": False, "file": rel, "backup": ""}
    uy.load(new)            # still readable
    nl = "\r\n" if "\r\n" in old else "\n"
    backup = _backup(ws, f)
    f.write_bytes(new.replace("\n", nl).encode("utf-8"))
    return {"changed": True, "file": rel, "backup": backup}


# ---- countries -----------------------------------------------------------------------------------
def _country_path(res: Path, iso: str) -> Path:
    if not re.match(r"^[A-Za-z0-9_]{1,40}$", iso or ""):
        raise CountryError(f"'{iso}' isn't a country code")
    f = Path(res) / "Countries" / f"{iso}.asset"
    if not f.exists():
        raise CountryError(f"no country {iso} (Resources/Countries/{iso}.asset)")
    return f


def _country(d: dict, iso: str, refs: Refs) -> dict:
    return {"iso": iso, "name": str(d.get("defaultName") or ""), "starting_leader": refs.char(d.get("startingLeader")),
            "restored_leader": refs.char(d.get("restoredLeader")),
            "playable": _yes(d.get("playable", "1")), "yarn_tag": str(d.get("yarnTag") or "")}


def list_countries(res: Path, refs: Refs) -> list[dict]:
    out = []
    for f in sorted((Path(res) / "Countries").glob("*.asset")):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
            if COUNTRY_SCRIPT not in text:
                continue
            out.append(_country(uy.load(text), f.stem, refs))
        except Exception:  # noqa: BLE001 - one unreadable asset shouldn't hide the others
            continue
    return out


def read_country(res: Path, iso: str, refs: Refs) -> dict:
    f = _country_path(res, iso)
    out = _country(uy.load(f.read_text(encoding="utf-8", errors="replace")), iso, refs)
    out["file"] = f.relative_to(Path(res).parent.parent).as_posix()
    return out


def save_country(ws, iso: str, values: dict, refs: Refs) -> dict:
    res = Path(ws.ix.res)
    f = _country_path(res, iso)
    old = f.read_bytes().decode("utf-8")
    text = old.replace("\r\n", "\n")
    values = _changed(values, _country(uy.load(text), iso, refs))
    put = lambda key, v: CH.set_field(text, key, v, COUNTRY_ORDER)  # noqa: E731
    if "name" in values:
        name = _clean(values["name"])
        if not name:
            raise CountryError("the country's name can't be empty")
        text = put("defaultName", CH.yaml_str(name))
    for k, field, what in (("starting_leader", "startingLeader", "starting leader"),
                           ("restored_leader", "restoredLeader", "restored leader")):
        if k in values:
            key = str(values[k] or "")
            if key and not key.startswith("Leaders/"):
                raise CountryError(f"{key} isn't a leader (a {what} is in Characters/Leaders)")
            text = put(field, refs.char_ref(key, what))
    if "playable" in values:
        text = put("playable", "1" if _yes(values["playable"]) else "0")
    if "yarn_tag" in values:
        tag = _clean(values["yarn_tag"]).upper()
        if tag and not TAG_RE.match(tag):
            raise CountryError(f"'{tag}' isn't a Yarn tag (capital letters, e.g. GER)")
        text = put("yarnTag", CH.yaml_str(tag))
    return _write(ws, f, old, text)


# ---- Unified Names -------------------------------------------------------------------------------
def _unified_path(res: Path, name: str, must_exist: bool = True) -> Path:
    if not CH.NAME_RE.match(name or ""):
        raise CountryError("a Unified Names asset's name is letters, digits and _ only, e.g. Russia")
    f = Path(res) / "UnifiedNames" / f"{name}.asset"
    if must_exist and not f.exists():
        raise CountryError(f"no Unified Names asset {name}")
    return f


def _unified(d: dict, name: str, refs: Refs) -> dict:
    def lines(key):
        return [x for x in d.get(key) or [] if isinstance(x, dict)]
    try:
        priority = int(str(d.get("priority") or "0"))
    except ValueError:
        priority = 0
    return {
        "id": name, "whole": str(d.get("wholeCountry") or ""), "iso": str(d.get("countryISO") or ""),
        "unifiers": [str(u) for u in d.get("unifiers") or [] if u],
        "wars": [w for w in (refs.war(x) for x in d.get("unifyingWars") or []) if w],
        "unified_flag": str(d.get("unifiedFlag") or ""), "priority": priority,
        "capital": str(d.get("capital") or ""),
        "default_name": str(d.get("defaultName") or ""), "default_flag": refs.sprite(d.get("defaultFlag")),
        "use_leader_names": _yes(d.get("useLeaderNames", "1")),
        "governments": [{"leader": refs.char(g.get("leader")), "name": str(g.get("name") or ""),
                         "flag": refs.sprite(g.get("flag"))} for g in lines("governments")],
        "ideologies": [{"ideology": refs.ideology(i.get("ideology")), "name": str(i.get("name") or ""),
                        "flag": refs.sprite(i.get("flag"))} for i in lines("ideologies")],
        "notes": str(d.get("designNotes") or ""),
    }


def list_unified(res: Path, refs: Refs) -> list[dict]:
    out = []
    for f in sorted((Path(res) / "UnifiedNames").glob("*.asset")):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
            if UNIFIED_SCRIPT not in text:
                continue
            u = _unified(uy.load(text), f.stem, refs)
            u["file"] = f.relative_to(Path(res).parent.parent).as_posix()
            out.append(u)
        except Exception:  # noqa: BLE001
            continue
    return out


def read_unified(res: Path, name: str, refs: Refs) -> dict:
    f = _unified_path(res, name)
    u = _unified(uy.load(f.read_text(encoding="utf-8", errors="replace")), name, refs)
    u["file"] = f.relative_to(Path(res).parent.parent).as_posix()
    return u


def _block(items: list[str]) -> str:
    """A list field's value as Unity writes it: '[]' or one '  - ' line per item (items already formatted)."""
    return "\n" + "\n".join(items) if items else "[]"


def apply_unified(text: str, values: dict, refs: Refs) -> str:
    put = lambda t, key, v: CH.set_field(t, key, v, UNIFIED_ORDER)  # noqa: E731
    if "whole" in values:
        text = put(text, "wholeCountry", CH.yaml_str(_clean(values["whole"])))
    if "iso" in values:
        iso = _clean(values["iso"])
        if iso and not CH.ISO_RE.match(iso):
            raise CountryError(f"'{iso}' isn't a country code")
        text = put(text, "countryISO", CH.yaml_str(iso))
    if "unifiers" in values:
        isos = []
        for u in values["unifiers"] or []:
            u = _clean(u)
            if not u:
                continue
            if not CH.ISO_RE.match(u):
                raise CountryError(f"unifiers: '{u}' isn't a country code")
            if u not in isos:
                isos.append(u)
        text = put(text, "unifiers", _block([f"  - {CH.yaml_str(u)}" for u in isos]))
    if "wars" in values:
        wars = [w for w in (_clean(x) for x in values["wars"] or []) if w]
        text = put(text, "unifyingWars", _block([f"  - {refs.war_ref(w)}" for w in dict.fromkeys(wars)]))
    if "unified_flag" in values:
        flag = _clean(values["unified_flag"])
        if flag and not FLAG_KEY_RE.match(flag):
            raise CountryError("the unified flag is letters, digits, _ and {ISO} only, e.g. {ISO}_RussiaReborn_Reunifier")
        text = put(text, "unifiedFlag", CH.yaml_str(flag))
    if "priority" in values:
        text = put(text, "priority", str(_int(values["priority"], "priority")))
    if "capital" in values:
        capital = _clean(values["capital"])
        if capital or re.search(r"^  capital:(?: |$)", text, re.M):      # an older asset without the line: empty already
            text = put(text, "capital", CH.yaml_str(capital))
    if "default_name" in values:
        text = put(text, "defaultName", CH.yaml_str(_clean(values["default_name"])))
    if "default_flag" in values:
        text = put(text, "defaultFlag", refs.sprite_ref(str(values["default_flag"] or "")))
    if "use_leader_names" in values:
        text = put(text, "useLeaderNames", "1" if _yes(values["use_leader_names"]) else "0")
    if "governments" in values:
        items = []
        for g in values["governments"] or []:
            leader = str(g.get("leader") or "")
            if not leader:
                raise CountryError("a line under Names by leader has no leader")
            items += [f"  - leader: {refs.char_ref(leader, 'names by leader')}",
                      f"    name: {CH.yaml_str(_clean(g.get('name')))}",
                      f"    flag: {refs.sprite_ref(str(g.get('flag') or ''))}"]
        text = put(text, "governments", _block(items))
    if "ideologies" in values:
        items = []
        for i in values["ideologies"] or []:
            if not i.get("ideology"):
                raise CountryError("a line under Names by ideology has no ideology")
            items += [f"  - ideology: {refs.ideology_ref(str(i.get('ideology')))}",
                      f"    name: {CH.yaml_str(_clean(i.get('name')))}",
                      f"    flag: {refs.sprite_ref(str(i.get('flag') or ''))}"]
        text = put(text, "ideologies", _block(items))
    if "notes" in values:
        text = put(text, "designNotes", CH.yaml_str(str(values["notes"] or "").replace("\r\n", "\n").strip()))
    return text


def save_unified(ws, name: str, values: dict, refs: Refs) -> dict:
    f = _unified_path(Path(ws.ix.res), name)
    old = f.read_bytes().decode("utf-8")
    text = old.replace("\r\n", "\n")
    values = _changed(values, _unified(uy.load(text), name, refs))
    return _write(ws, f, old, apply_unified(text, values, refs))


UNIFIED_TEMPLATE = """%YAML 1.1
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
  m_EditorClassIdentifier: Assembly-CSharp::UnifiedNames
  wholeCountry:
  countryISO:
  unifiers: []
  unifyingWars: []
  unifiedFlag:
  priority: 0
  capital:
  defaultName:
  defaultFlag: {{fileID: 0}}
  useLeaderNames: 1
  governments: []
  ideologies: []
  designNotes:
"""


def create_unified(ws, name: str, values: dict, refs: Refs) -> dict:
    """A new Resources/UnifiedNames/<name>.asset (and its .meta, and the folder's if it's the first)."""
    res = Path(ws.ix.res)
    f = _unified_path(res, name, must_exist=False)
    if f.exists():
        raise CountryError(f"there is already a Unified Names asset called {name}")
    for other in f.parent.glob("*.asset") if f.parent.exists() else []:
        if other.stem.lower() == name.lower():
            raise CountryError(f"there is already a Unified Names asset called {other.stem}")
    if not _clean(values.get("whole")):
        raise CountryError("say which country it is (e.g. Russia)")
    created = []
    if not f.parent.exists():
        f.parent.mkdir(parents=True)
        meta = Path(str(f.parent) + ".meta")
        meta.write_text(CH.FOLDER_META.format(guid=uuid.uuid4().hex), encoding="utf-8", newline="\n")
        created.append(meta)
    text = apply_unified(UNIFIED_TEMPLATE.format(script=UNIFIED_SCRIPT, name=name), values, refs)
    uy.load(text)
    f.write_bytes(text.encode("utf-8"))
    meta = Path(str(f) + ".meta")
    meta.write_text(CH.ASSET_META.format(guid=uuid.uuid4().hex), encoding="utf-8", newline="\n")
    created += [f, meta]
    return {"id": name, "file": f.relative_to(Path(ws.repo)).as_posix(),
            "created": [p.relative_to(Path(ws.repo)).as_posix() for p in created]}
