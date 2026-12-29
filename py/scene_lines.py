"""A finished text becomes the scene's lines: one line is one text box at the bottom of the screen (Dec 2026).

The drafts are written like the events of TNO and Red Flood, a page at a time. The game shows them in a dialogue box, a line at a
time, with the speaker's name on a plate. Here the code cuts the text; the model never writes it again, so no word can get lost or
change on the way:

- narration: a paragraph becomes boxes of one or two sentences. A sentence stays whole as long as it fits in the box.
- speech: every quotation is a line of its own,  Name Surname: "..."  "He said" goes, because the name plate says it; a "he said"
  that tells more ("Bormann said, turning the page") stays as narration.
- who speaks: from the "said Lie" around it. Only for the quotations that don't say it, the model is asked for the name.

Nobody has to speak: a text without quotations is only cut into boxes.

Measured in the game (VN Dialogue prefab: 1324 x 144 for the text, LibreFranklin at 30, shrinking to 20): two rows are about 190
characters, three 270; past 350 the letters get smaller. Half the lines written by hand in the game are under 91, nine in ten under 181.
"""
from __future__ import annotations

import re

import scene_writer as SW
from yarn_colons import fix_colons

BOX = 190                   # two rows
SPEECH = 170                # about 30 words, the most the checker likes in one spoken line
WHOLE = 270                 # one sentence may fill three rows before it is cut at a comma

UP = "A-ZÄÖÜÉÈÁÅØÆČŠŽŁŚÓÍÚ"
NAME = rf"(?:(?:von|van|de|di|al|el|da|le) )?[{UP}][\w'’\-]*\.?(?: (?:(?:von|van|de|di|al|el|da|le|der|den) ){{0,2}}[{UP}][\w'’\-]*\.?){{0,4}}"
ROLE = r"(?:[Tt]he|[Aa]n?|[Hh]is|[Hh]er|[Tt]heir|[Oo]ne of the|[Aa]nother|[Tt]he other|[Ss]omeone|[Ss]omebody)(?: (?!said\b|asked\b)[a-zäöüß\-]+){0,3}?(?: [A-Z][\w\-]+)?"
PRON = r"(?:[Hh]e|[Ss]he|[Tt]hey|I|[Ii]t)"
# only says that somebody spoke: the name plate does that
PLAIN = r"(?:said|says|asked|asks|replied|replies|answered|answers|added|adds|continued|continues|went on|goes on|repeated|responded|began|concluded|countered|told (?:him|her|them)|remarked|spoke)"
SPOKE = (r"(?:" + PLAIN[3:-1] + r"|explained|insisted|agreed|noted|observed|offered|objected|demanded|declared|announced|argued|warned|admitted|suggested|protested|pressed|called|cried|shouted|yelled|barked|snapped|hissed|growled|"
         r"muttered|murmured|mumbled|whispered|sighed|laughed|roared|bellowed|grumbled|corrected|interrupted|interjected|finished|started|told|exclaimed|stated|stammered|sneered|joked|mused|ventured|proposed|quipped|thundered|croaked|"
         r"urged|conceded|confirmed|reported|recited|read|thought|wondered|inquired|enquired|echoed|pleaded|begged|intoned|drawled|retorted|chuckled|groaned|gasped|scoffed|snarled|smiled|nodded|shrugged)")
