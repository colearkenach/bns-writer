"""The narration style for scenes (Dec 2026), beside the visual novel style of scene_prompts.py.

The designer found the visual novel scenes too wordy, hard to follow and too much like a machine showing off, and wrote the
German prologue (DE_Hitler_0) by hand as plain narration instead: third person, short paragraphs that each tell the player
something, no dialogue. This is that manner, as an option ("Writing style" on the Scenes page; job["style"] == "narration").

What differs from the visual novel style:
- another system prompt, other samples: real events without talk from the reference folder (mod_events.py), and the project's
  own prologues for a prologue; examples/narration_*.yarn only where there is no reference folder;
- people come with their job, not with a voice sheet (voice sheets pull the model back into dialogue);
- a plan of facts and reasons, not of wants, moods and surprises;
- each stretch is written in one go (it is five to seven text boxes, not thirty to fifty lines), and the option texts stay
  exactly as the project has them;
- its own checks: too much talk, comparisons, looks and voices, "not this but that", a dramatic last line.

scene_prompts.py hands over to this module when plan.manner is "narration".
"""
from __future__ import annotations

import re
from pathlib import Path

import guide as G
from project_index import ProjectIndex
from prompts import HERE, Plan

NAME = "narration"

SYSTEM = """You write the scene texts of Blood and Soil, an alternate-history strategy game that runs from 1961 to 1972. The Axis won the Second World War. This world has a history of its own, which the notes give you, and there is no other. A scene text tells the player what has happened and what has to be decided. It is a few short paragraphs of plain narration in the third person, one text box each, followed by a choice.

What a good scene text is here:
- Clear at first reading, to somebody who has never heard of these people. It says who they are, what they did, what they want and why.
- Every sentence tells the player something they need: a fact, an event, a reason, a result. When there is nothing more to tell, it stops.
- It reports, the way a good history book does. It is not a novel, a play or a film: no scene-setting, no mood, no hidden meaning.
- Both sides of a decision get their real argument.
- It calls cruelty by its name. Where officials use a soft word, the narration uses the true one, once and plainly. Nothing is glorified.

Racial and ethnic slurs are written as --censored--. Write only what is asked for, in the format given: no preamble, no commentary, no markdown."""

THINK_ASK = ("Think first, in under 150 words: what the player has to know to understand this, in which order, which facts from the notes "
             "belong here, and what has been said already (don't say it again). Then write.")

BOXES = {"20-35": (3, 5), "30-50": (5, 7), "50-80": (9, 11)}            # the page's Short / Medium / Long, in text boxes
BRANCH = {"short": "1-1", "full": "2-2", "long": "3-4"}                 # after each option
BOX_CHARS = 380                                                        # the designer's own boxes run up to about 390
CAST = "The people in this scene"

SAMPLES = {"US": "examples/narration_washington.yarn", "UK": "examples/narration_whitehall.yarn", "DE": "examples/narration_germania.yarn"}
PROLOGUES = ("DE_Hitler_0", "US_Nixon_0")                               # the designer's own, read from the project


def on(plan) -> bool:
    return getattr(plan, "manner", "") == NAME


# ---- what the model is shown ---------------------------------------------------------------------------------------
def samples(ix: ProjectIndex, title: str, iso: str, cast: list[str], prologue: bool, free: set) -> list[tuple[str, str]]:
    """Two finished texts in this manner (the designer's own for a prologue, else real events, mod_events.py), never one about somebody in this scene (the model would borrow its sentences)."""
    order = ["US", "UK", "DE"] if iso.split("_")[0] in free else ["DE", "UK", "US"]
    texts = []
    if prologue:
        for t in PROLOGUES:
            x = ix.node_text(t) if t in ix.nodes else None
            if x and "Dev Note:" not in x:
                x = re.sub(r"\s*#line:\w+", "", x)
                texts.append((t, "\n".join(l.strip() for l in x.split("\n") if l.strip() and not l.strip().startswith(("//", "<<")))))
    import mod_events as M
    lasts = tuple(n for a in cast if len(n := str((ix.people.get(a) or {}).get("name", "")).split(" ")[-1]) > 3)
    texts += M.for_scene(ix.node_text(title) or "", lasts, n=2 if not texts else 1)      # real ones first (Dec 2026); below, the old samples
    for k in order if len(texts) < 2 else []:                                            # for a copy without the reference folder
        p: Path = HERE / SAMPLES[k]
        if p.exists():
            x = "\n".join(l for l in p.read_text(encoding="utf-8-sig").splitlines() if not l.startswith("//")).strip()
            texts.append((re.search(r"(?m)^title:\s*(\w+)", x).group(1), x))
    out = []
    for name, x in texts:
        raw = ix.node_text(name) or ""
        if name == title or set(re.findall(r"<<show_portrait\s+\w+\s+(\w+)>>", raw)) & set(cast):
            continue
        out.append((name, x))
    return out[:2]


