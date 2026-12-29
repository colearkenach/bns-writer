"""Build on my draft (Dec 2026), from the designer's writing handoff: the designer writes the scene, the model strengthens it.

  1. mark:  every sentence of the draft gets a tag (KEEP, TRIM, MOVE or CUT) with a reason.
  2.        the designer changes the tags and says what should be added, if anything. Nothing is decided by the model.
            (Until 2026-12-29 a scene card said what was missing, and it put a punch line into every scene.)
  3. build: the code puts the scene together from the approved sentences. The model never sees them as something to write out
            again: it only writes the few new lines that were asked for, and says where they go. So a KEEP sentence is word for word,
            and no command, option or portrait can get lost.
  4.        the report: what was added and for which field, what was cut and why. The page shows it before anything is replaced.

Tried first as the handoff has it (the model tags freely and writes the whole node again): it kept 92% of a 780-word draft, cut
nothing, and kept "It boiled down to". So the code says how many words have to go, and tags what the checker knows itself.
"""
from __future__ import annotations

import re

import guide as G
import scene_card as C
import scene_lint as L
import scene_writer as SW
from prompts import Plan

TAGS = ("KEEP", "TRIM", "MOVE", "CUT")
NEW_SHARE = 0.40            # new words are at most this much of the result
ROOM = 60                   # words the tags leave free below the limit, for what the card adds


WHOLE = re.compile(r"^[\"“](.*)[\"”]$")        # a speech that stands in quotation marks as a whole


# ---- the draft, sentence by sentence -----------------------------------------------------------------------------------------
def units(body: list[str], is_name) -> list[dict]:
    """[{n, line, speaker, text, option}]: option 0 is before the choice. Commands, comments and options aren't in it."""
    out, option = [], 0
    for i, raw in enumerate(body):
        s = L.clean(raw).strip()
        if s.startswith("->"):
            option += 1
            continue
        if not s or s.startswith(("<<", "//", "title:", "---", "===")) or s.startswith("Dev Note"):
            continue
        m = L.SPEAKER.match(s)
        who = m.group(1).strip() if m and is_name(m.group(1).strip()) else ""
        said = m.group(2).strip() if who else s
        if who:
            said = WHOLE.sub(r"\1", said)
        under = option if raw[:1].isspace() else 0
        for x in SW.split_sentences(said):
            out.append({"n": len(out) + 1, "line": i, "speaker": who, "text": x, "option": under})
    return out


def limit(before: int) -> int:
    """Rule 4: no longer than the original, and at most 400 words before the options, unless the original was under 150."""
    return L.MAX_WORDS if before < 150 else min(before, L.MAX_WORDS)


def _lead(us: list[dict], tags: dict | None = None) -> int:
    """Words before the choice, the speakers' names included (as the checker counts them)."""
    here = [u for u in us if not u["option"]]
    names = {u["line"]: u["speaker"] for u in here if u["speaker"] and (not tags or tags[u["n"]]["tag"] in ("KEEP", "TRIM"))}
    return sum(L.words(u["text"] if not tags or tags[u["n"]]["tag"] == "KEEP" else tags[u["n"]]["new"] if tags[u["n"]]["tag"] in ("TRIM", "MOVE") else "")
               for u in here) + sum(L.words(n) for n in names.values())


def _shown(us: list[dict], options: list[str]) -> str:
    out, last = [], None
    for u in us:
        if u["option"] != last:
            last = u["option"]
            out.append("BEFORE THE CHOICE" if not last else f"AFTER THE OPTION \"{options[last - 1]}\"")
        out.append(f"{u['n']}. " + (f"[{u['speaker']} says] " if u["speaker"] else "") + u["text"])
    return "\n".join(out)


