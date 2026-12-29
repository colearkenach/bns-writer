"""The prompts for writing a scene (Dec 2026: rewritten so that people sound like themselves and stay in the game's own
history). bns_writer.generate uses them in this order:

  build_scene        what the model is told: the world and the country at the scene's date (guide/), what isn't true
                     here, the path, the original node, two finished sample scenes, and the voices of the people in it
  set_scene_plan     a short plan first: whose head the narration sits in, what each person wants, what happens
  set_scene_leadin   then the scene, one question at a time (scene_writer.py puts it back together)
  set_scene_part
  set_scene_branch
  set_scene_fixes    and last the lines that slipped into stock phrases or real history, to be written again

The old scenes were stiff for reasons that lay in the old prompt: under 1% of it said who was speaking, a third was
notes on something else, it asked for "concrete and restrained" prose with "a room, the weather, a gesture", and nothing
said what the world was like in that month.

This is the visual novel style. The narration style (plan.manner == "narration") is scene_narration.py: the functions
here that set a task hand over to it.
"""
from __future__ import annotations

import re
from pathlib import Path

import guide as G
import scene_narration as N
from project_index import ProjectIndex
from prompts import HERE, Plan, country_header, design_notes, stats_text

SYSTEM = """You write the scenes of Blood and Soil, an alternate-history strategy game that runs from 1961 to 1972. The Axis won the Second World War. This world has a history of its own, which the notes give you, and there is no other. A scene is a short visual novel: portraits left and right, one text box at a time, then a choice for the player.

What a good scene is here:
- People who want things from each other. They bargain, dodge, tease, complain, brag, change the subject, lose their temper, tell a story to make a point. The politics comes out through that: who has the votes, who wasn't invited, what it costs, whose brother-in-law got the contract.
- Every person sounds like themselves and like nobody else in the room. Their voice sheet outranks any idea of how a statesman talks. They swear, joke, ramble or mumble if that is how they are.
- The narration sits in one person's head and thinks the way they think. It notices what they would notice, holds their grudges, and can be funny, petty or wrong. It is never a newsreel and never a film trailer.
- Big events arrive small: a form, a price, a seating plan, a telephone call at a bad moment.
- Cruelty is shown through its procedure. Officials use the soft word; the narration gives the plain fact once, with a number or a name, and goes on. Nothing is glorified. Being in a killer's head shows how he excuses himself, and the narration doesn't agree with him.
- In an argument both sides have a point.

Racial and ethnic slurs are written as --censored--. Write only what is asked for, in the format given: no preamble, no commentary, no markdown."""

# The sample scenes. A config.json that still names only the old sample means "the writer's own choice".
OLD_DEFAULT = ["examples/scene_example.yarn"]
SAMPLES = {"US": "examples/scene_washington.yarn", "UK": "examples/scene_whitehall.yarn",
           "DE": "examples/scene_germania.yarn"}
FREE = {"US", "UK", "CA", "AT", "NZ", "IE", "IC", "SA", "FF", "IN", "PH", "ID", "SW", "SE", "MX", "LB"}


def scene_samples(ix: ProjectIndex, cfg: dict, title: str, iso: str, cast: list[str]) -> list[tuple[str, str]]:
    """Two finished scenes to show the manner, never one about somebody in this scene (the model would borrow lines)."""
    chosen = cfg.get("scene_examples")
    if not chosen or chosen == OLD_DEFAULT:
        order = ["US", "UK", "DE"] if iso.split("_")[0] in FREE else ["DE", "UK", "US"]
        chosen = [SAMPLES[k] for k in order]
    out = []
    for ex in chosen:
        p = Path(ex) if Path(ex).is_absolute() else HERE / ex
        text = None
        if p.suffix == ".yarn" and p.exists():
            text = "\n".join(l for l in p.read_text(encoding="utf-8-sig").splitlines() if not l.startswith("//")).strip()
        elif ex in ix.nodes:
            text = ix.node_text(ex)
        m = re.search(r"(?m)^title:\s*(\w+)", text or "")
        if not text or (m and m.group(1) == title):
            continue
        if set(re.findall(r"<<show_portrait\s+\w+\s+(\w+)>>", text)) & set(cast):
            continue
        out.append((m.group(1) if m else ex, text))
    return out[:2]


# ---- who is in it ---------------------------------------------------------------------------------------------
def person_line(ix: ProjectIndex, asset: str, turn: int) -> str:
    """Someone without a voice sheet: what the game says about them."""
    key = ix.leader_by_asset.get(asset)
    ldr = ix.leaders.get(key or "")
    if not ldr:
        return asset
    return ldr["name"] + (f" ({ldr['ideology']})" if ldr["ideology"] else "") + \
        (f": {ldr['description']}" if ldr["description"] else "")


def name_of(ix: ProjectIndex, asset: str) -> str:
    ldr = ix.leaders.get(ix.leader_by_asset.get(asset) or "")
    v = G.voice(asset)
    return ldr["name"] if ldr else (v["name"] if v else asset.split("_", 1)[-1])


def voices_text(ix: ProjectIndex, assets: list[str], turn: int) -> str:
    out = []
    for a in assets:
        card = G.voice_card(a, name_of(ix, a), turn)
        out.append(card or f"## {name_of(ix, a)}\n{person_line(ix, a, turn)}\n(No voice sheet: use how the real person "
                   "spoke if you know it, or settle on a manner of their own and keep to it.)")
    return "\n\n".join(out)


def others_text(ix: ProjectIndex, iso: str, turn: int, cast: list[str]) -> str:
    """The rest of the country's people who have a post at that date: who else could come in or be talked about."""
    return "\n".join(f"- {name}: {role[:220]}" for a, name, role in G.people(iso, turn)[:40] if a not in cast)


