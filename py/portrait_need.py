"""Which characters need a portrait most (Dec 2026).

Hundreds of characters still have the ZZ_Unknown placeholder, and most of them are shown nowhere yet. Each one without a
portrait gets one of four levels:

  1 Needed now   the game shows them already: a scene puts them on the stage (<<show_portrait>>), a national menu lists
                 them, or their country starts with them. Read from the project each time, so writing a scene with
                 somebody in it moves them up by itself.
  2 Next         they matter to their country's content and will surely come up.
  3 Can wait     they could turn up once.
  4 Not needed   shown nowhere and part of nothing; a generic character or no picture will do.

2 to 4 come from WriterDrafts/portrait_priority.json: Claude's judgment of every character (Dec 2026), which the
Characters tab and the Images tab correct. What you pick yourself always wins, over 1 too. Somebody in neither place (a
new character) is 3. Without the file (the hosted page) there are no levels at all.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import filecache as fc

LEVELS = {1: "needed now", 2: "next", 3: "can wait", 4: "not needed"}
ABOUT = ("How much each character without a portrait needs one, by asset name: 1 needed now, 2 next, 3 can wait, 4 not "
         "needed. guess: true is Claude's judgment; the B&S Writer sets guess: false when you pick a level, and your pick "
         "wins over what the game shows.")
_SHOW = re.compile(r"<<\s*show_portrait\s+\w+\s+(\w+)")
_ID = re.compile(r"\b[A-Z][A-Z0-9]{1,2}_[A-Za-z0-9_]+\b")
_REF = re.compile(r"guid: ([0-9a-f]{32})")
_START = re.compile(r"^  startingLeader: \{.*?guid: ([0-9a-f]{32})", re.M)
MENUS = {"Congress": "Congress", "Ledger": "Germany's Ledger", "Ringi": "Japan's Ringi", "Sippenbuch": "Burgundy's Sippenbuch",
         "GrandCouncil": "Italy's Grand Council", "Diarchy": "Iberia's Diarchy", "Realm": "Britain's Realm", "Takeover": "the power struggle panel"}
_FILES = fc.FileCache()
_PEOPLE: dict = {}


def file(ws) -> Path:
    return Path(ws.drafts_dir) / "portrait_priority.json"


def people(ws) -> dict:
    """{asset name: {"level": 1-4, "why": ..., "guess": bool}} from the file; {} when there is none."""
    f = file(ws)
    try:
        st = f.stat()
    except OSError:
        return {}
    stamp = (str(f), st.st_mtime_ns, st.st_size)
    if _PEOPLE.get("stamp") != stamp:
        try:
            got = json.loads(f.read_text(encoding="utf-8")).get("people") or {}
        except (OSError, ValueError, AttributeError):
            got = {}
        _PEOPLE.update(stamp=stamp, people=got)
    return _PEOPLE["people"]


def _yarn(path: str) -> dict:
    return {"scene": sorted(set(_SHOW.findall(Path(path).read_text(encoding="utf-8", errors="replace"))))}


def _asset(path: str) -> dict:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return {"ids": sorted(set(_ID.findall(text))), "refs": sorted(set(_REF.findall(text)))}


def _country(path: str) -> dict:
    return {"refs": _START.findall(Path(path).read_text(encoding="utf-8", errors="replace"))}


def _menu(res: Path, path: str) -> str:
    parts = Path(path).relative_to(res / "NationMechanics").parts
    if parts[0] == "Gathering":
        # Only the warlords' setups list the people their panels show; the cards beside them name people in effects.
        m = re.match(r"(\w+?)(?:Game|Balance|Payday|Rot)?Setup$", Path(path).stem)
        return f"the {re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', m.group(1))} panel" if m and len(parts) > 2 else ""
    if parts[0] == "Parliament":
        # Every member with a character can speak on a bill's card, and every party's leader is on the panel. Not the bills: laws, not people.
        return f"{parts[1]}'s parliament" if len(parts) == 3 and Path(path).stem in ("ParliamentRoster", "ParliamentSetup") else ""
    # The council's factions list their people one folder down; not Congress/Landmarks and the like: laws, not people.
    return MENUS.get(parts[0], "") if len(parts) == 2 or parts[1] == "Currents" else ""


def shown(ws, art) -> dict[str, str]:
    """{asset name: where the game shows them now} for everybody shown in a scene, a menu or as a starting leader. art:
    the Images tab's picture index, for the characters' guids. Reads only the files that changed since the last time."""
    res = Path(ws.ix.res)
    by_guid = {a["guid"]: Path(a["asset"]).stem for a in art.leaders.values() if a.get("guid")}
    names = set(by_guid.values())
    scenes: dict[str, int] = {}
    out: dict[str, str] = {}
    for p, st in fc.walk(res / "Countries", (".asset",)):
        for g in _FILES.get(p, st, _country)["refs"]:
            if g in by_guid:
                out.setdefault(by_guid[g], f"{Path(p).stem} starts with them")
    for p, st in fc.walk(res / "NationMechanics", (".asset",)):
        where = _menu(res, p)
        if not where:
            continue
        got = _FILES.get(p, st, _asset)
        for a in {by_guid[g] for g in got["refs"] if g in by_guid} | (names & set(got["ids"])):
            out.setdefault(a, f"shown in {where}")
    for p, st in fc.walk(res / "Dialogue", (".yarn",)):
        for a in _FILES.get(p, st, _yarn)["scene"]:
            scenes[a] = scenes.get(a, 0) + 1
    low = {n.lower(): n for n in names}                            # <<show_portrait>> doesn't mind the case
    for a, n in scenes.items():
        a = low.get(a.lower(), a)
        out.setdefault(a, f"on stage in {n} scene file{'s' if n > 1 else ''}")
    return out


def level_of(asset: str, marks: dict, seen: dict[str, str]) -> dict:
    """{"level", "name", "why", "yours"} for a character without a portrait; {} without the file."""
    if not marks:
        return {}
    m = marks.get(asset) or {}
    yours = bool(m) and not m.get("guess", True)
    try:
        lv = int(m.get("level") or 3)
    except (TypeError, ValueError):
        lv = 3
    lv = min(4, max(1, lv))
    why = str(m.get("why") or "")
    if not yours and asset in seen:
        lv, why = 1, seen[asset]
    elif not yours and lv == 1:                                    # was shown when it was judged, and isn't any more
        lv = 2
    return {"level": lv, "name": LEVELS[lv], "why": why, "yours": yours}


def set_level(ws, asset: str, level) -> dict:
    """Your own level for a character (1-4), or 0 to go back to the judged one."""
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]{1,63}$", asset or ""):
        raise ValueError(f"'{asset}' isn't an asset name")
    level = int(level or 0)
    if level not in (0, 1, 2, 3, 4):
        raise ValueError("a level is 1 to 4, or 0 for the suggested one")
    f = file(ws)
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    got = dict(doc.get("people") or {})
    old = got.get(asset) or {}
    judged = old.get("judged") or ({"level": old["level"]} if old.get("guess", True) and old.get("level") else {})
    if level:
        got[asset] = {"level": level, "why": old.get("why", ""), "guess": False, **({"judged": judged} if judged else {})}
    elif judged:
        got[asset] = {"level": judged["level"], "why": old.get("why", ""), "guess": True}
    else:
        got.pop(asset, None)
    doc = {"about": ABOUT, "people": dict(sorted(got.items(), key=lambda kv: kv[0].lower()))}
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, f)
    _PEOPLE.clear()
    return got.get(asset) or {}