def set_mark(plan: Plan, title: str, us: list[dict], options: list[str], go: int, only: list[int] | None = None) -> None:
    """only: the numbers it skipped the first time."""
    plan.task = "\n\n".join(x for x in [
        f"# Task\nYou are editing {title}, a scene written by the game's author. Their voice and their details are the point. Your job is to strengthen the scene's structure while "
        "keeping as much of their writing as possible. Tag every sentence:",
        "KEEP: a concrete detail, a character beat, or a line in the author's voice. It stays word for word.\n"
        "TRIM: a good sentence that runs long, or that has a mistake in it. Give the shorter or corrected version, in the author's own words.\n"
        "MOVE: narration that should be a character's thought, or something said out loud that should be narration. Give the new version.\n"
        "CUT: the narrator explaining the theme or the situation, background the player knows, a line telling characters what they already know, two people agreeing with each other, or a repeat.",
        f"The draft:\n{_shown(us, options)}",
        (f"The part before the choice has {_lead(us)} words and at most {limit(_lead(us))} may stay, so about {go} words have to go there, most of them by CUT. "
         if go > 0 else "The length is fine, so CUT only what really is explanation or a repeat. ") +
        "Look first at sentences that say what something meant, weigh the options in the abstract, or tell the history. Leave the objects, the gestures and what people want alone.",
        (f"One line for each of the {len(us)} sentences" if not only else f"Only the sentences {', '.join(map(str, only))}, one line each") + ", in order, with its number:\n1 | KEEP | <reason, under 10 words>\n2 | TRIM | <the shorter version> | <reason>\n"
        "3 | MOVE | <the new version> | <reason>\n4 | CUT | <reason>\nDon't write the names in brackets. No colon in narration. Then END on its own line."] if x)
    plan.prefill = f"{only[0] if only else 1} |"


def read_marks(text: str, us: list[dict], first: int = 1) -> dict[int, dict]:
    """{number: {tag, new, why}}, without the sentences the model skipped."""
    by = {u["n"]: u for u in us}
    out: dict[int, dict] = {}
    for raw in (f"{first} |" + text if not re.match(rf"\s*\**{first}\b", text) else text).split("\n"):
        m = re.match(r"^\W*(\d{1,3})\s*[|.)]\W*(KEEP|TRIM|MOVE|CUT)\b\W*(.*)$", raw.strip(), re.I)
        if not m or int(m.group(1)) not in by:
            continue
        u, tag = by[int(m.group(1))], m.group(2).upper()
        bits = [b.strip() for b in m.group(3).split("|")]
        new, why = (bits[0], " ".join(bits[1:]).strip()) if tag in ("TRIM", "MOVE") else ("", " ".join(bits).strip())
        if tag in ("TRIM", "MOVE"):
            new = re.sub(r"^\[[^\]]*\]\s*", "", new).strip()
            new = re.sub(r"^[\"“](.*)[\"”]$", r"\1", new)
            if not u["speaker"] or tag == "MOVE":
                new = re.sub(r":\s+", ", ", new)
            if not new or re.search(r"[{}#\[\]<>]", new) or L.words(new) > L.words(u["text"]) + (12 if tag == "MOVE" else 2):
                tag, new, why = "KEEP", "", ""
            elif new == u["text"]:
                tag, new = "KEEP", ""
        out[u["n"]] = {"tag": tag, "new": new, "why": why.strip(" .") + ("." if why else "")}
    return out


def flag_known(marks: dict[int, dict], us: list[dict]) -> None:
    """What the checker knows by itself: the narrator explaining, and stock beats."""
    for u in us:
        k = marks[u["n"]]
        text = k["new"] or u["text"]
        hit = next((rx for rx in L.BANNED if not u["speaker"] and re.search(rx, text, re.I)), None)
        if hit and k["tag"] != "CUT":
            marks[u["n"]] = {"tag": "CUT", "new": "", "why": f"\"{L.SAYS.get(hit, hit)}\": " + ("the narrator explains the theme." if hit in L.EXPLAINS else "a stock beat.")}