def cast_text(ix: ProjectIndex, assets: list[str], turn: int) -> str:
    """Who is in it: name and job. How they talk is one sentence, for the one line that may be quoted."""
    import scene_prompts as SP
    out = []
    for a in assets:
        name, v = SP.name_of(ix, a), G.voice(a)
        about = G.role(a, turn) or re.sub(rf"^{re.escape(name)}\s*:?\s*", "", SP.person_line(ix, a, turn))
        talk = re.split(r"(?<=[.!?])\s+", v["fields"].get("TALKS", ""))[0] if v else ""
        out.append(f"- {name}: {about}" + (f" (If quoted, talks like this: {talk})" if talk else ""))
    return "\n".join(out)


# ---- how to write --------------------------------------------------------------------------------------------------
def prologue(plan: Plan) -> bool:
    return not any(l.strip().startswith("->") for l in plan.node.split("\n"))


def commands_between(parts: list) -> bool:
    """Commands among the notes, not only at the top: <<if>> around some of them, a portrait that changes halfway."""
    for k, p in enumerate(parts):
        cmd = [bool(re.match(r"^\s*<<.*>>\s*$", l)) for l in p.lead]
        while k == 0 and cmd and cmd[0]:
            cmd.pop(0)
        if any(cmd):
            return True
    return False


def style(plan: Plan) -> str:
    tense = ("Present tense for how things stand now, past tense for how they came about." if prologue(plan) else "Past tense.")
    return f"""How to write it:
- Third person, from outside, by a narrator who knows the facts. {tense} What somebody thinks is told only where it explains what they do ("she signed it because she needed his votes").
- Each line is one text box: one to three sentences, 20 to 50 words, about one thing. The next box goes on from it.
- Almost no dialogue. What people said is told in the narration: "The minister warned him that the money would run out by the autumn." At most one line in the whole text may be spoken, and only if the exact words matter; it stands on a line of its own as Full Name: what they say.
- Plain words in plain order: who did what, and why. Short and middling sentences. Call people by name instead of "he" when it could be two people; the first time, give the full name and what they are.
- Keep to the few people and groups this matter is about, two to four of them. Leave out everybody else at court or in the government, even if the notes above describe them.
- Say the thing itself. No comparisons ("like a", "as if"), no figures of speech, no objects that stand for something, no weather, light, rooms, food, looks, hands or voices unless they are what the text is about.
- The subject of a sentence is a person, an office, a group or a country that does something: "The mayors wrote to the ministry", not "The question passed to private letters". No sentences about the question, the decision, the silence or the argument.
- Don't hint and don't pad. If the player needs to know something, say it once; if a sentence could go without anybody missing it, leave it out.
- No effects: no "not this but that", no rows of three, no questions to the reader, no dashes, no short punchy sentence to end on.
- Everything comes from the notes above. Don't make up public events, laws, dates, offices or figures. Someone the notes don't name is called by their job ("his doctor", "the Finance Ministry").
- The notes are written to the designer. Don't copy their sentences, leave out what they say about the game or about later years, and never speak to the player as "you".
- No colon in the narration (the game reads the words before it as a name) and never {{ }} [ ] # or //."""


def numbered(n: int, last: str) -> str:
    if n == 1:
        return f"Write exactly 1 text box, on one line that starts with its number and a bar:\n1| The text of the box.\n{last} It is finished, and between 20 and 55 words."
    return (f"Write exactly {n} text boxes, one per line, each starting with its number and a bar, like this:\n1| The text of the first box.\n"
            f"2| The text of the second box.\nBox {n} is the last one. {last} Every box is finished, and between 20 and 50 words. No options (->), no commands (<<...>>).")


def span(plan: Plan) -> tuple[int, int]:
    return BOXES.get((plan.lines or "").replace(" ", ""), BOXES["30-50"])


def count_for(plan: Plan, options: bool, first: bool = True) -> int:
    """How many text boxes a stretch gets."""
    lo, hi = span(plan)
    if not options:
        return hi + 3 if first and prologue(plan) else 2
    asks = sum(1 for p in plan.parts or [] if p.options)
    return max(3, round((lo + hi) / 2 / max(1, asks)) + (1 if asks > 1 and first else 0))


