"""What the scene writer knows about people and the world, from plain text files in guide/ that anyone can edit:

  guide/voices/<ASSET>.txt      how one character talks (US_Nixon.txt), who they are by date, sample lines
  guide/world.txt               what is true everywhere, in dated blocks (@ always, @ 1961-01..1964-06)
  guide/countries/<ISO>.txt     the same for one country
  guide/not_here.txt            real history that isn't true in this game: words | what is true here | dates | countries
  guide/dates.txt               when a leader's scenes can really happen, where the path tree only says January 1961
  guide/stock_phrases.json      phrases the local model falls back on, measured against good scenes

guide/FORMAT.md describes each format. Everything here works (returns nothing) when a file or the folder is missing, as
in the hosted version. Files are read again when they change, so an edit counts from the next scene on.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from project_index import date_to_turn, turn_to_date

GUIDE = Path(__file__).resolve().parent / "guide"
LAST_TURN = 144
_cache: dict = {}


def _load(rel: str, parse, empty):
    f = GUIDE / rel
    try:
        st = f.stat()
    except OSError:
        return empty
    key = (str(f), st.st_mtime_ns, st.st_size)
    hit = _cache.get(rel)
    if hit and hit[0] == key:
        return hit[1]
    try:
        val = parse(f.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n"))
    except (OSError, ValueError):
        return empty
    _cache[rel] = (key, val)
    return val


def span(text: str) -> tuple[int, int] | None:
    """'1961-01..1964-06' -> (1, 42); '1964-07..' is open-ended; 'always' and '' cover everything."""
    t = (text or "").strip().lower()
    if t in ("", "always"):
        return 1, LAST_TURN
    m = re.match(r"^(\d{4}-\d{2})?\s*\.\.\s*(\d{4}-\d{2})?$", t)
    if not m:
        one = date_to_turn(t) if re.match(r"^\d{4}-\d{2}$", t) else None
        return (one, one) if one else None
    lo = date_to_turn(m.group(1)) if m.group(1) else 1
    hi = date_to_turn(m.group(2)) if m.group(2) else LAST_TURN
    return (lo, hi) if lo and hi else None


MONTHS = ("January February March April May June July August September October November December").split()


def month(turn: int) -> str:
    y, m = turn_to_date(turn).split("-")[:2]
    return f"{MONTHS[int(m) - 1]} {y}"


# ---- the world and the countries -------------------------------------------------------------------------
def _parse_blocks(text: str) -> list:
    out, cur = [], None
    for line in text.split("\n"):
        if line.startswith("@"):
            cur = [span(line[1:]), []]
            out.append(cur)
        elif cur is not None and not line.startswith("#"):
            cur[1].append(line)
    return [(s, "\n".join(b).strip()) for s, b in out if s and "\n".join(b).strip()]


def _blocks(rel: str, turn: int) -> str:
    return "\n".join(b for (lo, hi), b in _load(rel, _parse_blocks, []) if lo <= turn <= hi)


def world(turn: int) -> str:
    return _blocks("world.txt", turn)


def country(iso: str, turn: int) -> str:
    base = (iso or "").split("_")[0]
    return _blocks(f"countries/{base}.txt", turn) if re.match(r"^\w+$", base) else ""


# ---- voices -------------------------------------------------------------------------------------------------
FIELDS = ("TALKS", "PRESSED", "PEOPLE", "HEAT", "RETURNS TO", "PUBLIC", "INSIDE", "NEVER")


def parse_voice(text: str) -> dict:
    v = {"name": "", "roles": [], "fields": {}, "lines": []}
    in_lines = False
    for raw in text.split("\n"):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if in_lines:
            if s.startswith("-"):
                v["lines"].append(s[1:].strip())
                continue
        m = re.match(r"^ROLE\s*([\d.\- ]*)\s*:\s*(.+)$", s)
        if m:
            v["roles"].append((span(m.group(1)) or (1, LAST_TURN), m.group(2)))
            continue
        m = re.match(r"^([A-Z][A-Z ]+):\s*(.*)$", s)
        if m and m.group(1) == "LINES":
            in_lines = True
        elif m and m.group(1) in FIELDS:
            v["fields"][m.group(1)] = m.group(2)
        elif not v["name"]:
            v["name"] = s
    return v


def voice(asset: str) -> dict | None:
    v = _load(f"voices/{asset}.txt", parse_voice, None) if re.match(r"^\w+$", asset or "") else None
    return v if v and (v["fields"].get("TALKS") or any(v["lines"])) else None        # a sheet nobody filled in is no sheet


def role(asset: str, turn: int) -> str:
    v = voice(asset)
    return " ".join(t for (lo, hi), t in v["roles"] if lo <= turn <= hi) if v else ""


def voice_card(asset: str, name: str, turn: int, lines: int = 7) -> str:
    """The sheet as the model reads it, headed by the exact speaker name the scene uses."""
    v = voice(asset)
    if not v:
        return ""
    label = {"TALKS": "How they talk", "PRESSED": "When pressed", "PEOPLE": "With others", "HEAT": "Temper and humour",
             "RETURNS TO": "Keeps coming back to", "PUBLIC": "In public", "INSIDE": "Inside their head", "NEVER": "Never"}
    out = [f"## {name}"]
    r = role(asset, turn)
    if r:
        out.append(r)
    out += [f"{label[k]}: {v['fields'][k]}" for k in FIELDS if v["fields"].get(k)]
    if v["lines"] and lines:
        out.append("Lines that sound right (for the manner; never reuse them):")
        out += [f"- {l}" for l in v["lines"][:lines]]
    return "\n".join(out)


def people(iso: str, turn: int) -> list[tuple[str, str, str]]:
    """(asset, name, who they are at that date) for a country's characters with a voice sheet and a role by then."""
    base = (iso or "").split("_")[0]
    out = []
    d = GUIDE / "voices"
    if d.is_dir():
        for f in sorted(d.glob(f"{base}_*.txt")):
            v = voice(f.stem)
            r = role(f.stem, turn)
            if v and r:
                out.append((f.stem, v["name"], r))
    return out