def flag_between(marks: dict[int, dict], us: list[dict], people: list[str]) -> None:
    """One sentence of commentary left standing between two that go is part of the same passage. A sentence with somebody in it stays."""
    who = re.compile(r"\b(?:he|she|his|her|him|" + "|".join(re.escape(p) for p in people if len(p) > 2) + r")\b", re.I)
    for a, u, b in zip(us, us[1:], us[2:]):
        if marks[u["n"]]["tag"] != "CUT" and marks[a["n"]]["tag"] == marks[b["n"]]["tag"] == "CUT" and a["option"] == u["option"] == b["option"] and not (a["speaker"] or u["speaker"] or b["speaker"]) \
                and not who.search(u["text"]):
            marks[u["n"]] = {"tag": "CUT", "new": "", "why": "part of the passage around it, which is cut."}


def set_more_cuts(plan: Plan, us: list[dict], marks: dict, go: int) -> None:
    left = [u for u in us if not u["option"] and marks[u["n"]]["tag"] != "CUT"]
    plan.task = "\n\n".join([
        "# Task\nThese sentences of the scene are left:\n" + "\n".join(f"{u['n']}. " + (f"[{u['speaker']} says] " if u["speaker"] else "") + (marks[u["n"]]["new"] or u["text"]) + f" ({L.words(marks[u['n']]['new'] or u['text'])} words)"
                                                                       for u in left),
        f"The scene is still about {go} words too long. Choose the sentences it can best do without, the least needed first, until their words add up to {go}. Choose background, explanation, "
        "arguments in the abstract, and things said twice. Don't choose objects, gestures, what somebody wants, or the only line somebody speaks.",
        "One line each: the number, a bar and the reason in under 10 words. Then END on its own line."])
    plan.prefill = ""


# ---- putting it together --------------------------------------------------------------------------------------------------------
def assemble(body: list[str], us: list[dict], marks: dict[int, dict], options: list[str]) -> list[dict]:
    """The approved draft: [{text, mine, option}]. mine: "KEEP" when the line holds a sentence that stays word for word, else
    "TRIM"; "" for commands and the like."""
    by: dict[int, list[dict]] = {}
    for u in us:
        by.setdefault(u["line"], []).append(u)
    out, k = [], 0
    for i, raw in enumerate(body):
        line = L.clean(raw)
        s = line.strip()
        if s.startswith("->"):
            k += 1
            cond = re.search(r"\s*<<\s*if\b.*?>>\s*$", s)
            text = options[k - 1] if k <= len(options) and options[k - 1] else s[2:].strip()
            out.append({"text": line[:len(line) - len(line.lstrip())] + f"-> {text}" + (cond.group(0) if cond and "<<" not in text else ""), "mine": "", "option": k, "head": True})
            continue
        if i not in by:
            if s and not s.startswith("Dev Note"):
                out.append({"text": line, "mine": "", "option": k if raw[:1].isspace() else 0})
            continue
        indent, who, quote = line[:len(line) - len(line.lstrip())], by[i][0]["speaker"], '"' if WHOLE.match(L.SPEAKER.match(s).group(2).strip() if by[i][0]["speaker"] else "") else ""
        run: list[tuple[str, bool]] = []

        def put(told: bool = False):
            if run:
                said = " ".join(x for x, _keep in run)
                out.append({"text": indent + (f"{who}: {quote}{said}{quote}" if who and not told else said), "mine": "KEEP" if any(keep for _x, keep in run) else "TRIM",
                            "option": by[i][0]["option"]})
                run.clear()
        for u in by[i]:
            m = marks[u["n"]]
            if m["tag"] == "CUT":
                continue
            if m["tag"] == "MOVE" and who:                 # said out loud before, told now
                put()
                run.append((m["new"], False))
                put(told=True)
                continue
            run.append((u["text"], True) if m["tag"] == "KEEP" else (m["new"], False))
        put()
    return out