def build_scene(ix: ProjectIndex, cfg: dict, title: str, brief: str = "", lines: str = "30-50",
                current: str | None = None, allow_new: bool = False, manner: str = "") -> Plan:
    node = current if current is not None else ix.node_text(title)
    if node is None:
        raise ValueError(f"no node {title} in the project")
    rel = (ix.nodes.get(title) or {}).get("file", "")
    iso = G.scene_iso(ix, title)
    path = ix.paths.get(title) or next((p for p in ix.paths.values() if p["scene"] == title), None)
    leader = ix.path_leader.get(path["id"]) if path else None
    turn = G.scene_turn(ix, title)
    when = G.month(turn)
    plan = Plan(kind="scene", system=N.SYSTEM if manner == N.NAME else SYSTEM, title=title)
    plan.manner = manner
    plan.turn, plan.iso, plan.brief, plan.lines = turn, iso, brief, lines
    cast = list(dict.fromkeys(re.findall(r"<<show_portrait\s+\w+\s+(\w+)>>", node)))
    cast = [a for a in cast if not a.startswith("ZZ_")]
    own = ix.leaders[leader]["asset"] if leader and leader in ix.leaders else ""
    if own and own not in cast:
        cast.insert(0, own)
    plan.cast = cast
    plan.leader_name = ix.leaders[leader]["name"] if own else (name_of(ix, cast[0]) if cast else "")
    plan.prefix = (own + "_") if own else (iso.split("_")[0] + "_")
    plan.portraits = sorted(set(cast) | {ix.leaders[k]["asset"] for k in ix.country_leaders(iso.split("_")[0])})

    S = plan.sections
    S.append((9, f"The world in {when}", G.world(turn)))
    here = G.country(iso, turn)
    S.append((9, f"{country_header(ix, iso)} in {when}", here or design_notes(ix, iso, 6000, turn)))
    if own:
        S.append((6, f"The designer's notes on {plan.leader_name}", ix.leader_notes(own, plan.leader_name)))
    S.append((7, "Real history that did NOT happen here (never write the word on the left; what is true instead is on the right)",
              G.traps_text(turn, iso)))
    header = ix.file_header_comments(rel)
    if header:
        S.append((5, f"The designer's notes for this file ({rel})", header[:2500]))
    if path:
        txt = (f"\"{path['name']}\" ({path['id']}). The scene is set in {when}, or soon after. Nobody in it knows what comes later.\n"
               f"Description: {path['description']}")
        if path["notes"]:
            txt += f"\nDesign note (for you, not for the characters): {path['notes'][:1200]}"
        S.append((9, "The path this scene belongs to", txt))
        before = []
        for g in path["needs"][:3]:
            for pid in g[:1]:
                p2 = ix.paths.get(pid)
                if p2:
                    before.append(f"- \"{p2['name']}\": {p2['description']}")
        if before:
            S.append((4, "What this leader did just before (it has happened; don't replay it)", "\n".join(before)))
    counters = set(re.findall(r"<<\s*(?:add|set)_counter\s+(\w+)", node))
    if allow_new or brief.strip():
        S.append((3, "Stats and flags", stats_text(ix, iso, leader)[:6000]))
    elif counters:
        said = [f"- {ix.variables[k]['label']}: {ix.variables[k]['description'][:240]}" for k in sorted(counters)
                if ix.variables.get(k, {}).get("description")]
        S.append((3, "What the numbers behind the options stand for (never named in the scene)", "\n".join(said)))
    plan.node = node
    if N.on(plan):
        samples = N.samples(ix, title, iso, cast, N.prologue(plan), FREE)
        if samples:
            S.append((8, "Finished texts from this game. Match their manner: how plainly they say things, and how much each box tells. Don't "
                         "borrow their people, facts or sentences", "\n\n".join(t for _n, t in samples)))
            plan.examples = [n for n, _t in samples]
    samples = [] if N.on(plan) else scene_samples(ix, cfg, title, iso, cast)[:1]      # one for the format; the manner comes from real events
    if samples:
        S.append((7, "A finished scene from this game, for the format: who speaks how, and where the commands go. Don't borrow its people, jokes or phrases",
                  "\n\n".join(t for _n, t in samples)))
        plan.examples = [n for n, _t in samples]
        import mod_events as M
        real = M.for_scene(node, tuple(x for a in cast if len(x := name_of(ix, a).split()[-1]) > 3), talk=True)
        if real:
            S.append((8, "Two events by writers of other games, for the way their people talk and the way things are told. Match that. Don't borrow their people, facts or sentences",
                      "\n\n".join(x for _t, x in real)))
            plan.examples = [t for t, _x in real] + plan.examples[:1]
    S.append((10, "The node to write (the original: commands, developer notes, options)", node))
    plan.node_options = [re.sub(r"\s*<<.*$", "", m) for m in re.findall(r"(?m)^\s*->\s*(.+?)\s*$", node)]
    others = others_text(ix, iso, turn, cast)
    if others:
        S.append((6, f"Others who hold a post in {when} " + ("(for the right name and job; name one only if the matter needs them)" if N.on(plan) else
                                                             "(they can be talked about, telephoned or come in)"), others))
    if N.on(plan):
        S.append((10, N.CAST, N.cast_text(ix, cast, turn)))
    else:
        S.append((10, VOICES, voices_text(ix, cast, turn) or "(nobody is on stage: decide who the scene follows)"))
    plan.used = [t for _p, t, x in S if x]
    import scene_writer as SW
    np = SW.node_parts(node)
    plan.parts = np[1] if np and np[2] else None
    if N.on(plan) and plan.parts and N.commands_between(plan.parts):
        plan.parts = None                       # a condition or a portrait among the notes: scene_tree.py keeps each where it stands
    plan.tree = None
    if plan.parts:
        set_scene_part(plan, 0, [], allow_new=allow_new)
        return plan
    import scene_tree as ST
    from project_index import split_nodes
    plan.tree = ST.parse(split_nodes(node)[0]["body"])
    set_scene_place(plan, [], [], [], None, 0, 1, True)
    return plan


VOICES = "The people in this scene and how each of them talks"


def _brief(plan: Plan) -> str:
    return f"The designer's brief (it comes before everything else): {plan.brief.strip()}" if plan.brief.strip() else ""