WEAK = r"(?:sighed|laughed|smiled|nodded|shrugged|chuckled|groaned|gasped|scoffed|sneered|thought|wondered|read|started|finished|began|offered|pressed|called)"      # may also be all that somebody does
BY = re.compile(rf"^(?:(?P<a>{NAME}|{ROLE}|{PRON})(?: (?:then|only|just|at last|[a-z]+ly))? (?P<v>{SPOKE})|(?P<v2>{SPOKE}) (?P<b>{NAME}|{ROLE}|{PRON}))\b(?P<rest>.*)$", re.S)
BARE = re.compile(rf"^(?:(?:{NAME}|{ROLE}|{PRON})(?: then)? {PLAIN}|{PLAIN} (?:{NAME}|{ROLE}|{PRON}))(?: then| again)?\s*[.,:]?$")
WRITTEN = re.compile(r"(?:\b(?:read|reads|reading|titled|entitled|called|named|marked|labell?ed|headed|stamped|dubbed|the words?|phrase|slogan|motto|headline|sign|banner|so-called|as)\W*)$", re.I)
# what goes on with the sentence, so the comma before "he said" was only there for the "he said"
NO_COMMA = re.compile(r"^(?:has|have|had|is|are|was|were|will|would|can|cannot|could|should|must|may|might|does|do|did|isn't|aren't|wasn't|won't|can't|doesn't|don't|didn't|needs|wants|that|to|of|in|on|for|with|from|by|at|into|until|when|if)\b")
AND_SAID = re.compile(rf",?\s+(?:and then|then|and|but|before)\s+((?:(?:{NAME}|he|she) )?(?:said|asked|replied|answered|added|continued|went on|spoke)(?: again)?)\s*[.,:]?$")      # Lie turned round and said, "..."
# words a sentence starts with; never somebody's name
FIRST = set("""a an and after again all also although an another any anyway are as at because before behind below but by despite did do does during each either even every few finally first for from had has have here how however if in
indeed inside instead is it its just last later like many maybe meanwhile more most neither never next no none nor not nothing now of often on once one only or our out outside over perhaps please quite rather second several since so some
soon still such suddenly that the then there these they this those though through thus to today together tomorrow tonight two under until up upon very was we were what when where whether which while who why will with within without yes yet you""".split())
ENDS = ".!?…—–-"


def sentences(text: str) -> list[str]:
    out: list[str] = []
    for s in SW.split_sentences(re.sub(r"\s+", " ", text).strip()):
        if out and s[:1].islower() and out[-1][-1:] in ".…":
            out[-1] += " " + s
        else:
            out.append(s)
    return out


# ---- boxes -----------------------------------------------------------------------------------------------------------------------
def halves(s: str, most: int) -> list[str]:
    """One sentence that is too long for the box, cut where it takes a breath."""
    if len(s) <= most:
        return [s]
    best = None
    for m in re.finditer(r"(?:;|:|—|–)\s+|,\s+(?=(?:and|but|or|so|while|which|who|whose|where|because|until|though|although|as|if|when|yet|nor)\b)|,\s+", s):
        a, b = len(s[:m.end()].rstrip()), len(s) - m.end()
        if min(a, b) < 50 or (s[:m.start()].count("(") > s[:m.start()].count(")")):
            continue
        weak = 0.0 if s[m.start()] in ";:—–" else 0.1 if re.match(r"(?:and|but|or|so|while|which|who|whose|where|because|until|though|although|as|if|when|yet|nor)\b", s[m.end():]) else 0.3
        cost = weak + abs(a - b) / len(s)
        if best is None or cost < best[0]:
            best = (cost, m.end())
    if best is None:
        return [s]
    a, b = s[:best[1]].rstrip(), s[best[1]:].strip()
    if a[-1:] in ";:":                                      # what follows stands in a box of its own: a full stop
        a, b = a[:-1] + ".", b[:1].upper() + b[1:]
    return halves(a, most) + halves(b, most)


def boxes(text: str, box: int = BOX, whole: int = WHOLE) -> list[str]:
    """A paragraph -> text boxes: one or two sentences each, three if they are very short, no box much emptier than the others."""
    ss = [h for s in sentences(text) for h in halves(s, whole)]
    n = len(ss)
    if n < 2:
        return ss
    best: list[tuple[float, int]] = [(0.0, 0)] + [(1e9, 0)] * n
    for j in range(1, n + 1):
        for i in range(max(0, j - 3), j):
            size = sum(map(len, ss[i:j])) + j - i - 1
            if j - i > 1 and size > box:
                continue
            cost = best[i][0] + 0.12 + max(0.0, (100 - size) / 100) ** 2 + (0.3 if j - i > 2 else 0.0)
            if i and len(ss[i].split()) < 7 and re.match(r"(?:Or|And|Nor|But|Not)\b", ss[i]):      # "Or a courier with orders." belongs to the one before
                cost += 0.6
            if cost < best[j][0]:
                best[j] = (cost, i)
    out, j = [], n
    while j:
        i = best[j][1]
        out.append(" ".join(ss[i:j]))
        j = i
    return out[::-1]


# ---- quotations ------------------------------------------------------------------------------------------------------------------
def _leak(q: str) -> int:
    """Where the narration starts in a quotation that was never closed ("The bridges. Göring said this cheerfully, ..."), or -1."""
    at = 0
    for n, s in enumerate(SW.split_sentences(q)):
        at = q.find(s, at)
        if n and re.match(rf"(?:{NAME}|[Tt]he [a-z]+|He|She|They) (?:{SPOKE}|looked|turned|leaned|stood|sat|walked)\b", s):
            return at
        at += len(s)
    return -1


