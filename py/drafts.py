"""The draft format for paths, events and decisions: a plain-text template the local model writes
and you can edit by hand. This module parses it, checks it against the project, and writes
existing project content in the same format (for examples and context).

    ## PATH TR_Inonu_Railways
    Leader: TR/TR_Inonu
    Name: Iron Roads to the East
    Position: 5, 2
    Available: 1962-06
    Needs: TR_Inonu_FiveYear
    Needs: TR_Inonu_Straits or TR_Inonu_Caucasus
    If: flag TR_Inonu_DemocratsLegal
    Description: Shown in game.
    Note: Design note, never shown.
    Scene:
    <<show_portrait left TR_Inonu>>
    Dev Note: ...
    -> An option
        <<add_counter TR_Economy 1>>

    ## EVENT TR_StraitsIncident
    Country: TR
    Super: no
    Fires: once
    From: 1962-03
    Requires: exists TR
    Title: ...
    Text: ...
    Option: We hold the Straits.
      set flag TR_StraitsClosed
      add TR_DE_Relations -2
      60%: The ships turn back. => add TR_Power 1

    ## DECISION TR_Railways
    Country: TR
    Leader: TR/TR_Inonu
    Category: Economy
    Title: ...
    Text: ...
    Repeat: every 6 turns
    Approach: Lay the track
      Text: ...
      Cost: TR_Economy 1
      Takes: 3
      On done: add TR_Economy 2
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from project_index import ProjectIndex, date_to_turn, turn_to_date

KINDS = ("PATH", "EVENT", "DECISION")
HEADER_RE = re.compile(r"^\s*#{1,4}\s*(EDIT\s+)?(PATH|EVENT|DECISION)\b[\s:]*([A-Za-z0-9_\-]*)\s*(?:\(edit\))?\s*$", re.I)
KEY_RE = re.compile(r"^\s*([A-Za-z][A-Za-z ]{0,20}?)\s*:\s*(.*)$")
OUTCOME_RE = re.compile(r"^\s*[-*]?\s*(\d+(?:\.\d+)?)\s*%\s*[:\-]\s*(.*?)\s*=>\s*(.*)$")

PATH_KEYS = {"leader", "name", "position", "available", "from", "deadline", "until", "needs", "excludes", "if",
             "on done", "description", "note", "notes", "scene"}
EVENT_KEYS = {"country", "owner", "super", "fires", "from", "until", "chance", "pulp", "silent", "headline", "requires", "if", "title",
              "text", "quote", "quote by", "option", "note", "notes"}
OPTION_KEYS = {"ai weight", "show if"}
DECISION_KEYS = {"country", "leader", "category", "title", "text", "description", "from", "until", "repeat", "hidden",
                 "if", "approach", "note", "notes"}
APPROACH_KEYS = {"text", "if", "cost", "per turn", "upkeep", "takes", "on start", "on done", "on cancel", "fails if",
                 "on fail", "start scene", "done scene"}
TEXT_KEYS = {"name", "description", "note", "notes", "title", "text", "quote", "quote by"}


@dataclass
class Problem:
    severity: str          # error | warning | note
    line: int
    message: str
    block: str = ""

    def to_dict(self):
        return {"severity": self.severity, "line": self.line, "message": self.message, "block": self.block}


@dataclass
class Option:
    text: str
    line: int
    ai: float = 1.0
    show_if: list = field(default_factory=list)      # [(line, text)]
    effects: list = field(default_factory=list)      # [(line, text)]
    outcomes: list = field(default_factory=list)     # [(line, weight, message, effects text)]


@dataclass
class Approach:
    name: str
    line: int
    fields: dict = field(default_factory=dict)       # key -> [(line, value)]
    outcomes: list = field(default_factory=list)


@dataclass
class Block:
    kind: str
    id: str
    line: int
    end_line: int = 0
    fields: dict = field(default_factory=dict)       # key -> [(line, value)]
    options: list = field(default_factory=list)
    approaches: list = field(default_factory=list)
    outcomes: list = field(default_factory=list)     # PATH "On done" random outcomes
    scene: str | None = None
    scene_line: int = 0
    edit: bool = False                               # "## EDIT PATH id": changes an item that exists

    def get(self, key: str, default: str = "") -> str:
        v = self.fields.get(key)
        return v[0][1].strip() if v else default

    def line_of(self, key: str) -> int:
        v = self.fields.get(key)
        return v[0][0] if v else self.line

    def all(self, key: str) -> list:
        return self.fields.get(key, [])


ALIASES = {"from": "available", "until": "deadline", "notes": "note", "upkeep": "per turn", "if": "if",
           "requires": "requires"}


def _norm_key(key: str, kind: str) -> str:
    k = re.sub(r"\s+", " ", key.strip().lower())
    if kind == "PATH":
        if k == "from":
            return "available"
        if k == "until":
            return "deadline"
    if kind == "EVENT" and k == "if":
        return "requires"
    if kind in ("PATH", "DECISION") and k == "requires":
        return "if"
    if kind == "EVENT" and k in ("quote author", "quoted by", "author"):
        return "quote by"
    if k == "notes":
        return "note"
    if k == "upkeep":
        return "per turn"
    if kind == "DECISION" and k == "description":
        return "text"
    return k


def parse(text: str) -> tuple[list[Block], list[Problem]]:
    """Splits a draft into blocks. Unknown lines are reported, not dropped silently."""
    blocks: list[Block] = []
    problems: list[Problem] = []
    lines = text.replace("\r\n", "\n").split("\n")
    cur: Block | None = None
    opt: Option | None = None
    app: Approach | None = None
    last_text: tuple | None = None          # (container dict, key) a following plain line continues
    in_scene = False
    scene_lines: list[str] = []

    def close():
        nonlocal cur, in_scene, scene_lines
        if cur is not None:
            if in_scene:
                cur.scene = "\n".join(scene_lines).strip("\n")
            cur.end_line = i
            blocks.append(cur)
        cur, in_scene, scene_lines = None, False, []

    i = 0
    for i, raw in enumerate(lines, 1):
        line = raw.rstrip()
        m = HEADER_RE.match(line)
        if m and m.group(3):
            close()
            cur = Block(kind=m.group(2).upper(), id=m.group(3).strip(), line=i,
                        edit=bool(m.group(1)) or "(edit)" in line.lower())
            opt = app = None
            last_text = None
            continue
        if cur is None:
            if line.strip() and not line.strip().startswith(("#", "//", "```")):
                problems.append(Problem("warning", i, "text outside a block (blocks start with '## PATH id', "
                                        "'## EVENT id' or '## DECISION id'); it is ignored"))
            continue
        if in_scene:
            if line.strip().startswith("```"):
                continue
            scene_lines.append(raw.rstrip("\r"))
            continue
        if not line.strip():
            if last_text:
                container, key = last_text
                if container.get(key):
                    ln, val = container[key][-1]
                    if not val.endswith("\n\n"):
                        container[key][-1] = (ln, val + "\n\n")
            continue
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("//"):
            continue
        stripped = re.sub(r"^[-*]\s+(?=[A-Za-z]+[A-Za-z ]*:)", "", stripped)   # "- Cost: X 1" bullet style
        km = KEY_RE.match(stripped)
        key = _norm_key(km.group(1), cur.kind) if km else ""
        value = km.group(2).strip() if km else ""

        if cur.kind == "PATH":
            if km and key in PATH_KEYS:
                last_text = None
                if key == "scene":
                    in_scene = True
                    cur.scene_line = i + 1
                    if value:
                        scene_lines.append(value)
                    continue
                cur.fields.setdefault(key, []).append((i, value))
                if key in TEXT_KEYS:
                    last_text = (cur.fields, key)
                continue
            om = OUTCOME_RE.match(stripped)
            if om:
                cur.outcomes.append((i, float(om.group(1)), om.group(2).strip(), om.group(3).strip()))
                continue

        elif cur.kind == "EVENT":
            if km and key == "option":
                opt = Option(text=value, line=i)
                cur.options.append(opt)
                last_text = None
                continue
            if km and opt is not None and key == "requires" and raw[:1] in (" ", "\t"):
                opt.show_if.append((i, value))          # an indented "If:" under an option
                continue
            if km and key in EVENT_KEYS:
                opt = None
                cur.fields.setdefault(key, []).append((i, value))
                last_text = (cur.fields, key) if key in TEXT_KEYS else None
                continue
            if opt is not None:
                last_text = None
                if km and key == "ai weight":
                    try:
                        opt.ai = float(value)
                    except ValueError:
                        problems.append(Problem("error", i, f"AI weight must be a number, not '{value}'", cur.id))
                    continue
                if km and key == "show if":
                    opt.show_if.append((i, value))
                    continue
                om = OUTCOME_RE.match(stripped)
                if om:
                    opt.outcomes.append((i, float(om.group(1)), om.group(2).strip(), om.group(3).strip()))
                    continue
                opt.effects.append((i, re.sub(r"^[-*]\s+", "", stripped)))
                continue

        elif cur.kind == "DECISION":
            if km and key == "approach":
                app = Approach(name=value, line=i)
                cur.approaches.append(app)
                last_text = None
                continue
            if app is not None:
                if km and key in APPROACH_KEYS:
                    app.fields.setdefault(key, []).append((i, value))
                    last_text = (app.fields, key) if key == "text" else None
                    continue
                om = OUTCOME_RE.match(stripped)
                if om:
                    app.outcomes.append((i, float(om.group(1)), om.group(2).strip(), om.group(3).strip()))
                    last_text = None
                    continue
                if km and key in DECISION_KEYS:
                    app = None          # a decision-level key ends the approach
                elif last_text and not km:
                    container, k = last_text
                    ln, val = container[k][-1]
                    container[k][-1] = (ln, (val + ("" if val.endswith("\n\n") else " ") + stripped).strip(" "))
                    continue
            if km and key in DECISION_KEYS:
                cur.fields.setdefault(key, []).append((i, value))
                last_text = (cur.fields, key) if key in TEXT_KEYS else None
                continue

        # A plain line continues the text field above it. So does a line that only looks like a field ("Dallas: the
        # motorcade turns..."), since it isn't a field name (Dec 2026: text written in the page's forms can start a
        # paragraph that way).
        if last_text:
            container, k = last_text
            ln, val = container[k][-1]
            container[k][-1] = (ln, (val + ("" if val.endswith("\n\n") else " ") + stripped).strip(" "))
            if km:
                problems.append(Problem("note", i, f"'{km.group(1)}:' isn't a field name, so this line is part of "
                                        f"the {k} above", cur.id))
            continue
        if km:
            problems.append(Problem("error", i, f"unknown field '{km.group(1)}' in a {cur.kind.lower()}", cur.id))
        else:
            problems.append(Problem("error", i, f"don't know what to do with this line in a {cur.kind.lower()}: "
                                    f"'{stripped[:60]}'", cur.id))
    i += 1
    close()
    for b in blocks:
        for fields in [b.fields] + [a.fields for a in b.approaches]:
            for k, vals in fields.items():
                fields[k] = [(ln, v.strip()) for ln, v in vals]
    return blocks, problems


# ---- conditions and effects ------------------------------------------------------------------
class Expr:
    """A parsed condition: ('flag', key, True), ('or', [..]), ('and', [..]) ..."""


def _split_top(text: str, word: str) -> list[str]:
    parts, depth, cur = [], 0, ""
    tokens = re.split(r"(\(|\)|\s+)", text)
    for tok in tokens:
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        if depth == 0 and tok.strip().lower() == word:
            parts.append(cur)
            cur = ""
            continue
        cur += tok
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def _strip_parens(text: str) -> str:
    t = text.strip()
    while t.startswith("(") and t.endswith(")"):
        depth = 0
        for k, ch in enumerate(t):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and k < len(t) - 1:
                return t
        t = t[1:-1].strip()
    return t


CMP_RE = re.compile(r"^(?:counter\s+)?([A-Za-z][A-Za-z0-9_]*)\s*(>=|<=|>|<|=>|=<|==|=)\s*(-?\d+)$")


def parse_condition(text: str, ix: ProjectIndex | None = None, *, roll_hint: str = "") -> tuple:
    """Returns an expression tuple, or raises ValueError with a helpful message."""
    t = _strip_parens(text.strip().rstrip(".;,"))
    if not t:
        raise ValueError("empty condition")
    if re.match(r"^any\s*:", t, re.I):
        t = re.sub(r"^any\s*:\s*", "", t, flags=re.I)
        items = [x for x in re.split(r"\s*[;|]\s*", t) if x.strip()]
        return ("or", [parse_condition(x, ix, roll_hint=roll_hint) for x in items])
    ors = _split_top(t, "or")
    if len(ors) > 1:
        return ("or", [parse_condition(x, ix, roll_hint=roll_hint) for x in ors])
    ands = _split_top(t, "and")
    if len(ands) > 1:
        return ("and", [parse_condition(x, ix, roll_hint=roll_hint) for x in ands])
    t = re.sub(r"\s+", " ", t)
    low = t.lower()
    neg = False
    if low.startswith("not "):
        neg, t, low = True, t[4:].strip(), low[4:].strip()

    m = CMP_RE.match(t)
    if m and not neg:
        op = {"=>": ">=", "=<": "<=", "==": "=", "=": "="}.get(m.group(2), m.group(2))
        return ("cmp", m.group(1), op, int(m.group(3)))
    words = t.split(" ")
    w0 = low.split(" ")[0]

    def arg(n: int) -> str:
        if len(words) <= n:
            raise ValueError(f"'{text}' is missing a value")
        return words[n].strip("`\"'")

    if w0 == "flag":
        return ("flag", arg(1), not neg)
    if low.startswith("path done") or low.startswith("path completed"):
        return ("path", arg(2), not neg)
    if low.startswith("decision done"):
        return ("decision", arg(2), not neg)
    if w0 == "fired" or low.startswith("event fired"):
        return ("fired", arg(1) if w0 == "fired" else arg(2), not neg)
    if low.startswith("turns since"):
        m2 = re.match(r"^turns since (\S+)\s*(>=|=>)?\s*(\d+)$", t, re.I)
        if not m2:
            raise ValueError(f"write 'turns since EVENT_ID >= N', not '{text}'")
        return ("since", m2.group(1), int(m2.group(3)))
    if low.startswith("war active"):
        return ("war_active", arg(2), not neg)
    if low.startswith("war over") or low.startswith("war ended"):
        return ("war_over", arg(2))
    if low.startswith("war won"):
        m2 = re.match(r"^war won (\S+) (?:by )?side (\d)$", t, re.I)
        if not m2:
            raise ValueError(f"write 'war won WAR_ID side 0', not '{text}'")
        return ("war_won", m2.group(1), int(m2.group(2)))
    if low.startswith("white peace"):
        return ("white_peace", arg(2))
    if w0 == "leader" or low.startswith("leader is"):
        rest = words[2:] if low.startswith("leader is") else words[1:]
        return ("leader",) + _iso_and_leader(rest, ix, text) + (not neg,)
    if w0 == "exists":
        return ("exists", arg(1), not neg)
    if w0 == "gone":
        return ("exists", arg(1), neg)
    if low.startswith("at war"):
        return ("at_war", arg(2), not neg)
    if w0 == "member":
        return ("member", arg(1), arg(2), not neg)
    if w0 == "playing":
        return ("playing", arg(1), not neg)
    if w0 == "chance":
        m2 = re.match(r"^chance (\d+)\s*%?(?:\s+(?:once\s*)?\(?([A-Za-z0-9_]+)\)?)?$", t, re.I)
        if not m2:
            raise ValueError(f"write 'chance 40%', not '{text}'")
        return ("chance", int(m2.group(1)), m2.group(2) or "")
    if w0 == "pulp":
        return ("pulp", not neg)
    if low.startswith("won election"):
        if len(words) < 4:
            raise ValueError(f"write 'won election ELECTION_ID LEADER', not '{text}'")
        iso, key = _iso_and_leader(words[3:], ix, text)
        return ("won", words[2], key, not neg)
    if w0 in ("from", "after") and re.match(r"^\d{4}", arg(1)):
        turn = date_to_turn(arg(1))
        if turn is None:
            raise ValueError(f"'{arg(1)}' is not a date (write YYYY-MM, e.g. 1964-06)")
        return ("from", turn)
    raise ValueError(f"unknown condition '{text}'. Use e.g. 'flag KEY', 'KEY >= 3', 'fired EVENT', "
                     "'leader ISO LEADER', 'war active WAR', 'exists ISO', 'not playing ISO', 'chance 40%', "
                     "'from 1964-01', joined with 'and' / 'or'")


def _iso_and_leader(words: list[str], ix: ProjectIndex | None, text: str) -> tuple[str, str]:
    words = [w.strip("`\"',") for w in words if w.strip()]
    if not words:
        raise ValueError(f"'{text}': which leader?")
    iso, who_words = "", words
    if len(words) >= 2:
        first, rest = words[0], " ".join(words[1:])
        if ix is not None:
            if first in ix.isos and ix.resolve_leader(rest):
                iso, who_words = first, words[1:]
        elif re.match(r"^[A-Z]{2}(_\w+)?$", first):
            iso, who_words = first, words[1:]
    who = " ".join(who_words)
    key = ix.resolve_leader(who) if ix else (who if "/" in who else None)
    if not key:
        raise ValueError(f"unknown leader '{who}' (use the leader's asset, e.g. TR/TR_Inonu)")
    if not iso:
        iso = ix.iso_of_leader(key) if ix else key.split("/")[0]
    return iso, key


def parse_effect(text: str, ix: ProjectIndex | None = None) -> tuple:
    t = re.sub(r"\s+", " ", text.strip().rstrip(".;,"))
    t = re.sub(r"^[-*]\s+", "", t)
    low = t.lower()
    words = t.split(" ")

    def arg(n: int) -> str:
        if len(words) <= n:
            raise ValueError(f"'{text}' is missing a value")
        return words[n].strip("`\"'")

    def num(n: int) -> int:
        try:
            return int(arg(n).lstrip("+"))
        except ValueError:
            raise ValueError(f"'{arg(n)}' in '{text}' should be a whole number") from None

    m = re.match(r"^if (.+?) =>\s*(.+)$", t, re.I) or re.match(r"^if (.+?) then (.+)$", t, re.I)
    if m:
        cond = parse_condition(m.group(1), ix)
        effs = [parse_effect(x, ix) for x in re.split(r"\s*;\s*", m.group(2)) if x.strip()]
        return ("if", cond, effs)
    if low.startswith("set flag"):
        return ("set_flag", arg(2))
    if low.startswith("clear flag"):
        return ("clear_flag", arg(2))
    m = re.match(r"^add (?:counter )?([A-Za-z]\w*) ([+-]?\d+)$", t, re.I)
    if m:
        return ("add", m.group(1), int(m.group(2)))
    m = re.match(r"^([A-Za-z]\w*) ([+-]\d+)$", t)
    if m:
        return ("add", m.group(1), int(m.group(2)))
    if low.startswith("trigger"):
        w = words[1:]
        if w and w[0].lower() == "event":
            w = w[1:]
        if not w:
            raise ValueError(f"'{text}': which event?")
        show = len(w) > 1 and w[1].lower() in ("show", "shown", "(show)")
        return ("trigger", w[0].strip("`\"'"), show)
    m = re.match(r"^set (?:counter )?([A-Za-z]\w*) (?:to )?([+-]?\d+)$", t, re.I)
    if m:
        return ("set", m.group(1), int(m.group(2)))
    if low.startswith("war progress"):
        return ("war_progress", arg(2), num(3), num(4))
    if low.startswith("declare war"):
        return ("declare", arg(2))
    if low.startswith("end war"):
        return ("end_war", arg(2), num(3))
    if low.startswith("leader") or low.startswith("new leader") or low.startswith("regime change"):
        rest = words[2:] if low.startswith(("new leader", "regime change")) else words[1:]
        iso, key = _iso_and_leader(rest, ix, text)
        return ("leader", iso, key)
    if low.startswith("join faction"):
        rank = "dependent"
        m = re.search(r"\bas (none|leader|partner|dependent|slave)$", low)
        if m:
            rank = m.group(1)
        return ("join_faction", arg(2), arg(3), rank)
    if low.startswith("leave faction"):
        return ("leave_faction", arg(2))
    # unify country ISO NAMES (Dec 2026): ISO has unified a whole country and takes the name its Unified Names asset
    # (Resources/UnifiedNames/NAMES.asset) gives, e.g. "unify country RA Russia"
    if low.startswith("unify country") or low.startswith("unifies country"):
        return ("unify", arg(2), arg(3))
    if low.startswith("scene") or low.startswith("play scene"):
        return ("scene", words[-1].strip("`\"'"))
    raise ValueError(f"unknown effect '{text}'. Use e.g. 'set flag KEY', 'clear flag KEY', 'add KEY 2', "
                     "'trigger EVENT', 'war progress WAR 0 5', 'declare war WAR', 'leader ISO LEADER', "
                     "'join faction TAG ISO', 'unify country ISO Russia', 'if CONDITION => effect; effect'")


def split_effects(text: str) -> list[str]:
    if re.match(r"^\s*if\b", text, re.I):
        return [text]
    return [x for x in re.split(r"\s*;\s*", text) if x.strip()]


def expr_refs(e: tuple):
    """Yields (kind, value) references in a condition or effect expression."""
    tag = e[0]
    if tag in ("or", "and"):
        for x in e[1]:
            yield from expr_refs(x)
    elif tag == "if":
        yield from expr_refs(e[1])
        for x in e[2]:
            yield from expr_refs(x)
    elif tag in ("flag", "set_flag", "clear_flag"):
        yield ("flag", e[1])
    elif tag in ("cmp", "add", "set"):
        yield ("counter", e[1])
    elif tag == "won":
        yield ("leader", e[2])
    elif tag == "path":
        yield ("path", e[1])
    elif tag == "decision":
        yield ("decision", e[1])
    elif tag in ("fired", "since", "trigger"):
        yield ("event", e[1])
    elif tag in ("war_active", "war_over", "war_won", "white_peace", "war_progress", "declare", "end_war"):
        yield ("war", e[1])
    elif tag == "leader":
        yield ("iso", e[1])
        yield ("leader", e[2])
    elif tag in ("exists", "at_war", "playing", "leave_faction"):
        yield ("iso", e[1])
    elif tag == "member":
        yield ("iso", e[1])
        yield ("faction", e[2])
    elif tag == "join_faction":
        yield ("faction", e[1])
        yield ("iso", e[2])
    elif tag == "unify":
        yield ("iso", e[1])
        yield ("unified", (e[1], e[2]))
    elif tag == "scene":
        yield ("node", e[1])


# ---- checking ----------------------------------------------------------------------------------
class DraftContext:
    """What other drafts define, so drafts can refer to each other."""

    def __init__(self):
        self.ids: dict[str, tuple[str, str]] = {}     # id -> (kind, draft file)
        self.flags_set: set[str] = set()
        self.nodes: set[str] = set()

    def add(self, blocks: list[Block], source: str):
        for b in blocks:
            self.ids.setdefault(b.id, (b.kind, source))
            if b.kind == "PATH":
                self.nodes.add(b.id)
                if b.scene:
                    self.flags_set |= set(re.findall(r"<<\s*set_flag\s+(\w+)", b.scene))
            for e in _all_effect_texts(b):
                for m in re.finditer(r"set flag (\w+)", e[1], re.I):
                    self.flags_set.add(m.group(1))


def _all_effect_texts(b: Block) -> list[tuple[int, str]]:
    out = []
    for ln, v in b.all("on done"):
        out.append((ln, v))
    for o in b.options:
        out += o.effects
        out += [(ln, effs) for ln, _w, _m, effs in o.outcomes]
    for a in b.approaches:
        for k in ("on start", "on done", "on cancel", "on fail"):
            out += a.fields.get(k, [])
        out += [(ln, effs) for ln, _w, _m, effs in a.outcomes]
    out += [(ln, effs) for ln, _w, _m, effs in b.outcomes]
    return out


def check(text: str, ix: ProjectIndex, others: DraftContext | None = None, source: str = "") -> tuple[list[Block], list[Problem]]:
    blocks, problems = parse(text)
    others = others or DraftContext()
    if not ix.yarn_sets["flag"]:
        ix.scan_yarn_keys()
    if not blocks:
        problems.append(Problem("error", 1, "no blocks found: start each item with '## PATH id', '## EVENT id' or "
                                "'## DECISION id'"))
        return blocks, problems
    own = DraftContext()
    own.add(blocks, source)
    seen: dict[str, int] = {}
    for b in blocks:
        P = lambda sev, ln, msg, b=b: problems.append(Problem(sev, ln, msg, b.id))  # noqa: E731
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", b.id):
            P("error", b.line, f"'{b.id}' is not a valid id (letters, digits and _ only)")
        if b.id in seen:
            P("error", b.line, f"{b.id} appears twice in this draft (also line {seen[b.id]})")
        seen[b.id] = b.line
        existing = _existing_kind(ix, b.id)
        other = others.ids.get(b.id)
        if other and other[1] != source:
            P("error", b.line, f"{b.id} is also {'edited' if b.edit else 'defined'} in the draft {other[1]}")
        if b.edit:
            import edits
            edits.check_edit(b, ix, others, own, P)
            continue
        if existing:
            P("error", b.line, f"{b.id} already exists in the project as a {existing}: to change it, use "
              f"'## EDIT {b.kind} {b.id}' (or Edit in a draft on the page), or give the new one another id")
        if b.kind == "PATH":
            _check_path(b, ix, others, own, P)
        elif b.kind == "EVENT":
            _check_event(b, ix, others, own, P)
        else:
            _check_decision(b, ix, others, own, P)
        _check_mentions(b, ix, others, own, P)
    problems.sort(key=lambda p: (p.line, {"error": 0, "warning": 1, "note": 2}[p.severity]))
    return blocks, problems


ID_RE = re.compile(r"\b([A-Z]{2,3}_[A-Za-z0-9]+(?:_[A-Za-z0-9]+)*)\b")


def _check_mentions(b: Block, ix: ProjectIndex, others: DraftContext, own: DraftContext, P) -> None:
    """Ids named in a Note that exist nowhere: often a model's invention that the developer should know about."""
    for ln, v in b.all("note"):
        for tok in sorted(set(ID_RE.findall(v))):
            if (tok in ix.paths or tok in ix.events or tok in ix.decisions or tok in ix.wars or tok in ix.variables
                    or tok in ix.leader_by_asset or tok in ix.nodes or tok in ix.yarn_sets["flag"]
                    or tok in ix.yarn_sets["counter"] or tok in others.ids or tok in own.ids
                    or tok in own.flags_set or tok in others.flags_set):
                continue
            P("note", ln, f"the note mentions {tok}, which isn't in the project or the drafts")