# ---- real history that isn't true here -----------------------------------------------------------------------
def _parse_traps(text: str) -> list[dict]:
    out = []
    for line in text.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = [c.strip() for c in line.split("|")]
        words = [w.strip() for w in re.split(r"\s/\s", cols[0]) if w.strip()]
        when = span(cols[2]) if len(cols) > 2 else (1, LAST_TURN)
        if not words or len(cols) < 2 or not when:
            continue
        isos = [c for c in re.split(r"[,\s]+", cols[3]) if c] if len(cols) > 3 else []
        rx = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words))
        out.append({"words": words, "truth": cols[1], "span": when, "isos": isos, "rx": rx})
    return out


def traps(turn: int, iso: str = "") -> list[dict]:
    base = (iso or "").split("_")[0]
    return [t for t in _load("not_here.txt", _parse_traps, []) if t["span"][0] <= turn <= t["span"][1]
            and (not t["isos"] or not base or base in t["isos"])]


def traps_text(turn: int, iso: str, limit: int = 4200) -> str:
    """The list for the prompt, this country's own entries first."""
    ts = sorted(traps(turn, iso), key=lambda t: not t["isos"])
    out, n = [], 0
    for t in ts:
        line = f"- {' / '.join(t['words'])}: {t['truth']}"
        if n + len(line) > limit:
            break
        out.append(line)
        n += len(line) + 1
    return "\n".join(out)


def trap_hits(text: str, turn: int, iso: str = "") -> list[tuple[str, str]]:
    """(the word found, what is true here) for each slip into real history in a line."""
    out = []
    for t in traps(turn, iso):
        m = t["rx"].search(text or "")
        if m:
            out.append((m.group(0), t["truth"]))
    return out


# ---- stock phrases ----------------------------------------------------------------------------------------------
def _parse_stock(text: str) -> list[tuple]:
    return [(re.compile(p["rx"]), p["name"]) for p in json.loads(text)]


def stock_hits(line: str) -> list[str]:
    return [name for rx, name in _load("stock_phrases.json", _parse_stock, []) if rx.search(line or "")]


def _bare(line: str) -> list[str]:
    """The words of a line without the speaker's name."""
    s = re.sub(r"^\s*[^:<>]{1,60}?:\s+", "", line or "")
    return re.findall(r"[a-z0-9']+", s.lower().replace("\u2019", "'"))


def echo(line: str, before: list[str]) -> str:
    """The words a line hands back from the two lines before it ("You already have the list?" "I already have the list,
    sir."), or ""."""
    w = _bare(line)
    for prev in before[-2:]:
        p = _bare(prev)
        grams = {tuple(p[i:i + 4]) for i in range(len(p) - 3)}
        run = next((w[i:i + 4] for i in range(len(w) - 3) if tuple(w[i:i + 4]) in grams), None)
        if run:
            return " ".join(run)
        if 3 <= len(w) <= 12 and len(p) >= 3 and sum(1 for x in w if x in p) >= 0.75 * len(w):
            return " ".join(w)
    return ""