def set_add(plan: Plan, title: str, rows: list[dict], card: dict, open_: list[str], options: list[str], budget: int, voice: list[str], new: list[str] = (), talk: bool = False) -> None:
    shown = [f"{n}. {r['text'].strip()}" for n, r in enumerate(rows, 1) if r["mine"] or r.get("head")]
    want = []
    for k in open_:
        m = re.match(r"OUTCOME (\d+)$", k)
        if m:
            at = [n for n, r in enumerate(rows, 1) if r["option"] == int(m.group(1)) and (r["mine"] or r.get("head"))]
            want.append(f"- {k} (goes after line {at[-1]}): {card[k]}")
        else:
            want.append(f"- {k}" + f": {card[k]}")
    plan.task = "\n\n".join(x for x in [
        f"# Task\nThis is {title}, as its author wrote it, with a few sentences taken out:\n" + "\n".join(shown),
        "Already added: " + " / ".join(new) if new else "",
        "Its author wants this added:\n" + "\n".join(want),
        f"Write only the new lines that supply it, {'one or two short lines' if len(want) > 1 else 'one to three short lines'} for each, at most {max(8, budget // len(want))} words for each. "
        "Nothing the author wrote is changed or said again, and everything they wrote stays true: check where each object and person is by then (an empty cup can't spill). "
        "Write in the author's voice: their words, their sentence length, their plainness. For instance:\n" + "\n".join(f"  {v}" for v in voice),
        ("The scene has enough talking in it already, so the new lines are narration (no colon): what somebody does, sees or notices, and at most one of them something said, as Full Name: \"...\" "
         "under 15 words. " if talk else "A new line either is narration (no colon in it) or something said, as Full Name: \"...\" under 25 words. ") + "When somebody already answers a thing in the scene, don't answer it again. Each new "
        "line has to follow from the line before it and lead to the line after it. No new named people, no sentence that says what the scene means, nobody deciding what the player decides.",
        "One new line a row: AFTER, the number of the line it follows, the field it is for, and the line. Like this:\nAFTER 7 | ADD 1 | Kasche had lost two trains to partisans that month and wanted soldiers before he promised anything.\n"
        "Then END on its own line."] if x)
    plan.prefill = "AFTER"


def read_adds(text: str, rows: list[dict], open_: list[str]) -> list[dict]:
    out = []
    for raw in ("AFTER" + text if not re.match(r"\s*AFTER", text, re.I) else text).split("\n"):
        m = re.match(r"^\W*AFTER\W*(?:LINE\s*)?(\d+)\s*\|\s*([^|]+?)\s*\|\s*(.+?)\s*$", raw.strip(), re.I)
        if not m:
            continue
        name = re.sub(r"\s*\(.*$", "", m.group(2)).strip().upper()
        f = next((k for k in open_ if k == name), None) or next((k for k in open_ if k.split()[-1] == name.split()[-1]), None)
        n = int(m.group(1))
        if f and (1 <= n <= len(rows) or f.startswith(("OUTCOME", "LAST"))):          # those two have a place of their own
            at, s = min(max(n, 1), len(rows)) - 1, m.group(3).strip()
            # 'Hitler looked at Kasche. "Then we clear faster."': the narration, then what he says
            both = None if L.SPEAKER.match(s) else re.match(r"^(\w[\w'’-]+)\b([^\"“]*[.!?])\s+([\"“][^\"”]+[\"”])$", s)
            out += [{"after": at, "field": f, "text": x} for x in ([both.group(1) + both.group(2), f"{both.group(1)}: {both.group(3)}"] if both else [s])]
    return out


def E_tells(text: str) -> list[str]:
    import scene_event
    return scene_event.tells(text)