def _existing_kind(ix: ProjectIndex, id_: str) -> str | None:
    if id_ in ix.paths:
        return "path"
    if id_ in ix.events:
        return "event"
    if id_ in ix.decisions:
        return "decision"
    return None


def _check_refs(expr: tuple, ln: int, ix: ProjectIndex, others: DraftContext, own: DraftContext, P, *, setting: bool):
    known_ids = {**others.ids, **own.ids}
    for kind, val in expr_refs(expr):
        if kind == "flag":
            if val not in ix.variables and val not in others.flags_set and val not in own.flags_set \
                    and val not in ix.yarn_sets["flag"] and not setting:
                P("warning", ln, f"nothing sets the flag {val} yet (no scene, event or draft sets it)")
        elif kind == "counter":
            v = ix.variables.get(val)
            if v is None and val not in ix.yarn_sets["counter"]:
                P("warning", ln, f"{val} is not a registered counter: use one of the country's stats, or set it in a "
                  "path scene (<<add_counter>>) so the build registers it")
            elif v and v["type"] == "flag":
                P("error", ln, f"{val} is a flag, not a counter")
        elif kind == "path":
            if val not in ix.paths and known_ids.get(val, ("",))[0] != "PATH":
                P("error", ln, f"no path {val}")
        elif kind == "event":
            if val not in ix.events and known_ids.get(val, ("",))[0] != "EVENT":
                P("error", ln, f"no event {val}")
        elif kind == "decision":
            if val not in ix.decisions and known_ids.get(val, ("",))[0] != "DECISION":
                P("error", ln, f"no decision {val}")
        elif kind == "war":
            if val not in ix.wars:
                P("error", ln, f"no war {val} (wars can't be drafted here; use an existing one)")
        elif kind == "iso":
            if val not in ix.isos and val not in ix.leader_by_asset:
                P("error", ln, f"unknown country ISO {val}")
        elif kind == "leader":
            if val not in ix.leaders:
                P("error", ln, f"no leader {val}")
        elif kind == "faction":
            if val not in ix.factions:
                P("error", ln, f"no faction with the tag {val} (known: {', '.join(sorted(ix.factions))})")
        elif kind == "node":
            if val not in ix.nodes and val not in others.nodes and val not in own.nodes:
                P("warning", ln, f"no Yarn node {val} yet")
        elif kind == "unified":
            iso, names = val
            u = getattr(ix, "unified", {}).get(names)
            if not u:
                known = ", ".join(sorted(getattr(ix, "unified", {}))) or "none yet"
                P("error", ln, f"no Unified Names asset {names} (Resources/UnifiedNames; known: {known}). Make one in the "
                  "Countries tab")
            elif iso not in u["unifiers"]:
                P("warning", ln, f"{iso} isn't one of {names}'s unifiers ({', '.join(u['unifiers']) or 'none'}): the game "
                  "names it anyway, but add it to the list in the Countries tab")


