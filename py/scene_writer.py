"""Writes a scene node one question at a time and assembles it, so the mechanics can't be lost.

A Blood and Soil node often asks several questions in a row (developer notes put "Dev Note: Another choice
follows." between them). Local models tend to write a long opening, answer the first question and stop. So the
node is split into parts, one per question: each part's lead-in (the Dev Notes before the options) and its options.
The model writes one part at a time, continuing the scene so far, and only the writing is taken from it:

- every existing option keeps its original commands exactly (the model is asked not to write them);
- the model's option text and the lines it writes under each option are kept;
- new options the brief asks for are planned first (plan_options: text, a flag of their own and counters), then
  written in after the original options like the others; options the model invents on its own are dropped;
- an option the model left out comes back with its original text, so a question is never short of an option.

Also tidies the writing: speaker names become the game's leader names ("John Kennedy" -> "John F. Kennedy"),
walls of text are split into text boxes of one or two sentences, stray Dev Notes and blank lines are dropped.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from project_index import ProjectIndex, split_nodes

CMD_LINE = re.compile(r"^\s*<<.*>>\s*$")
MECH = re.compile(r"^\s*<<\s*(set_flag|clear_flag|add_counter|set_counter|war_progress|end_war|end_game|trigger_event|"
                  r"battle|jump|stop)\b")
# Commands that only show something, or that go with the text around them. Any other command in a lead does something in the game.
SHOWS = re.compile(r"^\s*<<\s*(if|elseif|else|endif|show_portrait|hide_portrait|wait|fade_in|fade_out|play_sfx|play_bgm|stop_bgm)\b")
SPEAKER = re.compile(r"^(\s*)([^:<>#\[\]{}]{1,60}?):\s+(.*)$")


@dataclass
class Option:
    text: str
    body: list = field(default_factory=list)     # raw lines under the option


@dataclass
class Part:
    lead: list = field(default_factory=list)     # raw lines before the options
    options: list = field(default_factory=list)


def _indent(line: str) -> int:
    e = line.expandtabs(4)
    return len(e) - len(e.lstrip())


def split_parts(body: list[str]) -> tuple[list[Part], bool]:
    """A node body as parts (lead-in + options). Returns (parts, simple); simple is False when options sit inside
    <<if>> blocks or deeper, where writing part by part isn't safe."""
    opt_lines = [l for l in body if l.strip().startswith("->")]
    if not opt_lines:
        return [Part(lead=list(body))], True
    oi = min(_indent(l) for l in opt_lines)
    parts = [Part()]
    cur: Option | None = None
    for line in body:
        s = line.strip()
        ind = _indent(line) if s else 999
        if s.startswith("->") and _indent(line) == oi:
            cur = Option(text=s[2:].strip())
            parts[-1].options.append(cur)
        elif cur is not None and (ind > oi):
            cur.body.append(line)
        elif not s:
            continue
        else:
            if parts[-1].options:
                parts.append(Part())
            cur = None
            parts[-1].lead.append(line)
    return parts, oi == 0


def node_parts(node_text: str) -> tuple[str, list[Part], bool] | None:
    nodes = split_nodes(node_text)
    if not nodes:
        return None
    parts, simple = split_parts(nodes[0]["body"])
    return nodes[0]["title"], parts, simple


def part_text(p: Part) -> str:
    out = list(p.lead)
    for o in p.options:
        out.append(f"-> {o.text}")
        out += o.body
    return "\n".join(out)


# ---- tidying the writing ------------------------------------------------------------------------------
def speaker_map(ix: ProjectIndex, portraits: list[str], iso: str) -> tuple[dict, list]:
    """(exact leader names by lowercase, candidates [(name, words, shown)]) for fixing speaker labels."""
    shown = set(portraits)
    cands = []
    for key, ldr in ix.leaders.items():
        if ldr["iso"] != iso and ldr["asset"] not in shown and not key.startswith(iso + "/"):
            continue
        words = set(re.findall(r"[\w'’-]+", ldr["name"].lower())) - {"f", "j", "the"}
        cands.append((ldr["name"], words, ldr["asset"] in shown))
    return {c[0].lower(): c[0] for c in cands}, cands


def fix_speaker(label: str, exact: dict, cands: list) -> str:
    if label.lower() in exact or label == "Dev Note":
        return exact.get(label.lower(), label)
    short = {"dick": "richard", "jack": "john", "bobby": "robert", "bob": "robert"}
    words = {short.get(w, w) if len(label.split()) > 1 else w for w in re.findall(r"[\w'\u2019-]+", label.lower())} - {
        "f", "j", "the", "president", "mr", "senator", "general"}
    if not words:
        return label
    hits = [c for c in cands if words <= c[1]]
    if len(hits) > 1:
        hits = [c for c in hits if c[2]] or hits
    if not hits and len(label.split()) == 2:
        # "Richard Colson": somebody's first name with somebody else's surname. The surname counts.
        first, last = label.lower().split()
        hits = [c for c in cands if c[2] and c[0].lower().split()[-1] == last] if any(
            c[2] and c[0].lower().split()[0] == first for c in cands) else []
    if not hits and len(label) >= 8:
        import difflib                              # "Kishi Nobususe"
        near = difflib.get_close_matches(label.lower(), [c[0].lower() for c in cands if c[2]], 1, 0.88)
        hits = [c for c in cands if near and c[0].lower() == near[0]][:1]
    return hits[0][0] if len(hits) == 1 else label


