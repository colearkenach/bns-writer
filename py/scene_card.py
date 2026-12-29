"""What Event (scene_event.py) and Build on my draft (scene_build.py) share: a scene of the project with its notes and options, what the
model is told about the world, and the way from prose to checked Yarn. The text is cut into lines by scene_lines.py, and the commands,
options and portraits are put in by the code, so neither a sentence nor a flag can get lost.

(Dec 2026. Until the 29th this was also the scene card, from the designer's writing handoff: one image, a turn and a last line, filled in
and written out by the model. Every scene ended on a punch line. The name of the file is all that is left of it.)
"""
from __future__ import annotations

import re

import guide as G
import scene_lint as L
import scene_writer as SW
from project_index import split_nodes
from prompts import HERE, Plan

DRAFTS, PROSE_TOKENS, FIXES = 3, 600, 2

FIELDS = ["FORM", "POV", "WANT", "OBSTACLE", "THE IMAGE", "THE TURN", "LAST LINE", "IN THE ROOM", "FACTS THAT ARE TRUE", "FACTS TO AVOID"]

# Part A of the brief, as the designer wrote it. The one line added at the end is the rule the other two styles have.
SYSTEM = """You write short story events for Blood and Soil, a grand strategy game set in an alternate 1960s where Germany won the Second World War. Each event is one moment, in the style of the event texts in the mod The New Order: close third person, locked to one character's point of view, mostly narration, with that character's own judgements mixed into it.

HARD RULES
1. One point-of-view character. Narrate only what they see, hear, think and judge.
2. 150 to 400 words. If you run short of story, stop. Never pad.
3. Dialogue is at most a third of the words. At most three people speak. Each spoken line is under 25 words and does one thing: ask, refuse, offer, threaten or reveal.
4. Start on the moment itself. No paragraph of background. Assume the player knows the situation.
5. Something changes halfway: a reveal, an interruption, a physical detail that gives someone away, or someone saying the quiet part.
6. Build the event around the ONE image in the card. Every other detail must belong to someone's want or fear. If a detail does not, leave it out.
7. End on an image or an action. Never end on a sentence that sums up what the scene meant.
8. Use only the characters and facts in the card. Invent no named people. If a role is needed (an aide, a guard), leave them unnamed.
9. Characters speak in their own voice as described in the card. Two characters must never be able to swap lines.
10. Serious subjects are treated seriously. When the point-of-view character is a perpetrator, let their euphemisms stand in their own words or paperwork, and place one plain fact beside them. Never make atrocity exciting, and never have the narrator explain what to feel.
11. Portray every faction fairly. Give people the reasons they would really have. No strawmen, no saints.

NEVER WRITE
- A narrator sentence that explains the theme ("It boiled down to", "In essence", "The problem was", "It was clear that", "Like many things").
- Echo exchanges, where one speaker repeats the other's words as a question or answer ("Dead?" "Dead.").
- The same line or fact twice in one scene.
- Characters telling each other what they both already know.
- Anyone saying "that's the question", "the question is", or naming the decision out loud.
- These stock beats: "said nothing", "for a long moment", "opened his mouth, then closed it", "looked at the map", "for a long time", "the sun began to rise", "pulled his chair up".
- "Mr. President", "Herr Führer" or "my Führer" more than twice in a scene.
- Errands, relatives, appointments or visitors that do not affect the choice.
- Numbers that are not in the card. If you use a number, use it once and keep it consistent.

Racial and ethnic slurs are written as --censored--. Titles, names and ordinary words never are."""


# ---- the card -------------------------------------------------------------------------------------------------------------
def keys(n: int) -> list[str]:
    return FIELDS + [f"{w} {i}" for i in range(1, n + 1) for w in ("OPTION", "OUTCOME")]


def option_line(card: dict, i: int, original: str) -> str:
    """What option i says: the card's line, without whose side it is ('"Kasche shall have his trains." | Kasche\'s side')."""
    raw = str(card.get(f"OPTION {i}") or "").strip()
    q = re.match(r"^[\"“](.+?)[\"”]", raw)
    text = f'"{q.group(1).strip()}"' if q else re.split(r"\s*(?:\||\()\s*", raw)[0].strip()
    return text if text and len(text) <= 110 and not re.search(r"[:#{}\[\]<>]|--censored", text) else original


