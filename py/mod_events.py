"""Real writing as the model's example (Dec 2026): the events of The New Order and Red Flood, as plain text files in reference/.

The designer's idea: scenes should lean on what real people wrote, always, instead of an AI following an AI's rules. Telling a model
about that style (voice sheets, rules) didn't do it, and the scene card made it worse: 18 props per 1000 words where TNO has 2,
sentences of 11 words instead of 18, a mic drop at the end. So the model gets the events themselves, as if it had just written them
(scene_event.py).

  python mod_events.py            makes the text files from the mods in Steam's folder (existing files are left alone)
  python mod_events.py --again    makes them all again (what was pruned or changed by hand comes back)

reference/<mod>/<file>.txt can be read, changed and pruned: delete an event and the model never sees it. Any other .txt put in a
folder in there is used as well, so the designer's own events can go in reference/Mine/. The format is in reference/README.txt.
All of it stays on this computer: build_pages.py doesn't publish it, and a draft that repeats a line of it is refused.
"""
from __future__ import annotations

import math
import pickle
import re
import sys
from pathlib import Path

import scene_lint as L

HERE = Path(__file__).resolve().parent
FOLDER = HERE / "reference"
STEAM = Path(r"C:\Program Files (x86)\Steam\steamapps\workshop\content\394360")
MODS = {"TNO": "2438003901/localisation/english", "Red Flood": "2815832636/localisation/english"}
LINE = re.compile(r'^\s*([\w.\-]+)\s*:\s*\d*\s*"(.*)"\s*(?:#.*)?$')
KEY = re.compile(r"^(.*?\.\d+)\.(t|title|d|desc|[a-h])(?:[._]?\d+)?$", re.I)
VERSION = 5
_LOADED: dict = {}

BODY = re.compile(r"\b(?:hands?|fingers?|eyes|jaw|knees|shoulders?|breath|lips|thumb|palm|gaze)\b", re.I)
PROPS = re.compile(r"\b(?:cup|tea|coffee|glass|pen|folder|chair|desk|table|window|map|papers?|saucer|coat|door|cigarettes?|ash|ashtray|clock|curtains?|envelope)\b", re.I)
LIKE = re.compile(r"\b(?:like (?:an?|the)|as if|as though)\b", re.I)
README = """What the B&S Writer learns its scenes from
==========================================

Real events written by real people: The New Order (TNO) and Red Flood, copied out of the mods in your
Steam folder. Only story text is in here, no tooltips, stats or menus. The model gets a few of these as
its examples every time it writes a scene, picked by what the scene is about and who is in it.

You can
- delete an event you don't like, or a whole file: the model will never see it again
- fix one, or change its wording
- add your own: make a folder next to TNO (for example "Mine") and put .txt files in it. Those are
  preferred over everything else.

An event looks like this:

    ### The title
    The text, as many paragraphs as you like.

    > an option
    > another option

Save as UTF-8 (Notepad does). Changes count from the next scene on; nothing has to be restarted.

These texts belong to the people who wrote the mods. They are for this computer only: they are not part
of the website, and the writer refuses a draft that repeats a line from them.
"""


# ---- making the text files -----------------------------------------------------------------------------------------------------
def _clean(s: str) -> str:
    s = re.sub(r"£\w+", "", re.sub(r"§.", "", s.replace("\\n", "\n").replace('\\"', '"')))
    return re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n\n", s)).strip()


def _story(e: dict) -> bool:
    return len(e["text"].split()) >= 60 and bool(e["title"]) and not re.search(r"[\[\]$@]|\+\d+%", e["title"] + e["text"])


def extract(root: Path, to: Path, again: bool = False) -> tuple[int, int]:
    """One .txt for each of the mod's files that has events in it. (files, events)"""
    files = n = 0
    for f in sorted(root.rglob("*.yml")):
        found: dict[str, dict] = {}
        for raw in f.read_text(encoding="utf-8-sig", errors="replace").split("\n"):
            m = LINE.match(raw)
            k = KEY.match(m.group(1)) if m else None
            if not k:
                continue
            e = found.setdefault(k.group(1), {"title": "", "text": "", "options": []})
            part, v = k.group(2).lower(), _clean(m.group(2))
            if part in ("t", "title"):
                e["title"] = e["title"] or " ".join(v.split())
            elif part in ("d", "desc"):
                e["text"] = e["text"] or v
            elif v and not re.search(r"[\[\]$@]", v):
                e["options"].append(" ".join(v.split()))
        story, seen = [], set()
        for e in found.values():
            if _story(e) and e["text"] not in seen:
                seen.add(e["text"])
                story.append(e)
        name = re.sub(r"^(?:TNO|RF)_|_l_english$|_loc(?=_l_english$)", "", f.stem)
        name = re.sub(r"_l_english$", "", name)
        out = to / f"{name}.txt"
        if not story or (out.exists() and not again):
            continue
        to.mkdir(parents=True, exist_ok=True)
        out.write_text("\n\n".join(f"### {e['title']}\n{e['text']}\n" + "".join(f"\n> {o}" for o in dict.fromkeys(e["options"])) for e in story) + "\n", encoding="utf-8")
        files, n = files + 1, n + len(story)
    return files, n