def stranded(line: str, before: str) -> str:
    """The second half of a long sentence whose first half was written again and now ends by itself: "and he'd sat there" -> "He'd sat there"."""
    m = re.match(r"^(\s*(?:[^\s:<>][^:<>]{0,60}?:\s+)?)(?:(?:and|but|so|then),? )?([a-z])(.*)$", line)
    if not m or re.match(r"^\s*(?:<<|->|//)", line) or not re.search(r"[.!?][\"')\u201d]*\s*$", before or ""):
        return line
    return m.group(1) + m.group(2).upper() + m.group(3)


ASIDE = re.compile(r"(?<=[.!?])\s+((?:He|She) said (?:it|that|this) (?:without|like|the way|as if|as though|quietly|slowly|flatly|flat|softly|with)\b.*)$")
STAGE = re.compile(r"^(?:He|She|[A-Z][\w'\u2019-]+(?: [A-Z][\w'\u2019-]+)?) (?:sat|stood|leaned|walked|looked|turned|pulled|pushed|nodded|crossed|picked|reached)\b")


def stage_line(text: str) -> bool:
    """Narration that got somebody's name in front ("Lyndon B. Johnson: Seigenthaler sat in the chair across from the desk")."""
    return bool(STAGE.match(text)) and not re.search(r"\b(?:I|you|we|me|my|us|our|your)\b|\?|'(?:m|ll|re|ve)\b", text, re.I)


SELF_TALK = re.compile(r"^\W*(?:wait|okay|ok|sorry|note|hmm|actually|let me|i (?:have been|was|am|will|need to|should)|i['\u2019](?:m|ll|ve)|here (?:is|are)|"
                       r"as (?:requested|instructed))\b.*\b(?:write|writing|written|rewrite|restart|start over|scene|prompt|instructions?|numbered)\b", re.I)


def self_talk(line: str) -> bool:
    """The model talking about its task instead of telling the scene ("Wait, I have been asked to write ONLY...")."""
    s = line.strip()
    return bool(SELF_TALK.match(s)) and not SPEAKER.match(s) and not s.startswith(("<<", "->", "//", "Dev Note"))


def counted(text: str, n: int) -> str:
    """A reply in numbered lines ("7| Richard Nixon: ..."; the first number stands in the prefill) -> the lines alone, at
    most n, without one that broke off in the middle."""
    rows = []
    for l in text.replace("\r\n", "\n").split("\n"):
        bare = re.sub(r"^\s*(?:LINE\s*)?\d{1,2}\s*[|.)]\s*", "", l).rstrip()
        if bare == l.rstrip() and rows and re.match(r"\s*[a-z]", bare) and re.search(r"[\w,'\u2019]$", rows[-1]):
            rows[-1] += " " + bare.strip()              # one line that came over two
        else:
            rows.append(bare)
    end = next((i for i, l in enumerate(rows) if l.strip().upper() == "END"), None)
    whole = end is not None or text.endswith("\n")
    rows = [l for l in rows[:end] if l.strip()]
    if rows and not whole and not re.search(r"[.!?\u2026\"\u201d\u2019')\-\u2014]$", rows[-1].strip()):
        rows.pop()
    slip = [i for i, l in enumerate(rows) if self_talk(l)]
    if slip:                                   # it started over: what comes after counts, when there is enough of it
        rows = rows[slip[-1] + 1:] if len(rows) - slip[-1] > 4 else rows[:slip[0]]
    return "\n".join(rows[:n]) + "\n"


ODD_CMD = re.compile(r"[<«《‹〈]{1,2}\s*(?:set_flag|clear_flag|add_counter|set_counter|war_progress|end_war|end_game|"
                     r"trigger_event|show_portrait|hide_portrait|battle|jump)\b[^>»》›〉]*[>»》›〉]{1,2}")
_NOT_NAME = {"a", "an", "the", "this", "that", "these", "those", "it", "he", "she", "they", "we", "i", "you", "his", "her",
             "their", "our", "but", "and", "then", "now", "here", "there", "one", "some", "all", "every", "no", "what",
             "when", "where", "why", "how", "in", "on", "at", "for", "with", "as", "if", "so"}
_PARTICLES = {"de", "von", "van", "der", "da", "del", "di", "y", "al", "bin", "ibn", "la", "le", "du", "dos", "das", "zu", "of",
              "dalla", "della", "delle", "dei", "degli", "und", "e", "i", "bint", "el", "ul", "ud", "abu", "ter", "ten", "den",
              "des", "do", "st"}


def looks_like_name(label: str) -> bool:
    """'Senator Fulbright', 'Robert McNamara', 'Abd al-Karim Qasim', 'Carlo Alberto dalla Chiesa' (yes); 'An aide',
    'It's 5', 'Nixon made the hardest choice of all' (no). Narration with a colon fails this and gets a dash."""
    label = re.sub(r"\b(of|for) the (?=[A-Z])", r"of ", re.sub(r"\bfor (?=[A-Z])", "of ", label))    # Vice-Minister of the Navy, Minister for War
    words = [w.strip("'\u2019\"") for w in label.replace(".", " ").split()]
    words = [w for w in words if w]
    if not words or words[0].lower() in _NOT_NAME or any(ch.isdigit() for ch in label):
        return False
    core = [w for w in words if w.lower() not in _PARTICLES]
    if not core or len(core) > 4 or len(words) > 6:
        return False

    def named(w: str) -> bool:
        parts = [x for x in w.split("-") if x]
        return any(x[:1].isupper() for x in parts) and all(x[:1].isupper() or x.lower() in _PARTICLES for x in parts)
    return all(named(w) or w.lower() in _PARTICLES for w in words)


