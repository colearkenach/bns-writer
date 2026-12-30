"""Where a character is used (Dec 2026): the scenes, events, paths, decisions, national menus, goals, wars and battles that
name them, and what each does with them, for the Characters tab's "Where they're used".

An asset names a character by its guid (an effect's leader, a condition's who) or by its asset name (a warlord's list of
leaders, a Yarn command, or a breakaway state's country code, which is its leader's asset name). Names in running text
don't count: "Nixon" in an event's text isn't a reference to US_Nixon. The countries and the Unified Names aren't listed
here: the page shows those itself.

The first look reads every asset (~12,500, a few seconds) and keeps which ones each names; after that only the files that
changed are read again.
"""
from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path

import characters as CH
import filecache as fc
from project_index import split_nodes, turn_to_date

SKIP = {"Art", "Audio", "Characters", "Countries", "Dialogue", "Factions", "Fonts", "Help", "Ideologies", "MapStyles",
        "Music", "Names", "UnifiedNames", "WMSK"}
GENERATED = {"YarnOptionIndex.asset"}        # made from the scenes, which are listed themselves
_TOKEN = re.compile(rb"guid: ([0-9a-f]{32}), type: 2|\b([A-Z][A-Z0-9]{1,3}_\w+)")
_CLASS = re.compile(r"^\s*type: \{class: (\w+)")
_KEY = re.compile(r"^\s*(?:- )*([A-Za-z_]\w*):(?: |$)")
_COMMAND = re.compile(r"<<\s*(\w+)(.*?)>>")
_CALL = re.compile(r"(\w+)\(([^()]*)\)")
_WORD = re.compile(r"\w+")
_FILES = fc.FileCache()
_LOCK = threading.Lock()

# What an asset does with them: (class, field) -> words, the most telling first (the order they are listed in).
REASONS = [
    ("RegimeChangeEffect", "leader", "puts them in power"),
    ("ElectionEffect", "leader", "candidate in an election"),
    ("CivilWarEffect", "rebelLeader", "leads the rebels in a civil war"),
    ("BalkanizeEffect", "leader", "leads a new country that breaks away"),
    ("BiggestPartyEffect", "leader", "can take office for the biggest party"),
    ("SetFateEffect", "who", "sets their fate"),
    ("RestorePreviousLeaderEffect", "onlyIfLeaderIs", "acts only while they lead"),
    ("RestorePreviousLeaderEffect", "skip", "doesn’t bring them back as an earlier leader"),
    ("ElectionWonCondition", "leader", "checks if they won an election"),
    ("LeaderIsCondition", "leader", "checks if they lead"),
    ("WarlordLeaderCondition", "leaders", "checks if they lead"),
    ("ParliamentLeaderCondition", "leaders", "checks if they lead"),
    ("FateCondition", "who", "checks their fate"),
    ("PlayerIdeologyCondition", "notLeaders", "not offered while they lead"),
]
_REASON = {(c, k): (n, text) for n, (c, k, text) in enumerate(REASONS)}
_PLAIN = {"leader": "lists them as a leader", "leaders": "lists them as a leader", "notLeaders": "leaves them out",
          "portrait": "shows their portrait", "picture": "shows their portrait", "character": "shows them",
          "presidents": "lists them as a president", "designNotes": "its notes name them"}
_COUNTRY = {"countryOwner", "countries", "country", "ssCountries"}
SCENE = {"show_portrait": (0, "on stage"), "set_fate": (1, "sets their fate"), "can_lead": (2, "checks their fate"),
         "is_dead": (2, "checks their fate"), "add_counter": (5, "changes a counter with their name"),
         "set_counter": (5, "changes a counter with their name"), "set_flag": (6, "sets a flag with their name"),
         "clear_flag": (6, "clears a flag with their name")}


def _words(s: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s).replace("_", " ").strip().lower()


def _tokens(path: str) -> frozenset:
    with open(path, "rb") as fh:
        return frozenset(sys.intern((g or n).decode("ascii", "replace")) for g, n in _TOKEN.findall(fh.read()))


def _yarn(path: str) -> list:
    """[(node, ((command, word in lower case), ...)), ...] for the nodes with a command that could name somebody."""
    out = []
    for node in split_nodes(Path(path).read_text(encoding="utf-8-sig", errors="replace")):
        got = []
        for line in node["body"]:
            for cmd, rest in _COMMAND.findall(line):
                for fn, args in _CALL.findall(rest):
                    got += [(fn, w.lower()) for w in _WORD.findall(args) if "_" in w]
                got += [(cmd, w.lower()) for w in _WORD.findall(_CALL.sub(" ", rest)) if "_" in w]
        if got:
            out.append((node["title"], tuple(dict.fromkeys(got))))
    return out