# ---- the plan ----------------------------------------------------------------------------------------------------------
def set_plan(plan: Plan) -> None:
    import scene_prompts as SP
    import scene_tree as ST
    parts = plan.parts or []
    qs = [k for k, p in enumerate(parts) if p.options]
    lines = ["SITUATION: <how things stand and how it came to that, from the notes>"]
    if parts and not qs:
        lines += [f"STEP {n}: <{what}>" for n, what in enumerate(
            ["the country or the people this is about, and their recent past", "who holds power, and what they want",
             "who stands against them, or what is wrong", "what is at stake in the coming years"], 1)]
    for n, k in enumerate(qs, 1):
        lines.append(f"{SP._step_key(n, 1, len(qs))}: <what has happened that makes a decision necessary now>")
        if len(qs) > 1:
            lines.append(f"STEP {n}.2: <who wants which of these, and their reason: {SP._all_opts(plan, k)}>")
    if not parts:
        lines.append("STEP 1: <what is true whichever of the cases below holds>")
        lines += [f"CASE {c['n']}: <only {c['cond']}: what has happened, and who wants which answer>" for c in ST.cases(plan.tree or [])]
    if plan.node_options:
        lines.append("WANTS <Full Name, or an office or a group>: <which answer they want>, because <their reason>")
        lines.append("(one WANTS line for each side, two to four)")
    lines += ["FACT: <a fact from the notes that the player has to know>", "FACT: <another>"]
    lines += [f"AFTER \"{o}\": <what is done, and what comes of it in the next weeks>" for o in plan.node_options]
    about = " ".join(re.sub(r"^\s*Dev Note:\s*", "", l).strip() for l in re.findall(r"(?m)^\s*Dev Note:.*$", plan.node))
    plan.task = "\n\n".join(x for x in [
        f"# Task\nPlan the text of {plan.title} before it is written. {when(plan)}",
        f"What it is about (the designer's notes; the text stays on this): {about[:2400]}" if about else "",
        f"What has to be decided: {' | '.join(plan.node_options)}." if plan.node_options else "",
        "Fill in this form, one line each, in plain words:", "\n".join(lines),
        "Under 35 words a line. Only facts, reasons and results, taken from the notes. No moods, no props, no secrets, no invented figures. "
        "The result of each answer is something the player would be told, and it follows from that answer.",
        SP._brief(plan), "Write only the form, then END on its own line."] if x)
    plan.prefill = "SITUATION:"


# ---- the text ------------------------------------------------------------------------------------------------------------
def _notes(lines: list[str]) -> str:
    return "\n".join("- " + re.sub(r"^Dev Note:\s*", "", l.strip()) for l in lines
                     if l.strip() and not l.strip().startswith("<<") and "another choice follows" not in l.lower())


def _start(plan: Plan, options: list[str], first: bool, before: list[str] = ()) -> tuple[str, str]:
    """(what to write, in which order; what the last box does). before: the answers to the question before this one."""
    either = (f"The player has just answered with one of these: {' | '.join(before)}. What you write now is shown after any of them, so it has to be true "
              "after each: don't say or imply which one it was, how it went or how long it took. ") if before else ""
    if not options and first:
        return ("Write the whole text: it introduces the player to this country and its people, and no decision follows. Take the notes in their "
                "order. Start with the largest fact, then the people one after another (each in a box of their own), then what is at stake.",
                "It says what the coming years will be about, as a plain fact.")
    if not options:
        return either + "Write how it goes on after the decision.", "It finishes the matter."
    say = " | ".join(options)
    order = ("Start with what has happened or how things stand, and who this is about. Then why it has come up now. Then who wants which answer "
             "and their reason, each side in a box of its own." if first else
             either + "Go on to the next matter. Say what has come up, then who wants which answer and why. Don't tell again what has been said.")
    return (f"Write the text that leads up to this decision: {say}. {order}",
            "It says what has to be decided now, in one short sentence that names who decides. Don't go through the answers or weigh them again.")


def when(plan: Plan) -> str:
    return f"It is {G.month(plan.turn)}. What the notes say about later months hasn't happened yet."


def _again(wrong: list[str]) -> str:
    return ("The last try can't be used. " + " ".join(wrong)) if wrong else ""