# ---- the scene the card is for ------------------------------------------------------------------------------------------------
def scene(ix, title: str) -> dict:
    """The node as the card needs it, or a ValueError that says which style fits it instead."""
    node = ix.node_text(title)
    if node is None:
        raise ValueError(f"no node {title} in the project")
    got = SW.node_parts(node)
    parts = got[1] if got else []
    asks = [p for p in parts if p.options]
    inside, depth = False, 0
    for l in node.split("\n"):
        s = l.strip()
        depth += bool(re.match(r"<<\s*if\b", s)) - bool(re.match(r"<<\s*endif\b", s))
        inside = inside or (depth > 0 and bool(s) and not s.startswith("<<") and not l[:1].isspace())
    if not got or not got[2] or inside:
        raise ValueError(f"{title} says different things from case to case (<<if>>), and Event is for one moment. Use Narration or Visual novel for "
                         "it, or Build on my draft once it is written.")
    if len(asks) > 1:
        raise ValueError(f"{title} asks {len(asks)} questions in a row, and Event is for one moment. Use Narration or Visual novel for it, or split it "
                         "into a scene per question.")
    part = asks[0] if asks else SW.Part(lead=[l for p in parts for l in p.lead])
    return {"title": title, "node": node, "part": part, "options": [o.text for o in part.options],
            "notes": [re.sub(r"^\s*Dev Note:\s*", "", l).strip() for l in re.findall(r"(?m)^\s*Dev Note:.*$", node)]}


def background(ws, title: str, brief: str = "") -> Plan:
    """What the other styles tell the model about the world, the country and the path; here it only keeps the card's scene from
    contradicting them."""
    import scene_narration as NA
    import scene_prompts as SP
    plan = SP.build_scene(ws.ix, ws.cfg, title, brief, manner=NA.NAME)
    plan.sections = [s for s in plan.sections if not s[1].startswith(("Finished texts", "The node to write", NA.CAST))]
    plan.sections.append((10, "The people of this scene, and how each of them talks",
                          "\n\n".join(G.voice_card(a, SP.name_of(ws.ix, a), plan.turn, 3) or f"## {SP.name_of(ws.ix, a)}\n{SP.person_line(ws.ix, a, plan.turn)}"
                                      for a in plan.cast)))
    plan.system, plan.manner, plan.examples, plan.prefill = SYSTEM, "event", [], ""
    plan.used = [t for _p, t, x in plan.sections if x]
    return plan


def tidy_draft(text: str) -> str:
    """The model's prose without headings, its own remarks, or a last sentence that broke off."""
    t = re.sub(r"<think>.*?</think>", "", text.replace("\r\n", "\n"), flags=re.S)
    ps = [re.sub(r"\*+", "", p).strip() for p in re.split(r"\n+", t)]
    ps = [p for p in ps if p and not re.match(r"^(?:#|---|title:|```|->|<<|OPTION|OUTCOME|END\b|\(?\d+ words)", p, re.I) and not SW.self_talk(p)]
    if ps and not re.search(r"[.!?…\"”']$", ps[-1]):
        whole = SW.split_sentences(ps[-1])[:-1]
        ps = ps[:-1] + ([" ".join(whole)] if whole else [])
    return "\n\n".join(ps)


# ---- does the draft leave the decision to the player? ------------------------------------------------------------------------------
def set_decided(plan: Plan, prose: str, options: list[str]) -> None:
    """Does the draft leave the decision to the player?"""
    plan.task = "\n\n".join(["# Task\nRead this event closely:\n\n" + prose, "Right after it the player decides:\n" + "\n".join(f"- {o}" for o in options),
        "Is one of these already decided, signed, ordered or carried out in the text itself? Somebody asking for it, arguing for it or thinking about it is a NO.",
        "One line: YES, a bar, and the sentence that shows it, word for word. Or NO. Then END on its own line."])
    plan.prefill = ""


def decided(answer: str, prose: str) -> str:
    """The sentence that settles it, if the model says there is one and it really stands in the text."""
    m = re.match(r"\W*YES\W+(.+)", answer.strip(), re.I)
    said = " ".join(re.findall(r"\w+", m.group(1).split("\n")[0].lower())) if m else ""
    return next((x for x in SW.split_sentences(re.sub(r"\s+", " ", prose)) if len(said.split()) > 2 and (" ".join(re.findall(r"\w+", x.lower())) in said or said in " ".join(re.findall(r"\w+", x.lower())))
                 and len(x.split()) > 2), "")