def quotes(p: str) -> tuple[list[tuple[bool, str]], bool]:
    """A paragraph as [(in quotation marks?, text)], and whether its marks were in order."""
    out: list[tuple[bool, str]] = []
    buf, inside, clean = "", False, True

    def close(text: str, good: bool) -> None:
        cut = -1 if good else _leak(text)
        if cut > 0:
            out.append((True, text[:cut].strip()))
            out.append((False, text[cut:]))
        else:
            out.append((True, text.strip()))
    for i, c in enumerate(p):
        if c not in "\"“”„«»":
            buf += c
            continue
        before, after = p[i - 1] if i else " ", p[i + 1] if i + 1 < len(p) else " "
        opens = c in "“„«" or (c == '"' and (before.isspace() or before in "([—–-") and not after.isspace()) and not (inside and before in "—–-")
        if inside and not opens:
            close(buf, True)
            buf, inside = "", False
        elif inside:                                        # another one opens: the last was never closed
            clean = False
            close(buf, False)
            buf = ""
        elif opens:
            out.append((False, buf))
            buf, inside = "", True
        else:                                               # a mark that closes nothing
            clean = False
    if inside:
        clean = False
        close(buf, False)
    elif buf:
        out.append((False, buf))
    return [(q, t) for q, t in out if t.strip()], clean


def spoken(q: str, before: str, after: str) -> bool:
    """Somebody says it, or it is only a word or a title in quotation marks (the "peace party", a banner that read "Norway")?"""
    b, a, q = before.rstrip(), after.lstrip(), q.strip()
    if WRITTEN.search(b) and not re.search(r"[.!?]$", b):
        return False
    alone = not b or b[-1] in ".!?…,:;—–"
    if alone and b[-1:] != "," and q[-1:] in ENDS + "," and (q[:1].isupper() or q[:1] in ".…'’" or q[:1].isdigit() or len(q.split()) > 3):
        return True
    if q[-1:] == ",":
        return bool(BY.match(a)) or alone
    if b[-1:] in (",", ":") and (q[-1:] in ENDS or not a):
        return True
    if q[-1:] in "?!…—–" and BY.match(a):
        return True
    if BY.match(a) and alone:                               # "Göring" said von Thomsen
        return True
    return bool(q[-1:] in ".!?…" and q[:1].isupper() and len(q.split()) > 2 and (not a or a[:1].isupper()))


def subject(s: str, leads: bool = False) -> str:
    """Who speaks, by the narration that follows a quotation or (leads) stands in front of it: "Hei nodded, but Chun said," is Chun."""
    hits = [(m.group(1), m.group(2)) for m in re.finditer(rf"(?<![\w'’])({NAME}|{ROLE}|{PRON})(?: (?:then|only|just|at last|[a-z]+ly))? ({SPOKE})\b", s)]
    hits += [(m.group("b"), m.group("v2")) for m in [BY.match(s)] if m and m.group("b")]
    strong = [w for w, v in hits if not re.fullmatch(WEAK, v)]
    if hits:
        return (strong or [w for w, _v in hits])[-1 if leads else 0]
    m = re.match(rf"^({NAME}|{ROLE}|{PRON}) [a-z]", s) if leads else None
    return m.group(1) if m else ""


ASIDE = re.compile(rf"^(?:{NAME}|{ROLE}|{PRON})(?: [a-z]+ly)? {SPOKE}(?: [a-z]+ly)?, (?!and\b|but\b|then\b|which\b|who\b)")


def same_words(old: str, new: str) -> bool:
    """Is it still the same sentence, with only the "said" gone and the verbs in another form (stopping: stopped)?"""
    ws = lambda s: [w for w in re.findall(r"[^\W\d_]+", s.lower()) if len(w) > 3 and not re.fullmatch(SPOKE, w) and w not in ("with", "that", "then", "were", "been", "while")]  # noqa: E731
    a, b = ws(old), ws(new)
    left = [w for w in a if not any(w[:4] == x[:4] for x in b)]
    more = [x for x in b if not any(w[:4] == x[:4] for w in a)]
    return all(w.endswith("ing") for w in left) and len(more) <= len(left) and abs(len(old.split()) - len(new.split())) <= 4 and new.split()[0][:3].lower() == old.split()[0][:3].lower()