# ---- reading them ------------------------------------------------------------------------------------------------------------------
def read(f: Path, mod: str) -> list[dict]:
    out = []
    for part in re.split(r"(?m)^###[ \t]*", f.read_text(encoding="utf-8-sig", errors="replace"))[1:]:
        title, _nl, rest = part.partition("\n")
        options = [x[1:].strip() for x in rest.split("\n") if x.startswith(">")]
        text = "\n".join(x for x in rest.split("\n") if not x.startswith(">")).strip()
        if text:
            out.append({"mod": mod, "file": f.stem, "title": title.strip(), "text": text, "options": options, "good": mod not in MODS or plain(text)})
    return out


def events(folder: Path | None = None, cache: Path | None = None) -> list[dict]:
    """Every event in reference/. A file is read again when it changed; the rest comes from cache/."""
    folder, cache = folder or FOLDER, cache or HERE / "cache"
    now = {}
    for f in sorted(folder.rglob("*.txt")) if folder.is_dir() else []:
        if f.parent != folder:
            s = f.stat()
            now[str(f)] = (s.st_mtime_ns, s.st_size)
    if _LOADED.get("stamp") == now and _LOADED.get("folder") == str(folder):
        return _LOADED["events"]
    keep: dict = {}
    c = cache / "reference.pickle"
    try:
        v, keep = pickle.loads(c.read_bytes())
        keep = keep if v == VERSION else {}
    except Exception:  # noqa: BLE001 - none yet, or not readable
        keep = {}
    fresh = {k: keep[k] if k in keep and keep[k][0] == s else (s, read(Path(k), Path(k).relative_to(folder).parts[0])) for k, s in now.items()}
    if fresh != keep:
        cache.mkdir(parents=True, exist_ok=True)
        c.write_bytes(pickle.dumps((VERSION, fresh)))
    _LOADED.update(stamp=now, folder=str(folder), events=[e for _s, evs in fresh.values() for e in evs])
    return _LOADED["events"]


def sentences(text: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?…])[\"”']?\s+(?=[\"“'A-Z0-9ÄÖÜÉ-])", text.strip()) if x.strip()]


def manner(text: str) -> dict:
    """The numbers in which AI prose and these events differ most."""
    s = sentences(text) or [""]
    w = [len(x.split()) for x in s]
    n = max(1, sum(w))
    said = sum(len(q.split()) for q in re.findall(r"[\"“]([^\"”]+)[\"”]", text))
    return {"words": n, "per": n / len(s), "short": sum(x < 7 for x in w) / len(w), "last": w[-1], "props": 1000 * len(PROPS.findall(text)) / n, "body": 1000 * len(BODY.findall(text)) / n,
            "like": 1000 * len(LIKE.findall(text)) / n, "nots": 1000 * len(re.findall(r"\b(?:did not|didn[’']t|had not|hadn[’']t|was not|wasn[’']t)\b", text, re.I)) / n, "said": said / n}


KNOWN = re.compile("|".join(f"(?:{rx})" for rx in L.BANNED), re.I)


def plain(text: str) -> bool:
    """Fit to learn from: told straight, whole sentences, no closing flourish, not in the player's "we". The cheap tests come first."""
    n = len(text.split())
    if not 110 <= n <= 340 or text.rstrip()[-1:] not in ".!?\"”" or text.count('"') % 2:
        return False
    w = [len(x.split()) for x in sentences(text)]
    if not 14 <= n / len(w) <= 27 or sum(x < 7 for x in w) / len(w) > 0.2 or w[-1] < 9:
        return False
    if len(PROPS.findall(text)) > 0.009 * n or len(BODY.findall(text)) > 0.009 * n or len(LIKE.findall(text)) > 0.004 * n:
        return False
    told = re.sub(r"[\"“][^\"”]*[\"”]", "", text)
    if len(told.split()) < 0.55 * n or len(re.findall(r"\b(?:we|our|us)\b", told, re.I)) > 1:
        return False
    return not re.search(r"(?m)^\s*(?:[-•*]|\d+[.)]|From:|To:|SUBJECT|MEMO)|[A-Z]{4,} [A-Z]{4,}", text) and not KNOWN.search(text)


STOP = set("the a an and or of to in on at for from by with as is are was were be been it its this that these those he she they him her his their them who which what when where will would could should can may "
           "not no but if then than so into out up down over about after before more most one two all any some has have had do does did than there here new only just also very own every each other".split())