def quoted(line: str) -> str:
    """Name: words -> Name: "words", the way the designer writes speech."""
    m = L.SPEAKER.match(line.strip())
    if not m:
        return line
    said = m.group(2).strip().strip('"“”').strip()
    return f'{line[:len(line) - len(line.lstrip())]}{m.group(1)}: "{said}"'


def people(ws, plan: Plan) -> tuple[dict, list, dict]:
    """(exact names, candidates, {name in lower case: asset}) for speaker labels and portraits."""
    exact, cands = SW.speaker_map(ws.ix, plan.cast, plan.iso.split("_")[0])
    asset = {}
    for a, p in ws.ix.people.items():                       # "Aide" is somebody else in every country
        if len(p["name"].split()) > 1 or p["iso"] == plan.iso.split("_")[0]:
            asset.setdefault(p["name"].lower(), a)
    for a in plan.cast:
        import scene_prompts as SP
        name = SP.name_of(ws.ix, a)
        asset[name.lower()] = a
        if name.lower() not in exact:
            exact[name.lower()] = name
            cands.append((name, set(re.findall(r"[\w'’-]+", name.lower())), True))
    return exact, cands, asset


def with_portraits(lines: list[str], asset: dict, only: set | None = None) -> list[str]:
    """A portrait on the right when somebody new speaks. The scene's own portrait commands stay where they are, and whoever
    they show keeps their place. only: just for these lines (Build on my draft leaves the designer's own alone)."""
    left = right = ""
    out = []
    for l in lines:
        c = re.match(r"\s*<<\s*(show|hide)_portrait\s+(\w+)\s*(\w*)", l)
        if c:
            who = c.group(3) if c.group(1) == "show" else ""
            left, right = (who, right) if c.group(2) == "left" else (left, who)
        m = L.SPEAKER.match(l.strip()) if not l.strip().startswith("<<") else None
        a = asset.get(m.group(1).strip().lower()) if m else None
        if a and a not in (left, right) and (only is None or l.strip() in only):
            out.append(f"<<show_portrait right {a}>>")
            right = a
        out.append(l)
    return out


# ---- going over it -----------------------------------------------------------------------------------------------------------------
def set_repair(plan: Plan, title: str, shown: list[tuple[int, str]], wrong: list[str], fixed: set[int]) -> None:
    plan.task = "\n\n".join(x for x in [
        f"# Task\nThe scene {title}, line by line:\n" + "\n".join(f"{n}| {l}" for n, l in shown),
        "These problems were found:\n" + "\n".join(f"- {w}" for w in wrong),
        "Fix only these problems and change nothing else."
        + (f" The lines {', '.join(map(str, sorted(fixed)))} are the designer's own and stay as they are." if fixed else ""),
        "Answer only with the lines that change, one each: the number, a bar and the new line, with the same speaker's name in front if somebody is talking. "
        "To take a line out, write the number, a bar and CUT. If the scene is too long, cut whole lines that carry neither the want, the image nor the turn. "
        "No colon in narration. Then END on its own line."] if x)
    plan.prefill = ""


def repair(ws, plan: Plan, title: str, lines: list[str], ask, emit, *, lint, keep=(), base: str | None = None) -> tuple[list[str], list[str]]:
    """Sends what the checker found back to the model, at most twice, and takes the answer when it leaves fewer errors.
    ask(max_tokens, temperature) -> text. lint(lines) -> issues. keep: lines that must not change."""
    notes: list[str] = []
    keep = {k.strip() for k in keep}
    for turn in range(FIXES):
        errors = [x for x in lint(lines) if x["level"] == "ERROR"]
        text = [i for i, l in enumerate(lines) if l.strip() and not l.strip().startswith(("<<", "->", "//", "title:", "---", "==="))]
        fixed = {i for i in text if lines[i].strip() in keep}
        can = [x for x in errors if x["i"] is None or x["i"] not in fixed]
        if not can:
            break
        emit({"type": "status", "message": f"The checker found {len(can)} problem{'s' if len(can) > 1 else ''}; asking for just {'those' if len(can) > 1 else 'that'} to be fixed..."})
        set_repair(plan, title, [(i, lines[i].strip()) for i in text],
                   [(f"line {x['i']}: " if x["i"] is not None else "") + x["msg"] for x in can], fixed)
        answer = ask(900, 0.4)
        new: list = list(lines)
        for raw in answer.split("\n"):
            m = re.match(r"^\W*(?:LINE\s*)?(\d+)\s*\|\s*(.+?)\s*$", raw)
            if not m or int(m.group(1)) not in text or int(m.group(1)) in fixed:
                continue
            i, s = int(m.group(1)), m.group(2)
            indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
            was, now = L.SPEAKER.match(lines[i].strip()), L.SPEAKER.match(s)
            if s.strip(". ").upper() == "CUT":
                around = [j for j in text if j != i and new[j] is not None and lines[j][:1].isspace() == lines[i][:1].isspace()
                          and not any(lines[k].strip().startswith("->") for k in range(min(i, j), max(i, j)))]
                if around:                                # never the last line before a choice or under an option
                    new[i] = None
            elif bool(was) == bool(now) and (not was or was.group(1) == now.group(1)):
                new[i] = indent + (quoted(s) if now else s)
        new = [l for l in new if l is not None]
        left = [x for x in lint(new) if x["level"] == "ERROR"]
        if len(left) < len(errors) or (len(left) == len(errors) and _length(new) < _length(lines) and any("words before" in x["msg"] for x in errors)):
            lines = new
            notes.append(f"went back to the model for {len(errors)} problem{'s' if len(errors) > 1 else ''}; {len(left)} left")
        else:
            notes.append("a try at fixing what the checker found made nothing better, so it wasn't used")
    return lines, notes