def plain_asides(bits: list, ask) -> list[tuple[str, str]]:
    """"Göring said, stopping beside Kessler" stands in a box of its own now: "Göring stopped beside Kessler." The model puts it that way,
    and only an answer with the same words in it is taken. Returns what was changed."""
    todo = [b for b in bits if not b.said and b.tag and ASIDE.match(b.text)]
    if not todo or not ask:
        return []
    got = ask([{"role": "system", "content": "You edit sentences. You keep every detail and add nothing."},
               {"role": "user", "content": "In each of these the words that say somebody is speaking are not needed any more. Leave them out and make the rest a plain sentence in the past tense. Keep every other word.\n\n"
                                           "Example\n1. Morell said, turning a page and frowning.\n2. The driver asked, his hand on the door.\nAnswer\n1. Morell turned a page and frowned.\n2. The driver had his hand on the door.\n\n"
                                           "Now these:\n" + "\n".join(f"{n}. {b.text}" for n, b in enumerate(todo, 1)) + "\n\nAnswer with the numbered sentences only."}], 40 * len(todo) + 30, 0.1)
    new = {int(n): s.strip() for n, s in re.findall(r"(?m)^\s*(\d+)[.):|]\s*(.+)$", got)}
    out = []
    for n, b in enumerate(todo, 1):
        x = new.get(n, "")
        if x and x[-1] in ".!?" and '"' not in x and same_words(b.text, x):
            out.append((b.text, x))
            b.text = x
    return out


class Bit:
    """One stretch of a paragraph: narration (who None, said False) or something said."""
    def __init__(self, text: str, said: bool = False):
        self.text, self.said, self.who, self.sure, self.n, self.near = text.strip(), said, "", False, 0, ""
        self.beat = ""                                      # who does something right before it
        self.tag = False                                    # a "he said" that tells more than that


def _sentence(s: str, dropped: list[str] | None = None) -> str:
    s = s.strip()
    if dropped is not None and (m := AND_SAID.search(s)) and len(s[:m.start()].split()) > 1:
        dropped.append(re.sub(r"[^\w ]", "", m.group(0)).strip())
        s = s[:m.start()]
    s = re.sub(r"\s*[,:;]$", "", s)
    if s and s[-1] not in ".!?…—\"”)":
        s += "."
    return s[:1].upper() + s[1:]


def _join(a: str, b: str) -> str:
    """"The Führer," Terboven said, "has made his wishes known." -> The Führer has made his wishes known."""
    a, b = a.strip(), b.strip()
    if a[-1:] == ",":
        if b[:1].islower():
            a = a[:-1] if NO_COMMA.match(b) and not re.match(r"^(?:well|no|yes|then|now|so|and|but|sir|perhaps|of course|still|look|listen)\b", a, re.I) else a
        elif not re.match(r"^(?:I|I'm|I'll|I've|I'd)\b", b) and b[:1].isupper():
            a = a[:-1] + "."
    return f"{a} {b}"