def usable(adds: list[dict], rows: list[dict], budget: int, known, is_name, exact: dict, cands: list, new: list[str] = (), share: int = 1) -> tuple[list[dict], list[str]]:
    """New lines without the ones that break the rules: over the budget, a made-up speaker, something said already, a stock phrase."""
    out, notes, used, by, broken = [], [], 0, {}, set()
    before = [r["text"] for r in rows if r["mine"]] + list(new)
    most = budget if share < 2 else max(18, budget * 1.5 / share)   # so that the first field doesn't use up what the others need
    for a in adds:
        t = a["text"]
        if a["field"] in broken:                            # it goes on from a line that was refused
            continue
        m = L.SPEAKER.match(t)
        if m and (is_name(m.group(1).strip()) or m.group(1).strip().lower() in exact or len(m.group(1).split()) == 1):
            who = SW.fix_speaker(m.group(1).strip(), exact, cands)
            if not known(who):
                notes.append(f"left out a new line by '{who}', who isn't one of the game's people")
                broken.add(a["field"])
                continue
            t = C.quoted(f"{who}: {m.group(2)}")
        else:
            t = re.sub(r":\s+", ", ", t).strip()
        t = re.sub(r"[{}#\[\]<>]", "", t)
        n = L.words(t)
        said_ = E_tells(t)
        hit = next((rx for rx in L.BANNED if re.search(rx, t, re.I)), None)
        why = ("speech inside narration" if not m and re.search(r"[\"“][^\"”]*\s[^\"”]*\s[^\"”]*[\"”]", t) else "it repeats a line" if G.same_again(t, before) else f"\"{L.SAYS.get(hit, hit)}\"" if hit else f"it reads like AI: {said_[0]}" if said_ else
               f"more than {budget} new words" if used + n > budget else "over its share of the new words" if by.get(a["field"], 0) + n > most else "")
        if why:
            notes.append(f"left out a new line for {a['field'].lower()} ({why}): {t[:90]}")
            broken.add(a["field"])
            continue
        used += n
        by[a["field"]] = by.get(a["field"], 0) + n
        before.append(t)
        out.append({**a, "text": t})
    return out, notes


def insert(rows: list[dict], adds: list[dict]) -> list[dict]:
    out = []
    by: dict[int, list[dict]] = {}
    for a in adds:
        i = a["after"]
        r = rows[i]
        if a["field"].startswith("OUTCOME"):               # always under its option, after its commands
            k = int(a["field"].split()[-1])
            i = max([j for j, x in enumerate(rows) if x["option"] == k], default=i)
        elif a["field"] == "LAST LINE" or r["option"] or r.get("head"):     # nothing else belongs under an option
            i = max([j for j, x in enumerate(rows) if x["mine"] and not x["option"]], default=0)
        by.setdefault(i, []).append(a)
    for i, r in enumerate(rows):
        out.append(r)
        if i not in by:
            continue
        indent = ""
        if r["option"]:
            under = next((x["text"] for x in rows if x["option"] == r["option"] and not x.get("head")), "\t")
            indent = under[:len(under) - len(under.lstrip())] or "\t"
        out += [{"text": indent + a["text"], "mine": "", "option": r["option"], "new": a["field"]} for a in by[i]]
    return out