def is_speaker(label: str) -> bool:
    """For yarn_colons: the text before a colon is a speaker (a name like 'Richard Nixon' or 'Senator Fulbright', or a
    Dev Note), not narration that happens to contain a colon ('It's 5:30', 'three to one: a rout')."""
    return label == "Dev Note" or looks_like_name(label)


_NAMES_CACHE: dict = {}


def speaker_test(ix=None):
    """is_speaker, plus every leader's and character's name in the project ('He Yingqin' starts like a pronoun)."""
    if ix is None:
        return is_speaker
    key = id(ix)
    if key not in _NAMES_CACHE:
        names = {"dev note"}
        for ldr in ix.leaders.values():
            names |= {ldr["name"].lower(), ldr["asset"].lower()}
        chars = getattr(ix, "res", None)
        if chars is not None:
            for f in (chars / "Characters").rglob("*.asset"):
                if "Leaders" in f.parts:
                    continue
                m = re.search(r"^\s*characterName:\s*\"?(.*?)\"?\s*$", f.read_text(encoding="utf-8", errors="replace"), re.M)
                if m:
                    names.add(m.group(1).encode().decode("unicode_escape", "ignore").lower() if "\\u" in m.group(1)
                              else m.group(1).lower())
                names.add(f.stem.lower())
        _NAMES_CACHE.clear()
        _NAMES_CACHE[key] = names
    names = _NAMES_CACHE[key]
    return lambda label: label.lower() in names or is_speaker(label)


_SENT = re.compile(r"(?<=[.!?…])[\"”’]?\s+(?=[\"“A-Z0-9])")
_ABBR = re.compile(r"\b(Mr|Mrs|Ms|Dr|St|Gen|Col|Lt|Sgt|Capt|Adm|Gov|Sen|Rep|Jr|Sr|No|Mt|U\.S|U\.K|[A-Z])\.$")   # [A-Z]: "John F."


def split_sentences(text: str) -> list[str]:
    out, buf = [], ""
    for piece in re.split(r"(?<=[.!?…])(\s+)", text):
        buf += piece
        if piece.strip() and re.search(r"[.!?…][\"”’)]?$", piece.strip()) and not _ABBR.search(piece.strip()):
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def box_lines(text: str, max_chars: int = 240, sentences_each: int = 2) -> list[str]:
    """One long line of prose -> lines of one or two sentences (each line is a text box in game)."""
    if len(text) <= max_chars:
        return [text]
    out, cur = [], ""
    sentences = []
    for s in split_sentences(text):
        # A single run-on sentence: break it at a comma, semicolon or dash near the middle.
        while len(s) > max_chars + 60:
            cut = max((m.end() for m in re.finditer(r"[,;](?= )|—| - ", s[:max_chars])), default=0)
            if cut < 60:
                break
            sentences.append(s[:cut].rstrip())
            s = s[cut:].lstrip()
        sentences.append(s)
    for s in sentences:
        if cur and (len(cur) + 1 + len(s) > max_chars or cur.count(". ") + cur.count("? ") + cur.count("! ") >= sentences_each - 1):
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


_SPLIT_AT = re.compile(r"(?<=[.!?…\"”])\s+|\s[-–—]\s+|(?<=\w):\s+")
_LABEL = re.compile(r"([^:<>#\[\]{}\"“”!?]{1,40}?):\s+\S")


def split_inline_speakers(s: str, exact: dict, cands: list) -> list[str]:
    """'Wallace's voice was cold. Governor George Wallace: "..."' -> narration line + speaker line. The model sometimes
    runs a speaker's line into narration (or two speakers into one line); Yarn would take everything before the first
    colon as the speaker's name."""
    out, start = [], 0
    for m in _SPLIT_AT.finditer(s):
        if m.start() <= start or re.search(r"(?:\b[A-Z]|\b(?:Mr|Mrs|Ms|Dr|St|Gen|Col|Lt|Sgt|Capt|Adm|Gov|Sen|Rep|Jr|Sr|U\.S))"
                                           r"\.$", s[:m.start()]):
            continue
        lm = _LABEL.match(s, m.end())
        if not lm:
            continue
        label = lm.group(1).strip()
        if not (fix_speaker(label, exact, cands).lower() in exact or looks_like_name(label)):
            continue
        head = s[start:m.start()].strip().rstrip(":-–— ").strip()
        tail = re.search(r"(?:(?<=[.!?…\"”])\s+|^)(\w+)$", head)
        if tail and tail.group(1).lower() in _NOT_NAME:        # '... a moment. Then' -> '... a moment.'
            head = head[:tail.start()].strip()
        if head:
            out.append(head)
        start = m.end()
    out.append(s[start:].strip())
    return [x for x in out if x]


NARRATION_LABEL = re.compile(r"^(?:[\[(](?:narration|narrator)[\])]\s*[:.\u2013\u2014-]*\s*|(?:narration|narrator)\s*(?:[:.\u2013\u2014-]+\s*|$))", re.I)


