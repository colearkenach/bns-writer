"""Checks Yarn scenes for Blood and Soil: structure, the game's commands and functions, the names
they refer to (portraits, events, wars, paths, flags and counters), text that Yarn would misread,
and, for a rewrite of an existing node, that every mechanic (flags, counters, wars, events, the
options and their order) is still there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import yarn_commands as YC
from project_index import ProjectIndex, split_nodes

FLOW = {"if", "elseif", "else", "endif", "set", "declare", "local", "once", "endonce"}
MECHANICS = {"set_flag", "clear_flag", "add_counter", "set_counter", "war_progress", "end_war", "end_game",
             "set_fate", "introduce_bill", "ledger_bloc", "ledger_pool", "sphere_card", "imperial_withdraw", "reveal_plot",
             "reveal_underground", "council_motion", "council_course", "council_goodwill", "council_resolve", "realm_region",
             "diarchy_propose", "diarchy_strain", "diarchy_standing", "land_hold", "land_mark", "kt_fleet",
             "trigger_event", "battle", "jump", "stop"}
# The commands and functions themselves come from the game's scripts (yarn_commands.py).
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
    commands = YC.load(ix.assets)["commands"]
    # Everyone the scene puts on the stage somewhere: "Kennedy" is still John F. Kennedy after someone took his side.
    staged = {f"{i}": a for i, a in enumerate(re.findall(r"<<\s*show_portrait\s+\S+\s+\"?(\w+)", body))}
    strangers: dict[str, list] = {}          # speakers who aren't characters in the game -> [first line, how many lines]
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
            _check_command(m.group(2), m.group(3), ln, ix, P, slots, depth_if, known_nodes, draft_flags or set(), commands)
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
            cond = re.search(r"<<\s*if\b(.*?)>>", text)            # -> Option <<if ...>>: only offered when it's true
            if cond:
                _check_expression(cond.group(1), ln, ix, P)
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
            if not known_speaker(who, ix, staged):
                strangers.setdefault(who, [ln, 0])[1] += 1
    _check_world(lines, start_line, title, ix, P)
    for who, (ln, n) in strangers.items():
        near = near_people(who, ix, title)
        P("note", ln, f"'{who}'{f' ({n} lines)' if n > 1 else ''} isn't a character in the game (Leader or Non-leader): fine for a "
          "minor part, who is only a name on the text box" + (f". Did you mean {' or '.join(near)}?" if near else ""))
    if depth_if:
        P("error", depth_if[-1], "<<if>> without <<endif>>")
    return probs


def _same_person(name: str, label: str) -> bool:
    """Whether the game lights up the portrait of `name` when `label` speaks (VNDialogueView.IsSpeaker): one name is in
    the other, whatever the case."""
    a, b = name.strip().lower(), label.strip().lower()
    return bool(a and b) and (a in b or b in a)


def known_speaker(label: str, ix: ProjectIndex, slots: dict) -> bool:
    """A leader's or non-leader's full name, or whoever is on the stage under a shorter one ('Rusk' for US_Rusk)."""
    names = _names(ix)
    if label.strip().lower() in names:
        return True
    return any(_same_person(ix.people.get(a, {}).get("name", ""), label) for a in slots.values())


_NAMES: dict = {}


def _names(ix: ProjectIndex) -> dict[str, list]:
    """Lower-case name -> the characters called that."""
    if _NAMES.get("ix") is not ix:
        by: dict[str, list] = {}
        for p in ix.people.values():
            by.setdefault(p["name"].strip().lower(), []).append(p)
        _NAMES.update(ix=ix, by=by)
    return _NAMES["by"]


_TITLES = {"president", "vice", "secretary", "senator", "general", "governor", "admiral", "colonel", "major", "captain", "marshal",
           "minister", "prime", "mr", "mrs", "ms", "dr", "sir", "lord", "king", "queen", "prince", "comrade", "chairman", "the",
           "of", "de", "von", "van"}


def near_people(label: str, ix: ProjectIndex, title: str = "") -> list[str]:
    """'Name (ASSET)' of up to two characters a speaker label may stand for: the ones of the scene's country (the ISO its
    title starts with) whose name has all of its words, titles aside."""
    words = {w for w in re.findall(r"[^\W\d_]+", label.lower()) if w not in _TITLES and len(w) > 2}
    if not words:
        return []
    iso = title.split("_")[0]
    hits = [p for p in ix.people.values() if words <= set(re.findall(r"[^\W\d_]+", p["name"].lower()))]
    home = [p for p in hits if p["asset"].split("_")[0] == iso or p["iso"].split("_")[0] == iso]
    hits = home or hits
    return [f"{p['name']} ({p['asset']})" for p in hits] if len(hits) <= 2 else []


def _check_world(lines: list[str], start: int, title: str, ix, P) -> None:
    """Real history that isn't true in the game (guide/not_here.txt, at the scene's date), and a scene that leans on the
    local model's stock phrases (one note for the whole scene: now and then they are fine)."""
    import guide as G
    turn, iso = G.scene_turn(ix, title), G.scene_iso(ix, title)
    words, hits = 0, []
    for k, raw in enumerate(lines):
        s = raw.strip()
        if not s or s.startswith(("//", "<<", "===", "Dev Note:")):
            continue
        text = re.sub(r"\s*<<.*$", "", s[2:].strip() if s.startswith("->") else s)
        for word, truth in G.trap_hits(text, turn, iso):
            P("warning", start + k, f"'{word}' is real history, not this world ({G.month(turn)}): {truth}")
        if not s.startswith("->"):
            words += len(text.split())
            hits += [(start + k, name) for name in G.stock_hits(text)]
    if words >= 150 and len(hits) >= 4 and len(hits) * 10000 / words > G.STOCK_LIMIT:
        often = {}
        for ln, name in hits:
            often.setdefault(name, []).append(ln)
        top = sorted(often.items(), key=lambda x: -len(x[1]))[:5]
        P("note", hits[0][0], f"style: {len(hits)} stock phrases in {words} words (good scenes have about {max(1, round(words * 20 / 10000))}). "
          "Most used: " + "; ".join(f"{n} (line{'s' if len(l) > 1 else ''} {', '.join(map(str, l[:4]))})" for n, l in top))