def _conds(b: Block, items: list, ix, others, own, P) -> None:
    for ln, v in items:
        if not v:
            P("error", ln, "empty condition")
            continue
        try:
            e = parse_condition(v, ix)
        except ValueError as ex:
            P("error", ln, str(ex))
            continue
        _check_refs(e, ln, ix, others, own, P, setting=False)


def _effects(items: list, ix, others, own, P) -> None:
    for ln, v in items:
        for part in split_effects(v):
            try:
                e = parse_effect(part, ix)
            except ValueError as ex:
                P("error", ln, str(ex))
                continue
            _check_refs(e, ln, ix, others, own, P, setting=True)


def _outcomes(outcomes: list, ix, others, own, P) -> None:
    if not outcomes:
        return
    total = sum(w for _ln, w, _m, _e in outcomes)
    if abs(total - 100) > 0.5:
        P("warning", outcomes[0][0], f"the chances add up to {total:g}%, not 100% (they are used as weights)")
    for ln, _w, msg, effs in outcomes:
        if not msg:
            P("warning", ln, "this outcome has no message (the player is told what happened)")
        _effects([(ln, effs)], ix, others, own, P)


def _date(b: Block, key: str, P, required: bool = False) -> int | None:
    v = b.get(key)
    if not v or v.lower() in ("-", "none", "no", "never"):
        if required:
            P("error", b.line_of(key), f"{key.title()}: missing (write YYYY-MM)")
        return None
    v = re.split(r"[,(]", v)[0].strip()
    t = date_to_turn(v)
    if t is None:
        P("error", b.line_of(key), f"{key.title()}: '{v}' is not a date (write YYYY-MM, e.g. 1962-06)")
        return None
    if not 1 <= t <= 144:
        P("error", b.line_of(key), f"{key.title()}: {v} is outside the game (1961-01 to 1972-12)")
    return t