def paragraph(p: str, dropped: list[str]) -> tuple[list[Bit], bool]:
    """A paragraph as narration and speech, in the order in which the game shows them. dropped: the "he said" that went."""
    p = re.sub(r"(?<=[\w'’])([\"”])\s*,(?=\s+(\S.*))", lambda m: "," + m.group(1) if BY.match(m.group(2)) else m.group(0), p)
    raw, clean = quotes(p)
    parts: list[list] = []                                  # [said?, text], what is only a word in quotation marks back in its sentence
    for i, (q, t) in enumerate(raw):
        before = parts[-1][1] if parts and not parts[-1][0] else ""
        after = raw[i + 1][1] if i + 1 < len(raw) and not raw[i + 1][0] else ""
        if q and not spoken(t, before, after):
            t = f'"{t.strip()}"'
            if parts and not parts[-1][0]:
                parts[-1][1] = parts[-1][1].rstrip() + " " + t if parts[-1][1][-1:].isspace() else parts[-1][1] + t
            else:
                parts.append([False, t])
        elif not q and parts and not parts[-1][0]:
            parts[-1][1] += t
        else:
            parts.append([q, t])
    out: list[Bit] = []
    goes_on = None                                          # the speech that a "he said," interrupts
    for i, (q, t) in enumerate(parts):
        if q:
            if goes_on is not None:
                goes_on.text = _join(goes_on.text, t)
            else:
                out.append(Bit(t, True))
            goes_on = None
            continue
        t = t.strip()
        last = out[-1] if out and out[-1].said else None
        more = i + 1 < len(parts)                           # another quotation comes in this paragraph
        if last is not None:
            ss = SW.split_sentences(t)
            head = ss[0] if ss else ""
            by = BY.match(head)
            if head and (by and last.text[-1:] != "." or head[:1].islower() or last.text[-1:] == ","):
                who = subject(head)
                last.who = last.who or who
                rest = t[len(head):].strip()
                open_ = more and not rest and head[-1:] in ",—–"
                if last.text[-1:] == "," and not open_:
                    last.text = last.text[:-1] + "."
                elif re.search(r"\w$", last.text):
                    last.text += "."
                first = bool(BARE.match(head))              # nothing stands between this speech and what may follow it
                if first:
                    dropped.append(head.strip(" ,.:"))
                else:
                    turned = by and by.group("v2") and f"{by.group('b')} {by.group('v2')}{by.group('rest')}"       # "said Lie, turning round"
                    tag = Bit(_sentence(turned or head))
                    tag.tag = True
                    # "Cárdenas replied, his voice steady." leads up to what he says; "..., and the word sounded like ..." looks back on it
                    if by and (open_ or (len(head.split()) <= 14 and not re.search(r",? and\b|\bas (?:he|she|they)\b|\bthe word", head))):
                        out.insert(len(out) - 1, tag)
                        first = True
                    else:
                        out.append(tag)
                if open_:
                    goes_on = last
                    continue
                if not rest and more and first:             # "Yes," he said. "Go on."  is one speech
                    goes_on = last
                    continue
                t = rest
                if not t:
                    continue
        if more:                                            # what leads up to the next quotation:  Lie turned round and said, "..."
            ss = SW.split_sentences(t)
            lead = ss[-1] if ss else ""
            if lead and lead[-1:] not in ".!?…\"”)":
                name = re.match(rf"^({NAME})\s*:$", lead)
                t = t[:len(t) - len(lead)].strip()
                if t:
                    out.append(Bit(t))
                if name or BARE.match(lead):
                    dropped.append(lead.strip(" ,.:"))
                else:
                    out.append(Bit(_sentence(lead, dropped)))
                who = name.group(1) if name else subject(lead, True)
                nxt = Bit("", True)
                nxt.who = who
                out.append(nxt)
                goes_on = nxt
                nxt.text = ""
                continue
        if t:
            out.append(Bit(t))
    for b in out:
        b.text = b.text.strip()
    return [b for b in out if b.text], clean


# ---- who speaks ------------------------------------------------------------------------------------------------------------------
def label(who: str, prose: str, names: list[str], exact: dict, cands: list) -> str:
    """The name on the plate for "Lie", "the district officer" or "General von Thomsen"; "" for a "he"."""
    who = re.sub(r"['’]s$", "", who.strip(" ,.:\"'“”"))
    if not who or who.lower() in FIRST or re.fullmatch(PRON, who) or re.fullmatch(r"[Ss]ome(?:one|body)|[Tt]hey|[Nn]obody|[Nn]o one|NOBODY", who):
        return ""
    while len(who.split()) > 1 and who.split()[-1].lower() in FIRST:
        who = who.rsplit(" ", 1)[0]
    m = re.match(r"^(?:the other|one of the|the|an?|his|her|their|another)\s+(.+)$", who, re.I)
    if m and (named := re.search(rf"^[a-z][\w\- ]* ((?:(?:von|van|de) )?[{UP}][\w\-]+)$", m.group(1))) and not re.match(r"[a-z\-]+ (?:von|van|de) ", m.group(1)):       # a confused Tukhachevsky
        who, m = named.group(1), None
    if m and m.group(1)[:1].islower() and not any(n.lower() == who.lower() for n in names):
        return " ".join(w[:1].upper() + w[1:] for w in m.group(1).split())
    who = m.group(1) if m else who
    last = who.split()[-1].lower()
    full = [n for n in names if n.lower() == who.lower()] or [n for n in names if n.split()[-1].lower() == last or n.lower().endswith(" " + who.lower())] \
        or ([n for n in names if n.split()[0].lower() == who.lower()] if len(who.split()) == 1 else [])
    if len(full) == 1 or (full and len(set(full)) == 1):
        return full[0]
    if full:
        return full[0]                                      # the scene's own people come first in names
    fixed = SW.fix_speaker(who, exact, cands)
    if fixed.lower() in exact:
        return fixed
    if re.match(r"(?:Von|Van|De|Di|Al|El|Da|Le) ", who) and re.search(rf"\b{re.escape(who[:1].lower() + who[1:])}\b", prose):
        who = who[:1].lower() + who[1:]                     # "Von Thomsen" only starts a sentence
    if len(who.split()) == 1 and not re.search(rf"(?:[a-z,;\"“] ?|\b(?:{SPOKE}) ){re.escape(who)}\b", prose) and len(re.findall(rf"\b{re.escape(who.split()[-1])}\b", prose)) < 2:
        return ""                                           # "Rubbing his forehead, ...": a capital only because the sentence starts there
    longest = max((x.strip() for x in re.findall(rf"\b(?:[{UP}][\w\-]+ ){{0,3}}(?:(?:von|van|de|di|al|el|da|le) )?{re.escape(who)}\b", prose)), key=len, default=who)
    longest = re.sub(r"^(?:The|A|An|But|And|When|Then|So|If|As|For|In|On|At|To|His|Her)\s+", "", longest)
    return longest[:1].upper() + longest[1:]