def tidy_prose(lines: list[str], indent: str, exact: dict, cands: list, box: int = 240) -> tuple[list[str], list[str]]:
    """Prose lines (no commands) -> clean text boxes at the given indent. Returns (lines, notes). box: the most characters a
    box of narration holds (the narration style writes longer ones, of up to four sentences)."""
    out, notes = [], []
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("Dev Note:") or s.startswith("//") or s.upper() == "END":
            continue
        s = re.sub(r"\s*#line:\w+", "", s)
        s = ODD_CMD.sub("", s).strip()       # commands the model wrote in other brackets (《add_counter X 5》)
        s = re.sub(r"\*\*?([^*\n]+?)\*\*?", r"\1", s)    # markdown emphasis shows literally in game
        s = NARRATION_LABEL.sub("", s)       # "Narration: He sat down." would be said by somebody called Narration
        if not s:
            continue
        s = s.replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")")
        pieces = split_inline_speakers(s, exact, cands)
        if len(pieces) > 1 or (pieces and pieces[0] != s):
            more, n = tidy_prose(pieces, indent, exact, cands, box)
            out += more
            notes += n
            continue
        if re.match(r"^[A-Z][^:<>]{1,50}:$", s) and len(s.split()) <= 5:
            continue                          # a name with nothing said (the model stopped there)
        # "Ota Kenji (Foreign Ministry, first secretary): ...": the name alone is the speaker
        s = re.sub(r"^([A-Z][^:()<>]{1,50}?)\s*\([^()]{1,80}\)\s*:\s+", r"\1: ", s)
        # "Theodore Sorensen, without looking up: ...": he says it all the same
        by = re.match(r"^([A-Z][^:,()<>]{1,40}), [a-z][^:<>]{1,60}:\s+", s)
        if by and fix_speaker(by.group(1), exact, cands).lower() in exact:
            s = f"{by.group(1)}: {s[by.end():]}"
        m = SPEAKER.match(s)
        if m and len(m.group(2).split()) <= 5 and stage_line(m.group(3)):
            s, m = m.group(3), None
        aside = ASIDE.search(s) if m else None
        if aside:                             # narration at the end of what somebody says gets a line of its own
            for half in (s[:aside.start()], aside.group(1)):
                more, n = tidy_prose([half], indent, exact, cands, box)
                out += more
                notes += n
            continue
        if m and len(m.group(2).split()) <= 5:
            label = m.group(2).strip()
            fixed = fix_speaker(label, exact, cands)
            if fixed != label or fixed.lower() in exact or looks_like_name(label):
                if fixed != label:
                    notes.append(f"speaker '{label}' -> '{fixed}'")
                for piece in box_lines(m.group(3)):
                    out.append(f"{indent}{fixed}: {piece}")
                continue
        if m:
            # A colon in narration: Yarn would read the text before it as a speaker.
            s = f"{m.group(2)} - {m.group(3)}"
        for piece in box_lines(s, box, 4 if box > 240 else 2):
            out.append(f"{indent}{piece}")
    return out, notes


# ---- putting a part back together ----------------------------------------------------------------------
def unwrap(lines: list[str]) -> list[str]:
    """Joins prose the model hard-wrapped at ~70 characters back into whole lines (each line is a text box, so a
    wrapped sentence would show as fragments)."""
    out: list[str] = []
    for line in lines:
        s = line.strip()
        prev = out[-1] if out else None
        if (prev is not None and s and prev.strip() and not s.startswith(("->", "<<", "//")) and not CMD_LINE.match(prev)
                and not prev.strip().startswith(("->", "//")) and _indent(line) == _indent(prev)
                and not re.search(r"[.!?…\"”’):]$", prev.strip()) and not SPEAKER.match(s)):
            out[-1] = prev.rstrip() + " " + s
        else:
            out.append(line.rstrip())
    return out


def parse_model_part(text: str) -> Part:
    """The model's answer for one part: lead lines, then options (with whatever it wrote under them)."""
    lines = text.replace("\r\n", "\n").split("\n")
    lines = [l for l in lines if not re.match(r"^\s*(```|title:|---\s*$|===)", l)]
    cut = next((i for i, l in enumerate(lines) if l.strip().upper() == "END"), None)
    if cut is not None:
        lines = lines[:cut]
    lines = unwrap(lines)
    p = Part()
    cur = None
    for line in lines:
        s = line.strip()
        if s.startswith("->"):
            cur = Option(text=s[2:].strip())
            p.options.append(cur)
        elif cur is not None and (line[:1] in (" ", "\t") or not s):
            cur.body.append(line)
        elif cur is not None and CMD_LINE.match(line) and MECH.match(line):
            cur.body.append(line)          # an unindented command right under an option still belongs to it
        elif not s:
            continue
        else:
            if cur is not None:
                # Prose after the options: the model went on to the next question; keep what belongs to this part.
                break
            p.lead.append(line)
    return p


def _cmds(o: Option) -> list[str]:
    return sorted(re.sub(r"\s+", " ", l.strip()) for l in o.body if MECH.match(l))


