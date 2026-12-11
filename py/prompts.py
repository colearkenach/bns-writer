"""Builds the prompts for the four kinds of work: a scene (one Yarn node), paths, events and decisions.

Each prompt carries the country's design note, its stats and flags, the leader(s), what already
exists (the tree, events, wars), real examples from the game in the target format, and the
designer's brief. Sections are trimmed, lowest priority first, to fit the model's context.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import drafts as D
from project_index import ProjectIndex, split_nodes, turn_to_date

HERE = Path(__file__).resolve().parent

# The designer's standing rule on endings, condensed from Docs/Style/Style_Guide.md in the game's repo (keep it in step
# with that file). The long form goes into the system prompt; the short form goes into the rules next to each scene
# task, because local models follow an instruction near the end of the prompt far better than one at the top.
ENDINGS = """Endings (the designer's standing rule):
- End a paragraph, a description or a line of narration when the information ends. The last sentence gives the player something they would otherwise miss: who is involved, what is at stake, what it costs, what happens next. If the player would not miss the last sentence, leave it out.
- No artificial dramatic endings: no short punchy closer after longer sentences, no one-line declaration meant to sound profound, no ominous or wry last word, no clever twist. Not every text needs a hook.
- Don't swap one closing device for another. Never end on someone watching, waiting or listening; on nobody asking, knowing or saying; on "X calls it Y"; on a "Now he has to..." reversal; on "There is no X"; on "So does X" or "Nor does X"; on "X wants A; Y does not"; on a rhetorical question, a dash twist or a trailing ellipsis.
- Vary sentence length and paragraph shape. Three sentences of equal weight are fine.
- Before: "Men who ran camps and Gaue for twenty years have started meeting in a hunting lodge in the Schorfheide. They have the SS's guns and nothing left to lose."
  After: "Men who ran camps and Gaue for twenty years have started meeting in a hunting lodge in the Schorfheide. Several of them still command SS units."
- Before: "The Yasuda empire has fallen, and the markets with it. The Diet has kept the Emperor's cabinet. Now it must govern the wreckage."
  After: "The Yasuda empire has fallen, and the markets with it. The Diet has kept the Emperor's cabinet in office."
- No real-world history: never say what happened to a person or event in our real history ("Real life: hanged 1946", "in our history he..."). The game has its own history. Events from before the point of divergence are part of it and can be mentioned as such ("Eva Peron died in 1952")."""

ENDINGS_SHORT = ("- End each line when its information ends. No punchline, ominous one-liner, rhetorical question or "
                 "trailing ellipsis to close a beat, and no closer about someone watching, waiting or listening, or "
                 "about nobody saying, asking or moving. End the scene on what happens, said plainly.")

SYSTEM = """You are a senior narrative designer and writer on Blood and Soil, a grand-strategy game in the spirit of The New Order: Last Days of Europe. The Axis won the Second World War. The game runs from January 1961 (turn 1, one turn per month) to December 1972. The player leads one country through a leader's path tree (focus tree), decisions, events and short visual-novel scenes written in Yarn Spinner.

House style:
- Sober, literary and specific: the real names, places, institutions and dates of this alternate world. Concrete detail over adjectives. No purple prose, no modern idiom, no jokes (unless the content is marked pulp).
- Dark subject matter is treated with gravity. Atrocities, collaboration, racism and repression are named plainly for what they are, never glorified and never gratuitous. Villains are convincing in their own voice; the narration never endorses them.
- Period slurs are written as --censored-- (never in brackets or braces).
- Stay consistent with the design notes. Where something is undecided, choose the most plausible option.
- Output only what is asked for, in the exact format given. No preamble, no commentary, no markdown fences.

""" + ENDINGS

FORMAT_PATH = """Format of a path (one block per path; keep the field names exactly):
## PATH <id>                     new id, starting with the leader's prefix, e.g. TR_Inonu_Railways
Leader: <leader asset>           e.g. TR/TR_Inonu
Name: <title shown in the tree>  a few words
Position: <column>, <row>        a free cell; rows go down the tree, a path sits below what it needs
Available: <YYYY-MM>             earliest date it can be taken (1961-01 .. 1972-12)
Deadline: <YYYY-MM>, bypass      optional: after this date it is skipped (bypass) or lost (fail)
Needs: <path id>                 one line per prerequisite; "Needs: A or B" means either one
Excludes: <path id>              optional: mutually exclusive paths
If: <condition>                  optional, one per line (see the conditions below)
Description: <1-3 sentences shown in game: the situation and what is at stake; end on a fact, not a closing flourish>
Note: <design note for the developer: what it sets, what it feeds, what it is modelled on>
Scene:
<the Yarn body of the path's scene, as in the examples: portraits, Dev Note lines that set out the situation, then 2-3 options (->) with the commands they cause, indented with a tab>"""

FORMAT_EVENT = """Format of an event (one block per event; keep the field names exactly):
## EVENT <id>                    new id, starting with the country ISO, e.g. TR_RailStrike
Country: <ISO>                   the country whose player sees it
Super: no                        yes = a full-screen world event (with Quote / Quote by)
Fires: once                      once | repeatable, every 6 turns | when triggered
From: <YYYY-MM>                  optional earliest date
Until: <YYYY-MM>                 optional last date
Chance: <1-100>%                 optional chance per turn once the requirements hold
Headline: yes                    optional world news: the player sees a one-line headline when another country gets it
Requires: <condition>           one per line; all must hold (e.g. exists TR, leader TR TR/TR_Inonu)
Title: <headline>
Text: <the event text, 2-5 sentences; end on what the player needs for the choice, not a dramatic closer>
Quote: <optional, super events>
Quote by: <who said it>
Option: <what the player answers>
  <effect>                       one per line under the option
  60%: <what happened> => <effect>; <effect>     optional random outcomes (weights add up to 100)
Option: <another answer>
  AI weight: 2                   optional: how much the AI favours this option"""

FORMAT_DECISION = """Format of a decision (one block per decision; keep the field names exactly):
## DECISION <id>                 new id, starting with the country ISO, e.g. TR_RailBonds
Country: <ISO>
Leader: <leader asset or any>    e.g. TR/TR_Inonu, or any
Category: <heading in the decisions list>
Title: <title>
Text: <1-2 sentences>
Repeat: every 6 turns            or: no
If: <condition>                  optional, one per line, before the approaches
Approach: <name of one way to do it>
  Text: <one sentence>
  Cost: <COUNTER> <amount>       optional, paid when chosen
  Per turn: <COUNTER> <amount>   optional upkeep while it runs
  Takes: <turns>                 optional
  If: <condition>                optional
  On start: <effect>; <effect>   optional
  On done: <effect>; <effect>
  70%: <what happened> => <effect>; <effect>     optional random outcomes when done
Approach: <another way>
  ..."""

VOCAB = """Conditions (one per line; combine with "and" / "or" and parentheses):
  flag KEY | not flag KEY | KEY >= 3 | KEY <= -2 | fired EVENT | not fired EVENT | turns since EVENT >= 6
  path done PATH | decision done DECISION | leader ISO LEADER | not leader ISO LEADER | exists ISO | gone ISO
  war active WAR | war over WAR | war won WAR side 0 | white peace WAR | at war ISO | not at war ISO
  member ISO FACTIONTAG | not member ISO FACTIONTAG | playing ISO | not playing ISO | chance 40% | from 1964-01 | pulp | not pulp
  won election ELECTION_ID LEADER | not won election ELECTION_ID LEADER
Effects (one per line, or several joined with ";"):
  set flag KEY | clear flag KEY | add KEY 2 | add KEY -1 | set KEY 0 | trigger EVENT | trigger EVENT show | war progress WAR SIDE 5 | declare war WAR
  end war WAR SIDE | leader ISO LEADER | join faction TAG ISO | join faction TAG ISO as partner | leave faction ISO | scene NODE
  unify country ISO NAMES (ISO has unified a whole country and takes its name, e.g. unify country RA Russia)
  if CONDITION => effect; effect
Only use stats, flags, events, wars, leaders and factions that exist (listed above) or that your own drafts create.
New flags are fine; name them with the leader's or country's prefix. Don't invent new stats."""

SCENE_RULES = """Rules for the rewrite:
1. Keep every command line (<<...>>) exactly as written, in the same place: the same commands before the options, under each option, and inside each <<if>>.
2. Keep every option (->) in the same order, with the same commands under it. You may polish an option's text, keeping its meaning, under 90 characters.
3. Replace the Dev Note lines with the scene itself: narration and dialogue that cover everything the notes say. A "Writer's note" tells you something to respect; don't print it. Don't invent history the notes and design note don't support (no new dates, reforms, crises or past events); invent only small concrete detail: a room, the weather, an aide, a gesture.
4. Narration: plain lines in the PAST tense throughout ("He read the petition", never "He reads"), third person. One to three sentences per line, because each line is one text box. No blank lines.
5. Dialogue: "Full Name: what they say". Use the exact names given below for leaders. Minor characters (aides, generals, journalists) may speak too, with their real name or a short title.
6. Under each option, after its commands and indented the same way, you may add one to four lines showing the immediate result.
7. Never put { } [ ] # or // in a line of text. Never put a colon in narration: Yarn reads the text before a colon as a speaker's name. Use a dash instead.
8. Only use <<show_portrait left|right ASSET>> with the portrait assets listed below; the commands already in the node are usually enough.
9. Write the whole node: start with the title line, then ---, and end with === on its own line.
10. Endings: end each line when its information ends. No punchline, ominous one-liner, rhetorical question or trailing ellipsis to close a beat, and no closer about someone watching, waiting or listening, or about nobody saying, asking or moving. End the scene on what happens, said plainly."""


@dataclass
class Plan:
    kind: str
    system: str
    sections: list = field(default_factory=list)      # (priority, title, text); lower priority = trimmed first
    task: str = ""
    prefill: str = ""
    title: str = ""                                    # scene: node title
    used: list = field(default_factory=list)
    trimmed: list = field(default_factory=list)
    examples: list = field(default_factory=list)

    @property
    def user(self) -> str:
        parts = [f"# {t}\n{x.strip()}" for _p, t, x in self.sections if x and x.strip()]
        parts.append(self.task.strip())
        return "\n\n".join(parts)

    def messages(self) -> list[dict]:
        msgs = [{"role": "system", "content": self.system}, {"role": "user", "content": self.user}]
        if self.prefill:
            msgs.append({"role": "assistant", "content": self.prefill})
        return msgs

    def fit(self, budget_tokens: int, count) -> None:
        """Trims sections (lowest priority first) until the prompt fits."""
        for _ in range(40):
            total = count(self.system + self.user + self.prefill)
            if total <= budget_tokens:
                return
            cands = [s for s in self.sections if s[2] and len(s[2]) > 400]
            if not cands:
                return
            low = min(cands, key=lambda s: s[0])
            idx = self.sections.index(low)
            p, t, x = low
            over = total - budget_tokens
            cut = max(len(x) // 3, int(over * 3.6) + 200)
            if cut >= len(x) - 300 or p <= 1:
                self.sections[idx] = (p, t, "")
                self.trimmed.append(f"dropped {t}")
            else:
                keep = x[:len(x) - cut].rsplit("\n", 1)[0]
                self.sections[idx] = (p + 0.5, t, keep + "\n[...]")
                self.trimmed.append(f"shortened {t}")


# ---- context pieces --------------------------------------------------------------------------
def country_header(ix: ProjectIndex, iso: str) -> str:
    c = ix.countries.get(iso) or ix.countries.get(iso.split("_")[0]) or {"name": iso, "tag": iso}
    start = ix.leaders.get(c.get("starting_leader") or "", {}).get("name", "")
    return f"{c['name']} (ISO {iso}, Yarn folder {c.get('tag', iso)})" + (f", starting leader {start}" if start else "")


def design_notes(ix: ProjectIndex, iso: str, limit: int = 16000) -> str:
    chunks = ix.country_docs(iso)
    text = "\n\n".join(t for _title, t in chunks)
    # Tables of file paths are noise for the model.
    text = re.sub(r"(?m)^\| (Data|Scenes) \|.*\n", "", text)
    return text[:limit]


def stats_text(ix: ProjectIndex, iso: str, leader: str | None = None) -> str:
    vs = ix.country_variables(iso.split("_")[0])
    lines, flags = [], []
    for v in vs:
        if v["type"] == "counter":
            lines.append(f"- {v['key']} \"{v['label']}\" ({v['min']}..{v['max']}, starts {v['default']}"
                         f"{', shown' if v['shown'] else ', hidden'}): {v['description'][:220]}")
        else:
            flags.append(v["key"])
    out = "Counters (use with add KEY N / <<add_counter KEY N>>, and in conditions):\n" + "\n".join(lines[:40])
    if flags:
        if leader:
            prefix = leader.split("/")[-1] + "_"
            mine = [f for f in flags if f.startswith(prefix)]
            other = [f for f in flags if not f.startswith(prefix)]
            flags = mine + other
        out += "\nFlags already used (set by scenes or events): " + ", ".join(flags[:120])
    return out


def leader_text(ix: ProjectIndex, key: str) -> str:
    ldr = ix.leaders.get(key)
    if not ldr:
        return key
    bits = [f"{ldr['name']} (asset {key}, portrait {ldr['asset']})"]
    if ldr["ideology"]:
        bits.append(ldr["ideology"])
    out = ", ".join(bits)
    if ldr["description"]:
        out += f": {ldr['description']}"
    return out


def leaders_text(ix: ProjectIndex, iso: str) -> str:
    out = []
    for key in ix.country_leaders(iso.split("_")[0]):
        n = len(ix.leader_paths.get(key, []))
        out.append(f"- {leader_text(ix, key)}" + (f" [{n} paths]" if n else ""))
    return "\n".join(out[:30])


def events_text(ix: ProjectIndex, iso: str, limit: int = 60) -> str:
    evs = ix.country_events(iso.split("_")[0])
    out = []
    for e in evs[:limit]:
        when = turn_to_date(e["first"]) if e["first"] > 1 else "any time"
        mode = "" if e["mode"] == "once" else f", {e['mode']}"
        out.append(f"- {e['id']} ({when}{mode}{', super' if e['super'] else ''}) \"{e['title']}\"")
    return "\n".join(out)


def wars_text(ix: ProjectIndex, iso: str) -> str:
    out = []
    for w in ix.country_wars(iso.split("_")[0])[:20]:
        sides = " vs ".join(f"side {i}: {s['name']} ({', '.join(s['countries'])})" for i, s in enumerate(w["sides"]))
        out.append(f"- {w['id']} \"{w['name']}\": {sides}")
    return "\n".join(out)


def decisions_text(ix: ProjectIndex, iso: str) -> str:
    return "\n".join(f"- {d['id']} \"{d['title']}\" ({d['category']}; {d['leader'] or 'any leader'})"
                     for d in ix.country_decisions(iso.split("_")[0]))


def factions_text(ix: ProjectIndex) -> str:
    return ", ".join(f"{tag} ({name})" for tag, name in sorted(ix.factions.items()))


# ---- scene ------------------------------------------------------------------------------------------
def scene_examples(ix: ProjectIndex, cfg: dict, exclude: str) -> list[tuple[str, str]]:
    out = []
    for ex in cfg.get("scene_examples") or ["examples/scene_example.yarn"]:
        p = Path(ex) if Path(ex).is_absolute() else HERE / ex
        text = None
        if p.suffix == ".yarn" and p.exists():
            text = p.read_text(encoding="utf-8-sig")
            text = "\n".join(l for l in text.splitlines() if not l.startswith("//")).strip()
        elif ex in ix.nodes:
            text = ix.node_text(ex)
        if not text:
            continue
        nodes = split_nodes(text)
        if nodes and nodes[0]["title"] == exclude:
            continue
        out.append((nodes[0]["title"] if nodes else ex, text))
    return out


def scene_portraits(ix: ProjectIndex, node_text: str, iso: str) -> list[str]:
    names = set(re.findall(r"<<show_portrait\s+\w+\s+(\w+)>>", node_text))
    for key in ix.country_leaders(iso.split("_")[0]):
        names.add(ix.leaders[key]["asset"])
    return sorted(names)


def build_scene(ix: ProjectIndex, cfg: dict, title: str, brief: str = "", lines: str = "30-50",
                current: str | None = None, allow_new: bool = False) -> Plan:
    node = current if current is not None else ix.node_text(title)
    if node is None:
        raise ValueError(f"no node {title} in the project")
    meta = ix.nodes.get(title) or {}
    rel = meta.get("file", "")
    tag = rel.split("/")[0] if rel else ""
    iso = ix.tag_to_iso.get(tag, tag)
    path = ix.paths.get(title) or next((p for p in ix.paths.values() if p["scene"] == title), None)
    leader = ix.path_leader.get(path["id"]) if path else None
    plan = Plan(kind="scene", system=SYSTEM, title=title)
    S = plan.sections
    S.append((3, f"Country: {country_header(ix, iso)}", design_notes(ix, iso, 14000)))
    header = ix.file_header_comments(rel)
    if header:
        S.append((6, f"Notes at the top of {rel}", header))
    # Who appears
    portraits = scene_portraits(ix, node, iso)
    who = []
    for asset in sorted(set(re.findall(r"<<show_portrait\s+\w+\s+(\w+)>>", node))):
        key = ix.leader_by_asset.get(asset)
        if key:
            who.append(f"- {leader_text(ix, key)}")
    if leader and not any(ix.leaders[leader]["asset"] in w for w in who):
        who.insert(0, f"- {leader_text(ix, leader)}")
    S.append((8, "Characters in this scene (speak with these exact names)", "\n".join(who) or "(no portraits)"))
    S.append((2, "Other leaders of the country", leaders_text(ix, iso)))
    if path:
        info = [f"{path['id']} \"{path['name']}\", available {turn_to_date(path['turn'])}"]
        if path["needs"]:
            info.append("needs " + " + ".join(" or ".join(g) for g in path["needs"]))
        txt = "; ".join(info) + f"\nDescription: {path['description']}"
        if path["notes"]:
            txt += f"\nDesign note: {path['notes']}"
        S.append((9, "The path this scene belongs to", txt))
        # Continuity: the scenes of the paths it needs
        prev = []
        for g in path["needs"][:2]:
            for pid in g[:1]:
                p2 = ix.paths.get(pid)
                t2 = ix.node_text(p2["scene"]) if p2 else None
                if t2:
                    prev.append(t2)
        if prev:
            S.append((4, "Earlier scenes in this leader's story (for continuity)", "\n\n".join(prev)[:5000]))
    S.append((5, "Stats and flags", stats_text(ix, iso, leader)))
    exs = scene_examples(ix, cfg, title)
    if exs:
        S.append((7, "Style example: a finished scene from this game (match its manner, not its content)",
                  "\n\n".join(t for _n, t in exs[:2])))
        plan.examples = [n for n, _t in exs[:2]]
    S.append((10, "The node to write (the whole original, for reference)", node))
    plan.used = [t for _p, t, x in S if x]
    plan.portraits = portraits
    plan.iso = iso
    plan.prefix = (ix.leaders[leader]["asset"] + "_") if leader and leader in ix.leaders else (iso.split("_")[0] + "_")
    plan.leader_name = ix.leaders[leader]["name"] if leader and leader in ix.leaders else ""
    import scene_writer as SW
    np = SW.node_parts(node)
    plan.parts = np[1] if np and np[2] else None
    plan.brief = brief
    plan.lines = lines
    if plan.parts:
        set_scene_part(plan, 0, [], allow_new=allow_new)
        return plan
    task = [f"# Task\nWrite {title} as a finished scene, about {lines} lines long.", SCENE_RULES,
            "Portrait assets you may use: " + ", ".join(portraits)]
    if brief.strip():
        task.append(f"The designer's brief (follow it): {brief.strip()}")
    plan.task = "\n\n".join(task)
    plan.prefill = f"title: {title}\n---\n"
    return plan


PART_STYLE = """Style:
- Narration in the PAST tense, third person, one or two sentences per line (each line is one text box). No blank lines.
- Dialogue as "Full Name: what they say", with the exact names listed under Characters. Others may speak with a real
  name or a short title.
- Concrete and restrained. Don't repeat a phrase or a sentence pattern; don't pile up "and ... and ... and".
- Don't invent history the notes don't support (no new appointments, dates, crises or past events); invent only small
  detail: a room, the weather, an aide, a gesture.
- Never put { } [ ] # or // in a line, and no colon in narration (Yarn reads the text before a colon as a speaker's
  name; use a dash).
""" + ENDINGS_SHORT


def _lines_per_part(lines: str, n: int) -> str:
    m = re.match(r"(\d+)\s*-\s*(\d+)", lines or "")
    lo, hi = (int(m.group(1)), int(m.group(2))) if m else (30, 50)
    lo, hi = max(6, lo // max(1, n)), max(10, hi // max(1, n))
    return f"{lo}-{hi}"


def _new_opts(plan: Plan, k: int) -> list:
    return (getattr(plan, "new_options", None) or {}).get(k, [])


def _all_opts(plan: Plan, k: int) -> str:
    return " | ".join([o.text for o in plan.parts[k].options] + [o.text for o in _new_opts(plan, k)])


def set_option_planner(plan: Plan, parts: list, counters: list[str], *, force: bool = False,
                       wanted: int | None = None) -> None:
    """The task for planning the new options the brief asks for, before the scene is written (one line per option:
    'Q1 | text | KEY +N, KEY -N')."""
    import scene_writer as SW
    qs, q = [], 0
    for p in parts:
        if not p.options:
            continue
        q += 1
        qs.append(f"Question {q}:\n" + "\n".join(f"  -> {o.text}   [{SW.option_summary(o)}]" for o in p.options))
    seen = [m.group(1) for p in parts for o in p.options for l in o.body
            for m in [re.match(r"\s*<<\s*add_counter\s+(\w+)", l)] if m]
    a, b = list(dict.fromkeys(seen + counters + ["SOME_COUNTER", "OTHER_COUNTER"]))[:2]
    plan.task = "\n\n".join(x for x in [
        "# Task",
        f"{plan.title} is about to be rewritten. First, plan the NEW options the designer's brief asks for. The existing "
        "options stay exactly as they are; the new ones are added after them.",
        f"The {'questions' if q > 1 else 'question'} the scene asks, with the existing options and what each does:\n"
        + "\n\n".join(qs),
        f"The designer's brief: {plan.brief.strip()}",
        "Write one line per new option:\nQ<question number> | <the option as the player sees it, under 90 characters, in "
        "the voice of the existing options> | <its effects>",
        "Effects: one to three of the Counters listed above, as KEY +N or KEY -N, separated by commas, on the same scale as "
        "the existing options' amounts. Make the option what the brief asks for: an extreme or harsh option has big "
        "swings and real costs, not only gains. Its flag is added automatically.",
        f"Example of the format: Q1 | Have the ringleaders arrested tonight | {a} +8, {b} -5",
        (f"The brief asks for {'one new option: write exactly one line' if wanted == 1 else f'{wanted} new options: write exactly {wanted} lines'}. "
         if wanted else "Write only the options the brief asks for (if it asks for one option, write one line). ") + (
            "" if force else "If the brief doesn't ask for any new option, write NONE. ") + "Then write END.",
    ] if x)
    plan.prefill = "Q" if force else ""


def _part_outline(plan: Plan, k: int, per: str, retry: bool) -> str:
    """A Yarn comment at the end of the prefill that tells the model what comes next. Local models follow an outline in
    their own text far better than an instruction several thousand tokens back (without it they skip the transition
    and list the next options straight away)."""
    part = plan.parts[k]
    n = len(plan.parts)
    hint = next((re.sub(r"^\s*Dev Note:\s*", "", l).strip() for l in part.lead
                 if l.strip().startswith("Dev Note:") and "another choice follows" not in l.lower()), "")
    hint = (hint[:160] + "...") if len(hint) > 160 else hint
    first = "the opening" if k == 0 else "a transition from the last answer to the next subject"
    out = (f"// Part {k + 1} of {n}. First " if n > 1 else "// First ") + first + (f" ({hint})" if hint else "") + \
        f": narration and dialogue, about {per} lines."
    if part.options:
        out += " Then the options: " + _all_opts(plan, k) + "."
    if retry:
        out += " The transition comes first and is at least " + per.split("-")[0] + " lines long; no option before it."
    return out + "\n"


def set_scene_leadin(plan: Plan, k: int, written: list[str]) -> None:
    """The task for the transition into question k on its own (no options in sight, so the model writes prose)."""
    part = plan.parts[k]
    n = len(plan.parts)
    per = _lines_per_part(plan.lines, n)
    hint = next((re.sub(r"^\s*Dev Note:\s*", "", l).strip() for l in part.lead
                 if l.strip().startswith("Dev Note:") and "another choice follows" not in l.lower()), "")
    opts = _all_opts(plan, k)
    plan.task = "\n\n".join(x for x in [
        "# Task",
        f"Here is {plan.title} as written so far:\n" + "\n".join(written),
        f"Write the next lines: the transition from the last answer to the next question, about {per} lines of narration "
        f"and dialogue. Move the scene on (a new subject, a later hour, another room) and lead up to the decision whose "
        f"answers will be: {opts}." + (f" What the designer's notes say about it: {hint}" if hint else ""),
        "These lines are played whichever answer the player gave to the last question, so don't assume or mention a "
        "particular answer; pick the scene up after the decision has been made.",
        "Write only those lines: no options (->), no commands (<<...>>), no title. Then write END on its own line.",
        PART_STYLE,
        f"The designer's brief: {plan.brief.strip()}" if plan.brief.strip() else "",
    ] if x)
    plan.prefill = ""


def set_scene_branch(plan: Plan, view: list[str], options: list[dict], i: int, effects: str, lines: str) -> None:
    """The task for what happens right after option i is chosen: a short scene of its own, with the others reacting."""
    chosen = options[i]["text"]
    others = [o["text"] for j, o in enumerate(options) if j != i]
    who = getattr(plan, "leader_name", "") or "the leader"
    plan.task = "\n\n".join(x for x in [
        "# Task",
        f"Here is {plan.title} so far, up to a decision:\n" + "\n".join(view),
        f"The player chose: \"{chosen}\"" + (f" (instead of: {'; '.join(others)})" if others else "") + ".",
        f"What this choice does in the game: {effects}.",
        f"Write what happens right after this choice, about {lines} lines. The others in the room react in character to "
        f"THIS choice: they argue, push back, warn, bargain, approve grudgingly or press for more, and {who} answers. Show "
        "what the choice means and what it costs, in story terms (the effects above, never as numbers): who is pleased, who "
        "is not, and why. Mostly dialogue, with a little narration. End on the immediate consequence, stated plainly "
        "(not a punchline or an ominous last line), so the scene can move on.",
        "Write only those lines: no options (->), no commands (<<...>>), no title. Then write END on its own line.",
        PART_STYLE,
        f"The designer's brief: {plan.brief.strip()}" if plan.brief.strip() else "",
    ] if x)
    plan.prefill = ""


def set_scene_part(plan: Plan, k: int, written: list[str], *, allow_new: bool = False, retry: bool = False,
                   after_leadin: bool = False, options_only: bool = False) -> None:
    """The task and prefill for part k of a scene written part by part (one part per question)."""
    import scene_writer as SW
    parts = plan.parts
    n = len(parts)
    asks = sum(1 for p in parts if p.options)
    per = _lines_per_part(plan.lines, n)
    part = parts[k]
    lead_word = "The opening" if k == 0 else "A transition from the last answer"
    task = [
        "# Task",
        f"Write {plan.title} as a finished scene. " + (
            f"It asks {asks} questions, so it is written one part at a time, continuing the scene as it stands. "
            f"Now write part {k + 1} of {n}." if n > 1 else "Write it now."),
        f"The original of this part (rewrite it; don't copy the Dev Note lines):\n{SW.part_text(part)}",
    ]
    new = _new_opts(plan, k)
    new_txt = " | ".join(o.text for o in new)
    if after_leadin:
        steps = ["1. The transition is already written: it is at the end of the scene so far. Continue straight with the "
                 "options."]
    else:
        steps = [f"1. {lead_word} and the lead-up" + (" to the question" if part.options else "") +
                 f": narration and dialogue covering what the Dev Notes above say, about {per} lines." +
                 ("" if k == 0 else " Move the scene on (a new subject, a later hour, another room) rather than going back "
                                    "over the last part.") +
                 (f" The designer added {'a new answer' if len(new) == 1 else 'new answers'} ({new_txt}): let someone "
                  "in the room raise it or push for it, so it is plainly on the table." if new else "")]
    if part.options:
        if new:
            steps.append("2. The options, each on a line starting with \"-> \" (you may polish the wording; under 90 "
                         "characters): first the existing ones in the same order, then the new option"
                         f"{'s' if len(new) > 1 else ''} the designer asked for: {new_txt}. All of them: "
                         + _all_opts(plan, k) + ".")
        else:
            steps.append("2. The options, in the same order, each on a line starting with \"-> \" (you may polish the "
                         "wording; under 90 characters).")
        if options_only:
            steps.append("3. Nothing under the options: what follows each answer is written separately.")
        else:
            steps.append("3. Under each option, indented with one tab, one to three lines showing the immediate result.")
        steps.append("Don't write <<commands>> under the options: their flags and counters are added afterwards.")
    if k == n - 1:
        steps.append("This is the last part: end the scene after the last option's lines. Then write END on its own line.")
    else:
        steps.append("Then write END on its own line and stop; the next part comes later.")
    task.append("Write, in this order:\n" + "\n".join(steps))
    task.append(PART_STYLE)
    if plan.brief.strip():
        task.append(f"The designer's brief (follow it): {plan.brief.strip()}")
    plan.task = "\n\n".join(task)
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
    elif n > 1 or retry or new:
        plan.prefill += _part_outline(plan, k, per, retry)


# ---- paths, events, decisions -------------------------------------------------------------------
def _example_paths(ix: ProjectIndex, leader: str, n: int = 2) -> list[str]:
    tree = ix.leader_tree(leader)
    with_scene = [p for p in tree if ix.nodes.get(p["scene"]) and "->" in (ix.node_text(p["scene"]) or "")]
    pick = with_scene[1:1 + n] if len(with_scene) > n else with_scene[:n]
    if not pick:
        iso = ix.iso_of_leader(leader).split("_")[0]
        others = [k for k in ix.country_leaders(iso) if ix.leader_tree(k)] or ["TR/TR_Inonu"]
        tree = ix.leader_tree(others[0])
        pick = [p for p in tree if ix.nodes.get(p["scene"])][1:1 + n]
        leader = others[0]
    return [D.path_to_text(p, ix, scene=True, leader=ix.path_leader.get(p["id"], leader)) for p in pick]


def build_paths(ix: ProjectIndex, cfg: dict, leader: str, brief: str, count: int = 3) -> Plan:
    if leader not in ix.leaders:
        raise ValueError(f"no leader {leader}")
    iso = ix.iso_of_leader(leader)
    asset = leader.split("/")[-1]
    plan = Plan(kind="paths", system=SYSTEM)
    S = plan.sections
    S.append((3, f"Country: {country_header(ix, iso)}", design_notes(ix, iso)))
    S.append((6, "The leader", leader_text(ix, leader)))
    S.append((2, "Other leaders of the country", leaders_text(ix, iso)))
    S.append((7, "Stats and flags", stats_text(ix, iso, leader)))
    tree = D.tree_summary(ix, leader)
    used = sorted({(p["x"], p["y"]) for p in ix.leader_tree(leader)})
    S.append((9, f"{ix.leaders[leader]['name']}'s current tree: id (column, row) available \"Name\"; needs",
              tree or "(no paths yet: start at row 0)"))
    S.append((4, "Events about this country (ids you may trigger or require)", events_text(ix, iso)))
    S.append((4, "Wars this country is in", wars_text(ix, iso)))
    S.append((1, "Factions (tags)", factions_text(ix)))
    exs = _example_paths(ix, leader)
    S.append((8, "Examples: existing paths in this format", "\n\n".join(exs)))
    S.append((10, "Format", FORMAT_PATH + "\n\n" + VOCAB))
    free = ""
    if used:
        cols = sorted({x for x, _y in used})
        free = (f"Cells already taken (column, row): {', '.join(f'{x},{y}' for x, y in used)}. "
                f"Columns in use: {cols[0]} to {cols[-1]}; you may add a new column ({cols[-1] + 1}) for a new branch.")
    plan.task = "\n".join([
        "# Task",
        f"Draft {count} new path(s) for {ix.leaders[leader]['name']}'s tree ({leader}).",
        f"The designer's brief: {brief.strip() or 'continue the tree where it is thinnest, in keeping with the design notes.'}",
        f"- New ids starting with {asset}_ that are not in the tree above.",
        "- Connect them to the tree with Needs (existing ids or ones you draft); dates later than what they need.",
        f"- {free}" if free else "- Start at row 0.",
        "- Each path gets a Scene like the examples: <<show_portrait left " + asset + ">>, <<hide_portrait right>> "
        "(or another leader on the right), Dev Note lines that set out the situation and what's at stake, then two or "
        "three options (or as many, and as harsh, as the brief asks for). Each option sets a flag or moves the country's "
        "counters with <<set_flag KEY>> / <<add_counter KEY N>>.",
        f"- New flags start with {asset}_. Use the existing counters; amounts are small (1 to 2, sometimes 3).",
        "- Write the Note for the developer: what each option's flag is for, and anything that should hook into events later.",
        "Output only the ## PATH blocks.",
    ])
    plan.prefill = f"## PATH {asset}_"
    plan.examples = [e.split("\n", 1)[0] for e in exs]
    plan.used = [t for _p, t, x in S if x]
    return plan


def build_events(ix: ProjectIndex, cfg: dict, iso: str, brief: str, count: int = 2) -> Plan:
    if iso not in ix.isos:
        raise ValueError(f"unknown country {iso}")
    plan = Plan(kind="events", system=SYSTEM)
    S = plan.sections
    S.append((3, f"Country: {country_header(ix, iso)}", design_notes(ix, iso)))
    S.append((6, "Leaders (use the asset in conditions and effects)", leaders_text(ix, iso)))
    S.append((7, "Stats and flags", stats_text(ix, iso)))
    S.append((8, "Events that already exist for this country", events_text(ix, iso, 80)))
    S.append((5, "Wars this country is in", wars_text(ix, iso)))
    S.append((2, "Decisions", decisions_text(ix, iso)))
    S.append((1, "Factions (tags)", factions_text(ix)))
    evs = [e for e in ix.country_events(iso.split("_")[0]) if e["options"] and e["text"]]
    pick = [e for e in evs if not e["super"] and len(e["options"]) > 1][:1] + [e for e in evs if e["super"]][:1]
    if len(pick) < 2:
        pick += [e for e in evs if e not in pick][:2 - len(pick)]
    if not pick:
        pick = [ix.events[k] for k in ("TR_GurselHandover", "TR_FreeElection") if k in ix.events]
    exs = [D.event_to_text(e) for e in pick]
    S.append((9, "Examples: existing events in this format", "\n\n".join(exs)))
    S.append((10, "Format", FORMAT_EVENT + "\n\n" + VOCAB))
    base = iso.split("_")[0]
    plan.task = "\n".join([
        "# Task",
        f"Draft {count} new event(s) for {country_header(ix, iso)}.",
        f"The designer's brief: {brief.strip() or 'events that bring the design notes to life between the existing ones.'}",
        f"- New ids starting with {base}_ that don't exist yet.",
        f"- Requirements that make sense: usually 'exists {iso}', the leader in power, flags set by paths, dates.",
        "- Two or three options for an ordinary event, each with real consequences in the country's counters or flags. "
        "Super events (world news) usually have one acknowledgement option.",
        "- An event that only a path or another event should fire uses 'Fires: when triggered'; say in a comment line "
        "which path would trigger it (start the line with //).",
        "Output only the ## EVENT blocks.",
    ])
    plan.prefill = f"## EVENT {base}_"
    plan.examples = [e["id"] for e in pick]
    plan.used = [t for _p, t, x in S if x]
    return plan


REWRITE_RULES = """Rules for the rewrite:
1. Output every block above, in the same order, with the same header line (## EDIT ... id).
2. Rewrite only the wording: a path's Name, Description and Note; an event's Title, Text, Quote and Option lines; a
   decision's Title, Text, Approach names and their Text lines. Names stay short (a few words); options under 90
   characters.
3. Copy every other line exactly as it is: Leader, Country, Position, dates, Needs, If, Requires, effects, costs, chances.
   (Only the wording is taken from your answer; everything else is kept from the original anyway.)
4. Keep the facts: who, where, when and what is at stake must stay as the original says. Make it sharper, more
   specific and more in period, not longer for its own sake."""


def build_rewrite(ix: ProjectIndex, cfg: dict, blocks: list, brief: str) -> Plan:
    """Rewrites the wording of EDIT blocks (paths, events, decisions that exist)."""
    import edits as E
    iso = None
    for b in blocks:
        if b.kind == "PATH":
            leader = ix.path_leader.get(b.id) or ix.resolve_leader(b.get("leader"))
            iso = ix.iso_of_leader(leader) if leader else None
        else:
            iso = b.get("country") or None
        if iso and iso in ix.isos:
            break
    iso = iso if iso and iso in ix.isos else blocks[0].id.split("_")[0]
    plan = Plan(kind="rewrite", system=SYSTEM)
    S = plan.sections
    S.append((3, f"Country: {country_header(ix, iso)}", design_notes(ix, iso)))
    S.append((5, "Leaders", leaders_text(ix, iso)))
    S.append((10, "The items to rewrite", "\n\n".join(E.block_to_text(b) for b in blocks)))
    plan.task = "\n".join([
        "# Task",
        f"Rewrite the wording of the {len(blocks)} item(s) above.",
        f"The designer's brief: {brief.strip() or 'make the wording sharper, more specific and more in keeping with the design notes.'}",
        REWRITE_RULES,
        "Output only the ## EDIT blocks.",
    ])
    plan.prefill = "## EDIT "
    plan.used = [t for _p, t, x in S if x]
    return plan


def build_decisions(ix: ProjectIndex, cfg: dict, iso: str, leader: str | None, brief: str, count: int = 1) -> Plan:
    if iso not in ix.isos:
        raise ValueError(f"unknown country {iso}")
    plan = Plan(kind="decisions", system=SYSTEM)
    S = plan.sections
    S.append((3, f"Country: {country_header(ix, iso)}", design_notes(ix, iso)))
    S.append((6, "Leaders", leaders_text(ix, iso)))
    S.append((8, "Stats and flags", stats_text(ix, iso, leader)))
    S.append((7, "Decisions that already exist", decisions_text(ix, iso)))
    S.append((4, "Events (ids you may trigger or require)", events_text(ix, iso)))
    S.append((4, "Wars this country is in", wars_text(ix, iso)))
    base = iso.split("_")[0]
    decs = ix.country_decisions(base)
    pick = sorted(decs, key=lambda d: -len(d["approaches"]))[:2]
    if not pick:
        pick = [ix.decisions[k] for k in ("TR_Gendarmerie", "TR_StateEnterprises") if k in ix.decisions]
    exs = [D.decision_to_text(d) for d in pick]
    S.append((9, "Examples: existing decisions in this format", "\n\n".join(exs)))
    S.append((10, "Format", FORMAT_DECISION + "\n\n" + VOCAB))
    who = f"for {ix.leaders[leader]['name']} only (Leader: {leader})" if leader and leader in ix.leaders else "for any leader (Leader: any)"
    plan.task = "\n".join([
        "# Task",
        f"Draft {count} new decision(s) for {country_header(ix, iso)}, {who}.",
        f"The designer's brief: {brief.strip() or 'a decision that gives the player a lever over one of the country stats.'}",
        f"- New ids starting with {base}_ that don't exist yet.",
        "- Two or three approaches with different trade-offs: costs, time, risk (random outcomes) and consequences.",
        "- Costs and upkeep only in the country's counters listed above.",
        "Output only the ## DECISION blocks.",
    ])
    plan.prefill = f"## DECISION {base}_"
    plan.examples = [d["id"] for d in pick]
    plan.used = [t for _p, t, x in S if x]
    return plan
