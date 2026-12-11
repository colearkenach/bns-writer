"""Checks Yarn scenes for Blood and Soil: structure, the game's commands and functions, the names
they refer to (portraits, events, wars, paths, flags and counters), text that Yarn would misread,
and, for a rewrite of an existing node, that every mechanic (flags, counters, wars, events, the
options and their order) is still there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from project_index import ProjectIndex, split_nodes

# command -> (min args, max args, arg kinds)
COMMANDS = {
    "show_portrait": (2, 2, ("slot", "portrait")),
    "hide_portrait": (1, 1, ("slot_all",)),
    "clear_portraits": (0, 0, ()),
    "set_background": (1, 1, ("any",)),
    "clear_background": (0, 0, ()),
    "fade_out": (0, 1, ("number",)),
    "fade_in": (0, 1, ("number",)),
    "play_bgm": (1, 3, ("any", "number", "number")),
    "stop_bgm": (0, 1, ("number",)),
    "play_sfx": (1, 2, ("any", "number")),
    "wait": (1, 1, ("number",)),
    "battle": (2, 5, ("iso", "battle", "any", "number", "war")),
    "set_flag": (1, 2, ("flag", "bool")),
    "clear_flag": (1, 1, ("flag",)),
    "add_counter": (2, 2, ("counter", "int")),
    "set_counter": (2, 2, ("counter", "int")),
    "war_progress": (3, 3, ("war", "side", "int")),
    "end_war": (2, 2, ("war", "side")),
    "end_game": (0, 2, ("any", "any")),
    "trigger_event": (1, 2, ("event", "bool")),
    # game commands added with the Congress, Ledger and Ringi panels (Dec 2026)
    "introduce_bill": (1, 2, ("any", "any")),
    "ledger_bloc": (2, 2, ("any", "number")),
    "ledger_pool": (2, 2, ("any", "number")),
    "sphere_card": (3, 3, ("iso", "any", "number")),
    "imperial_withdraw": (1, 1, ("int",)),
    "reveal_plot": (0, 0, ()),
    "reveal_underground": (0, 0, ()),
    # Yarn built-ins
    "jump": (1, 1, ("node",)),
    "stop": (0, 0, ()),
}
FLOW = {"if", "elseif", "else", "endif", "set", "declare", "local", "once", "endonce"}
MECHANICS = {"set_flag", "clear_flag", "add_counter", "set_counter", "war_progress", "end_war", "end_game",
             "introduce_bill", "ledger_bloc", "ledger_pool", "sphere_card", "imperial_withdraw", "reveal_plot",
             "reveal_underground",
             "trigger_event", "battle", "jump", "stop"}
FUNCTIONS = {"flag": "flag", "counter": "counter", "path_completed": "path", "event_fired": "event", "turn": None,
             "war_active": "war", "war_ended": "war", "at_war": "iso", "at_war_with": "iso"}
BATTLE_TYPES = {"assault", "landing", "urban", "breakthrough", "hold", "raid"}
CMD_RE = re.compile(r"^(\s*)<<\s*(\w+)\s*(.*?)\s*>>\s*(#.*)?$")
def _misread(line: str, ix=None) -> str | None:
    """The speaker Yarn would wrongly take from a line or option with a colon in it (yarn_colons.py), or None."""
    import scene_writer as SW
    import yarn_colons
    return yarn_colons.misread_speaker(line, SW.speaker_test(ix))


SPEAKER_RE = re.compile(r"^\s*([^:<>#\[\]{}]{1,60}?):\s+\S")


@dataclass
class Problem:
    severity: str
    line: int
    message: str
    block: str = ""

    def to_dict(self):
        return {"severity": self.severity, "line": self.line, "message": self.message, "block": self.block}


def _args(rest: str) -> list[str]:
    return [a.strip('"') for a in re.findall(r'"[^"]*"|\S+', rest)]


def check_scene_body(body: str, ix: ProjectIndex, *, start_line: int = 1, title: str = "",
                     draft_flags: set | None = None, extra_nodes: set | None = None) -> list[Problem]:
    """Checks the lines between --- and === of one node."""
    probs: list[Problem] = []
    if not ix.yarn_sets["flag"]:
        ix.scan_yarn_keys()
    P = lambda sev, ln, msg: probs.append(Problem(sev, ln, msg, title))  # noqa: E731
    depth_if: list[int] = []
    slots: dict[str, str] = {}
    opt_indents: list[int] = []
    lines = body.replace("\r\n", "\n").split("\n")
    known_nodes = set(ix.nodes) | (extra_nodes or set())
    leader_names = {n.lower() for n in ix.leader_names}
    last_option_indent = None
    for k, raw in enumerate(lines):
        ln = start_line + k
        line = raw.rstrip()
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        if s.startswith("===") or s == "---" or re.match(r"^title:", s):
            P("error", ln, f"'{s[:12]}' inside the scene body (one node per scene; the export adds title/---/===)")
            continue
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        if "#line:" in s:
            P("warning", ln, "#line: tags are added by Yarn Spinner; a draft should not have them")
        m = CMD_RE.match(line)
        if s.startswith("<<") and not m:
            P("error", ln, "a command must be on its own line and end with >>")
            continue
        if m:
            _check_command(m.group(2), m.group(3), ln, ix, P, slots, depth_if, known_nodes, draft_flags or set())
            continue
        if s.startswith("->"):
            text = s[2:].strip()
            if not text:
                P("error", ln, "an option with no text")
            who = _misread(s, ix)
            if who is not None:
                P("warning", ln, f"Yarn reads '{who[:40]}' as a speaker's name in this option (the text before a colon). "
                  "Rephrase without the colon (write a time out: 'five-thirty'); it can't be escaped")
            _check_text(text, ln, P, option=True)
            last_option_indent = indent
            continue
        if last_option_indent is not None and indent <= last_option_indent and not s.startswith("->"):
            last_option_indent = None
        # A line of narration or dialogue
        _check_text(s, ln, P)
        misread = _misread(s, ix)
        if misread is not None:
            P("warning", ln, f"Yarn reads '{misread[:40]}' as the speaker's name (the text before a colon). Rephrase "
              "without the colon (write a time out: 'five-thirty'), or use a dash; a colon can't be escaped")
            continue
        sm = SPEAKER_RE.match(s)
        if not sm or sm.group(1).strip() == "Dev Note":
            # Narration and Dev Notes: Docs/Style/Style_Guide.md (dramatic closers, real-world fate notes).
            # Dialogue is left to the character's own voice.
            from style_check import ending_issues
            note_text = s.split(":", 1)[1].strip() if sm else s
            for msg in ending_issues(note_text, short_closer=bool(sm)):
                P("warning" if msg.startswith("a real-world") else "note", ln, "style: " + msg)
        if sm:
            who = sm.group(1).strip()
            if who == "Dev Note":
                continue
            # (A colon Yarn would misread is reported above, by _misread.)
            if who.lower() not in leader_names:
                P("note", ln, f"speaker '{who}' is not a leader's name: fine for a minor character, but no portrait "
                  "is highlighted for them")
    if depth_if:
        P("error", start_line + depth_if[-1], "<<if>> without <<endif>>")
    return probs


def _check_text(s: str, ln: int, P, option: bool = False) -> None:
    body = re.sub(r"<<.*?>>", "", s)
    if re.search(r"[{}]", body):
        P("error", ln, "{ } in text: Yarn reads braces as an expression. Remove them")
    if re.search(r"[\[\]]", body):
        P("error", ln, "[ ] in text: Yarn reads brackets as markup. Use parentheses or dashes")
    if "#" in body:
        P("warning", ln, "# in text: Yarn reads what follows as a hashtag and drops it from the line")
    if "//" in body:
        P("warning", ln, "// in text: Yarn reads the rest of the line as a comment")
    if re.search(r"\*\*|__|^#+\s", body):
        P("warning", ln, "markdown formatting (** or headings) shows up literally in game")


def _check_command(cmd: str, rest: str, ln: int, ix: ProjectIndex, P, slots, depth_if, known_nodes, draft_flags):
    if cmd in FLOW:
        if cmd == "if":
            depth_if.append(ln)
            _check_expression(rest, ln, ix, P)
        elif cmd == "elseif":
            if not depth_if:
                P("error", ln, "<<elseif>> without <<if>>")
            _check_expression(rest, ln, ix, P)
        elif cmd == "else" and not depth_if:
            P("error", ln, "<<else>> without <<if>>")
        elif cmd == "endif":
            if not depth_if:
                P("error", ln, "<<endif>> without <<if>>")
            else:
                depth_if.pop()
        return
    spec = COMMANDS.get(cmd)
    if not spec:
        P("error", ln, f"unknown command <<{cmd}>> (the game has: {', '.join(sorted(COMMANDS))})")
        return
    args = _args(rest)
    lo, hi, kinds = spec
    if not lo <= len(args) <= hi:
        want = str(lo) if lo == hi else f"{lo}-{hi}"
        P("error", ln, f"<<{cmd}>> takes {want} argument(s), got {len(args)}")
    for a, kind in zip(args, kinds):
        _check_arg(cmd, a, kind, ln, ix, P, known_nodes, draft_flags)
    if cmd == "show_portrait" and len(args) == 2:
        slots[args[0].lower()] = args[1]


def _check_arg(cmd, a, kind, ln, ix: ProjectIndex, P, known_nodes, draft_flags):
    if kind == "slot" and a.lower() not in ("left", "right", "1", "2"):
        P("error", ln, f"<<{cmd}>>: slot '{a}' (use left or right)")
    elif kind == "slot_all" and a.lower() not in ("left", "right", "1", "2", "all"):
        P("error", ln, f"<<{cmd}>>: slot '{a}' (use left, right or all)")
    elif kind == "portrait" and a not in ix.portrait_names:
        guess = [n for n in ix.leader_by_asset if n.lower().endswith(a.lower().split("_")[-1].lower())][:3]
        P("error", ln, f"<<show_portrait>>: no character asset '{a}'" + (f" (did you mean {', '.join(guess)}?)" if guess else
                                                                         " (use a leader asset name, e.g. TR_Inonu)"))
    elif kind in ("int", "side"):
        if not re.match(r"^[+-]?\d+$", a):
            P("error", ln, f"<<{cmd}>>: '{a}' should be a whole number")
        elif kind == "side" and a not in ("0", "1", "2", "3"):
            P("warning", ln, f"<<{cmd}>>: side {a}? (wars usually have sides 0 and 1)")
    elif kind == "number" and not re.match(r"^[+-]?\d+(\.\d+)?$", a):
        P("error", ln, f"<<{cmd}>>: '{a}' should be a number")
    elif kind == "bool" and a.lower() not in ("true", "false"):
        P("error", ln, f"<<{cmd}>>: '{a}' should be true or false")
    elif kind == "war" and a and a not in ix.wars:
        P("error", ln, f"<<{cmd}>>: no war '{a}'")
    elif kind == "event" and a not in ix.events:
        P("warning", ln, f"<<{cmd}>>: no event '{a}' in the project (fine if a draft adds it)")
    elif kind == "node" and a not in known_nodes:
        P("error", ln, f"<<jump>>: no node '{a}'")
    elif kind == "iso" and a not in ix.isos:
        P("error", ln, f"<<{cmd}>>: unknown country '{a}'")
    elif kind == "battle" and a.lower() not in BATTLE_TYPES:
        P("error", ln, f"<<battle>>: type '{a}' (use {', '.join(sorted(BATTLE_TYPES))})")
    elif kind == "counter":
        v = ix.variables.get(a)
        if v and v["type"] == "flag":
            P("error", ln, f"<<{cmd}>>: {a} is a flag, not a counter")
        elif not v and a not in ix.yarn_sets["counter"]:
            P("note", ln, f"new counter {a}: the build registers it hidden, from -10 to 10. Use a country stat if one fits")
    elif kind == "flag":
        v = ix.variables.get(a)
        if v and v["type"] == "counter":
            P("error", ln, f"<<{cmd}>>: {a} is a counter, not a flag")
        elif not v and a not in ix.yarn_sets["flag"] and a not in draft_flags:
            P("note", ln, f"new flag {a}: the build registers it; nothing reads it yet")


YARN_WORDS = {"and", "or", "not", "is", "eq", "neq", "gt", "lt", "lte", "gte", "xor", "true", "false", "null"}


def _check_expression(expr: str, ln: int, ix: ProjectIndex, P) -> None:
    # Anything left after removing strings, function calls, numbers, variables and operators must be a Yarn keyword.
    bare = re.sub(r'"[^"]*"', " ", expr)
    bare = re.sub(r"\b\w+\s*\([^)]*\)", " ", bare)
    bare = re.sub(r"\$\w+|\b\d+(\.\d+)?\b", " ", bare)
    stray = [w for w in re.findall(r"[A-Za-z_]\w*", bare) if w.lower() not in YARN_WORDS]
    if stray:
        P("error", ln, f"'{' '.join(stray[:3])}' in a condition: Yarn conditions call functions, e.g. "
          "<<if flag(\"KEY\")>>, <<if counter(\"KEY\") >= 3>>, <<if not event_fired(\"ID\")>>")
    if not expr.strip():
        P("error", ln, "<<if>> without a condition")
    for fn, arg in re.findall(r"(\w+)\s*\(\s*\"?([^\")]*)\"?\s*(?:,[^)]*)?\)", expr):
        kind = FUNCTIONS.get(fn)
        if fn not in FUNCTIONS:
            P("error", ln, f"unknown function {fn}() (the game has: {', '.join(sorted(FUNCTIONS))})")
            continue
        if kind == "path" and arg not in ix.paths:
            P("warning", ln, f"path_completed: no path '{arg}' in the project")
        elif kind == "event" and arg not in ix.events:
            P("warning", ln, f"event_fired: no event '{arg}' in the project")
        elif kind == "war" and arg not in ix.wars:
            P("error", ln, f"{fn}: no war '{arg}'")
        elif kind == "counter" and arg not in ix.variables and arg not in ix.yarn_sets["counter"]:
            P("warning", ln, f"counter('{arg}'): not a registered counter")
        elif kind == "flag" and arg not in ix.variables and arg not in ix.yarn_sets["flag"]:
            P("note", ln, f"flag('{arg}'): nothing registers or sets this flag yet")
    if re.search(r"\$\w+", expr):
        P("note", ln, "Yarn $variables are not saved with the game: use flag()/counter() and <<set_flag>>/<<add_counter>>")


# ---- whole nodes -----------------------------------------------------------------------------
def check_node(text: str, ix: ProjectIndex, *, expect_title: str | None = None,
               original: str | None = None) -> list[Problem]:
    probs: list[Problem] = []
    nodes = split_nodes(text)
    if not nodes:
        return [Problem("error", 1, "no node found (a node starts with 'title: Name' and '---' and ends with '===')")]
    if len(nodes) > 1:
        probs.append(Problem("error", nodes[1]["start"] + 1, "more than one node in this draft"))
    n = nodes[0]
    lines = text.replace("\r\n", "\n").split("\n")
    if n["end"] >= len(lines) or not lines[n["end"]].strip().startswith("==="):
        probs.append(Problem("error", len(lines), "the node never ends: add === on its own line"))
    if expect_title and n["title"] != expect_title:
        probs.append(Problem("error", n["start"] + 1, f"title is {n['title']}, expected {expect_title}"))
    body_start = n["start"] + len(n["header"]) + 2
    for k in range(0, n["start"]):
        if lines[k].strip() and not lines[k].strip().startswith("//"):
            probs.append(Problem("warning", k + 1, "text before the node is ignored"))
            break
    probs += check_scene_body("\n".join(n["body"]), ix, start_line=body_start, title=n["title"])
    if original is not None:
        probs += compare_mechanics(original, text)
    return probs


def mechanics(text: str) -> list[tuple[str, str]]:
    """(context, command) for every mechanic in a node. Context = the chain of options and ifs it sits under,
    e.g. 'option 2 > if flag("X")'."""
    nodes = split_nodes(text)
    body = nodes[0]["body"] if nodes else text.split("\n")
    out = []
    stack: list[tuple[int, str]] = []        # (indent, label) for options
    counters: dict[int, int] = {}            # indent -> option count within the current group
    ifs: list[str] = []
    for raw in body:
        line = raw.rstrip()
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        while stack and indent <= stack[-1][0]:
            stack.pop()
        for lvl in [k for k in counters if k > indent]:
            del counters[lvl]
        if s.startswith("->"):
            counters[indent] = counters.get(indent, 0) + 1
            stack.append((indent, f"option {counters[indent]}"))
            continue
        m = CMD_RE.match(line)
        if not m:
            continue
        cmd, rest = m.group(2), m.group(3)
        if cmd == "if":
            ifs.append(f"if {rest.strip()}")
        elif cmd in ("elseif", "else"):
            if ifs:
                ifs[-1] = f"{cmd} {rest.strip()}".strip()
        elif cmd == "endif":
            if ifs:
                ifs.pop()
        elif cmd in MECHANICS:
            ctx = " > ".join([lbl for _i, lbl in stack] + ifs) or "scene"
            out.append((ctx, f"<<{cmd} {' '.join(_args(rest))}>>".replace(" >>", ">>")))
    return out


def option_count(text: str) -> int:
    nodes = split_nodes(text)
    body = nodes[0]["body"] if nodes else []
    return sum(1 for l in body if l.strip().startswith("->"))


def _option_rows(text: str) -> tuple[list[dict], list[str], int]:
    """Top-level options of a node with their mechanics: [{q, i, text, mech (Counter), line}], lead mechanics, questions."""
    from collections import Counter
    import scene_writer as SW
    nodes = split_nodes(text)
    if not nodes:
        return [], [], 0
    n = nodes[0]
    body = n["body"]
    first_body_line = n["start"] + len(n["header"]) + 2        # 1-based line of the first body line
    parts, _simple = SW.split_parts(body)
    rows, lead_mech = [], []
    pos = 0
    q = 0
    for p in parts:
        lead_mech += [_norm_cmd(l) for l in p.lead if SW.MECH.match(l)]
        if p.options:
            q += 1
        for i, o in enumerate(p.options):
            # find this option's line in the body (in order)
            while pos < len(body) and not (body[pos].strip().startswith("->") and body[pos].strip()[2:].strip() == o.text):
                pos += 1
            rows.append({"q": q, "i": i + 1, "text": o.text, "line": first_body_line + pos if pos < len(body) else n["start"] + 1,
                         "mech": Counter(_norm_cmd(l) for l in o.body if SW.MECH.match(l))})
            pos += 1
    return rows, lead_mech, q


def _norm_cmd(line: str) -> str:
    m = CMD_RE.match(line)
    if not m:
        return line.strip()
    return f"<<{m.group(2)} {' '.join(_args(m.group(3)))}>>".replace(" >>", ">>")


def compare_mechanics(original: str, draft: str) -> list[Problem]:
    """Compares the options of a rewrite with the original's by what they do (their commands), not by position, so
    polished option texts and added options don't count as changes. Reports, per question, options whose commands
    were lost or changed, options left out, and new options."""
    from collections import Counter
    orig, orig_lead, qa = _option_rows(original)
    new, new_lead, qb = _option_rows(draft)
    probs: list[Problem] = []
    many = qa > 1

    def where(r):
        return (f"question {r['q']}, " if many else "") + f"'{r['text'][:60]}'"

    for cmd, k in (Counter(orig_lead) - Counter(new_lead)).items():
        probs.append(Problem("error", 1, f"lost {cmd} (before the options){' x' + str(k) if k > 1 else ''}"))
    for cmd, k in (Counter(new_lead) - Counter(orig_lead)).items():
        probs.append(Problem("warning", 1, f"added {cmd} before the options: not in the original"))
    if qb < qa:
        probs.append(Problem("error", 1, f"the original asks {qa} questions, the draft only {qb}: a whole question "
                                         "(its options and their commands) is missing"))
    used: set[int] = set()
    match: dict[int, int] = {}
    # 1. Same commands (prefer the same question, then the same position)
    for a, r in enumerate(orig):
        if not r["mech"]:
            continue
        cands = [b for b, d in enumerate(new) if b not in used and d["mech"] == r["mech"]]
        if cands:
            b = min(cands, key=lambda b: (new[b]["q"] != r["q"], abs(new[b]["i"] - r["i"])))
            match[a] = b
            used.add(b)
    # 2. Options without commands, and options whose commands changed: same question, closest text, then position
    import difflib
    for a, r in enumerate(orig):
        if a in match:
            continue
        cands = [b for b, d in enumerate(new) if b not in used and d["q"] == r["q"]]
        if not cands:
            continue
        b = max(cands, key=lambda b: (sum((new[b]["mech"] & r["mech"]).values()),
                                      difflib.SequenceMatcher(None, r["text"].lower(), new[b]["text"].lower()).ratio(),
                                      -abs(new[b]["i"] - r["i"])))
        if r["mech"] and not (new[b]["mech"] & r["mech"]) and difflib.SequenceMatcher(
                None, r["text"].lower(), new[b]["text"].lower()).ratio() < 0.35:
            continue
        match[a] = b
        used.add(b)
    for a, r in enumerate(orig):
        b = match.get(a)
        if b is None:
            cmds = ", ".join(r["mech"]) or "no commands"
            probs.append(Problem("error", 1, f"{where(r)} is missing from the draft (it had {cmds})"))
            continue
        d = new[b]
        for cmd, k in (r["mech"] - d["mech"]).items():
            probs.append(Problem("error", d["line"], f"{where(r)} lost {cmd}{' x' + str(k) if k > 1 else ''}"))
        for cmd, k in (d["mech"] - r["mech"]).items():
            probs.append(Problem("warning", d["line"], f"{where(r)} gained {cmd}: not in the original"))
    orig_flags = {}
    for r in orig:
        for cmd in r["mech"]:
            m = re.match(r"<<set_flag (\w+)", cmd)
            if m:
                orig_flags.setdefault(m.group(1), r)
    for b, d in enumerate(new):
        if b in used:
            continue
        if d["mech"]:
            probs.append(Problem("note", d["line"], f"new option {where(d)}: {', '.join(d['mech'])}"))
            for cmd in d["mech"]:
                m = re.match(r"<<set_flag (\w+)", cmd)
                if m and m.group(1) in orig_flags:
                    probs.append(Problem("warning", d["line"], f"new option {where(d)} sets {m.group(1)}, like "
                                         f"{where(orig_flags[m.group(1)])}: later content can't tell them apart. Give it a "
                                         "flag of its own"))
        else:
            probs.append(Problem("warning", d["line"], f"new option {where(d)} has no commands, so choosing it changes nothing"))
    return probs