def _check_text(s: str, ln: int, P, option: bool = False) -> None:
    body = re.sub(r"\s*#line:\w+", "", re.sub(r"<<.*?>>", "", s))       # (#line: has a message of its own)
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


def _check_command(cmd: str, rest: str, ln: int, ix: ProjectIndex, P, slots, depth_if, known_nodes, draft_flags, commands):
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
    spec = commands.get(cmd)
    if not spec:
        import difflib
        near = difflib.get_close_matches(cmd, commands, 1, 0.75)
        P("error", ln, f"unknown command <<{cmd}>>" + (f": did you mean <<{near[0]}>>?" if near else
                                                       f" (the game has: {', '.join(sorted(commands))})"))
        return
    args = _args(rest)
    lo, hi = sum(1 for a in spec["args"] if not a["optional"]), len(spec["args"])
    if not lo <= len(args) <= hi:
        want = str(lo) if lo == hi else f"{lo}-{hi}"
        P("error", ln, f"<<{cmd}>> takes {want} argument(s)" + (f" ({', '.join(a['name'] for a in spec['args'])})" if hi else "")
          + f", got {len(args)}")
    for a, arg in zip(args, spec["args"]):
        if arg["kind"] == "choice":
            if a.lower() not in [c.lower() for c in arg["choices"]]:
                P("error", ln, f"<<{cmd}>>: {arg['name']} '{a}' (use {', '.join(arg['choices'])})")
        else:
            _check_arg(cmd, a, arg["kind"], ln, ix, P, known_nodes, draft_flags, args[0])
    if cmd == "show_portrait" and len(args) == 2:
        slots[args[0].lower()] = args[1]
    elif cmd == "clear_portraits" or (cmd == "hide_portrait" and args and args[0].lower() == "all"):
        slots.clear()
    elif cmd == "hide_portrait" and args:
        slots.pop(args[0].lower(), None)


