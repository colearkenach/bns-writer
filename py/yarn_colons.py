"""Colons that Yarn Spinner would read as a speaker's name ("It's 5:30 right now." -> speaker "It's 5").

Yarn Spinner 2.4 takes everything before the first ':' of a line, and of an option, as the character's name, with or
without a space after the colon. It can't be escaped: '\\:' is a compile error ("Unexpected ':'"), and [nomarkup]
doesn't stop it (both tested Dec 2026 with the projects' own YarnSpinner 2.4.2). Look-alike colons need glyphs the
games' fonts don't all have (Blood and Soil's Special Elite has none). So in a line whose text before the first colon
isn't a speaker, and in every option, the colons are rewritten in plain words:

  times     "5:30" -> "five-thirty", "10:15 p.m." -> "ten-fifteen p.m.", "7:00" -> "seven o'clock", "17:45" -> "17.45"
  numbers   "3:1" -> "3 to 1"
  others    "three to one: a rout" -> "three to one - a rout"

Dialogue ("Name: text") keeps every colon after the name: Yarn only splits at the first. #line tags, {expressions},
[markup] and // comments are left alone. Shared by the B&S Writer and the Divinity Syndrome Yarn Writer (identical
copies in both tools).
"""
from __future__ import annotations

import re
from typing import Callable

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty"}


def _words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    t, o = divmod(n, 10)
    return _TENS[t] + (f"-{_ONES[o]}" if o else "")


_TIME = re.compile(r"\b(\d{1,2}):([0-5]\d)\b(\s*(?:[ap]\.?\s?m\.?(?![a-z])|o'clock|hours|hrs))?", re.I)
_NUMS = re.compile(r"(\d+)\s*:\s*(\d+)")


def _time(m: re.Match) -> str:
    hs, mm, suffix = m.group(1), int(m.group(2)), m.group(3) or ""
    h = int(hs)
    if not (1 <= h <= 12) or (len(hs) == 2 and hs.startswith("0")):
        return f"{hs}.{m.group(2)}{suffix}"                       # 24-hour clock: 17:45 -> 17.45
    if mm == 0:
        return f"{_words(h)} o'clock" if not suffix.strip() else f"{_words(h)}{suffix}"
    minutes = f"oh-{_words(mm)}" if mm < 10 else _words(mm)
    return f"{_words(h)}-{minutes}{suffix}"


def fix_colons(text: str) -> str:
    """Every colon in a stretch of narration or an option, rewritten so Yarn doesn't see a speaker."""
    if ":" not in text:
        return text
    t = _TIME.sub(_time, text)
    t = _NUMS.sub(r"\1 to \2", t)
    t = re.sub(r"\s*:\s*", " - ", t)
    t = re.sub(r" {2,}", " ", t).strip()
    return re.sub(r"^-\s*", "", t)


# ---- one line --------------------------------------------------------------------------------------------------
_TAIL = re.compile(r"(\s+#[^\s#]+)+\s*$")                         # trailing #line:xxxx and other tags
_COND = re.compile(r"\s*<<[^<>]*>>\s*$")                          # an option's trailing <<if ...>>
_HEADER = re.compile(r"^(title|tags|position|colorID|tracking|group|when)\s*:")   # node headers, never text


def _protect(text: str) -> tuple[str, list[str]]:
    """{expressions} and [markup] swapped for placeholders, so their colons are never touched or counted."""
    kept: list[str] = []

    def keep(m):
        kept.append(m.group(0))
        return f"\x00{len(kept) - 1}\x00"
    return re.sub(r"\{[^{}]*\}|\[[^\[\]]*\]", keep, text), kept


def _restore(text: str, kept: list[str]) -> str:
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)


def _split(body: str) -> tuple[str, str]:
    """(text, tail): a // comment and trailing #tags go into tail unchanged."""
    tail = ""
    c = re.search(r"(?<!:)//", body)
    if c:
        body, tail = body[:c.start()], body[c.start():]
    m = _TAIL.search(body)
    if m:
        body, tail = body[:m.start()], body[m.start():] + tail
    return body, tail


def speaker_of(text: str) -> str | None:
    """What Yarn takes as the speaker of a line: the text before its first colon (None: no colon)."""
    t, _kept = _protect(text)
    if ":" not in t:
        return None
    return _restore(t.split(":", 1)[0], _kept).strip()


def fix_line(line: str, is_speaker: Callable[[str], bool]) -> str:
    """One body line of a node: an option, or a line of narration or dialogue. Commands, comments and blank lines come
    back unchanged."""
    s = line.strip()
    if not s or s.startswith(("<<", "//", "#", "===", "---")) or ":" not in s or _HEADER.match(s):
        return line
    ind = line[:len(line) - len(line.lstrip())]
    option = s.startswith("->")
    body = s[2:].lstrip() if option else s
    body, tail = _split(body)
    cond = ""
    if option:
        m = _COND.search(body)
        if m:
            body, cond = body[:m.start()], body[m.start():]
    work, kept = _protect(body)
    if ":" not in work:
        return line
    if option:
        new = fix_colons(work)
    else:
        label, rest = work.split(":", 1)
        if is_speaker(_restore(label, kept).strip()) or rest.lstrip().startswith(('"', "“")):
            return line                                                  # dialogue: later colons are fine
        new = fix_colons(work)
    new = _restore(new, kept)
    return f"{ind}{'-> ' if option else ''}{new}{cond}{tail}"


def fix_yarn(text: str, is_speaker: Callable[[str], bool]) -> tuple[str, list[str]]:
    """Every node body in a Yarn file (headers untouched). Returns (text, notes: one per changed line)."""
    out, notes = [], []
    in_body = False
    for i, raw in enumerate(text.split("\n")):
        cr = "\r" if raw.endswith("\r") else ""
        line = raw[:-1] if cr else raw
        s = line.strip()
        if s == "---":
            in_body = True
        elif s.startswith("==="):
            in_body = False
        elif in_body:
            new = fix_line(line, is_speaker)
            if new != line:
                notes.append(f"line {i + 1}: '{s[:50]}' -> '{new.strip()[:50]}' (Yarn would have read "
                             f"'{(speaker_of(s[2:] if s.startswith('->') else s) or '')[:30]}' as a speaker's name)")
                line = new
        out.append(line + cr)
    return "\n".join(out), notes


def misread_speaker(line: str, is_speaker: Callable[[str], bool]) -> str | None:
    """For a checker: the speaker name Yarn would wrongly take from this line or option, or None."""
    s = line.strip()
    if not s or s.startswith(("<<", "//", "#", "===", "---")):
        return None
    option = s.startswith("->")
    body, _tail = _split(s[2:].lstrip() if option else s)
    if option:
        m = _COND.search(body)
        body = body[:m.start()] if m else body
    who = speaker_of(body)
    if who is None:
        return None
    if not option and (is_speaker(who) or body.split(":", 1)[1].lstrip().startswith(('"', "“"))):
        return None
    return who