def doer(told: str, prose: str, names: list[str], exact: dict, cands: list) -> str:
    """Who does something in the sentence next to a quotation: most likely the one who speaks."""
    s = (SW.split_sentences(told) or [""])[-1]
    m = re.match(rf"^({NAME}|[Tt]he (?:[a-z\-]+ ){{0,2}}?[a-z\-]+)(?:['’]s? (?:[a-z\-]+ ){{1,2}}?[a-z]+ed\b| [a-z]+(?:ed|t|d|se|ook|ood|at|id|an|ew|oke|ung|ent|elt|ave)\b)", s)
    return label(m.group(1), prose, names, exact, cands) if m else ""


def ask_who(text: str, open_: list[int], people: list[str], ask, temp: float = 0.05) -> dict[int, str]:
    """{number: name} for the quotations whose speaker the text doesn't say outright."""
    last = max(open_)
    got = ask([{"role": "system", "content": "You read a scene closely and say who speaks each line."},
               {"role": "user", "content": f"In this scene every spoken line has a number.\n\n{text}\n\nWho says each line? Use the words around it, and what each person knows and wants. In a conversation the speakers take turns: "
                                           "a new paragraph is somebody else, unless the text says otherwise.\n"
                                           + (f"People in it: {', '.join(people)}. " if people else "") + "For anybody else, use the word the scene has for them (the driver: Driver).\n"
                                           f"Answer with the number and the name only, one line for each number from 1 to {last}, like this:\n1: Name\n2: Name"}], 12 * last + 30, temp)
    return {int(n): w.strip(" .\"*") for n, w in re.findall(r"(?m)^\W*(\d+)\W*[:|.)]\s*([^\n:]{2,50})", got)}