def _yesno(b: Block, key: str, P) -> bool:
    v = b.get(key).lower()
    if not v:
        return False
    if v in ("yes", "true", "y", "1"):
        return True
    if v in ("no", "false", "n", "0"):
        return False
    P("error", b.line_of(key), f"{key.title()}: write yes or no")
    return False


def _text(b: Block, key: str, P, *, required=True, max_len=0, label=None):
    v = b.get(key)
    label = label or key.title()
    if not v:
        if required:
            P("error", b.line_of(key), f"{label}: missing")
        return
    if max_len and len(v) > max_len:
        P("warning", b.line_of(key), f"{label} is long ({len(v)} characters; aim for under {max_len})")
    if re.search(r"[{}\[\]]", v) and key in ("name", "title"):
        P("warning", b.line_of(key), f"{label} contains brackets or braces")
    if key in ("description", "text"):
        # Docs/Style/Style_Guide.md: no dramatic closers, no real-world fate notes
        from style_check import ending_issues
        for msg in ending_issues(v.replace("\\n", "\n")):
            P("warning", b.line_of(key), f"{label} {msg}")


def _check_path(b: Block, ix: ProjectIndex, others, own, P) -> None:
    leader = ix.resolve_leader(b.get("leader"))
    if not b.get("leader"):
        P("error", b.line, "Leader: missing (e.g. Leader: TR/TR_Inonu)")
    elif not leader:
        P("error", b.line_of("leader"), f"unknown leader '{b.get('leader')}' (use the asset, e.g. TR/TR_Inonu)")
    _text(b, "name", P, max_len=60)
    _text(b, "description", P, max_len=420)
    if leader:
        asset = leader.split("/")[-1]
        if not b.id.startswith(asset + "_"):
            P("warning", b.line, f"path ids for this leader start with {asset}_ (e.g. {asset}_{b.id.split('_')[-1]})")
    pos = b.get("position")
    x = y = None
    if not pos:
        P("error", b.line, "Position: missing (column, row), e.g. Position: 3, 2")
    else:
        m = re.match(r"^\(?\s*(-?\d+)\s*[, ]\s*(-?\d+)\s*\)?$", pos)
        if not m:
            P("error", b.line_of("position"), f"Position: '{pos}' should be two whole numbers, e.g. 3, 2")
        else:
            x, y = int(m.group(1)), int(m.group(2))
            if leader and x is not None:
                for p in ix.leader_tree(leader):
                    if p["x"] == x and p["y"] == y:
                        P("warning", b.line_of("position"), f"{p['id']} already sits at {x}, {y} in this tree")
    _date(b, "available", P, required=True)
    dl = b.get("deadline")
    if dl:
        _date(b, "deadline", P)
        mode = dl.split(",", 1)[1].strip().lower() if "," in dl else "bypass"
        if mode not in ("bypass", "fail"):
            P("error", b.line_of("deadline"), "Deadline: after the date write 'bypass' or 'fail'")
    for key in ("needs", "excludes"):
        for ln, v in b.all(key):
            for pid in _path_list(v):
                if pid == b.id:
                    P("error", ln, f"{b.id} can't need itself")
                elif pid not in ix.paths and own.ids.get(pid, ("",))[0] != "PATH" and others.ids.get(pid, ("",))[0] != "PATH":
                    P("error", ln, f"no path {pid}")
                elif leader and pid in ix.paths and ix.path_leader.get(pid) not in (leader, None):
                    P("note", ln, f"{pid} is in another leader's tree ({ix.path_leader.get(pid)})")
    if leader and not b.all("needs") and ix.leader_tree(leader):
        P("note", b.line, "no Needs: this path is available from the start of the leader's rule")
    _conds(b, b.all("if"), ix, others, own, P)
    _effects(b.all("on done"), ix, others, own, P)
    _outcomes(b.outcomes, ix, others, own, P)
    if b.scene is None or not b.scene.strip():
        if b.id not in ix.nodes:
            P("note", b.line, "no Scene: the export writes a developer-note scene from the name and description")
    else:
        from yarn_check import check_scene_body
        for p in check_scene_body(b.scene, ix, start_line=b.scene_line, title=b.id, draft_flags=own.flags_set | others.flags_set):
            P(p.severity, p.line, p.message)