def _match_options(orig: list[Option], model: list[Option]) -> dict[int, int]:
    """original index -> model index: options carrying exactly the original's commands first, then by order when the
    counts agree, else by how alike the texts are."""
    out, used = {}, set()
    for i, o in enumerate(orig):
        if not _cmds(o):
            continue
        j = next((j for j, m in enumerate(model) if j not in used and _cmds(m) == _cmds(o)), None)
        if j is not None:
            out[i] = j
            used.add(j)
    if len(model) == len(orig) and not out:
        return {i: i for i in range(len(orig))}
    plain = [j for j, m in enumerate(model) if j not in used and not _cmds(m)]
    left = [i for i in range(len(orig)) if i not in out]
    pool = plain if len(plain) >= len(left) else [j for j in range(len(model)) if j not in used]
    pairs = []
    for i in left:
        for j in pool:
            r = difflib.SequenceMatcher(None, orig[i].text.lower(), model[j].text.lower()).ratio()
            pairs.append((r, i, j))
    for r, i, j in sorted(pairs, reverse=True):
        if i in out or j in used or r < 0.25:
            continue
        out[i] = j
        used.add(j)
    # Whatever is left, by order
    rest_o = [i for i in range(len(orig)) if i not in out]
    rest_m = [j for j in pool if j not in used]
    for i, j in zip(rest_o, rest_m):
        out[i] = j
    return out


@dataclass
class Built:
    """One part, finished except for the option branches: lead lines, then options with their commands and lines."""
    lead: list = field(default_factory=list)
    options: list = field(default_factory=list)     # {"text", "cmds", "prose", "indent", "new"}


def render(b: Built) -> list[str]:
    out = list(b.lead)
    for o in b.options:
        out.append(f"-> {o['text']}")
        out += o["cmds"]
        out += o["prose"]
    return out


def view(b: Built) -> list[str]:
    """The part as the model should see it when writing what comes later: the lead and the option texts, without the
    branches (they are parallel: only one of them is played)."""
    return [l for l in b.lead if not CMD_LINE.match(l)] + [f"-> {o['text']}" for o in b.options]


def own_flag(cmds: list[str], text: str, prefix: str, taken: set) -> tuple[list[str], list[str]]:
    """A new option must not set a flag an existing option sets (later content couldn't tell them apart): such a flag is
    renamed after the option, e.g. 'Full military build-up' -> US_Nixon_FullMilitaryBuildUp."""
    out, notes = [], []
    for c in cmds:
        m = re.match(r"(\s*)<<\s*set_flag\s+(\w+)\s*>>", c)
        if m and m.group(2) in taken:
            words = [w for w in re.findall(r"[A-Za-z]+", text) if w.lower() not in _NOT_NAME][:4] or ["Choice"]
            base = prefix + "".join(w[:1].upper() + w[1:].lower() for w in words)
            new, k = base, 2
            while new in taken:
                new, k = f"{base}{k}", k + 1
            notes.append(f"new option '{text}' set {m.group(2)}, like an existing option; it sets {new} instead")
            c = f"{m.group(1)}<<set_flag {new}>>"
            taken.add(new)
        elif m:
            taken.add(m.group(2))
        out.append(c)
    return out, notes


def node_flags(parts: list[Part]) -> set:
    return {m.group(1) for p in parts for o in p.options for l in o.body
            for m in [re.match(r"\s*<<\s*set_flag\s+(\w+)", l)] if m}


# ---- new options the designer's brief asks for -------------------------------------------------------
# The model is bad at adding options on its own while it rewrites a scene (it copies the original's), so they are
# planned first, in a short call of their own (text + counters), and then written into the scene like the others.
_GAP = r"(?:\s+(?!(?:between|under|after|before|for|to|in|into|of|on|with|about|from|than|each|every|all|the\s+existing)\b)[\w',’\-]+){0,4}?"
_ASKS_NEW = re.compile(r"\b(add|adding|adds|new|another|extra|more|additional|third|fourth|fifth|include|insert|offer|give|"
                       r"want|need)\b" + _GAP + r"\s+(options?|choices?|answers?|responses?|alternatives?)\b", re.I)
_NO_NEW = re.compile(r"\b(no|don'?t|do\s+not|without|never|not)\s+(?:add\w*\s+|any\s+|write\s+)*(?:new|more|extra|other)\s+"
                     r"(?:options?|choices?|answers?)", re.I)


_FILLER = {"let", "make", "get", "out", "off", "up", "down", "over", "them", "him", "its", "from", "into", "just", "to",
           "of", "by", "be", "is", "are", "was", "do", "go", "job"}


def brief_asks_for_options(brief: str) -> bool:
    """'add an extreme option', 'give the player a harsher choice' (yes); 'more dialogue between the options' (no)."""
    return bool(brief and _ASKS_NEW.search(brief) and not _NO_NEW.search(brief))


_NUMBERS = {"one": 1, "two": 2, "three": 3, "a couple of": 2, "a pair of": 2, "1": 1, "2": 2, "3": 3}


def options_wanted(brief: str) -> int | None:
    """How many new options the brief asks for: 'add an extreme option' -> 1, 'an extreme option for question 1 and a
    middle way option for question 2' -> 2, 'two harsher options' -> 2, 'more options' -> None (no limit given)."""
    m = _ASKS_NEW.search(brief or "")
    if not m:
        return None
    n = re.search(r"\b(one|two|three|a couple of|a pair of|[123])\s+(?:\w+\s+){0,3}?(?:new\s+)?(?:options|choices|answers)\b",
                  brief, re.I)
    if n:
        return _NUMBERS[n.group(1).lower()]
    if m.group(2).lower().endswith("s"):
        return None
    return max(1, len(re.findall(r"\b(?:option|choice|answer|alternative|response)\b(?!s)", brief, re.I)))