def _reason(cls: str, key: str, own: bool) -> tuple:
    if own and key == "leader" and not cls:
        return 0, "their own"
    if (cls, key) in _REASON:
        return _REASON[cls, key]
    if key.endswith("ISO") or key == "iso" or key in _COUNTRY:
        return 50, "their breakaway state, as a country"
    if key in ("key", "flag", "counter"):
        return 60, "a flag or counter with their name"
    if not cls:
        return 40, _PLAIN.get(key, f"named under “{_words(key)}”")
    return 45, f"{_words(re.sub(r'(?:Effect|Condition)$', '', cls))}: {_words(key)}"


def _why(path: str, name: str, guid: str, own: bool) -> list[str]:
    rx = re.compile(rf"\b{re.escape(name)}\b")
    cls = key = ""
    got = {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = _CLASS.match(line)
        if m:
            cls, key = m.group(1), ""
            continue
        m = _KEY.match(line)
        if m:
            key = m.group(1)
        if key != "m_Name" and ((guid and guid in line) or rx.search(line)):
            n, text = _reason(cls, key, own)
            got[text] = min(n, got.get(text, n))
    return sorted(got, key=lambda t: (got[t], t))


def _assets(res: Path):
    with os.scandir(res) as it:
        tops = sorted(e.path for e in it if e.is_dir() and e.name not in SKIP)
    for top in tops:
        for p, st in fc.walk(top, (".asset",)):
            if os.path.basename(p) not in GENERATED:
                yield p, st


def _where(rel: Path) -> str:
    """'NationMechanics/Parliament/AR/AR_Balbin' -> 'Parliament', 'Goals/GoalFigures' -> 'Goals'."""
    p = rel.parts
    return _words(p[1] if p[0] == "NationMechanics" and len(p) > 2 else p[0]).capitalize()


def uses(ws, key: str) -> dict:
    """{"scenes", "events", "paths", "decisions", "other": [{"id", "title", "why": [...]}], "tree": how many paths of
    their own} for the character with this Character Editor key."""
    ix = ws.ix
    res = Path(ix.res)
    f = CH._asset_path(res, key)
    name, guid, low = f.stem, CH._meta_guid(f), f.stem.lower()
    out: dict = {"key": key, "scenes": [], "events": [], "paths": [], "decisions": [], "other": []}
    with _LOCK:                     # two at once would both read everything
        hits = [p for p, st in _assets(res) if not _FILES.get(p, st, _tokens).isdisjoint((name, guid))]
        scenes = [(p, _FILES.get(p, st, _yarn)) for p, st in fc.walk(res / "Dialogue", (".yarn",))]
    for p, nodes in scenes:
        for title, words in nodes:
            why = sorted({SCENE.get(c, (4, _words(c))) for c, w in words if w == low})
            if why:
                out["scenes"].append({"id": title, "title": (ix.paths.get(title) or {}).get("name", ""),
                                      "why": list(dict.fromkeys(t for _n, t in why)), "file": Path(p).relative_to(res).as_posix()})
    for p in hits:
        rel = Path(p).relative_to(res).with_suffix("")
        if rel.parts[:2] == ("Paths", "Path Lists"):
            continue                # their own tree, counted below
        kind = {"Events": "events", "Paths": "paths", "Decisions": "decisions"}.get(rel.parts[0], "other")
        why = _why(p, name, guid, kind == "decisions")
        if not why:
            continue
        if rel.name == "StoryVariableRegistry":
            why = ["stats shown while they lead" if w == _PLAIN["leader"] else w for w in why]
        item = {"id": rel.name, "title": "", "why": why, "file": rel.as_posix() + ".asset"}
        if kind == "events" and rel.name in ix.events:
            e = ix.events[rel.name]
            item.update(title=e["title"], date=turn_to_date(e["first"]) if e["first"] > 1 else "")
        elif kind == "paths" and rel.name in ix.paths:
            item["title"] = ix.paths[rel.name]["name"]
        elif kind == "decisions" and rel.name in ix.decisions:
            item["title"] = ix.decisions[rel.name]["title"]
        elif kind == "other":
            item["title"] = (ix.wars.get(rel.name) or {}).get("name", "") if rel.parts[0] == "Wars" else ""
            item["where"] = _where(rel)
        out[kind].append(item)
    order = {text: n for n, (_c, _k, text) in enumerate(REASONS)} | {"their own": -1, "on stage": -1}
    for kind in ("scenes", "events", "paths", "decisions", "other"):
        out[kind].sort(key=lambda i: (min(order.get(w, 40) for w in i["why"]), i.get("where", ""), i["id"].lower()))
    out["tree"] = len(ix.leader_paths.get(key[len("Leaders/"):], [])) if key.startswith("Leaders/") else 0
    return out