def _path_list(v: str) -> list[str]:
    return [x.strip("`\"' ") for x in re.split(r"\s*(?:,|\bor\b|\|)\s*", v) if x.strip("`\"' ")]


def parse_fires(v: str) -> tuple[str, int] | None:
    low = v.strip().lower()
    if not low or low in ("once",):
        return ("once", 1)
    m = re.match(r"^(?:repeatable|repeat(?:s|ing)?)(?:\s*,?\s*every\s+(\d+)(?:\s*turns?)?)?$", low)
    if m:
        return ("repeatable", int(m.group(1) or 1))
    if low in ("when triggered", "only when triggered", "triggered", "on trigger"):
        return ("triggered", 1)
    return None


def _check_event(b: Block, ix: ProjectIndex, others, own, P) -> None:
    iso = b.get("country")
    if not iso:
        P("error", b.line, "Country: missing (the ISO whose folder the event goes in, e.g. TR)")
    elif iso not in ix.isos:
        P("error", b.line_of("country"), f"unknown country ISO {iso}")
    elif not b.id.startswith(iso.split("_")[0] + "_"):
        P("warning", b.line, f"event ids for this country start with {iso.split('_')[0]}_")
    _text(b, "title", P, max_len=70)
    _text(b, "text", P, max_len=900)
    super_ = _yesno(b, "super", P)
    _yesno(b, "pulp", P)
    silent = _yesno(b, "silent", P)
    # World news (BaseEvent.headline, Dec 2026): a one-line toast when the AI decides it for another country
    if _yesno(b, "headline", P) and silent:
        P("note", b.line_of("headline"), "Headline: a silent event never shows a headline")
    if b.get("quote") and not b.get("quote by"):
        P("warning", b.line_of("quote"), "Quote: add 'Quote by:' (who said it)")
    if b.get("quote") and not super_:
        P("note", b.line_of("quote"), "quotes are only shown on super events")
    fires = parse_fires(b.get("fires"))
    if fires is None:
        P("error", b.line_of("fires"), "Fires: write 'once', 'repeatable, every 6 turns' or 'when triggered'")
    _date(b, "from", P)
    _date(b, "until", P)
    ch = b.get("chance")
    if ch:
        m = re.match(r"^(\d+)\s*%?$", ch)
        if not m or not 1 <= int(m.group(1)) <= 100:
            P("error", b.line_of("chance"), "Chance: a percentage from 1 to 100")
    reqs = b.all("requires")
    if not reqs and (fires or ("once",))[0] != "triggered":
        P("warning", b.line, "no Requires: the event fires for everyone as soon as its date comes "
          "(add e.g. 'Requires: exists " + (iso or "XX") + "')")
    _conds(b, reqs, ix, others, own, P)
    if not b.options:
        P("error", b.line, "no options: add at least one 'Option: text' line")
    for o in b.options:
        if not o.text:
            P("error", o.line, "Option: the text is missing")
        elif len(o.text) > 140:
            P("warning", o.line, f"option text is long ({len(o.text)} characters)")
        _conds(b, o.show_if, ix, others, own, P)
        _effects(o.effects, ix, others, own, P)
        _outcomes(o.outcomes, ix, others, own, P)
    if fires and fires[0] == "triggered":
        triggered = any(re.search(r"\btrigger(?:\s+event)?\s+" + re.escape(b.id) + r"\b", t, re.I)
                        for blk in [b] for _ln, t in _all_effect_texts(blk))
        if not triggered:
            P("note", b.line, f"fires only when triggered: make sure a scene (<<trigger_event {b.id}>>), path or event "
              "triggers it")