def speakers(paras: list[list[Bit]], prose: str, names: list[str], exact: dict, cands: list, ask=None) -> list[Bit]:
    """Fills in who. Returns the lines that nobody can be sure about."""
    said = [b for p in paras for b in p if b.said]
    for n, b in enumerate(said, 1):
        b.n = n
        b.who = label(b.who, prose, names, exact, cands)
        b.sure = bool(b.who)
    open_ = [b for b in said if not b.sure]
    if not open_:
        return []
    for p in paras:
        here = {b.who for b in p if b.said and b.sure}      # one paragraph, one speaker, as a rule
        for i, b in enumerate(p):
            if b.said:
                # Lunde leaned forward. "Quisling always said ..."  In real conversations that is who speaks, more than 8 times in 10;
                # who does something right after a quotation is somebody else most of the time (2 in 10).
                b.beat = doer(p[i - 1].text, prose, names, exact, cands) if i and not p[i - 1].said else ""
                b.near = next(iter(here)) if len(here) == 1 else ""
        beats = {b.beat for b in p if b.said and b.beat}
        for b in p:
            if b.said and not b.near and len(beats) == 1:
                b.near = next(iter(beats))
    guess: dict[int, str] = {}
    again: dict[int, str] = {}
    if ask:
        shown = "\n\n".join(" ".join(f'[{b.n}] {b.who + ": " if b.sure else ""}"{b.text}"' if b.said else b.text for b in p) for p in paras)
        here = [n for n in names if re.search(rf"\b{re.escape(n.split()[-1])}\b", prose)]
        people = list(dict.fromkeys(here + [b.who for b in said if b.sure]))
        # asked twice, with the people in another order: where it is only guessing, the two answers differ
        for into, order, temp in ((guess, people, 0.05), (again, people[::-1], 0.6)):
            for n, w in ask_who(shown, [b.n for b in open_], order, ask, temp).items():
                w = label(w, prose, names, exact, cands)
                if w and w.split()[-1].lower() in prose.lower():
                    into[n] = w
    # paragraphs that are nothing but speech, one after the other: two people take turns
    row = [(p[0] if len(p) == 1 and p[0].said else None, next((b for b in p if b.said), None)) for p in paras]
    everybody = {b.who for b in said if b.sure} | set(guess.values())
    turns: dict[int, str] = {}
    if len(everybody) == 2:
        other = dict(zip(sorted(everybody), sorted(everybody, reverse=True)))
        for step in (1, -1):
            seen = ""
            for only, b in row[::step]:
                if b is None:
                    seen = ""                               # narration between them: anybody may go on
                    continue
                who = b.who if b.sure else other[seen] if seen and only is not None else ""
                if who and not b.sure:
                    turns.setdefault(b.n, who)
                    if turns[b.n] != who:
                        turns[b.n] = "?"
                seen = who
    doubt = []
    for b in open_:
        # "The room fell silent." is nobody who could speak, so a "the" has to turn up as a speaker somewhere
        beat = b.beat if b.beat in names or b.beat in everybody or not re.search(rf"\b[Tt]he {re.escape(b.beat.lower())}\b", prose) else ""
        g, t = guess.get(b.n, ""), beat or turns.get(b.n, "") or b.near
        t = "" if t == "?" else t
        b.who = beat or g or t
        if not b.who or (g and t and g != t) or again.get(b.n, g) != g:
            doubt.append(b)
            b.who = b.who or "Unknown"
    return doubt


# ---- all of it -------------------------------------------------------------------------------------------------------------------
def clean_text(text: str) -> str:
    """Without what Yarn would read as code."""
    t = text.replace("\r\n", "\n").replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")").replace("<<", "").replace(">>", "")
    return re.sub(r"\*+|(?<!\w)#(?=\w)", "", t)


def count(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for w in re.findall(r"\w+", text.lower()):
        out[w] = out.get(w, 0) + 1
    return out


def lost(prose: str, pairs: list[tuple[str, str]], dropped: list[str]) -> list[str]:
    """Words of the text that are not in the lines (or in them and not in the text). Always empty; checked all the same."""
    a = count(clean_text(prose))
    for l in [x for _who, x in pairs] + dropped:
        for w, n in count(l).items():
            a[w] = a.get(w, 0) - n
    return [w for w, n in a.items() if n]


def to_lines(prose: str, names: list[str], exact: dict, cands: list, ask=None) -> dict:
    """{lines, dropped, doubt: [which lines nobody can be sure about], said, odd: quotation marks that didn't match}"""
    text = clean_text(prose)
    dropped: list[str] = []
    paras, odd = [], False
    for p in re.split(r"\n+", text):
        if p.strip():
            bits, good = paragraph(re.sub(r"\s+", " ", p.strip()), dropped)
            odd = odd or not good
            if bits:
                paras.append(bits)
    doubt = speakers(paras, text, names, exact, cands, ask)
    before = "\n\n".join(b.text for p in paras for b in p)
    eased = plain_asides([b for p in paras for b in p], ask)
    lines, unsure = [], []
    for p in paras:
        told = ""
        for b in [*p, None]:
            if b is not None and not b.said:
                told = f"{told} {b.text}".strip()
                continue
            lines += [("", x) for x in boxes(told)] if told else []
            told = ""
            if b is not None:
                new = [(b.who, x) for x in boxes(b.text, SPEECH)]
                unsure += [len(lines)] if b in doubt else []
                lines += new
    # a colon in the narration: Yarn would take what stands before it for a speaker
    flat = [f'{who}: "{x}"' if who else fix_colons(x) for who, x in lines]
    return {"lines": flat, "dropped": dropped, "doubt": unsure, "said": sum(b.said for p in paras for b in p), "odd": odd, "lost": lost(prose, [("", before)], dropped) + lost("\n".join(b.text for p in paras for b in p), lines, []), "eased": eased, "people": {who for who, _x in lines if who}}