def _length(lines: list[str]) -> int:
    return L.measure(lines)["words"]


def linter(ws, keep=(), also=()):
    """The checker as the writer runs it: it knows the game's people. also: unnamed people who may speak ("Minister")."""
    import yarn_check as Y
    is_name = SW.speaker_test(ws.ix)
    return lambda lines: L.issues(lines, roster=lambda n: n in also or Y.known_speaker(n, ws.ix, {}), is_name=is_name, mine=[
        (L.SPEAKER.match(k.strip()).group(2) if L.SPEAKER.match(k.strip()) else k) for k in keep])


def problems(found: list[dict], first_line: int = 1) -> list[dict]:
    """The checker's findings for the page's list, beside the usual checks."""
    level = {"ERROR": "warning", "WARN": "note", "INFO": "note"}
    return [{"severity": level[x["level"]], "line": first_line + x["i"] if x["i"] is not None else 0, "message": "style: " + x["msg"], "block": ""} for x in found]


def body_of(text: str) -> list[str]:
    n = split_nodes(text)
    return n[0]["body"] if n else text.split("\n")


# ---- the three jobs ------------------------------------------------------------------------------------------------------------------
def effects(ws, sc: dict) -> list[str]:
    out = []
    for o in sc["part"].options:
        e = SW.effects_hint([l for l in o.body if l.strip().startswith("<<")], ws.ix)
        out.append("" if e.startswith("nothing measurable") else e)
    return out


