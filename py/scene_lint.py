#!/usr/bin/env python3
"""The scene checker from the writing handoff (Dec 2026): the habits that make a scene read flat.

It came as a script of its own. What changed when it moved in here:
- it prints on this PC (the script stopped at the first "ü" when another program read its output);
- the "#line:" tags Yarn Spinner adds and // comments are not text;
- a colon in narration is found by who the game knows, so "The answer was simple: no" is no longer taken for a speaker;
- every command counts when a scene is compared with the original (it only looked at flags, counters, wars and ifs), and a
  command that moved to another option is found;
- a scene that asks several questions is measured question by question;
- "closed it" is only a stock beat after an opened mouth.

The writer calls issues(); as a script:
  python scene_lint.py SCENES.yarn [more.yarn ...] [--original OLD.yarn] [--roster names.txt] [--json]
Exit code 1 if any node has an ERROR. The limits below are the designer's to tune.
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from difflib import SequenceMatcher

MAX_WORDS = 400             # before a decision
MIN_WORDS = 120
MAX_DIALOGUE_SHARE = 0.40
MAX_SPEAKERS = 3
MAX_LINE_WORDS = 30         # one spoken line
MAX_ADDRESS = 2             # "Mr. President", "Herr Führer", "my Führer"
MAX_OPTION_WORDS = 14

EXPLAINS = [                # the narrator says what the scene means
    r"boiled down to", r"\bin essence\b", r"the problem was", r"it was clear that", r"like many things",
    r"there were pros and cons", r"strengths,? and (their|his|her) flaws",
]
STOCK = [
    r"\bthe question is\b", r"that['’]?s the question", r"said nothing", r"for a long moment", r"opened (his|her) mouth",
    r"\bmouth\b.{0,60}\bclosed it\b|^then (he|she) closed it\b", r"looked at the map", r"for a long time", r"the sun began to rise", r"pulled (his|her) chair",
]
BANNED = EXPLAINS + STOCK
SAYS = {                    # the patterns above, as a person reads them
    r"boiled down to": "it boiled down to", r"\bin essence\b": "in essence", r"it was clear that": "it was clear that",
    r"the problem was": "the problem was", r"like many things": "like many things", r"there were pros and cons": "there were pros and cons",
    r"strengths,? and (their|his|her) flaws": "their strengths and their flaws", r"\bthe question is\b": "the question is",
    r"that['’]?s the question": "that's the question", r"opened (his|her) mouth": "opened his mouth",
    r"\bmouth\b.{0,60}\bclosed it\b|^then (he|she) closed it\b": "then closed it", r"pulled (his|her) chair": "pulled his chair",
}
ADDRESS = re.compile(r"mr\.? president|herr f(ü|ue)hrer|my f(ü|ue)hrer", re.I)
SPEAKER = re.compile(r"^([A-Z][\w\.\-'’ ]{1,40}?):\s+(.*)$")
SUMMARY = re.compile(r"\b(meant|realised|realized|knew that|understood|the truth was|it was clear)\b", re.I)
COMMAND = re.compile(r"^\s*<<\s*(\w+)\s*(.*?)\s*>>")
SHOWS = {"show_portrait", "hide_portrait", "wait", "fade_in", "fade_out", "play_sfx", "play_bgm", "stop_bgm"}
NOT_A_NAME = {"the", "a", "an", "he", "she", "it", "they", "there", "this", "that", "these", "those", "his", "her", "their", "one", "nobody",
              "what", "when", "where", "how", "why", "in", "on", "at", "by", "for", "and", "but", "then", "so", "if", "no", "every", "all", "some"}


def looks_like_name(label: str) -> bool:
    """For the script, which doesn't know the game's people: "Dr. Rehm" (yes), "He wanted one thing" (no)."""
    w = label.replace(".", " ").split()
    small = {"von", "van", "der", "de", "la", "al", "of", "bin", "ibn", "zu"}
    return bool(w) and len(w) <= 5 and w[0].lower() not in NOT_A_NAME and all(x[:1].isupper() or x.lower() in small for x in w)


def words(s: str) -> int:
    return len(re.findall(r"[\w'’\-]+", s))


def clean(line: str) -> str:
    return re.sub(r"\s*#line:\w+", "", line.rstrip())


def rows(lines: list[str], is_name=looks_like_name) -> tuple[list[dict], list[tuple[int, str]]]:
    """(the lines of text, the options). A text line: {i, text, speaker, speech, outcome, q}; i counts from 0 in lines, q is
    the question it leads up to."""
    body, opts, in_option, q, last = [], [], False, 0, False
    for i, raw in enumerate(lines):
        raw = clean(raw)
        s = raw.strip()
        if not s or s.startswith(("//", "<<", "title:", "---", "===")) or s.startswith("Dev Note"):
            continue
        if s.startswith("->"):
            opts.append((i, re.sub(r"\s*<<.*$", "", s[2:].strip())))
            in_option = last = True
            continue
        outcome = in_option and raw[:1].isspace()
        if not outcome and last:
            q, last = q + 1, False
        m = SPEAKER.match(s)
        who = m.group(1).strip() if m and is_name(m.group(1).strip()) else None
        body.append({"i": i, "text": s, "speaker": who, "speech": m.group(2) if who else s, "outcome": outcome, "q": q})
    return body, opts


def measure(lines: list[str], is_name=looks_like_name) -> dict:
    """Words before each decision, and how much of them is dialogue."""
    main = [e for e in rows(lines, is_name)[0] if not e["outcome"]]
    total = sum(words(e["text"]) for e in main)            # with the speakers' names, as the handoff's checker counts
    said = sum(words(e["speech"]) for e in main if e["speaker"])
    per = {q: sum(words(e["text"]) for e in main if e["q"] == q) for q in {e["q"] for e in main}}
    return {"words": total, "said": said, "share": said / total if total else 0.0, "most": max(per.values(), default=0)}


def issues(lines: list[str], *, roster=None, is_name=looks_like_name, mine=()) -> list[dict]:
    """[{level: ERROR | WARN | INFO, i: the line (or None), msg}]. roster: a set of names, or a test(name) -> bool.
    mine: lines the designer chose to keep word for word: what is wrong in one of those is only a WARN."""
    out: list[dict] = []
    mine = {re.sub(r"\W+", " ", x).lower().strip() for x in mine}

    def add(level: str, msg: str, e: dict | None = None):
        kept = level == "ERROR" and e is not None and re.sub(r"\W+", " ", e["speech"]).lower().strip() in mine
        out.append({"level": "WARN" if kept else level, "i": e["i"] if e else None, "msg": msg + (" (you kept this line)" if kept else "")})

    body, opts = rows(lines, is_name)
    main = [e for e in body if not e["outcome"]]
    if not main:
        add("INFO", "no prose yet (developer notes)")
        return out
    m = measure(lines, is_name)
    if m["most"] > MAX_WORDS:
        add("ERROR", f"{m['most']} words before the options (at most {MAX_WORDS}): it is probably two events, or has to be cut")
    elif m["words"] < MIN_WORDS:
        add("WARN", f"only {m['words']} words before the options")
    if m["share"] > MAX_DIALOGUE_SHARE:
        add("ERROR", f"dialogue is {int(100 * m['share'])}% of the words (at most {int(100 * MAX_DIALOGUE_SHARE)}%): tell more of it in narration")
    speakers = list(dict.fromkeys(e["speaker"] for e in body if e["speaker"]))
    if len(speakers) > MAX_SPEAKERS:
        add("WARN", f"{len(speakers)} people speak ({', '.join(speakers)}); at most {MAX_SPEAKERS}")
    if roster:
        known = roster if callable(roster) else (lambda n: n in roster)
        for who in speakers:
            if not known(who):
                add("ERROR", f"'{who}' is not one of the scene's or the game's people (made up?)", next(e for e in body if e["speaker"] == who))
    for e in body:
        if e["speaker"] and words(e["speech"]) > MAX_LINE_WORDS:
            add("WARN", f"a long line to speak ({words(e['speech'])} words)", e)
        if not e["speaker"] and re.search(r"^[^:]{1,60}:\s", e["text"]):
            add("ERROR", "a colon in the narration (Yarn reads what stands before it as a speaker)", e)
        if re.search(r"[{}#\[\]]", e["text"]):
            add("ERROR", "a character Yarn reads as code ({ } # [ ])", e)
        for rx in BANNED:
            if re.search(rx, e["text"], re.I):
                add("ERROR", f"\"{SAYS.get(rx, rx)}\": " + ("the narrator explains what the scene means" if rx in EXPLAINS else "a stock phrase"), e)
    n = sum(len(ADDRESS.findall(e["text"])) for e in body)
    if n > MAX_ADDRESS:
        add("WARN", f"\"Mr. President\", \"my Führer\" and the like {n} times (at most {MAX_ADDRESS})")
    said = [e for e in body if e["speaker"]]
    for a, b in zip(said, said[1:]):                 # "Dead?" / "Dead."
        wa, wb = (re.sub(r"[^\w ]", "", x["speech"]).lower().split() for x in (a, b))
        if a["speaker"] != b["speaker"] and 0 < len(wb) <= 6 and wa[-len(wb):] == wb:
            add("ERROR", f"an echo: it hands back \"{b['speech'].strip(chr(34))}\" from the line before", b)
    texts = [re.sub(r"\W+", " ", e["speech"]).lower().strip() for e in body]
    for j in range(1, len(texts)):
        if len(texts[j]) > 25 and any(len(t) > 25 and SequenceMatcher(None, t, texts[j]).ratio() > 0.8 for t in texts[:j]):
            add("ERROR", "it says the same as an earlier line", body[j])
    if SUMMARY.search(main[-1]["text"]) and not main[-1]["speaker"]:
        add("WARN", "the last line may sum up what the scene meant: end on an image or an action", main[-1])
    for i, o in opts:
        if words(o) > MAX_OPTION_WORDS:
            out.append({"level": "WARN", "i": i, "msg": f"a long option ({words(o)} words)"})
    return out


# ---- against the original ----------------------------------------------------------------------------------------------
def mechanics(lines: list[str]) -> list[str]:
    """Every command that does something, with the option it stands under."""
    out, n = [], 0
    for raw in lines:
        s = clean(raw).strip()
        if s.startswith("->"):
            n += 1
            c = re.search(r"<<\s*(if\b.*?)\s*>>", s)
            if c:
                out.append(f"option {n}: {c.group(1)}")
            continue
        m = COMMAND.match(raw)
        if m and m.group(1) not in SHOWS:
            out.append(f"{f'option {n}' if raw[:1].isspace() and n else 'scene'}: {m.group(1)} {' '.join(m.group(2).split())}".rstrip())
    return out


def against(original: list[str], lines: list[str]) -> list[dict]:
    a, b = mechanics(original), mechanics(lines)
    out = [{"level": "ERROR", "i": None, "msg": f"lost or moved: {x}"} for x in a if a.count(x) > b.count(x)]
    out += [{"level": "ERROR", "i": None, "msg": f"not in the original: {x}"} for x in b if b.count(x) > a.count(x)]
    na, nb = (sum(l.strip().startswith("->") for l in x) for x in (original, lines))
    if na != nb:
        out.append({"level": "ERROR", "i": None, "msg": f"the original has {na} options, this has {nb}"})
    return [x for k, x in enumerate(out) if x not in out[:k]]


# ---- as a script --------------------------------------------------------------------------------------------------------
def parse(path: str) -> list[tuple[str, list[str]]]:
    nodes = []
    for block in re.split(r"(?m)^===\s*$", open(path, encoding="utf-8-sig").read()):
        head, bar, body = block.partition("\n---")
        m = re.search(r"title:\s*(\S+)", head)
        if bar and m:
            nodes.append((m.group(1), body.splitlines()))
    return nodes


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--original")
    ap.add_argument("--roster")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    roster = {l.strip() for l in open(a.roster, encoding="utf-8-sig") if l.strip()} if a.roster else None
    is_name = (lambda n: n in roster or looks_like_name(n)) if roster else looks_like_name
    orig = dict(parse(a.original)) if a.original else {}
    found = []
    for pattern in a.files:                          # PowerShell hands *.yarn over as it stands
        for f in sorted(glob.glob(pattern)) or [pattern]:
            for title, lines in parse(f):
                got = issues(lines, roster=roster, is_name=is_name) + (against(orig[title], lines) if title in orig else [])
                found += [{"node": title, "level": x["level"], "msg": x["msg"], "line": lines[x["i"]].strip() if x["i"] is not None else ""} for x in got]
    if a.json:
        print(json.dumps(found, indent=1, ensure_ascii=False))
    else:
        for x in found:
            print(f"{x['level']:5} {x['node']}: {x['msg']}" + (f" | {x['line'][:80]}" if x["line"] else ""))
        print(f"{sum(x['level'] == 'ERROR' for x in found)} errors, {sum(x['level'] == 'WARN' for x in found)} warnings")
    return 1 if any(x["level"] == "ERROR" for x in found) else 0


if __name__ == "__main__":
    sys.exit(main())