def _check_decision(b: Block, ix: ProjectIndex, others, own, P) -> None:
    iso = b.get("country")
    if not iso:
        P("error", b.line, "Country: missing (ISO, e.g. TR)")
    elif iso not in ix.isos:
        P("error", b.line_of("country"), f"unknown country ISO {iso}")
    elif not b.id.startswith(iso.split("_")[0] + "_"):
        P("warning", b.line, f"decision ids for this country start with {iso.split('_')[0]}_")
    ldr = b.get("leader")
    if ldr and ldr.lower() not in ("any", "none", "-", "all", "any leader"):
        key = ix.resolve_leader(ldr)
        if not key:
            P("error", b.line_of("leader"), f"unknown leader '{ldr}' (or write 'any')")
    _text(b, "title", P, max_len=60)
    _text(b, "text", P, max_len=400, label="Text")
    if not b.get("category"):
        P("warning", b.line, "Category: missing (the heading it is listed under, e.g. Economy)")
    _date(b, "from", P)
    _date(b, "until", P)
    rep = b.get("repeat")
    if rep and not re.match(r"^(no|never|once|-|(?:yes,?\s*)?every\s+\d+(?:\s*turns?)?|\d+)$", rep.strip().lower()):
        P("error", b.line_of("repeat"), "Repeat: write 'no' or 'every 6 turns'")
    _yesno(b, "hidden", P)
    _conds(b, b.all("if"), ix, others, own, P)
    if not b.approaches:
        P("error", b.line, "no approaches: add at least one 'Approach: name'")
    for a in b.approaches:
        if not a.name:
            P("error", a.line, "Approach: the name is missing")
        if not a.fields.get("text"):
            P("warning", a.line, "approach has no Text")
        for key in ("cost", "per turn"):
            for ln, v in a.fields.get(key, []):
                for part in re.split(r"\s*[;,]\s*", v):
                    m = re.match(r"^([A-Za-z]\w*)\s+(-?\d+)$", part.strip())
                    if not m:
                        P("error", ln, f"{key.title()}: write 'COUNTER amount', e.g. 'TR_Economy 1', not '{part}'")
                        continue
                    var = ix.variables.get(m.group(1))
                    if not var or var["type"] != "counter":
                        P("error", ln, f"{key.title()}: {m.group(1)} is not a registered counter")
                    elif int(m.group(2)) < 0:
                        P("warning", ln, f"{key.title()}: a negative amount adds {m.group(2)[1:]} to {m.group(1)} instead of "
                          f"taking it (write {m.group(1)} {m.group(2)[1:]} for a cost)")
        tk = a.fields.get("takes")
        if tk and not re.match(r"^\d+(\s*turns?)?$", tk[0][1].strip().lower()):
            P("error", tk[0][0], "Takes: a number of turns, e.g. 'Takes: 3'")
        _conds(b, a.fields.get("if", []) + a.fields.get("fails if", []), ix, others, own, P)
        _effects(sum((a.fields.get(k, []) for k in ("on start", "on done", "on cancel", "on fail")), []), ix, others, own, P)
        _outcomes(a.outcomes, ix, others, own, P)
        for k in ("start scene", "done scene"):
            for ln, v in a.fields.get(k, []):
                if v and v not in ix.nodes and v not in others.nodes and v not in own.nodes:
                    P("warning", ln, f"no Yarn node {v} yet")
        if not any(a.fields.get(k) for k in ("on start", "on done", "on fail")) and not a.outcomes:
            P("warning", a.line, "this approach does nothing (no On done / On start effects or outcomes)")