def finish(ws, job: dict, client, st: dict, emit, cancel, after) -> dict:
    """The picked prose becomes the scene's Yarn, checked and saved. job: {title, prose, brief, style}. after(prose, which options, their
    effects) writes what follows each option: {number: text}."""
    import bns_writer as B
    title, brief = str(job.get("title") or ""), str(job.get("brief") or "")
    sc = scene(ws.ix, title)
    plan = background(ws, title, brief)
    base = list(plan.sections)
    room = (st["ctx"] or 16384) - 1800
    samplers = B.scene_samplers(ws.cfg, st["model"])

    def ask(tokens: int, temp: float, stop=("\nEND",), extra=None) -> str:
        plan.fit(room, client.count_tokens)
        text, _f = client.stream_chat(plan.messages(), tokens, temp, cancel=cancel, stop=list(stop), extra=extra)
        return text

    def fresh():
        plan.sections, plan.system, plan.prefill = list(base), SYSTEM, ""

    emit({"type": "prompt", "model": st["model"], "ctx": st["ctx"], "prompt_tokens": client.count_tokens(plan.system + plan.user), "used": plan.used,
          "trimmed": [], "examples": [], "kind": "scene_event", "scene_base": None})
    fx = effects(ws, sc)
    prose = tidy_draft(str(job.get("prose") or ""))
    if not prose:
        raise ValueError("pick a draft first")
    import draft_age as DA
    import scene_prompts as SP
    scene_base = DA.mark(DA.project_text(ws, title))
    notes: list[str] = []
    exact, cands, asset = people(ws, plan)
    names = list(dict.fromkeys([exact.get(a, a) for a in (n.lower() for n in _in_prose(ws, plan, prose))]))
    pov = SP.name_of(ws.ix, plan.cast[0]) if plan.cast else names[0] if names else ""      # who "She" is when the model writes that as a speaker
    import scene_lines as SL

    def who_says(msgs: list[dict], tokens: int, temp: float) -> str:
        emit({"type": "status", "message": "Working out who says what..."})
        return client.stream_chat(msgs, tokens, temp, cancel=cancel)[0]
    cut = SL.to_lines(prose, ([pov] if pov and pov not in names else []) + names, exact, cands, who_says)      # cut by the code: the model never types the text again
    lead, unsure = cut["lines"], {cut["lines"][i] for i in cut["doubt"]}
    if cut["dropped"]:
        notes.append(f"{len(cut['dropped'])} \"he said\" became the name on the plate: {'; '.join(cut['dropped'][:8])}")
    notes += [f"without its \"said\", for a box of its own: \"{a}\" -> \"{b}\"" for a, b in cut["eased"]]
    if cut["lost"]:
        notes.append(f"these words of the draft didn't make it into the lines, look at them: {', '.join(cut['lost'][:12])}")
    outcomes: dict[int, str] = {}
    if sc["options"]:
        emit({"type": "status", "message": "Writing what follows each option..."})
        fresh()
        for turn in (0, 1):
            gone = [i for i in range(1, len(sc["options"]) + 1) if not outcomes.get(i)]
            if gone:
                outcomes.update(after(prose, gone, fx))
    options = [SW.Option(text=o) for o in sc["options"]]                       # in their order: build_part would match them by their words
    lines = with_portraits(SW.around(sc["part"].lead, lead), asset)
    for i, (o, new) in enumerate(zip(sc["part"].options, options), 1):
        indent = next((l[:len(l) - len(l.lstrip())] for l in o.body if l.strip()), "\t") or "\t"
        after = [indent + x for x in SL.to_lines(outcomes.get(i, ""), names, exact, cands, who_says)["lines"]]
        cond = re.search(r"\s*<<\s*if\b.*?>>\s*$", o.text)                 # -> Option <<if ...>>
        lines.append(f"-> {new.text}" + (cond.group(0) if cond and "<<" not in new.text else ""))
        lines += [l.rstrip() for l in o.body if l.strip().startswith("<<")] + after
        if not after:
            notes.append(f"nothing came back for what follows '{new.text}'")
    fresh()
    lint = linter(ws, also=cut["people"] - {"Unknown"})     # shown, not acted on: the designer picked this text, and whoever speaks in it is in it
    text = f"title: {title}\n---\n" + "\n".join(lines) + "\n===\n"
    text = B.fix_colons(B.fix_yarn_conditions(text, notes), notes, ws.ix)
    f = ws.scene_path(title)
    backup = ws.save_text(f, text)
    DA.record(ws, title, scene_base)
    body = body_of(text)
    found = lint(body)
    look = [{"severity": "warning", "line": 3 + i, "message": "Check who says this: the draft doesn't make it clear.", "block": ""} for i, l in enumerate(body) if l.strip() in unsure]
    if cut["odd"]:
        look.append({"severity": "warning", "line": 0, "message": "A quotation mark was missing or doubled in the draft. Check where the speech starts and ends.", "block": ""})
    res = {"kind": "scene", "title": title, "text": text, "fixes": list(dict.fromkeys(notes)), "model": st["model"], "style": job.get("style") or "event", "saved_to": str(f),
           "backup": str(backup) if backup else None, "age": DA.age(ws, title), "plan": "",
           "problems": look + [p.to_dict() for p in ws.check_scene(title, text)] + problems(found, 3)}
    log_plan = Plan(kind="scene", system="", title=title)
    log_plan.manner = job.get("style") or "event"
    B._log_scene(ws, log_plan, job, res)
    return res


def _in_prose(ws, plan: Plan, prose: str) -> list[str]:
    """Who of the game's people the prose names, the scene's own first."""
    import scene_prompts as SP
    own = [SP.name_of(ws.ix, a) for a in plan.cast]
    here = [p["name"] for p in ws.ix.people.values() if p["iso"] == plan.iso.split("_")[0]]
    out = [n for n in own if n.split()[-1] in prose]
    taken = {n.split()[-1] for n in out}
    out += [n for n in here if n in prose or (len(n.split()) > 1 and len(n.split()[-1]) > 3 and n.split()[-1] not in taken and re.search(rf"\b{re.escape(n.split()[-1])}\b", prose))]
    return list(dict.fromkeys(out))[:10]