def same_again(line: str, earlier: list[str]) -> bool:
    """Nearly the same sentence as an earlier one of the same stretch."""
    from difflib import SequenceMatcher
    w = _bare(line)
    if len(w) >= 8 and any(f" {' '.join(w)} " in f" {' '.join(_bare(p))} " for p in earlier[-40:]):      # a piece of an earlier line
        return True
    return len(w) >= 6 and any(len(p) >= 6 and SequenceMatcher(None, w, p).ratio() > 0.72 for p in map(_bare, earlier[-40:]))


def restart(line: str, following: str) -> bool:
    """The next line begins with the same six words: the model started the sentence over, and the second try counts."""
    a, b = (re.split(r"(?<=[.!?])\s+", x.strip())[0].lower() for x in (line, following))
    if a == b and len(a.split()) >= 4:                 # "Dreher opened the file. ..." twice
        return True
    a, b = (re.findall(r"[\w'\u2019]+", x.lower()) for x in (line, following))
    return len(a) >= 7 and len(b) >= 7 and a[:len(a) if len(a) < 6 else 6] == b[:6] and len(set(a[:6])) >= 5


def chained(line: str, spoken: bool) -> bool:
    """One sentence strung together with and... and... and. People talk that way more than a narrator should."""
    w = _bare(line)
    runs = [" ".join(w[i:i + 4]) for i in range(len(w) - 3)]
    return any(runs.count(r) >= 3 for r in set(runs)) or any(          # "and then I spoke to the senator from..." over and over
        len(re.findall(r"\band\b", s, re.I)) >= (4 if spoken else 3) for s in re.split(r"(?<=[.!?])\s+", line))


LIGHT = re.compile(r"\b(?:sun|sunlight|sunshine|light|rain|snow|wind|fog|dusk|dawn|sky|clouds?|clock|twilight)\b", re.I)


STOCK_LIMIT = 75          # hits per 10,000 words; 95 of 100 good scenes measured stay under it (Dec 2026)


# ---- when a scene happens ------------------------------------------------------------------------------------------
def _parse_dates(text: str) -> dict:
    out = {"leader": {}, "path": {}}
    for line in text.split("\n"):
        m = re.match(r"^\s*(leader|path)\s+(\w+)\s*=\s*(\d{4}-\d{2})", line)
        t = date_to_turn(m.group(3)) if m else None
        if t:
            out[m.group(1)][m.group(2)] = t
    return out


def path_turn(ix, pid: str, _seen: frozenset = frozenset()) -> int:
    """The earliest month a path can really be taken: its own date, its leader's (guide/dates.txt), and the dates of
    the paths it needs. A path line in dates.txt settles it."""
    d = _load("dates.txt", _parse_dates, {"leader": {}, "path": {}})
    if pid in d["path"]:
        return d["path"][pid]
    p = ix.paths.get(pid)
    if not p or pid in _seen:
        return 1
    leader = ix.leaders.get(ix.path_leader.get(pid) or "") or {}
    turn = max(int(p.get("turn") or 1), d["leader"].get(leader.get("asset", ""), 1))
    for group in p.get("needs") or []:
        known = [path_turn(ix, q, _seen | {pid}) for q in group if q in ix.paths]
        if known:
            turn = max(turn, min(known))
    return min(turn, LAST_TURN)


def scene_turn(ix, title: str) -> int:
    path = ix.paths.get(title) or next((p for p in ix.paths.values() if p["scene"] == title), None)
    return path_turn(ix, path["id"]) if path else 1


def scene_iso(ix, title: str) -> str:
    rel = (ix.nodes.get(title) or {}).get("file", "")
    tag = rel.split("/")[0] if rel else ""
    return ix.tag_to_iso.get(tag, tag)


# ---- reading and saving the files from the page ------------------------------------------------------------------
FILE = re.compile(r"^(?:voices/\w{1,60}\.txt|countries/\w{1,12}\.txt|world\.txt|not_here\.txt|dates\.txt)$")


def read_file(rel: str) -> str | None:
    if not FILE.match(rel or ""):
        raise ValueError("not a guide file")
    f = GUIDE / rel
    return f.read_text(encoding="utf-8-sig", errors="replace") if f.exists() else None