# ---- blocks for the page's forms (Dec 2026) -----------------------------------------------------
def block_to_json(b: Block) -> dict:
    """A parsed block as the Paths and Events forms use it. line..end_line-1 are its lines in the draft."""
    outs = lambda items: [[w, m, e] for _ln, w, m, e in items]  # noqa: E731
    return {"kind": b.kind, "id": b.id, "edit": b.edit, "line": b.line, "end_line": b.end_line,
            "fields": {k: [v for _ln, v in vals] for k, vals in b.fields.items()},
            "options": [{"text": o.text, "ai": o.ai, "show_if": [v for _ln, v in o.show_if],
                         "effects": [v for _ln, v in o.effects], "outcomes": outs(o.outcomes)} for o in b.options],
            "outcomes": outs(b.outcomes), "approaches": len(b.approaches), "scene": b.scene}


# ---- writing existing content in the draft format -----------------------------------------------
def _one(text: str) -> str:
    """A text value for one draft line: paragraph breaks stay (as a blank line), single line breaks become spaces."""
    paras = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n"))]
    return "\n\n".join(p for p in paras if p)


def _line(text: str) -> str:
    """A one-line value (names, titles, options): all whitespace collapsed."""
    return re.sub(r"\s+", " ", text or "").strip()


def path_to_text(p: dict, ix: ProjectIndex, *, scene: bool = False, leader: str | None = None, edit: bool = False) -> str:
    out = [f"## {'EDIT ' if edit else ''}PATH {p['id']}"]
    out.append(f"Leader: {leader or ix.path_leader.get(p['id'], '?')}")
    out.append(f"Name: {_line(p['name'])}")
    out.append(f"Position: {p['x']}, {p['y']}")
    out.append(f"Available: {turn_to_date(p['turn'])}")
    if p["deadline"]:
        out.append(f"Deadline: {turn_to_date(p['deadline'])}, {p['expiry']}")
    for group in p["needs"]:
        out.append("Needs: " + " or ".join(group))
    if p["excludes"]:
        out.append("Excludes: " + ", ".join(p["excludes"]))
    for c in p["conditions"]:
        out.append(f"If: {_unwrap(c)}")
    for e in p["effects"]:
        out += _effect_lines("On done: ", e)
    out.append(f"Description: {_one(p['description'])}")
    if p["notes"]:
        out.append(f"Note: {_one(p['notes'])}")
    if scene and not edit:
        body = ix.node_text(p["scene"])
        if body:
            lines = body.split("\n")
            try:
                start = lines.index("---") + 1
            except ValueError:
                start = 0
            inner = [l for l in lines[start:] if l.strip() != "==="]
            out.append("Scene:")
            out += inner
    return "\n".join(out)