def _head(plan: Plan, cmds: list[str], view: list[str]) -> str:
    return f"title: {plan.title}\n---\n" + "\n".join(cmds + view) + ("\n" if cmds or view else "") + "1|"


def set_part(plan: Plan, k: int, written: list[str], wrong: list[str] = ()) -> None:
    """The text before decision k (or the whole text of a node without one)."""
    import scene_prompts as SP
    part = plan.parts[k]
    options = [o.text for o in part.options] + [o.text for o in SP._new_opts(plan, k)]
    first = not any(p.options for p in plan.parts[:k])
    plan.count = count_for(plan, bool(options), first and k == 0)
    prev = next((p for p in reversed(plan.parts[:k]) if p.options), None)
    what, last = _start(plan, options, first and k == 0, [o.text for o in prev.options] if prev else [])
    plan.task = "\n\n".join(x for x in [
        "# Task", ((f"The designer's notes for this part of {plan.title}:\n" if "Dev Note:" in "\n".join(part.lead) else
                    f"This part of {plan.title} has been written before, as follows. Tell the same events as narration; keep what matters for the "
                    "decision and leave out the small talk and the props:\n") + _notes(part.lead)) if _notes(part.lead) else "",
        when(plan), SP._plan_text(plan, k), what, _again(list(wrong)), style(plan), SP._brief(plan), numbered(plan.count, last)] if x)
    head = []
    for l in plan.parts[0].lead if k == 0 else []:
        if not re.match(r"^\s*<<.*>>\s*$", l):
            break
        head.append(l.strip())
    plan.prefill = _head(plan, head, written)


def set_place(plan: Plan, view: list[str], notes: list[str], options: list[str], case: dict | None, start: bool, wrong: list[str] = ()) -> None:
    """The text of one place in a scene with <<if>> blocks (scene_tree.py)."""
    import scene_prompts as SP
    import scene_tree as ST
    beats = getattr(plan, "beats", None) or []
    away, dead = SP.absent(plan, case), SP.dead_names(plan, case)
    mine = next((v for key, v in beats if case and key in (f"CASE {case['n']}", f"CASE {case['n']}, STEP 1")), "")
    rest = [f"{key}: {v}" for key, v in beats if not key.startswith(("CASE", "AFTER", "STEP", "POV", "VOICE"))
            and not (away and SP._named(key + " " + v, *away))]
    others = [c["cond"] for c in ST.cases(plan.tree or [])] if not case else []
    if others and not options:                  # the opening that every case shares: the plan's facts belong to one case or another
        rest = [f"{key}: {v}" for key, v in beats if key == "STEP 1"]
    plan.count = max(3, count_for(plan, True) - (2 if view else 0)) if options else 1 if len(_notes(notes).split()) < 45 else 2
    what, last = _start(plan, options, start) if options else (
        "Write this place" + (": how things stand, and who this is about." if start else ", straight on from the last box. Don't tell again what has been said."),
        "It leaves the matter open for what follows." if start else "It finishes what this place is about.")
    plan.task = "\n\n".join(x for x in [
        "# Task", f"{plan.title} is written one place at a time.", when(plan),
        ("The plan:\n" + "\n".join(rest)) if rest else "",
        (f"This place is only shown {case['cond']}. Write it as true." + "".join(
            f" {who} is dead, and is spoken of only in the past." if who in dead else f" {who} has no part in it." for who in away)) if case else
        ("These boxes are shown in every case, so nothing in them may depend on which of these is true: " + "; ".join(others) + ". Tell only what the notes for this place say. What is different from case to case is told right after, so leave it out."
         + "".join(f" Don't mention {who}." for who in away)) if others else "",
        f"The designer's notes for this place:\n{_notes(notes)}" if _notes(notes) else "",
        f"What happens here: {mine}" if mine else "", what if not view or not options else what + " Go straight on from the last box, and don't tell again what has been said.",
        ("The last try went wrong: these lines can't stand here. Write something else:\n" + "\n".join(f"- {l.strip()}" for l in wrong[:4])) if wrong else "",
        style(plan), SP._brief(plan), numbered(plan.count, last)] if x)
    head = []
    for x in plan.tree or []:
        if x["t"] != "cmd":
            break
        head.append(x["s"].strip())
    plan.prefill = _head(plan, head, view)