def problems(rel: str, text: str) -> list[str]:
    """What the program couldn't read in a guide file, in words for the page."""
    out = []
    if rel.startswith("voices/"):
        v = parse_voice(text)
        if not v["name"]:
            out.append("the first line should be the character's full name")
        if not v["fields"].get("TALKS"):
            out.append("there is no TALKS: line (how they talk)")
        if not v["lines"]:
            out.append("there are no sample lines (LINES: and then a line starting with '- ' for each)")
        for line in text.split("\n"):
            m = re.match(r"^([A-Z][A-Z ]+)( [\d.\- ]+)?:", line.strip())
            if m and m.group(1).strip() not in FIELDS + ("ROLE", "LINES"):
                out.append(f"'{m.group(1).strip()}:' isn't one of the fields, so it is ignored")
            if line.startswith("ROLE") and not re.match(r"^ROLE\s*([\d.\- ]*)\s*:", line):
                out.append(f"couldn't read the dates of '{line[:40]}' (e.g. ROLE 1961-01..1964-06: President)")
    elif rel == "world.txt" or rel.startswith("countries/"):
        if text.strip() and not _parse_blocks(text):
            out.append("no block starts with an @ line (e.g. '@ always' or '@ 1961-01..1964-06'), so nothing is used")
        out += [f"couldn't read the dates of '{l.strip()}'" for l in text.split("\n") if l.startswith("@") and not span(l[1:])]
    elif rel == "not_here.txt":
        for l in text.split("\n"):
            if l.strip() and not l.lstrip().startswith("#") and not _parse_traps(l):
                out.append(f"couldn't read '{l.strip()[:60]}' (words | what is true here)")
    elif rel == "dates.txt":
        for l in text.split("\n"):
            if l.strip() and not l.lstrip().startswith("#") and not any(_parse_dates(l).values()):
                out.append(f"couldn't read '{l.strip()[:60]}' (e.g. leader DE_Bormann = 1965-06)")
    return out


def set_path_date(pid: str, turn: int | None, history: Path) -> None:
    """The month a scene is set in, as the designer says (a 'path X = YYYY-MM' line in dates.txt; None takes it out)."""
    if not re.match(r"^\w+$", pid or ""):
        raise ValueError("not a path")
    old = read_file("dates.txt") or ""
    keep = [l for l in old.split("\n") if not re.match(rf"^\s*path\s+{pid}\s*=", l)]
    if turn:
        keep = "\n".join(keep).rstrip("\n").split("\n") + [f"path {pid} = {turn_to_date(turn)[:7]}    # set on the Scenes page"]
    save_file("dates.txt", "\n".join(keep), history)


def about_scene(ix, title: str) -> dict:
    """What the Scenes page shows: when the scene is set, whose voice sheets exist, and the notes that go with it."""
    if title not in ix.nodes:
        raise ValueError(f"no node {title} in the project")
    path = ix.paths.get(title) or next((p for p in ix.paths.values() if p["scene"] == title), None)
    turn, iso = scene_turn(ix, title), scene_iso(ix, title).split("_")[0]
    cast = list(dict.fromkeys(re.findall(r"<<show_portrait\s+\w+\s+(\w+)>>", ix.node_text(title) or "")))
    leader = ix.leaders.get(ix.path_leader.get(path["id"]) or "") if path else None
    if leader and leader["asset"] not in cast:
        cast.insert(0, leader["asset"])
    d = _load("dates.txt", _parse_dates, {"leader": {}, "path": {}})

    def name(a):
        ldr = ix.leaders.get(ix.leader_by_asset.get(a) or "")
        return ldr["name"] if ldr else (voice(a) or {}).get("name") or a.split("_", 1)[-1].replace("_", " ")
    return {"title": title, "path": path["id"] if path else "", "date": turn_to_date(turn)[:7], "when": month(turn),
            "tree_date": turn_to_date(path["turn"])[:7] if path else "", "set_by_you": bool(path and path["id"] in d["path"]),
            "iso": iso, "country": (ix.countries.get(iso) or {}).get("name", iso),
            "country_notes": (GUIDE / "countries" / f"{iso}.txt").exists(),
            "cast": [{"asset": a, "name": name(a), "voice": voice(a) is not None, "role": role(a, turn)} for a in cast if not a.startswith("ZZ_")],
            "others": sorted(({"asset": ix.leaders[k]["asset"], "name": ix.leaders[k]["name"], "voice": voice(ix.leaders[k]["asset"]) is not None}
                              for k in ix.country_leaders(iso) if ix.leaders[k]["asset"] not in cast), key=lambda p: p["name"])
                      + [{"asset": a, "name": n, "voice": True} for a, n, _r in people(iso, turn)
                         if a not in cast and a not in ix.leader_by_asset]}


def save_file(rel: str, text: str, history: Path) -> list[str]:
    """Saves a guide file (the version before it goes to history first). Returns what couldn't be read in it."""
    import datetime as dt
    if not FILE.match(rel or ""):
        raise ValueError("not a guide file")
    f = GUIDE / rel
    text = text.replace("\r\n", "\n").rstrip() + "\n"
    if f.exists() and f.read_text(encoding="utf-8-sig", errors="replace") != text:
        history.mkdir(parents=True, exist_ok=True)
        (history / f"{rel.replace('/', '-')}.{dt.datetime.now():%Y%m%d-%H%M%S}.txt").write_bytes(f.read_bytes())
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(f)
    return problems(rel, text)