# ---- the two jobs -----------------------------------------------------------------------------------------------------------------
def run(ws, job: dict, client, st: dict, emit, cancel) -> dict:
    """job: {title, op: 'mark' | 'build', text, marks: {n: {tag, new, why}}, card, open: [fields to supply]}."""
    import bns_writer as B
    import yarn_check as Y
    title, op, text = str(job.get("title") or ""), job.get("op"), str(job.get("text") or "")
    if title not in ws.ix.nodes:
        raise ValueError(f"no node {title} in the project")
    text = text.replace("\r\n", "\n")
    body = C.body_of(text)
    is_name = SW.speaker_test(ws.ix)
    us = units(body, is_name)
    if len(us) < 4:
        raise ValueError("there is no draft to build on yet: write the scene first (or pick another writing style to have one written)")
    raw_opts = [re.sub(r"\s*<<.*$", "", l.strip()[2:]).strip() for l in body if l.strip().startswith("->")]
    plan = C.background(ws, title)
    base = list(plan.sections)
    room = (st["ctx"] or 16384) - 4200

    def ask(tokens: int, temp: float) -> str:
        plan.fit(room, client.count_tokens)
        got, _f = client.stream_chat(plan.messages(), tokens, temp, cancel=cancel, stop=["\nEND"])
        return got

    def fresh():
        plan.sections, plan.system, plan.prefill = list(base), C.SYSTEM, ""
    emit({"type": "prompt", "model": st["model"], "ctx": st["ctx"], "prompt_tokens": 0, "used": plan.used, "trimmed": [], "examples": [], "kind": "scene_build", "scene_base": None})
    parts = _under(body)
    sc = {"title": title, "options": raw_opts, "notes": []}

    if op == "mark":
        before = _lead(us)
        most = limit(before)
        go = max(0, before - most + ROOM) if before > most - ROOM else 0
        emit({"type": "status", "message": f"Reading your {len(us)} sentences..."})
        plan.sections = []                                 # an editor's job: the world notes only get in the way
        set_mark(plan, title, us, raw_opts, go)
        marks = read_marks(ask(60 + 34 * len(us) + int(1.2 * sum(L.words(u["text"]) for u in us)), 0.3), us)
        skipped = [u["n"] for u in us if u["n"] not in marks]
        if skipped:
            emit({"type": "status", "message": f"Going back for {len(skipped)} it skipped..."})
            set_mark(plan, title, us, raw_opts, 0, skipped)
            marks = {**read_marks(ask(60 + 34 * len(skipped) + int(1.2 * sum(L.words(us[n - 1]["text"]) for n in skipped)), 0.3), us, skipped[0]), **marks}
        marks = {u["n"]: marks.get(u["n"]) or {"tag": "KEEP", "new": "", "why": ""} for u in us}
        flag_known(marks, us)
        over = _lead(us, marks) - (most - ROOM)
        if go and over > 15:
            emit({"type": "status", "message": f"Still about {over} words too long; choosing what the scene can do without..."})
            set_more_cuts(plan, us, marks, over)
            for raw in ask(500, 0.3).split("\n"):
                m = re.match(r"^\W*(\d{1,3})\s*[|.)]\s*(.*)$", raw.strip())
                n = int(m.group(1)) if m else 0
                if over <= 0:
                    break
                if n in marks and marks[n]["tag"] != "CUT" and not us[n - 1]["option"]:
                    only = us[n - 1]["speaker"] and not any(u["speaker"] == us[n - 1]["speaker"] and u["n"] != n and marks[u["n"]]["tag"] != "CUT" for u in us)
                    if only:                                # the one line somebody speaks
                        continue
                    over -= L.words(marks[n]["new"] or us[n - 1]["text"])
                    marks[n] = {"tag": "CUT", "new": "", "why": (m.group(2).split("|")[-1].strip() or "the scene can do without it").strip(" .") + ". (For length.)"}
        flag_between(marks, us, sorted({x for u in us if u["speaker"] for x in u["speaker"].split()}))
        # Nothing is added unless the designer asks for it. (Until 2026-12-29 a scene card was filled in here, and its image, turn and
        # last line were written into the draft: that put a punch line into every scene.)
        card = {f"OPTION {i}": o for i, o in enumerate(raw_opts, 1)}
        tips = {}
        opened = [f"OUTCOME {i}" for i in range(1, len(raw_opts) + 1) if not any(u["option"] == i for u in us)]
        return {"kind": "scene_build", "op": op, "title": title, "units": us, "marks": marks, "card": card, "tips": tips, "open": opened, "options": raw_opts,
                "words": before, "limit": most, "text": text}

    if op != "build":
        raise ValueError(f"unknown step {op}")
    marks, given = {}, {str(k): v for k, v in (job.get("marks") or {}).items()}
    for u in us:
        m = given.get(str(u["n"])) or {}
        tag = m.get("tag") if m.get("tag") in TAGS else "KEEP"
        new = re.sub(r"\s+", " ", str(m.get("new") or "")).strip()
        marks[u["n"]] = {"tag": "KEEP" if tag in ("TRIM", "MOVE") and not new else tag, "new": new, "why": str(m.get("why") or "")}
    card = {k: str(v) for k, v in (job.get("card") or {}).items() if k in C.keys(len(raw_opts))}
    asked = [x.strip(" -•\t") for x in str(job.get("add") or "").split("\n") if x.strip(" -•\t")][:5]
    card.update({f"ADD {i}": x for i, x in enumerate(asked, 1)})
    after = [k for k in job.get("open") or [] if re.fullmatch(r"OUTCOME \d+", k)]
    open_ = [f"ADD {i}" for i in range(1, len(asked) + 1)] + [k for k in after if card.get(k, "").strip()]
    options = [C.option_line(card, i, o) for i, o in enumerate(raw_opts, 1)]
    rows = assemble(body, us, marks, options)
    if not any(r["mine"] and not r["option"] for r in rows):
        raise ValueError("every sentence before the choice is marked CUT: keep some of them")
    exact, cands, asset = C.people(ws, plan)
    for u in us:                                            # whoever speaks in the draft may speak in the new lines
        if u["speaker"]:
            exact.setdefault(u["speaker"].lower(), u["speaker"])
    known = lambda n: n.lower() in exact or Y.known_speaker(n, ws.ix, {})  # noqa: E731
    mine = sum(L.words(_said(r["text"], is_name)) for r in rows if r["mine"])
    lead = sum(L.words(r["text"]) for r in rows if r["mine"] and not r["option"])
    top = limit(_lead(us))
    notes: list[str] = []
    adds: list[dict] = []
    talk = L.measure([r["text"] for r in rows], is_name)["share"] > L.MAX_DIALOGUE_SHARE - 0.08
    for where, fields, free in (("before the choice", [k for k in open_ if not k.startswith("OUTCOME")], top - lead), ("after the options", [k for k in open_ if k.startswith("OUTCOME")], 45 * len(raw_opts))):
        budget = int(min(free, mine * NEW_SHARE / (1 - NEW_SHARE) - sum(L.words(a["text"]) for a in adds)))
        if not fields:
            continue
        if budget < 12:
            notes.append(f"nothing new was written {where} ({', '.join(f.lower() for f in fields)}): there is only room for {max(0, budget)} words. Cut or trim more, or write it yourself")
            continue
        emit({"type": "status", "message": f"Writing the new lines {where}: " + ", ".join(f.lower() for f in fields) + "..."})
        fresh()
        own = sorted((u["text"] for u in us if not u["speaker"] and marks[u["n"]]["tag"] == "KEEP" and 6 <= L.words(u["text"]) <= 24), key=len)[-4:]
        best: list[dict] = []
        why: list[str] = []
        for turn in (0, 1, 2):                             # the fields that are still open, with the words that are left
            gone = [f for f in fields if f not in {a["field"] for a in best}]
            left = budget - sum(L.words(a["text"]) for a in best)
            if not gone or left < 10:
                break
            set_add(plan, title, rows, card, gone, options, left, own, [a["text"] for a in best], talk)
            got, more = usable(read_adds(ask(120 + 2 * left, 0.6 + 0.1 * turn), rows, gone), rows, left, known, is_name, exact, cands, [a["text"] for a in best], share=len(gone))
            best += got
            why += more
        adds += best
        notes += why
        gone = [f for f in fields if f not in {a["field"] for a in best}]
        if gone:
            notes.append("no usable line came back for " + ", ".join(f.lower() for f in gone) + "; write it yourself, or build again")
    left = [int(k.split()[1]) for k in after if not card.get(k, "").strip()]
    if left:                                                # nothing said about what follows: told the way the designer's own scenes tell it
        import scene_event as E
        emit({"type": "status", "message": "Writing what follows the options that have nothing under them..."})
        lead_text = " ".join(_said(r["text"], is_name) for r in rows if r["mine"] and not r["option"])
        got = E.told_after(ws, title, client, cancel, raw_opts)(lead_text, left, [SW.effects_hint(p, ws.ix) for p in parts])
        adds += [{"after": max([j for j, r in enumerate(rows) if r["option"] == i], default=len(rows) - 1), "field": f"OUTCOME {i}", "text": x} for i, x in got.items()]
        notes += [f"nothing came back for what follows option {i}; write it yourself, or build again" for i in left if i not in got]
    rows = insert(rows, adds)
    fresh_lines = {r["text"].strip(): r["new"] for r in rows if r.get("new")}
    own_lines = [r["text"].strip() for r in rows if r["mine"]]
    lines = [r["text"] for r in rows]
    lint = C.linter(ws, keep=own_lines)
    if fresh_lines:                                         # only the new lines may change
        only_new = lambda ls: [x for x in lint(ls) if x["i"] is not None and ls[x["i"]].strip() not in own_lines]  # noqa: E731
        was = list(lines)
        lines, more = C.repair(ws, plan, title, lines, ask, emit, lint=only_new, keep=own_lines)
        notes += more
        for a, b in zip(was, lines) if len(was) == len(lines) else []:
            if a != b and a.strip() in fresh_lines:
                fresh_lines[b.strip()] = fresh_lines.pop(a.strip())
        fresh_lines = {k: v for k, v in fresh_lines.items() if k in {l.strip() for l in lines}}
    lines = C.with_portraits(lines, asset, only=set(fresh_lines))
    out = f"title: {title}\n---\n" + "\n".join(lines) + "\n===\n"
    new_words = sum(L.words(_said(l, is_name)) for l in fresh_lines)
    total = sum(L.words(_said(l, is_name)) for l in lines if l.strip() and not l.strip().startswith(("<<", "->", "//")))
    m = L.measure(lines, is_name)
    kept = [u["text"] for u in us if marks[u["n"]]["tag"] == "KEEP"]
    lost = [k for k in kept if k not in out]
    if lost:                                                # can't happen; if it ever does, it has to be seen
        notes.append(f"{len(lost)} sentence{'s' if len(lost) > 1 else ''} you kept didn't come through word for word: " + " / ".join(x[:60] for x in lost))
    found = lint(C.body_of(out)) + L.against(body, C.body_of(out))
    return {"kind": "scene_build", "op": op, "title": title, "text": out, "fixes": notes, "model": st["model"],
            "report": {"added": [{"field": v, "text": k} for k, v in fresh_lines.items()],
                       "cut": [{"text": u["text"], "why": marks[u["n"]]["why"]} for u in us if marks[u["n"]]["tag"] == "CUT"],
                       "changed": [{"tag": marks[u["n"]]["tag"], "old": u["text"], "new": marks[u["n"]]["new"]} for u in us if marks[u["n"]]["tag"] in ("TRIM", "MOVE")],
                       "options": [{"old": a, "new": b} for a, b in zip(raw_opts, options) if a != b],
                       "kept": len(kept), "words": [_lead(us), m["words"]], "speech": int(100 * m["share"]), "yours": int(100 * (total - new_words) / max(1, total))},
            "problems": [p.to_dict() for p in ws.check_scene(title, out)] + C.problems(found, 3)}


def _said(line: str, is_name) -> str:
    m = L.SPEAKER.match(line.strip())
    return m.group(2) if m and is_name(m.group(1).strip()) else line.strip()


def _under(body: list[str]) -> list[list[str]]:
    """The commands under each option."""
    out: list[list[str]] = []
    for l in body:
        if l.strip().startswith("->"):
            out.append([])
        elif out and l[:1].isspace() and l.strip().startswith("<<"):
            out[-1].append(l)
    return out