def option_summary(o: Option) -> str:
    """'sets US_Nixon_CR_Condemn; US_Civil_Rights_Tension -10, US_Nixon_Popularity +5' for the planner."""
    flags, counters = [], []
    for l in o.body:
        m = re.match(r"\s*<<\s*(set_flag|clear_flag|add_counter|set_counter|trigger_event)\s+(\w+)\s*(-?\d+)?", l)
        if not m:
            continue
        if m.group(1) == "add_counter" and m.group(3):
            n = int(m.group(3))
            counters.append(f"{m.group(2)} {'+' if n > 0 else ''}{n}")
        elif m.group(1) == "set_flag":
            flags.append(f"sets {m.group(2)}")
        else:
            flags.append(f"{m.group(1)} {m.group(2)}" + (f" {m.group(3)}" if m.group(3) else ""))
    return "; ".join(x for x in ["; ".join(flags), ", ".join(counters)] if x) or "no commands"


_PLAN_LINE = re.compile(r"^\s*(?:[-*•]\s*)?(?:->\s*)?(?:Q(?:uestion)?\s*)?(\d+)\s*[|:.)\-–]\s*(.+?)\s*$", re.I)
_EFFECT = re.compile(r"(?:add_counter\s+)?([A-Za-z][A-Za-z0-9_]*)\s*[:=]?\s*([+\-−–]\s*\d+|\d+)\b")


def brief_overlap(option: str, brief: str) -> float:
    """How much of an option's wording comes from the brief: 'Send in the National Guard' against a brief that mentions
    sending in the National Guard -> 1.0."""
    words = {w for w in re.findall(r"[a-z]+", option.lower()) if len(w) > 3 and w not in _NOT_NAME | _FILLER}
    if not words:
        return 0.0
    said = set(re.findall(r"[a-z]+", brief.lower()))
    stems = {w[:5] for w in said}
    return sum(1 for w in words if w in said or w[:5] in stems) / len(words)


_GENERIC = {"nixon", "president", "country", "government", "national", "people", "public", "white", "house", "their",
             "there", "about", "would", "should", "could", "option", "options", "choice", "answer"}


def mentioned_in(option: str, brief: str) -> bool:
    """The brief names this option: one of its distinctive words (5+ letters) is in the brief ('Publicly endorse the
    marchers' against 'an option to endorse them' -> yes). Leans towards keeping."""
    said = {w[:6] for w in re.findall(r"[a-z]+", brief.lower()) if len(w) >= 5}
    return any(w[:6] in said for w in re.findall(r"[a-z]+", option.lower()) if len(w) >= 5 and w not in _GENERIC)