def set_branch(plan: Plan, view: list[str], options: list[dict], i: int, effects: str, lines: str, openings: list[str] | None = None,
               wrong: list[str] = ()) -> None:
    """What comes of option i."""
    import scene_prompts as SP
    chosen = options[i]["text"]
    lo, hi = (int(x) for x in lines.split("-"))
    plan.count = max(lo, min(hi, (lo + hi) // 2 + i % 2))                 # not every answer the same length
    others = [o["text"] for j, o in enumerate(options) if j != i]
    plan.task = "\n\n".join(x for x in [
        "# Task", f"Here is {plan.title} up to the decision:\n" + "\n".join(view), SP._plan_text(plan, after=chosen),
        f"The decision was: \"{chosen}\"" + (f" (and not: {'; '.join(others)})" if others else "") + ".",
        "Write what was done, and what came of it in the days or weeks after. Say it as it happened, with who did it. Only what follows from this answer, and nothing "
        "that was told before the decision.",
        f"In the game this answer does the following (say what it means in the world; never as numbers): {effects}." if effects else "",
        ("The other answers begin like this, so begin differently:\n" + "\n".join(f"- {o}" for o in openings)) if openings else "",
        _again(list(wrong)), style(plan), SP._brief(plan),
        numbered(plan.count, "It ends with a result, stated plainly. No outlook, no lesson.")] if x)
    plan.prefill = "1|"


# ---- checks ---------------------------------------------------------------------------------------------------------------
NOVEL = [(re.compile(rx, re.I), why) for rx, why in [
    (r"\b(?:as if|as though)\b|\b(?:was|were|is|are|looked|felt|sounded|moved|stood|sat|hung|fell|spread)\s(?:\w+\s){0,2}like (?:an?|the)\b",
     "a comparison: say the plain thing"),
    (r"\b(?:his|her|their|[A-Z]\w+'s) (?:eyes?|gaze|jaw|fingers?|voice|mouth|shoulders|lips|brow)\b", "a look or a gesture: say what was decided or done instead"),
    (r"\bnot (?:because|out of|merely|just|simply|only)\b[^.]{2,60}\bbut\b|\b(?:was|is|were|are)(?:n't| not) (?:an?|the) [^.,]{2,40}[.;,] (?:it|he|she|they|but) (?:was|is|were|are)?\b",
     "'not this but that': say only what it is"),
    (r"\b(?:the|a) (?:weight|shadow|ghost|specter|spectre|tapestry|fabric|echo|embers?|crucible|chessboard|razor's edge|house of cards|powder keg) of\b|\bhung (?:over|in the air)\b|\bhangs over\b|"
     r"\bbought? (?:him|her|them|it|the \w+) time\b|\bat a crossroads\b|\bcasts? a (?:long )?shadow\b", "a figure of speech: say the plain thing"),
]]


def spoken(lines: list[str]) -> int:
    """How many lines are dialogue."""
    import scene_writer as SW
    return sum(1 for l in lines if SW.SPEAKER.match(l.strip()) and not l.strip().startswith(("Dev Note:", "<<", "->", "//")))


def said_before(lines: list[str]) -> list[str]:
    """Narration without the sentences that an earlier line has already (a line written again may take over its neighbour's)."""
    import scene_writer as SW
    out: list[str] = []
    kept: list[str] = []
    for l in lines:
        s = l.strip()
        if not s or s.startswith(("<<", "->", "//", "Dev Note:")) or SW.SPEAKER.match(s):
            out.append(l)
            continue
        deep = l[:len(l) - len(l.lstrip())]
        own = [x for x in SW.split_sentences(s) if not G.same_again(x, kept[-12:])]
        kept += own
        if own:
            out.append(deep + " ".join(own))
    return out


def too_much_talk(lines: list[str]) -> str:
    """What to tell the model when a stretch came back as a conversation, or ""."""
    n = spoken(lines)
    return f"It had {n} lines of dialogue. Tell it in narration: what people said is reported (\"he warned them that...\")." if n > 1 else ""


def faults(line: str, last: bool) -> list[str]:
    """What makes a line read like a novel. last: it closes a stretch, where a dramatic closer would stand."""
    import scene_writer as SW
    import style_check as SC
    s = line.strip()
    if SW.SPEAKER.match(s):
        return []
    out = [why for rx, why in NOVEL if rx.search(s)]
    if re.search(r"\?[\"\u201d']?\s*$", s):
        out.append("a question in the narration: say it as a statement")
    if any(len(x.split()) > 36 for x in SW.split_sentences(s)):
        out.append("a sentence that runs on: make two or three of it")
    if last:
        out += [x.split(": \"")[0] + ": end when the information ends" for x in SC.ending_issues(s)]
    return out