def _check_arg(cmd, a, kind, ln, ix: ProjectIndex, P, known_nodes, draft_flags, war: str = ""):
    sides = len((ix.wars.get(war) or {}).get("sides") or [])
    if kind == "slot" and a.lower() not in ("left", "right", "1", "2"):
        P("error", ln, f"<<{cmd}>>: slot '{a}' (use left or right)")
    elif kind == "slot_all" and a.lower() not in ("left", "right", "1", "2", "all"):
        P("error", ln, f"<<{cmd}>>: slot '{a}' (use left, right or all)")
    elif kind == "portrait" and a not in ix.portrait_names:
        guess = [n for n in ix.leader_by_asset if n.lower().endswith(a.lower().split("_")[-1].lower())][:3]
        P("error", ln, f"<<{cmd}>>: no character asset '{a}'" + (f" (did you mean {', '.join(guess)}?)" if guess else
                                                                         " (use a leader asset name, e.g. TR_Inonu)"))
    elif kind in ("int", "side"):
        if not re.match(r"^[+-]?\d+$", a):
            P("error", ln, f"<<{cmd}>>: '{a}' should be a whole number")
        elif kind == "side" and not (cmd == "end_war" and a == "-1") and not 0 <= int(a) < max(2, sides):
            P("warning", ln, f"<<{cmd}>>: side {a}? (" + (f"{war} has sides 0 to {sides - 1})" if sides else "wars usually have sides 0 and 1)"))
    elif kind == "number" and not re.match(r"^[+-]?\d+(\.\d+)?$", a):
        P("error", ln, f"<<{cmd}>>: '{a}' should be a number")
    elif kind == "bool" and a.lower() not in ("true", "false"):
        P("error", ln, f"<<{cmd}>>: '{a}' should be true or false")
    elif kind == "war" and a and a not in ix.wars:
        P("error", ln, f"<<{cmd}>>: no war '{a}'")
    elif kind == "event" and a not in ix.events:
        P("warning", ln, f"<<{cmd}>>: no event '{a}' in the project" + (_event_hint(a, ix) or " (fine if a draft adds it)"))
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


def _event_hint(name: str, ix: ProjectIndex) -> str:
    """An event that is now called something else: 'FallSchwarz' is DE_FallSchwarz (the game looks for the exact name)."""
    low = name.lower()
    near = [e for e in ix.events if e.lower().split("_", 1)[-1] == low or e.lower() == low.split("_", 1)[-1]][:2]
    return f": did you mean {' or '.join(near)}?" if near else ""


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
    functions = YC.load(ix.assets)["functions"]
    for fn, arg in re.findall(r"(\w+)\s*\(\s*\"?([^\")]*)\"?\s*(?:,[^)]*)?\)", expr):
        if fn not in functions:
            if fn not in YC.YARN_FUNCTIONS:
                P("error", ln, f"unknown function {fn}() (the game has: {', '.join(sorted(functions))})")
            continue
        kinds = [a["kind"] for a in functions[fn]["args"]]
        kind = kinds[0] if kinds else None
        if kind == "portrait" and arg not in ix.portrait_names:
            P("error", ln, f"{fn}: no character asset '{arg}'")
            continue
        if kind == "path" and arg not in ix.paths:
            P("warning", ln, f"path_completed: no path '{arg}' in the project")
        elif kind == "event" and arg not in ix.events:
            P("warning", ln, f"event_fired: no event '{arg}' in the project" + _event_hint(arg, ix))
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