# ---- how to write -------------------------------------------------------------------------------------------------
def style(plan: Plan) -> str:
    if N.on(plan):
        return N.style(plan)
    pov = getattr(plan, "pov", "") or getattr(plan, "leader_name", "") or "one person in the room"
    return f"""How to write it:
- Narration: past tense, third person, from inside {pov}'s head, in the words {pov} would use. One to three sentences per line; each line is one text box. Most lines are dialogue.
- Dialogue: Full Name: what they say. No quotation marks around it. Whatever anybody says is a dialogue line of its own, never inside the narration, and no narration goes into a dialogue line. Use the exact names given above; anyone else gets a name or a short title.
- Follow each person's voice sheet closely enough that a reader could cover the names and still know who is talking.{voices_short(plan)}
- Mix the lengths. Many lines run 8 to 25 words, some are two or three words, and now and then somebody goes on for 40 words because they are explaining, boasting, telling a story or talking themselves into something.
- People answer sideways: with a question, a grievance, a joke, a price, another subject. Never repeat the other person's words back at them ("You have a list?" "I have a list, sir."); the answer brings something new.
- One thought to a sentence. Don't string clauses together with "and ... and ... and"; stop and start a new sentence. Don't say the same thing twice in other words.
- Plain sense comes first: every line has to make sense to somebody hearing it once. When a habit of speech gets in the way of sense, drop the habit; a saying from a voice sheet turns up once at most, and only in its owner's mouth.
- Keep names, times, places and who holds which job the same all through. At most three figures in the whole scene, each said once and not recited back; nobody counts aloud. One day and one hour at most: say "last week" or "this morning", not a list of weekdays and clock times.
- {getattr(plan, "leader_name", "") or pov} carries the scene: argues, complains, bargains, remembers. Not just short questions that feed the others ("And?", "Meaning what?").
- Narration says what {pov} sees, hears or means to do about it. It never explains what somebody is like, sums up a policy or says what will come of it.
- Be particular: a name, a town, an object with a history, who said it to whom. Where a line wants to say cost, risk, weakness, strength, choice or the future, say the actual thing.
- If somebody's hands do something, it is something only this person would do, with an object that matters here. No jaws, long looks, silences, windows, pens, folders or cold coffee.
- History comes only from the notes above. You may make up private people and small facts (a cousin, a hotel, the price of a ham), never a public event, law, war, date or office-holder.
- Finish on the next thing somebody does or asks for. No moral and no ominous line.
- Never put {{ }} [ ] # or // in a line, and no colon in narration (the game reads the words before a colon as a name; use a dash)."""


def voices_short(plan: Plan) -> str:
    """One line per person, from the voice sheets: how they talk, and what they never do."""
    out = []
    for a in plan.cast[:5]:
        v = G.voice(a)
        if not v:
            continue
        talk = " ".join(re.split(r"(?<=[.!?])\s+", v["fields"].get("TALKS", ""))[:3])
        never = re.split(r"(?<=[.!?])\s+", v["fields"].get("NEVER", ""))[0]
        out.append(f"  {v['name']}: {talk}" + (f" Never: {never}" if never else ""))
    return "\n" + "\n".join(out) if out else ""