def plan_options(text: str, parts: list[Part], ix: ProjectIndex, iso: str, prefix: str,
                 taken: set, wanted: int | None = None, brief: str = "") -> tuple[dict[int, list[Option]], list[str]]:
    """The planner's answer ('Q1 | option text | KEY +N, KEY -N' lines) -> {part index: [new Option]}, notes.
    Counters must exist (close spellings are fixed); amounts are kept on the scale of the node's own options; each new
    option gets a flag of its own named after it, so later content can tell it apart.
    There is no limit on how many: every option the brief asks for is kept. wanted (a count the brief gives, "an extreme
    option" = 1) only drops extra options the model made up: never one whose wording comes from the brief."""
    questions = [k for k, p in enumerate(parts) if p.options]
    if not questions:
        return {}, []
    counters = {v["key"]: v for v in ix.country_variables(iso.split("_")[0]) if v["type"] == "counter"}
    every = {k: v for k, v in ix.variables.items() if v.get("type") == "counter"}
    lower = {k.lower(): k for k in every}
    amounts = [abs(int(m.group(1))) for p in parts for o in p.options for l in o.body
               for m in [re.match(r"\s*<<\s*add_counter\s+\w+\s+(-?\d+)", l)] if m]
    limit = max(3, 2 * max(amounts, default=2))
    existing = [o.text.lower() for p in parts for o in p.options]
    out: dict[int, list[Option]] = {}
    notes: list[str] = []
    found: list[tuple] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if s.upper().startswith(("END", "NONE")):
            break
        m = _PLAN_LINE.match(line)
        if not m or "|" not in line:
            continue
        q = int(m.group(1))
        if not 1 <= q <= len(questions):
            if len(questions) != 1:
                continue
            q = 1
        k = questions[q - 1]
        bits = [b.strip() for b in m.group(2).split("|")]
        opt_text = clean_option(re.sub(r"^->\s*", "", bits[0]))
        if not opt_text:
            continue
        if len(opt_text) > 110:
            short = opt_text[:110].rsplit(" ", 1)[0].rstrip(",;:- ")
            notes.append(f"planned option '{opt_text}' was too long for an option; shortened to '{short}'")
            opt_text = short
        if any(difflib.SequenceMatcher(None, opt_text.lower(), e).ratio() > 0.85 for e in existing):
            notes.append(f"planned option '{opt_text}' is the same as an existing one; left out")
            continue
        existing.append(opt_text.lower())
        found.append((k, opt_text, bits))
    # The brief gave a count and the model planned more: keep everything taken from the brief, then the best of the rest.
    if wanted and len(found) > wanted:
        ranked = sorted(range(len(found)), key=lambda i: -brief_overlap(found[i][1], brief))
        keep = {i for i in range(len(found)) if mentioned_in(found[i][1], brief)}
        for i in ranked:
            if len(keep) >= wanted:
                break
            keep.add(i)
        for i, (_k, t, _b) in enumerate(found):
            if i not in keep:
                notes.append(f"planned option '{t}' left out: the brief asks for {wanted} and doesn't mention it")
        found = [f for i, f in enumerate(found) if i in keep]
    for k, opt_text, bits in found:
        cmds, said = [], []
        for key, num in _EFFECT.findall(" ".join(bits[1:])):
            real = key if key in every else lower.get(key.lower())
            if not real:
                close = difflib.get_close_matches(key, list(counters) or list(every), n=1, cutoff=0.8)
                real = close[0] if close else None
            if not real or real in said:
                if not real:
                    notes.append(f"planned option '{opt_text}': no counter called {key}; left that effect out")
                continue
            n = int(num.replace(" ", "").replace("−", "-").replace("–", "-"))
            v = every[real]
            span = (v.get("max", 10) or 10) - (v.get("min", -10) or -10)
            cap = max(1, min(limit, span // 2 if span > 0 else limit))
            if abs(n) > cap:
                notes.append(f"planned option '{opt_text}': {real} {n:+d} is far beyond this scene's scale; made it "
                             f"{cap if n > 0 else -cap:+d}")
                n = cap if n > 0 else -cap
            if n:
                cmds.append(f"<<add_counter {real} {n}>>")
                said.append(real)
            if len(cmds) >= 3:
                break
        words = [w for w in re.findall(r"[A-Za-z]+", opt_text) if w.lower() not in _NOT_NAME | _FILLER][:3] or ["Choice"]
        base = prefix + "".join(w[:1].upper() + w[1:].lower() for w in words)
        flag, n2 = base, 2
        while flag in taken or flag in ix.variables:
            flag, n2 = f"{base}{n2}", n2 + 1
        taken.add(flag)
        o = Option(text=opt_text, body=["\t" + c for c in [f"<<set_flag {flag}>>"] + cmds])
        out.setdefault(k, []).append(o)
    return out, notes


_IF = re.compile(r"^\s*<<\s*if\b")
_ELSE = re.compile(r"^\s*<<\s*(elseif|else)\b")
_ENDIF = re.compile(r"^\s*<<\s*endif\b")


def drop_empty_ifs(lines: list[str]) -> list[str]:
    """<<if ...>> <<else>> <<endif>> with nothing between them (the model copies an original's condition lines but not
    the mechanics inside, which are put back on their own) -> removed."""
    out = list(lines)
    changed = True
    while changed:
        changed = False
        for i, l in enumerate(out):
            if not _IF.match(l):
                continue
            j = i + 1
            while j < len(out) and _ELSE.match(out[j]):
                j += 1
            if j < len(out) and _ENDIF.match(out[j]):
                del out[i:j + 1]
                changed = True
                break
    return out


def around(orig: list[str], lines: list[str]) -> list[str]:
    """New lines between the commands of the original lead: its opening ones (portraits) in front, its mechanics (rare) behind."""
    head = []
    for l in orig:
        if not CMD_LINE.match(l):
            break
        head.append(l.strip())
    rest = [l.rstrip() for l in orig[len(head):] if CMD_LINE.match(l)]
    return head + lines + (rest if any(MECH.match(l) or not SHOWS.match(l) for l in rest) else [])


def build_part(model: Part, orig: Part, *, first: bool, allow_new: bool, exact: dict, cands: list,
               label: str, prefix: str = "", taken: set | None = None,
               planned: list | None = None, box: int = 240) -> tuple[Built, list[str]]:
    """planned: new options planned from the brief (Option with its commands in body); they come after the original
    options, with the model's wording when it wrote them, and are put back with the planned wording when it didn't."""
    notes: list[str] = []
    b = Built()
    # Lead: the original's opening commands (portraits) first, then the model's writing in its order. The model may use
    # presentation commands and <<if>> blocks for conditional text, but no mechanics of its own here.
    head = []
    for l in orig.lead:
        if not CMD_LINE.match(l):
            break
        head.append(l.strip())
    if first:
        b.lead += head
    body: list[str] = []
    for l in model.lead:
        s = l.strip()
        if CMD_LINE.match(l):
            if s in head or MECH.match(s):
                continue
            if re.match(r"<<\s*(if|elseif|else|endif|show_portrait|hide_portrait|wait|fade_in|fade_out|play_sfx|play_bgm|"
                        r"stop_bgm)\b", s):
                body.append(s)
            continue
        p, n = tidy_prose([l], "", exact, cands, box)
        notes += n
        body += p
    opens = sum(1 for s in body if re.match(r"<<\s*if\b", s))
    closes = sum(1 for s in body if re.match(r"<<\s*endif\b", s))
    if opens != closes:
        body = [s for s in body if not re.match(r"<<\s*(if|elseif|else|endif)\b", s)]
        notes.append(f"{label}: the model's <<if>> blocks didn't close, so their text is shown unconditionally")
    body = drop_empty_ifs(body)
    if not any(not CMD_LINE.match(s) for s in body):
        body += [l.strip() for l in orig.lead if l.strip().startswith("Dev Note:")]
        notes.append(f"{label}: the model wrote no lead-in, so the developer notes were kept")
    b.lead += body
    # Mechanics in the original lead (rare): keep them, with the <<if>> lines around them, exactly as they were.
    rest = [l.rstrip() for l in orig.lead[len(head) if first else 0:] if CMD_LINE.match(l)]
    if any(MECH.match(l) or not SHOWS.match(l) for l in rest):          # not only MECH: <<council_course reform 10>> got lost
        b.lead += rest
    # Options: the original ones, then the planned new ones
    planned = list(planned or [])
    targets = list(orig.options) + planned
    match = _match_options(targets, model.options)
    used = set(match.values())
    for i, o in enumerate(targets):
        is_new = i >= len(orig.options)
        j = match.get(i)
        m = model.options[j] if j is not None else None
        text = clean_option(m.text if m and m.text else o.text) or o.text
        if len(text) > 110:
            text = o.text
        indent = next((l[:len(l) - len(l.lstrip())] for l in o.body if l.strip()), "\t") or "\t"
        opt = {"text": text, "cmds": [l.rstrip() for l in o.body if l.strip() and l.strip().startswith("<<")],
               "prose": [], "indent": indent, "new": is_new}
        if m is None and is_new:
            notes.append(f"{label}: the model didn't write the new option '{o.text}', so it was added as planned")
        elif m is None:
            notes.append(f"{label}: the model left out '{o.text}', so it was put back")
        else:
            p, n = tidy_prose([l for l in m.body if not CMD_LINE.match(l)], indent, exact, cands)
            notes += n
            opt["prose"] = p
        b.options.append(opt)
    for j, m in enumerate(model.options):
        if j in used:
            continue
        cmds = [l.strip() for l in m.body if MECH.match(l)]
        same = next((o for o in orig.options if sorted(l.strip() for l in o.body if MECH.match(l)) == sorted(cmds)), None)
        if allow_new and cmds and same is not None:
            notes.append(f"{label}: dropped the new option '{m.text.strip()}' (it only repeated '{same.text}')")
        elif allow_new and cmds:
            p, n = tidy_prose([l for l in m.body if not CMD_LINE.match(l)], "\t", exact, cands)
            if taken is not None and prefix:
                cmds, n2 = own_flag(cmds, clean_option(m.text), prefix, taken)
                notes += [f"{label}: {x}" for x in n2]
            b.options.append({"text": clean_option(m.text), "cmds": ["\t" + c for c in cmds], "prose": p, "indent": "\t",
                              "new": True})
            notes.append(f"{label}: new option '{m.text.strip()}'")
        elif allow_new:
            notes.append(f"{label}: dropped the new option '{m.text.strip()}' (it had no commands, so it would do nothing)")
        else:
            notes.append(f"{label}: dropped an option the model added on its own ('{m.text.strip()}'); to add options, "
                         "ask for them in the brief (e.g. 'add a harsher option')")
    return b, notes


def assemble_part(model: Part, orig: Part, *, first: bool, allow_new: bool, exact: dict, cands: list,
                  label: str) -> tuple[list[str], list[str]]:
    """The finished lines for one part (without separate branches). Returns (lines, notes)."""
    b, notes = build_part(model, orig, first=first, allow_new=allow_new, exact=exact, cands=cands, label=label)
    return render(b), notes


def clean_option(text: str) -> str:
    t = ODD_CMD.sub("", text or "").strip()
    t = t.replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > 1 and t[0] in '"“' and t[-1] in '"”':          # the whole option in quotes
        t = t[1:-1].strip()
    if t.count('"') % 2:                                        # an unbalanced quote
        t = t.replace('"', "")
    return t


# ---- what a choice does, in words ----------------------------------------------------------------------
def effects_hint(cmds: list[str], ix: ProjectIndex) -> str:
    """'Kennedy's loyalty falls sharply (-10); civil-rights tension falls...' for the model to dramatise."""
    out = []
    for line in cmds:
        m = re.match(r"\s*<<\s*(\w+)\s*(.*?)\s*>>", line)
        if not m:
            continue
        cmd, args = m.group(1), re.findall(r'"[^"]*"|\S+', m.group(2))
        args = [a.strip('"') for a in args]
        if cmd in ("add_counter", "set_counter") and len(args) >= 2:
            v = ix.variables.get(args[0]) or {}
            label = v.get("label") or re.sub(r"([a-z])([A-Z])", r"\1 \2", args[0].split("_", 1)[-1].replace("_", " "))
            try:
                n = int(args[1])
            except ValueError:
                continue
            desc = re.split(r"(?<=[.!?])\s", v.get("description", "") or "")[0][:140]
            if cmd == "set_counter":
                out.append(f"{label} is set to {n}" + (f" ({desc})" if desc else ""))
                continue
            span = max(1, (v.get("max", 10) or 10) - (v.get("min", -10) or -10))
            size = abs(n) / span
            word = "a little" if size < 0.06 else ("noticeably" if size < 0.15 else "sharply")
            out.append(f"{label} {'rises' if n > 0 else 'falls'} {word}" + (f" ({desc})" if desc else ""))
        elif cmd in ("set_flag", "clear_flag") and args:
            out.append(f"{'records' if cmd == 'set_flag' else 'undoes'} the choice '{args[0]}'")
        elif cmd == "trigger_event" and args:
            e = ix.events.get(args[0]) or {}
            out.append(f"it sets off '{e.get('title') or args[0]}'")
        elif cmd == "war_progress" and len(args) >= 3:
            w = ix.wars.get(args[0]) or {}
            sides = w.get("sides") or []
            try:
                side = sides[int(args[1])]["name"]
            except (ValueError, IndexError, KeyError):
                side = f"side {args[1]}"
            out.append(f"{w.get('name') or args[0]} swings toward {side}")
        elif cmd == "end_war" and args:
            out.append(f"it ends the war {args[0]}")
        elif cmd == "end_game":
            out.append("it ends the game")
    return "; ".join(out) or "nothing measurable: it sets the tone"