def _unwrap(c: str) -> str:
    return c[1:-1] if c.startswith("(") and c.endswith(")") and c.count("(") == 1 else c


def _effect_lines(prefix: str, e: str) -> list[str]:
    if e.startswith("random: "):
        out = []
        for part in e[len("random: "):].split(" | "):
            out.append(("  " if prefix.startswith("  ") else "") + part)
        return out
    return [prefix + e]


def event_country(e: dict) -> str:
    return e["folder"].split("/")[0] or e["owner"] or e["id"].split("_")[0]


def event_to_text(e: dict, *, edit: bool = False) -> str:
    out = [f"## {'EDIT ' if edit else ''}EVENT {e['id']}"]
    country = event_country(e)
    out.append(f"Country: {country}")
    default_owner = "" if e["super"] else country
    if e["owner"] != default_owner:
        out.append(f"Owner: {e['owner'] or 'none'}")
    out.append(f"Super: {'yes' if e['super'] else 'no'}")
    fires = {"once": "once", "repeatable": f"repeatable, every {e['cooldown']} turns", "triggered": "when triggered"}[e["mode"]]
    out.append(f"Fires: {fires}")
    if e["first"] > 1:
        out.append(f"From: {turn_to_date(e['first'])}")
    if e["last"]:
        out.append(f"Until: {turn_to_date(e['last'])}")
    if e["chance"] != 100:
        out.append(f"Chance: {e['chance']}%")
    if e["silent"]:
        out.append("Silent: yes")
    if e.get("headline"):
        out.append("Headline: yes")
    if e["pulp"]:
        out.append("Pulp: yes")
    for c in e["conditions"]:
        out.append(f"Requires: {_unwrap(c)}")
    out.append(f"Title: {_line(e['title'])}")
    out.append(f"Text: {_one(e['text'])}")
    if e["quote"] or e["quote_by"]:
        out.append(f"Quote: {_one(e['quote'])}")
        out.append(f"Quote by: {_line(e['quote_by'])}")
    for o in e["options"]:
        out.append(f"Option: {_line(o['text'])}")
        if o["ai"] != 1:
            out.append(f"  AI weight: {o['ai']:g}")
        for c in o["show_if"]:
            out.append(f"  Show if: {_unwrap(c)}")
        for eff in o["effects"]:
            out += _effect_lines("  ", eff)
    return "\n".join(out)


def decision_to_text(d: dict, *, edit: bool = False) -> str:
    out = [f"## {'EDIT ' if edit else ''}DECISION {d['id']}"]
    out.append(f"Country: {d['iso']}")
    out.append(f"Leader: {d['leader'] or 'any'}")
    out.append(f"Category: {_line(d['category'])}")
    out.append(f"Title: {_line(d['title'])}")
    out.append(f"Text: {_one(d['description'])}")
    if d["first"] > 1:
        out.append(f"From: {turn_to_date(d['first'])}")
    if d["last"]:
        out.append(f"Until: {turn_to_date(d['last'])}")
    out.append(f"Repeat: every {d['cooldown']} turns" if d["repeatable"] else "Repeat: no")
    if not d["show_unavailable"]:
        out.append("Hidden: yes")
    for c in d["conditions"]:
        out.append(f"If: {_unwrap(c)}")
    for a in d["approaches"]:
        out.append(f"Approach: {_line(a['name'])}")
        if a["text"]:
            out.append(f"  Text: {_one(a['text'])}")
        for c in a["conditions"]:
            out.append(f"  If: {_unwrap(c)}")
        if a["costs"]:
            out.append("  Cost: " + ", ".join(f"{k} {n}" for k, n in a["costs"]))
        if a["upkeep"]:
            out.append("  Per turn: " + ", ".join(f"{k} {n}" for k, n in a["upkeep"]))
        if a["duration"]:
            out.append(f"  Takes: {a['duration']}")
        for key, label in (("start", "On start"), ("done", "On done"), ("cancel", "On cancel")):
            for eff in a[key]:
                out += _effect_lines(f"  {label}: ", eff)
        for c in a["fail_if"]:
            out.append(f"  Fails if: {_unwrap(c)}")
        for eff in a["fail"]:
            out += _effect_lines("  On fail: ", eff)
        if a["start_node"]:
            out.append(f"  Start scene: {a['start_node']}")
        if a["completion_node"]:
            out.append(f"  Done scene: {a['completion_node']}")
    return "\n".join(out)


def tree_summary(ix: ProjectIndex, leader: str) -> str:
    """One line per path, compact: id (x,y) date 'Name' needs ..."""
    out = []
    for p in sorted(ix.leader_tree(leader), key=lambda p: (p["y"], p["x"])):
        needs = "; needs " + " + ".join(" or ".join(g) for g in p["needs"]) if p["needs"] else ""
        ex = "; excludes " + ", ".join(p["excludes"]) if p["excludes"] else ""
        cond = "; if " + " and ".join(_unwrap(c) for c in p["conditions"]) if p["conditions"] else ""
        out.append(f"{p['id']} ({p['x']}, {p['y']}) {turn_to_date(p['turn'])} \"{p['name']}\"{needs}{ex}{cond}")
    return "\n".join(out)