def _lines_per_part(lines: str, n: int) -> str:
    m = re.match(r"(\d+)\s*-\s*(\d+)", lines or "")
    lo, hi = (int(m.group(1)), int(m.group(2))) if m else (30, 50)
    lo, hi = max(6, lo // max(1, n)), max(10, hi // max(1, n))
    return f"{lo}-{hi}"


def _new_opts(plan: Plan, k: int) -> list:
    return (getattr(plan, "new_options", None) or {}).get(k, [])


def _all_opts(plan: Plan, k: int) -> str:
    return " | ".join([o.text for o in plan.parts[k].options] + [o.text for o in _new_opts(plan, k)])


def _hint(part) -> str:
    return " ".join(re.sub(r"^\s*Dev Note:\s*", "", l).strip() for l in part.lead
                    if l.strip().startswith("Dev Note:") and "another choice follows" not in l.lower())


# ---- the plan -------------------------------------------------------------------------------------------------------
def set_scene_plan(plan: Plan) -> None:
    """The task for the short plan the scene is written from."""
    if N.on(plan):
        return N.set_plan(plan)
    parts = plan.parts or []
    qs = [k for k, p in enumerate(parts) if p.options]
    beats = []
    for n, k in enumerate(qs, 1):
        steps = _steps(plan)
        for s in range(1, steps + 1):
            what = ("who starts on whom, about what, and the answer they get" if s == 1 and steps > 1 else
                    f"somebody has to decide between: {_all_opts(plan, k)}; who pushes for which, with what argument" if s == steps else
                    "the talk turns: the surprise, a quarrel, a price, somebody new")
            beats.append(f"{_step_key(n, s, len(qs))}: <{what}>")
        beats += [f"AFTER \"{o.text}\": <what happens next because of it: an event, with a person and a place>"
                  for o in list(parts[k].options) + _new_opts(plan, k)]
    if not parts:                       # a scene with its options inside <<if>>
        import scene_tree as ST
        beats = ["STEP 1: <how the scene opens, whichever of the cases below is true: who starts on whom, about what>"
                 + "".join(f" ({who} isn't in the room yet, and nobody says whether {who} is alive)" for who in absent(plan, None))]
        for c in ST.cases(plan.tree or []):
            if c["options"]:
                beats += [f"CASE {c['n']}, STEP 1: <only {c['cond']}: who starts on whom about it, and the answer they get>",
                          f"CASE {c['n']}, STEP 2: <the talk turns: the surprise, a quarrel, a price, somebody new; then somebody has to decide between: "
                          f"{' | '.join(c['options'])}>"]
            else:
                beats.append(f"CASE {c['n']}: <only {c['cond']}: what is said and done then>"
                             + "".join(f" ({who} isn't there)" for who in _gone(plan, c)))
        beats += [f"AFTER \"{o}\": <what happens next because of it: an event, with a person and a place>" for o in plan.node_options]
    noted = [a for a in plan.cast if not G.voice(a)]
    about = " ".join(re.sub(r"^\s*Dev Note:\s*", "", l).strip() for l in re.findall(r"(?m)^\s*Dev Note:.*$", plan.node))
    plan.task = "\n\n".join(x for x in [
        f"# Task\nPlan the scene {plan.title} before it is written.",
        f"What it is about (the designer's notes; the whole scene stays on this): {about[:1800]}" if about else "",
        f"What has to be decided: {' | '.join(plan.node_options)}. Everybody in the scene wants something about THIS decision." if plan.node_options else "",
        "Fill in this form, one line each, short and particular:",
        "\n".join([
            "POV: <the full name of the person whose head the narration sits in>, <what else is on their mind today, something small>",
            "ROOM: <where, what hour, and what is already going on when the scene opens>",
            "WANTS <Full Name>: <what they want out of the others today>; <what they won't say aloud>",
            "(one WANTS line for each person who speaks, two to four people. Whoever has a portrait in the node must be there. "
            "The rest come from the list of people who hold a post, or are made up: a name and an ordinary job.)",
            *([f"VOICE {name_of_plan(plan, a)}: <how they talk: long or short, what they joke about, a habit>" for a in noted]),
            "FACT: <a fact from the notes about this subject, and who uses it to get what they want>",
            "FACT: <another>",
            "FACT: <a small invented one: a price, a relative, a hotel, something that broke>",
            "SURPRISE: <what one of them finds out, lets slip or refuses, that the others didn't expect>",
            *beats]),
        "Under 35 words a line. The wants must collide: two people in the room should need different answers, and both should "
        "have a point. Every STEP is something said or done to somebody, with its answer; no looks, no silences, nobody "
        "thinking. For each AFTER, write what somebody does next, not who will be pleased or angry. Keep one set of figures and "
        "names all through. Stay inside the notes: this world's history only, at this date.",
        _brief(plan), "Write only the form, then END on its own line."] if x)
    plan.prefill = "POV:"


def numbered(n: int, last: str) -> str:
    """The end of a task whose lines are counted. A local model ignores "about 12 lines", but it keeps to numbers."""
    return (f"Write exactly {n} lines, each starting with its number and a bar, like this:\n1| Full Name: what they say\n2| A line of narration.\n"
            f"Line {n} is the last one: {last} Every line is finished, and under 45 words. No options (->), no commands (<<...>>).")


def _steps(plan: Plan) -> int:
    """How many steps the talk before each decision is written in (a local model loses the thread after a dozen lines)."""
    qs = sum(1 for p in plan.parts or [] if p.options)
    hi = int(_lines_per_part(plan.lines, max(1, qs)).split("-")[1])
    return 3 if hi >= 36 else 2 if hi >= 18 else 1


def _step_key(n: int, s: int, questions: int) -> str:
    return f"STEP {n}.{s}" if questions > 1 else f"STEP {s}"


def steps_for(plan: Plan, k: int) -> list[str]:
    """The plan's steps up to the decision of part k, in order ([] when the plan has none)."""
    qs = [i for i, p in enumerate(plan.parts or []) if p.options]
    if k not in qs:
        return []
    n = qs.index(k) + 1
    out = []
    for key, val in getattr(plan, "beats", None) or []:
        m = re.match(r"STEP (\d+)(?:\.(\d+))?$", key)
        if m and (int(m.group(1)) == n if m.group(2) else len(qs) == 1):
            out.append(val)
    return out


def name_of_plan(plan: Plan, asset: str) -> str:
    return (getattr(plan, "names", None) or {}).get(asset) or asset.split("_", 1)[-1]


PLAN_LINE = re.compile(r"^\s*[-*]?\s*(POV|ROOM|SITUATION|FACT|SURPRISE|STEP \d+(?:\.\d+)?|CASE \d+(?:, STEP \d+)?|BEFORE CHOICE(?: \d+)?|WANTS [^:]{2,120}|VOICE [^:]{2,60}|AFTER\b[^:]*(?:\"[^\"]*\"[^:]*)?)\s*:\s*(.+)$")


def read_plan(text: str, ix: ProjectIndex, plan: Plan) -> dict:
    """The model's (or the designer's) plan -> plan.beats, plan.pov, and the voices of everyone it brings in."""
    beats, people = [], []
    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        s = raw.strip().replace("**", "")
        # AFTER "text with: a colon": keep the quoted option whole
        m = re.match(r'^(AFTER\s+["“].*?["”])\s*:\s*(.+)$', s) or PLAN_LINE.match(s)
        if not m or m.group(2).strip().startswith("<"):
            continue
        key, val = m.group(1).strip(), re.sub(r"\s+", " ", m.group(2)).strip()
        beats.append((key, val))
        if key.startswith("WANTS "):
            people.append(re.sub(r"\s*\(.*$", "", key[6:]).strip())
    pov = next((v for k, v in beats if k == "POV"), "")
    plan.beats = beats
    # Someone the plan brings in who has a voice sheet gets it too.
    names = {name.lower(): a for a, name, _r in G.people(plan.iso, plan.turn)}
    known = people + [name_of(ix, a) for a in plan.cast] + [n for _a, n, _r in G.people(plan.iso, plan.turn)]
    plan.pov = next((n for n in sorted(known, key=len, reverse=True) if pov.lower().startswith(n.lower())), "") or \
        re.split(r"[,;(]|\.\s*$|\s[-–—]\s", pov)[0].strip()[:50]
    if len(plan.pov.split()) > 5:
        plan.pov = ""
    for who in people + ([plan.pov] if plan.pov else []):
        a = names.get(who.lower()) or next((x for n, x in names.items() if who and who.lower().split()[-1] == n.split()[-1]
                                            and len(who) > 3), None)
        if a and a not in plan.cast and len(plan.cast) < 5:
            plan.cast.append(a)
    for i, (p, t, _x) in enumerate(plan.sections):
        if t == VOICES:
            plan.sections[i] = (p, t, voices_text(ix, plan.cast, plan.turn))
        elif t == N.CAST:
            plan.sections[i] = (p, t, N.cast_text(ix, plan.cast, plan.turn))
    return {"beats": beats, "pov": plan.pov}


def _plan_text(plan: Plan, k: int | None = None, after: str | None = None) -> str:
    """The plan as the writing tasks quote it: everything about the people, and only this part's events."""
    beats = getattr(plan, "beats", None) or []
    if not beats:
        return ""
    qs = [i for i, p in enumerate(plan.parts or []) if p.options]
    out = []
    for key, val in beats:
        if key.startswith("CASE") or (N.on(plan) and key.startswith(("POV", "VOICE"))):
            continue
        if key.startswith("AFTER"):
            if after is None or _norm(after) not in _norm(key):
                continue
        elif key.startswith("BEFORE CHOICE"):
            n = re.search(r"\d+", key)
            if after is not None or (k is not None and n and k in qs and qs.index(k) + 1 != int(n.group(0))):
                continue
        elif key.startswith("STEP"):
            m = re.match(r"STEP (\d+)\.", key)
            if after is not None or (k is not None and m and k in qs and qs.index(k) + 1 != int(m.group(1))):
                continue
        elif key in ("ROOM", "SITUATION", "SURPRISE", "FACT") and after is not None:
            continue
        out.append(f"{key}: {val}")
    return "The plan for the scene:\n" + "\n".join(out) if out else ""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


# ---- writing it, part by part --------------------------------------------------------------------------------------
def _part_outline(plan: Plan, k: int, per: str, retry: bool) -> str:
    """A Yarn comment at the end of the prefill that tells the model what comes next. Local models follow an outline in
    their own text far better than an instruction several thousand tokens back (without it they skip the transition and
    list the next options straight away)."""
    part, n = plan.parts[k], len(plan.parts)
    first = "the opening" if k == 0 else "on from the last answer to the next subject"
    out = (f"// Part {k + 1} of {n}. First " if n > 1 else "// First ") + first + f", about {per} lines, mostly people talking."
    if part.options:
        out += " Then the options: " + _all_opts(plan, k) + "."
    if retry:
        out += " The talk comes first and is at least " + per.split("-")[0] + " lines long; no option before it."
    return out + "\n"


def set_scene_step(plan: Plan, k: int, written: list[str], step: int, steps: list[str]) -> None:
    """The task for one step of the talk before decision k. The scene so far stands in the model's own reply, which it
    then carries on."""
    part, last = plan.parts[k], step == len(steps) - 1
    lo, hi = (int(x) for x in _lines_per_part(plan.lines, len(plan.parts)).split("-"))
    plan.count = max(7, round((lo + hi) / 2 / len(steps)) - (step == 0) + (step == 1))
    hint = _hint(part)
    start = k == 0 and step == 0
    plan.task = "\n\n".join(x for x in [
        "# Task", f"{plan.title} is written a few lines at a time. The original of this part:\n{SW_part_text(part)}",
        _plan_text(plan, k),
        f"Now write only this: {steps[step]}",
        ("Work in what the Dev Notes say, in your own words, through what people say and do." if hint and start else ""),
        ("Open in the middle of the talk: the first line is somebody saying something, or a plain fact, and it is about the decision "
         f"that is coming ({_all_opts(plan, k)}). Not the light, the weather or the furniture; no private business first. By the third line the player knows who is in the room and "
         "what has to be settled; the first time a name comes up, so does the job (\"Dillon, from the Treasury\")." if start else
         "The last decision has been made and the scene moves on: a later hour, another room, somebody new. These lines are played "
         "whichever answer the player gave, so don't mention a particular one." if step == 0 else
         "Go straight on from the last line. Don't tell again what has been said."),
        (f"The decision that is due: {_all_opts(plan, k)}. Don't give the answer." if last
         else "Don't come to the decision yet: more talk follows."),
        style(plan), _brief(plan),
        numbered(plan.count, "somebody wants the answer to that decision, now." if last else "it leaves something for the next line to answer.")] if x)
    head = [l.strip() for l in plan.parts[0].lead if re.match(r"^\s*<<.*>>\s*$", l)] if k == 0 else []
    plan.prefill = f"title: {plan.title}\n---\n" + "\n".join(head + written) + ("\n" if head or written else "") + "1|"


def SW_part_text(part) -> str:
    import scene_writer as SW
    return SW.part_text(part)


def set_scene_place(plan: Plan, view: list[str], notes: list[str], options: list[str], case: dict | None, step: int, steps: int,
                    start: bool, wrong: list[str] = ()) -> None:
    """The task for one place in a scene with <<if>> blocks (scene_tree.py). view: what the player has read on the way here;
    notes: the developer notes to write out; options: the decision it leads to, if any; case: the condition it is under."""
    if N.on(plan):
        return N.set_place(plan, view, notes, options, case, start, wrong)
    beats = getattr(plan, "beats", None) or []
    away = absent(plan, case)
    names = lambda v: any(_named(v, who) for who in away)  # noqa: E731
    mine = next((v for key, v in beats if case and key in (f"CASE {case['n']}, STEP {step + 1}", f"CASE {case['n']}")), "") if case else ""
    rest = [(key, v) for key, v in beats if not key.startswith(("CASE", "AFTER", "STEP")) and not names(key + " " + v)]
    opening = next((v for key, v in beats if key.startswith(("STEP", "BEFORE CHOICE"))), "") if start or not case else ""
    say = re.sub(r"\s*Dev Note:\s*", " ", " ".join(notes)).strip()
    if away and (names(mine or opening) or not (mine or opening)):        # the plan has somebody there who can't be
        others = [k[6:] for k, _v in beats if k.startswith("WANTS ") and not _named(k, *away)]
        who = " and ".join(others[:3]) or plan.leader_name or "the people in the room"
        mine = (f"{who} talk about what it means that {' and '.join(away)} {'is' if len(away) == 1 else 'are'} gone, each with a use for it, and "
                "one of them has already done something about it." if case else f"{who} are already on the subject, and they don't agree about it.")
    import scene_tree as ST
    cases = ST.cases(plan.tree or []) if not case else []
    last = bool(options) and step == steps - 1
    lo, hi = (int(x) for x in _lines_per_part(plan.lines, 1).split("-"))
    plan.count = max(6, (lo + hi) // 2 // 3 - step) if options else 6
    plan.task = "\n\n".join(x for x in [
        "# Task", f"{plan.title} is written one place at a time.",
        ("The plan for the scene:\n" + "\n".join(f"{key}: {v}" for key, v in rest)) if rest else "",
        (f"This place is only played {case['cond']}. Write it as true, without explaining it."
         + "".join(f" {who} is dead, and everybody here has known it for weeks: they speak of {who} only in the past ('he would have'), and nobody "
                   f"calls, expects or quotes {who} as if alive." if who in dead_names(plan, case) else
                   f" {who} isn't there: they don't come in, telephone or speak." for who in away)
         + "".join(f" {who} is alive here and comes in now." for who in absent(plan, None) if case and step == 0 and not view_has(view, who) and who not in away))
        if case else ("These lines are played in every case, so nothing in them may depend on which of these is true: "
         + "; ".join(c["cond"] for c in cases) + "." + "".join(f" {who} isn't in the room yet: no line, no telephone call, no look from {who}. Nobody says whether {who} is alive or dead, sends for "
                                                                f"{who}, or tells what {who} did or said lately: they talk about the business itself."
                                                                for who in away)) if cases else "",
        ("The last try went wrong: these lines can't stand here (somebody is there who can't be, or it was said before). Write something else:\n" + "\n".join(f"- {l.strip()}" for l in wrong[:4])) if wrong else "",
        f"The designer's notes for this place (work them in, in your own words, through what people say and do): {say}" if say and step == 0 else "",
        f"What happens here: {mine or opening}" if mine or opening else "",
        "Now write this place" + (". Open in the middle of the talk: the first line is somebody saying something, or a plain fact about "
                                          "the business in hand. Not the light, the weather or the furniture. By the third line the player knows who is in the "
                                          "room and what has to be settled; the first time a name comes up, so does the job." if start and step == 0 else
                                          ", straight on from the last line. Don't tell again what has been said."),
        f"The decision that is due: {' | '.join(options)}. Don't give the answer." if last else
        "Don't come to the decision yet: more talk follows." if options else "",
        style(plan), _brief(plan),
        numbered(plan.count, "somebody wants the answer to that decision, now." if last else "it leaves something for the next line to answer." if options
                 else "it finishes what this place is about.")] if x)
    head = []
    for x in plan.tree or []:
        if x["t"] != "cmd":
            break
        head.append(x["s"].strip())
    plan.prefill = f"title: {plan.title}\n---\n" + "\n".join(head + view) + ("\n" if head or view else "") + "1|"


def _gone(plan: Plan, case: dict) -> list[str]:
    """Who a case takes off the stage (<<hide_portrait right>>): their names."""
    at = {}
    for x in plan.tree or []:
        m = re.match(r"\s*<<\s*show_portrait\s+(\w+)\s+(\w+)", x["s"]) if x["t"] == "cmd" else None
        if m:
            at[m.group(1)] = name_of_plan(plan, m.group(2))
    return list(dict.fromkeys([at[s] for s in case.get("gone", []) if s in at] + [name_of_plan(plan, a) for a in case.get("dead", [])]))


def absent(plan: Plan, case: dict | None) -> list[str]:
    """Who can't be there: in a case, whoever it hides or has killed; in lines played in every case, whoever may be dead."""
    if case:
        return _gone(plan, case)
    import scene_tree as ST
    return list(dict.fromkeys(name_of_plan(plan, a) for c in ST.cases(plan.tree or []) for a in c["dead"]))


def dead_names(plan: Plan, case: dict | None) -> list[str]:
    import scene_tree as ST
    return list(dict.fromkeys(name_of_plan(plan, a) for c in ([case] if case else ST.cases(plan.tree or [])) for a in c.get("dead", [])))


def slips(plan: Plan, line: str, case: dict | None) -> bool:
    """The line has somebody there who can't be, or speaks of a dead person as if alive."""
    dead = dead_names(plan, case)
    return any(is_there(line, who) or (who in dead and as_alive(line, who)) for who in absent(plan, case))


def as_alive(line: str, who: str) -> bool:
    parts = who.split()
    name = "(?:" + "|".join(re.escape(x) for x in dict.fromkeys([who, *([parts[0]] if len(parts) > 1 else []), NICK.get(parts[0].lower(), ""), parts[-1]]) if x) + ")"
    return bool(re.search(rf"\b(?:call|calls|calling|tell|tells|ask|asks|phone|get|send|sends|sending|keep|keeping|drop|dropping|dump|dumping|send for|sent for|talk to|talked to|spoke to|lunch with|dinner with|"
                          rf"waiting (?:for|on)) {name}\b", line, re.I)
                or re.search(rf"\b{name}(?:'s (?:not(?! coming| here| around)|on|in|at|out|off|here|still|been|got|going|coming|\w+ing)\b|(?:'ll| will| knows| wants| thinks| needs| says| talks| won't|"
                             rf" doesn't| can| can't| has| is (?!dead|gone|buried|not here|in the ground|under)\w+))", line))


NICK = {"john": "Jack", "richard": "Dick", "robert": "Bobby"}
DOES = (r"(?:said|says|asked|answered|sat|sits|stood|stands|looked|looks|leaned|nodded|walked|turned|watched|picked|put|set|pulled|pushed|came|comes|went|smiled|"
        r"laughed|shook|took|opened|closed|shrugged|sighed|stopped|reached|crossed|rose|waited|listened|drank|read|held|tapped|didn't|doesn't|hadn't|"
        r"(?:was|is|had been) (?:\w+ing|already|still|standing|in the (?:room|doorway|chair)|at the (?:door|desk|window|table)))")


def _named(text: str, *who: str) -> bool:
    return any(re.search(rf"\b{re.escape(w.split()[-1])}\b", text, re.I) for w in who)


def view_has(view: list[str], who: str) -> bool:
    return any(is_there(l, who) for l in view)


def is_there(line: str, who: str) -> bool:
    """The line has this person in the room: they speak, they do something, or somebody talks to them."""
    import scene_writer as SW
    s = line.strip()
    parts = who.split()
    last, first = re.escape(parts[-1]), re.escape(parts[0])
    nick = NICK.get(parts[0].lower(), "")
    m = SW.SPEAKER.match(s)
    if m:
        if m.group(2).strip().lower() in (who.lower(), parts[-1].lower()):
            return True
        call = "|".join(x for x in (first, nick, last) if x)
        return len(parts) > 1 and bool(re.search(rf"(?:^|[,.!?]\s+|, )(?:{call})(?=[,?!]|\.$|\.\s)", m.group(3), re.I) and
                                       re.search(r"\b(?:you|your|you're|you've|you'll|we)\b", m.group(3), re.I))
    return bool(re.search(rf"\b{last}(?:'s (?:hands?|eyes?|face|fingers?|voice|mouth|jaw|smile|head|shoulders)\b|\s+(?:\w+ly\s+)?{DOES}\b)", s))


def set_scene_leadin(plan: Plan, k: int, written: list[str]) -> None:
    """The task for the transition into question k on its own (no options in sight, so the model writes prose)."""
    part = plan.parts[k]
    per = _lines_per_part(plan.lines, len(plan.parts))
    hint = _hint(part)
    plan.task = "\n\n".join(x for x in [
        "# Task", f"Here is {plan.title} as written so far:\n" + "\n".join(written), _plan_text(plan, k),
        f"Write the next {per} lines. The last decision has been made, and the scene moves on: a later hour, another room, "
        f"someone new, a different subject. It leads up to a decision between: {_all_opts(plan, k)}."
        + (f" The designer's notes on it: {hint}" if hint else ""),
        "These lines are played whichever answer the player gave before, so don't mention a particular answer. Don't open the "
        "way the scene opened.",
        style(plan), _brief(plan),
        "Write only those lines: no options (->), no commands (<<...>>), no title. Then END on its own line."] if x)
    plan.prefill = ""


def set_scene_branch(plan: Plan, view: list[str], options: list[dict], i: int, effects: str, lines: str,
                     openings: list[str] | None = None, wrong: list[str] = ()) -> None:
    """The task for what happens right after option i is chosen: a short scene of its own."""
    if N.on(plan):
        return N.set_branch(plan, view, options, i, effects, lines, openings, wrong)
    chosen = options[i]["text"]
    lo, hi = (int(x) for x in lines.split("-"))
    plan.count = max(lo, min(hi, (lo + hi) // 2 + (0, 1, -1, 2)[i % 4]))         # not every answer the same length
    others = [o["text"] for j, o in enumerate(options) if j != i]
    who = plan.leader_name or "the leader"
    plan.task = "\n\n".join(x for x in [
        "# Task", f"Here is {plan.title} up to the decision:\n" + "\n".join(view), _plan_text(plan, after=chosen),
        f"The player chose: \"{chosen}\"" + (f" (and not: {'; '.join(others)})" if others else "") + ".",
        f"Write what happens right after. {who} says it or does it in their own way; the others answer as "
        "themselves, for their own reasons, and it goes somewhere: by the last line something has been done, agreed, refused "
        "or found out. Stay with these people. They don't discuss how voters, newspapers or factions will take it.",
        f"Behind the scenes this choice does the following (let it show in what happens; never as numbers or as a report): {effects}."
        if effects else "",
        ("The other answers open like this, so open differently:\n" + "\n".join(f"- {o}" for o in openings)) if openings else "",
        style(plan), _brief(plan),
        numbered(plan.count, "something has been done, agreed, refused or found out, and nobody sums it up.")] if x)
    plan.prefill = "1|"


def set_scene_part(plan: Plan, k: int, written: list[str], *, allow_new: bool = False, retry: bool = False,
                   after_leadin: bool = False, options_only: bool = False) -> None:
    """The task and prefill for part k of a scene written part by part (one part per question)."""
    if N.on(plan):
        return N.set_part(plan, k, written)
    import scene_writer as SW
    parts = plan.parts
    n = len(parts)
    asks = sum(1 for p in parts if p.options)
    per = _lines_per_part(plan.lines, n)
    part = parts[k]
    task = ["# Task", f"Write {plan.title} as a finished scene. " + (
        f"It asks {asks} questions, so it is written one part at a time. Now write part {k + 1} of {n}." if n > 1 else "Write it now."),
        f"The original of this part:\n{SW.part_text(part)}", _plan_text(plan, k)]
    new = _new_opts(plan, k)
    new_txt = " | ".join(o.text for o in new)
    if after_leadin:
        steps = ["1. The lead-up is already written: it is at the end of the scene so far. Continue straight with the options."]
    else:
        steps = [f"1. {'The opening' if k == 0 else 'On from the last answer'}, up to the decision, about {per} lines. "
                 "The Dev Notes say what it is about; the plan says what happens. Work everything the notes say into what people "
                 "say and do. Don't copy the notes' sentences."
                 + (f" The designer added {'a new answer' if len(new) == 1 else 'new answers'} ({new_txt}): let someone in the "
                    "room raise it or push for it." if new else "")]
    if part.options:
        if new:
            steps.append("2. The options, each on a line starting with \"-> \" (you may polish the words; under 90 characters): "
                         f"first the existing ones in the same order, then the new option{'s' if len(new) > 1 else ''}: {new_txt}. "
                         "All of them: " + _all_opts(plan, k) + ".")
        else:
            steps.append("2. The options, in the same order, each on a line starting with \"-> \" (you may polish the words; under "
                         "90 characters).")
        steps.append("3. Nothing under the options: what follows each answer is written separately." if options_only else
                     "3. Under each option, indented with one tab, one to three lines of what happens next.")
        steps.append("Don't write <<commands>>: flags and counters are added afterwards.")
    steps.append("This is the last part. Then write END on its own line." if k == n - 1 else
                 "Then write END on its own line and stop; the next part comes later.")
    task += ["Write, in this order:\n" + "\n".join(steps), style(plan), _brief(plan)]
    plan.task = "\n\n".join(x for x in task if x)
    head = []
    if k == 0:
        for l in part.lead:
            if not re.match(r"^\s*<<.*>>\s*$", l):
                break
            head.append(l.strip())
    plan.prefill = f"title: {plan.title}\n---\n" + "\n".join(written + head) + ("\n" if written or head else "")
    if after_leadin:
        plan.prefill += ("// Now the options, in this order" + ("" if options_only else
                                                                  ", each with one to three indented lines under it")
                         + ": " + _all_opts(plan, k) + ".\n")
    else:
        plan.prefill += _part_outline(plan, k, per, retry)


# ---- lines to write again ----------------------------------------------------------------------------------------------
def set_scene_proof(plan: Plan, lines: list[str]) -> None:
    """The task of finding the lines a reader would stumble over. lines: the scene, prose lines numbered."""
    beats = [f"{k}: {v}" for k, v in getattr(plan, "beats", None) or [] if k.startswith(("POV", "ROOM", "SITUATION", "WANTS", "STEP", "CASE", "BEFORE"))]
    plan.task = "\n\n".join(x for x in [
        f"# Task\nProofread the scene {plan.title}. A player reads it once, line by line, and knows only what is on the page. "
        "A line with -> is one of the player's options; what stands under it happens only if they pick it. What stands under an <<if>> only happens then.",
        "The plan it was written from:\n" + "\n".join(beats) if beats else "", "\n".join(lines),
        "Find the lines that would stop the player. Only these faults:\n"
        "- a word that doesn't exist, the wrong word, or a sentence that makes no sense\n"
        "- it contradicts an earlier line: who is in the room, who is alive, who holds which job, a number, the time, who did what\n"
        "- it answers something nobody said, or has a \"he\" or a name the player can't place\n"
        "- it goes against the notes above, or against the option it stands under\n"
        "- it tells again what was told before",
        "Write up to 12, the worst first, one a line: the number, a bar, and what is wrong in under 20 words, with the right thing if you know it. Example:\n"
        "14 | Dillon left in line 9; he can't answer here\nIf there are none, write NONE. Don't rewrite anything and don't judge the style.",
        "Then END on its own line."] if x)
    plan.prefill = ""


def set_scene_fixes(plan: Plan, items: list[tuple[int, str, str, str, str]]) -> None:
    """items: (number, the line before, the line, the line after, what is wrong with it)."""
    shown = "\n\n".join(f"LINE {n}\nbefore: {a or '(start)'}\nthe line: {l}\nafter: {b or '(end)'}\nproblem: {why}"
                        for n, a, l, b, why in items)
    plan.task = "\n\n".join([
        f"# Task\nThese lines of {plan.title} need another go. For each one, write a better line that fits between the line "
        "before and the line after and keeps the sense.", shown,
        "Answer with one line each: the number, a bar, and the new line, with the same speaker's name in front if somebody is "
        "talking. Example:\n" + ("4 | The Treasury agreed with her and asked for it to be done in a single day.\n" if N.on(plan) else
                                 "4 | Richard Nixon: He sent me a ham. What am I supposed to do with a ham?\n") +
        "If a line of narration is only stage business (a look, a silence, a gesture) and nothing is lost without it, write the "
        "number, a bar and CUT. For history that isn't true here, use what the problem says is true, or leave the subject out.",
        style(plan), "Write only the numbered lines, then END on its own line."])
    plan.prefill = ""


# ---- a first voice sheet ------------------------------------------------------------------------------------------------
def build_voice(ix: ProjectIndex, asset: str, title: str = "") -> Plan:
    """The prompt for a character's first voice sheet, from the game's own text about them."""
    key = ix.leader_by_asset.get(asset)
    ldr = ix.leaders.get(key or "")
    if not re.match(r"^\w+$", asset or ""):
        raise ValueError("no such character")
    name, iso = name_of(ix, asset), asset.split("_")[0]
    turn = G.scene_turn(ix, title) if title in ix.nodes else 1
    plan = Plan(kind="voice", system=SYSTEM, title=asset)
    S = plan.sections
    S.append((5, f"The world in {G.month(turn)}", G.world(turn)))
    S.append((6, f"The country in {G.month(turn)}", G.country(iso, turn) or (design_notes(ix, iso, 4000, turn) if ldr else "")))
    about = [person_line(ix, asset, turn)]
    for pid in (ix.leader_paths.get(key) or [])[:14] if key else []:
        p = ix.paths[pid]
        about.append(f"- in \"{p['name']}\": {p['description']}")
    S.append((9, f"What the game says about {name}", "\n".join(about)))
    notes = []
    for t, n in ix.nodes.items():
        if len(notes) >= 14:
            break
        text = ix.node_text(t) if n.get("file", "").split("/")[0] == (ix.countries.get(iso) or {}).get("tag", iso) else ""
        if asset in (text or ""):
            notes += [f"- {l.strip()}" for l in text.split("\n") if name.split()[-1] in l and "Dev Note:" in l][:3]
    S.append((7, "What the scene notes say", "\n".join(notes)[:4000]))
    models = [a for a in ("US_Johnson", "UK_Thatcher", "DE_Speer") if a != asset and G.voice(a)][:2]
    S.append((8, "Two finished voice sheets, for the format and how particular they are",
              "\n\n".join((G.read_file(f"voices/{a}.txt") or "").strip() for a in models)))
    plan.examples = models
    plan.used = [t for _p, t, x in S if x]
    plan.task = f"""# Task
Write the voice sheet of {name}: what makes a line theirs and nobody else's. For a real person, go by how they really spoke and behaved, as they would be in this world; for an invented one, by the notes above.
One line each, in this order: the name; ROLE 1961-01..: who they are; TALKS: (sentence habits, words, rhythm); PRESSED: (what they do with a hard question or bad news); PEOPLE: (what they call others, how they treat underlings and rivals); HEAT: (temper, humour, swearing); RETURNS TO: (two to four subjects they drag every talk back to); PUBLIC: (how they change in front of a crowd); INSIDE: (what they notice first, their petty preoccupations); NEVER: (what would be wrong for them); then LINES: and six sample lines, each starting with "- ", about concrete things in this world, all of different shape and one of them long.
Say what to do, plainly. No general statesman's talk, no slogans. Then write END on its own line."""
    plan.prefill = f"{name}\nROLE "
    return plan