def terms(text: str) -> list[str]:
    return [w for w in dict.fromkeys(re.findall(r"[a-zäöüéèáóíßñç]{4,}", text.lower())) if w not in STOP]


def nearest(evs: list[dict], about: str, n: int, *, names: tuple = (), skip: int = 0, said: float = 0.45, least: int = 0) -> list[dict]:
    """n events that are about something like this and fit to learn from; events with one of these people in them come first.
    skip: another pick of the same kind (for three more drafts). least: words the event has to have."""
    q = terms(about)[:60]
    pool = [e for e in evs if e["good"] and len(e["text"].split()) >= least and manner(e["text"])["said"] <= said]
    low = [(e["title"] + " " + e["text"]).lower() for e in pool]
    weight = {}
    for t in q:
        df = sum(1 for x in low if t in x)
        if df and df < len(pool) * 0.12:
            weight[t] = math.log(len(pool) / df)
    rank = []
    for e, x in zip(pool, low):
        s = sum(w for t, w in weight.items() if t in x)
        s += sum(6 for p in names if re.search(rf"\b{re.escape(p.lower())}\b", x)) + (0 if e["mod"] in MODS else 14)      # the designer's own first
        rank.append((s, e))
    rank.sort(key=lambda r: -r[0])
    out, files = [], {}
    for _s, e in rank:                                     # not all from one story line
        if files.get(e["file"], 0) >= 2 + (1 if names else 0):
            continue
        files[e["file"]] = files.get(e["file"], 0) + 1
        out.append(e)
        if len(out) >= n * (skip + 1):
            break
    return out[n * skip:n * (skip + 1)] or out[:n]


def for_scene(node: str, names: tuple = (), talk: bool = False, n: int = 2) -> list[tuple[str, str]]:
    """Real events for a scene of the project, as (title, text): [] when the reference folder isn't there. talk: with a conversation."""
    notes = " ".join(re.sub(r"^\s*(?:Dev Note:|->)\s*|<<.*?>>", "", l) for l in node.split("\n") if l.strip() and not re.match(r"\s*(?:<<|//|title:|---|===)", l))
    try:
        evs = events()
    except OSError:
        return []
    got = nearest(evs, notes, 40 if talk else n, names=names, said=0.6 if talk else 0.03, least=150)
    return [(e["title"], e["text"]) for e in got if not talk or manner(e["text"])["said"] > 0.2][:n]


def passages(evs: list[dict], name: str, words: int = 260, most: int = 4) -> list[dict]:
    """How these writers handle somebody: paragraphs in which he thinks or talks. [{text, title, mod}]; [] when he isn't in the mods."""
    last = name.split()[-1]
    if len(last) < 4:
        return []
    rx, full = re.compile(rf"\b{re.escape(last)}\b"), re.compile(rf"\b{re.escape(name)}\b")
    got = []
    for e in evs:
        if last not in e["text"] or not rx.search(e["text"]) or (len(name.split()) > 1 and not full.search(e["text"]) and last.lower() not in e["file"].lower()):
            continue
        many = len(rx.findall(e["text"]))
        for p in e["text"].split("\n\n"):
            n = len(p.split())
            if not 25 <= n <= 110 or not rx.search(p):
                continue
            s = 2 * bool(re.search(rf"[\"”][^\"“”]{{0,40}}\b{re.escape(last)}\b|\b{re.escape(last)}\b[^.\"“”]{{0,60}}[:,]\s*[\"“]", p)) + 2 * bool(re.search(rf"\b{re.escape(last)}\b (?:\w+ )?(?:thought|knew|considered|believed|wanted|hated|liked|felt|remembered|wondered|had always|scoffed|preferred)", p))
            s += min(many, 4) / 2 + bool(full.search(e["text"])) - 2 * (PROPS.search(p) is not None) - 2 * len(BODY.findall(p)) - 2 * len(LIKE.findall(p))
            if s >= 2:
                got.append((s, p, e))
    got.sort(key=lambda x: -x[0])
    out, seen, left = [], set(), words
    for _s, p, e in got:
        if e["title"] in seen or len(p.split()) > left:
            continue
        seen.add(e["title"])
        left -= len(p.split())
        out.append({"text": p, "title": e["title"], "mod": e["mod"]})
        if len(out) >= most:
            break
    return out


def make(again: bool = False) -> None:
    FOLDER.mkdir(exist_ok=True)
    (FOLDER / "README.txt").write_text(README, encoding="utf-8")
    for mod, part in MODS.items():
        if not (STEAM / part).is_dir():
            print(f"{mod}: not found at {STEAM / part}")
            continue
        files, n = extract(STEAM / part, FOLDER / mod, again)
        print(f"{mod}: {n} events in {files} new text files" if files else f"{mod}: the text files are there already (--again makes them anew)")


if __name__ == "__main__":
    make("--again" in sys.argv)
