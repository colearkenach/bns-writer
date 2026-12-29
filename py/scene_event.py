"""Scenes written the way real events are (Dec 2026). It took the place of the scene card.

The card asked for one image, a turn and a last line, with AI-made samples and eleven rules: that is a recipe for mic drops and for a
Prime Minister's cup of tea as the most important thing in the world. Here there are no rules at all. Real events from
reference/ (mod_events.py), each under notes like the designer's, make one long document, and it breaks off where this scene's text
begins; the model goes on with it. It is not asked as a chat, because an assistant that answers falls back into its own manner. What it does with them is then checked against how those events are written, by numbers and by code, not by the model.

  drafts   three drafts, each learning from other events. One that reads like AI is written again before anybody sees it.
  finish   the picked one becomes Yarn: options and commands are the scene's own, word for word.
"""
from __future__ import annotations

import hashlib
import pickle
import re

import guide as G
import mod_events as M
import scene_card as C
import scene_lint as L
import scene_writer as SW

NAME = "event"
DRAFTS = 3
SHOTS = 5                    # real events in front of each draft
SPEECH = (0.0, 0.0, 0.4)    # how much speech the first, second and third draft are asked for
LABELS = ("told", "told another way", "with a conversation")
SHOWN = 3.0                  # a draft further from the real events than this isn't shown (9 real events in 10 are under 1.8)
TRIES = 4                    # how often one draft is written before the best try is shown

# ---- what gives AI prose away -------------------------------------------------------------------------------------------------
TELLS = {
    r"\blike an? [\w\s-]{2,40}? (?:he|she|they|that|who|which)\b": "a comparison",
    r"\bas (?:if|though)\b": "\"as if\"",
    r"\bthe (?:kind|sort) of \w+ (?:that|who|an?|he|she|you|no|men|people)\b": "\"the kind of ... that\"",
    r"\bthe way (?:a|an|one|men|people|you)\b": "\"the way a man ...\"",
    r"\b(?:it|this|that|he|she) (?:was|is|were) (?:not|n't) [^.;]{2,60}[.;,] (?:it|this|that|he|she) (?:was|is)\b": "\"it was not X, it was Y\"",
    r"\bnot (?:because|for|out of|from) [^.,]{3,50}, but\b": "\"not because X, but Y\"",
    r"(?:^|[.!?] )No [^.!?]{2,40}\. No\b": "\"No X. No Y.\"",
    r"\b(?:the|a) silence\b": "the silence", r"\bhung in the air\b|\blet (?:the|that|it) [\w ]{0,20}(?:sit|hang|settle|stand)\b": "words that hang in the air",
    r"\bsomething (?:like|close to|that might have been|in (?:his|her) (?:face|voice|eyes|chest))\b": "\"something like ...\"",
    r"\b(?:did not|didn't) (?:look up|look at|move|answer|smile|blink|flinch|reach|speak|need to)\b": "\"did not look up\"",
    r"\bfor (?:a (?:long |brief )?moment|the first time|a beat)\b": "\"for a moment\"",
    r"\b(?:said|says|saying) nothing\b": "\"said nothing\"", r"\bnobody (?:asked|spoke|moved|said|noticed)\b|\bno one (?:asked|spoke|moved|said)\b|\b(?:nobody|no one) \w+ed (?:him|her|them|it)\b": "\"nobody spoke\"",
    r"\bthe (?:weight|shape|taste|sound|smell) of\b": "\"the weight of ...\"", r"\btrying to (?:put|find) (?:\w+ )?words\b|\bput(?:ting)? words to\b": "\"trying to put words to\"",
    r"\b(?:is|are|was|were) real\b": "\"... are real\"", r"\b(?:leans?|leaned) (?:forward|back)\b": "leaning forward", r"\b(?:taps?|tapped|drums?|drummed)\b[^.]{0,30}\b(?:pen|pencil|fingers?|desk|table)\b": "tapping",
    r"\bsteepled\b|\bpinched the bridge\b|\bexhaled\b|\ba breath (?:he|she)\b": "a stock gesture", r"\bquiet(?:ly)?\b[^.]{0,20}\bdangerous\b|\bdeliberate(?:ly)?\b": "\"deliberately\"",
    r"\ban? (?:man|woman|country|state|party|people) (?:with|who|that) [\w' ]{3,40} (?:can|is|was|will|does|has|had) ": "a maxim (\"a man who ...\")",
    r"\bwhich (?:is|was) (?:not an? \w+, (?:but|and)|the answer (?:he|she|they))\b": "\"which is not a ..., but\"",
    r"\bsmell(?:ed|s|ing)? of\b": "smells", r"\bhands? (?:still|flat|folded)\b": "still hands", r"\bthe only (?:thing|one|man|sound) in the room\b": "\"the only thing in the room\"",
    r"(?:^|[.!?] )What (?:he|she|they|it) (?:did not|didn't|had not|was not|wasn't)\b": "\"What he did not ...\"", r"\b(?:is|are|were|was) a (?:people|nation|country) (?:who|that)\b": "\"are a people who ...\"",
    r"\b[Aa]n? (\w+) (?:that|who) [\w' ]{2,30} is an? \1\b": "a maxim (\"a man who ... is a man ...\")",
    r"\bsomewhere (?:in|down|outside|beyond|behind)\b": "\"somewhere outside\"", r"\bthat was the (?:thing|point|problem|trick)\b": "\"that was the thing\"",
    # the encyclopedia manner: none of these is in more than 1 real event in 100 (3,000 looked at)
    r"\b(?:duality|paradox)\b|\b(?:that|would|came to) define[ds]?\b": "an essay, not an event",
    r"\bimplement\w* (?:a )?(?:series|number|range|policies|economic|sweeping|reforms)\b|\ba series of (?:\w+ )?(?:reforms|policies|measures|changes)\b": "an essay, not an event ",
    r"\bin many ways\b|\bin the eyes of many\b|\bat once \w+ and \w+": "an essay, not an event  ",
    r"\b(?:was|is) (?:well )?known for (?:his|her|their)\b|\bman of the people\b|\bundisputed\b": "an essay, not an event   ",
    r"\b(?:reshape|usher in|pave the way|shape the future|in its (?:own )?image)\b|\ba (?:reflection|testament|reminder|symbol) (?:of|to|that)\b": "an essay, not an event    ",
    r"\bsought to (?:create|build|promote|address|ensure|establish)\b|\b(?:greatest|lasting|profound|significant) (?:impact|influence|effect|consequences)\b": "an essay, not an event     ",
    r"\b(?:sent |sending )?(?:shock ?waves|ripples) (?:through|across)\b|\b(?:ran|running) rampant\b|\bone thing (?:was|is) (?:certain|clear|sure)\b|\b(?:only )?time (?:will|would) tell\b|\b(?:the )?answers? remain(?:s|ed) (?:unknown|unclear|to be seen)\b"
    r"|\bremain(?:s|ed) to be seen\b|\b(?:brighter|better|bold new) (?:future|era)\b|\bpolitical landscape\b|\btaken aback\b|\bintriguing\b|\bsimple,? yet \w+|\b(?:bold|strategic) (?:move|step)\b|\bnone other than\b": "a newspaper phrase",
    # Hemmingway's own manner: in at most 1 real event in 100, up to forty times as often in what it writes
    r"\bthe way (?:that )?(?:he|she|they|it|you|some|other|certain|only)\b|\bin (?:the|a) way (?:that )?(?:a|an|the|only|he|she|it|[A-Z]\w+['\u2019]s)\b": "\"the way he ...\"",
    r"(?:^|[.!?] )Not (?:as |a |an |the |for |because )[^.!?]{2,60}\. (?:Not|But|He|She|It|Just)\b": "\"Not as a ... Not as a ...\"",
    r"\b(?:That|This|It) was the (?:fact|part|thing|news|trick|point|answer|difference|reason) (?:that|he|she|they)\b|, and that was (?:the|all|enough|what|why)\b": "\"That was the part that ...\"",
    r"\bsomething (?:approaching|resembling|closer to|better than whatever)\b|\bthe particular \w+ of\b|\bof (?:a man|men|someone|people) who\b|\bwith the \w+ of (?:a|an) \w+ (?:who|that)\b": "\"the ... of a man who\"",
    r"\bkept not \w+ing\b|\bHe did not (?:think about|say|mention|ask)\b[^.]{0,30}\.|\bNone of (?:this|it) (?:surprised|mattered)\b|(?:^|[.!?] )What (?:surprised|mattered|remained|worried|troubled)\b": "what somebody doesn't think or say",
    r"\bThe (?:problem|question|answer|truth|arithmetic|math|plan) was simple\b|\bread (?:it|the [\w ]{3,30}) twice\b": "a stock phrase",
    # what people do between two lines of AI dialogue: each in under 1 of 100 real conversations (900 looked at)
    r"\bjaws? (?:tightened|clenched|set|worked)\b|\bclenched (?:his|her) jaw\b|\beyes (?:narrow\w*|half-closed|darkened|hardened)\b|\bnarrowed (?:his|her) eyes\b|\b(?:his|her) voice (?:was )?(?:low|steady|flat|even|quiet|soft|calm|barely)\b"
    r"|\bin a (?:low|flat|even|quiet) voice\b|\b(?:spat|let) the word\b|\bthe word (?:sounded|hung|landed|tasted)\b|\bsaid (?:flatly|evenly|dryly|softly|simply)\b|\b(?:walked|moved|crossed|turned|stepped) (?:over )?to the window\b"
    r"|\b(?:did not|didn't) reach (?:his|her) eyes\b|\bsmile (?:did not|didn't) waver\b|\bwas (?:quiet|silent) for a\b": "stage business",
    r"\bA (?:society|nation|state|world) that (?:was|had|would)\b": "an essay, not an event      ",
}
FLOURISH = re.compile(r"\b(?:nobody|no one|nothing|neither|never|still|already|silence|alone|again|waited|waiting|watched|empty|dark|cold|quiet)\b", re.I)


# "..., which is the one place it has never been.": a sentence that turns round on itself at the end
QUIP = re.compile(r"\bthe (?:one|only) (?:\w+ ){1,2}(?:that )?(?:it|he|she|they|nobody|no one) (?:\w+ ){0,2}(?:never|not|no longer|still|ever)\b|, (?:which|and that) (?:is|was) (?:the (?:one|only|whole|real|entire)|all|not the same|another matter|enough|the (?:point|problem|trouble|difficulty))\b[^,]*$"
                  r"|\band (?:the rest|that) (?:is|was) (?:work|all|enough|the end of it)\.?$", re.I)
COUNTED = re.compile(r"(?m)^(?:And )?[Tt]he (?:second|third|fourth|fifth)\b")


def tells(text: str) -> list[str]:
    """The phrases that sound like AI, each as [what: the words]. Words that two of them match count once."""
    out, taken = [], []
    for rx, name in TELLS.items():
        for m in re.finditer(rx, text, re.I | re.M):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append(m.span())
            out.append(f"{name.strip()}: \"{' '.join(m.group(0).split())[:60]}\"")
    return out


def covered(notes: str, text: str) -> float:
    """How much of the notes the text tells (0 to 1). A draft that has let go of them falls back on brandy and windows."""
    stems = lambda x: {w[:6] for w in M.terms(x) if len(w) > 4}  # noqa: E731
    n = stems(notes)
    return len(n & stems(text)) / len(n) if len(n) > 7 else 1.0


def same_again(text: str) -> float:
    """The same three words over and over ("a society that", "he implemented a"): 0.004 in the usual real event, under 0.034 in 98 of 100."""
    w = re.findall(r"[\w']+", text.lower())
    g = [tuple(w[i:i + 3]) for i in range(len(w) - 2)]
    return (len(g) - len(set(g))) / max(1, len(g))


def twice(text: str, run: int = 7) -> str:
    """Seven words in a row that come back later in the same text."""
    w, seen = re.findall(r"[\w']+", text.lower()), set()
    for i in range(len(w) - run + 1):
        g = tuple(w[i:i + run])
        if g in seen:
            return " ".join(g)
        seen.add(g)
    return ""


def closer(sentence: str) -> bool:
    """A last sentence that is there for the effect: a few words, an object or a hand to look at, a hush."""
    told = re.sub(r"[\"“][^\"”]*[\"”]", "", sentence)
    n = len(sentence.split())
    if QUIP.search(told):
        return True
    if n < 8 or n < 26 and re.match(r"(?:Outside|Behind (?:him|her|them)|Somewhere|Beyond the|Far (?:off|away|below)|In the (?:corridor|courtyard|distance|street|hall|garden)|Down(?:stairs| in)|Above (?:him|her|them)|Below)\b", told):
        return True
    if n < 16 and re.match(r"(?:But|And|Yet|Then|Still)\b", told):
        return True
    prop = bool(M.PROPS.search(told) or M.BODY.search(told))
    return n < 26 and (prop or (n < 16 and bool(FLOURISH.search(told)))) or any(re.search(rx, told, re.I) for rx in TELLS)


LISTING = re.compile(r"\b(?:two|three|four|both|several) (?:\w+ )?(?:paths?|roads?|choices|options|answers|ways|courses|doors|possibilities)\b[^.!?]*(?:lay|lie|lies|were|are|remained?|stood|stand|open|before|in front)\b"
                     r"|\b[Tt]here (?:were|are) (?:two|three|four|several) (?:\w+ )?(?:ways|options|choices|paths|roads|courses|answers)\b|\b[Nn]othing (?:is|was|has been|had been) (?:yet )?decided\b"
                     r"|\bhad (?:\w+ )?options\b|\bweighed the options\b|\bIt could [^.;]{5,90}\. (?:Or it|It) could\b|\bhad not (?:yet )?decided\b"
                     r"|\b(?:is|was|has been|had been) not (?:yet )?(?:been )?decided\b|\b(?:is|was) still open\b|\bIt could be [^.!?]*, or [^.!?]*\bor\b"
                     r"|\bthe (?:choice|decision|question) (?:was|is|now|before|that)\b|\bhe (?:could|can) (?:either|send|choose)\b[^.!?]*\. (?:Or|He could)\b", re.I)


def without_options(text: str, options: list[str], least: int = 95, people: set = frozenset()) -> tuple[str, list[str]]:
    """"Court him and ... Tolerate it and ... Break it and ...": the options gone through one by one. The player sees them next."""
    first = {o.split()[0].lower().strip(",;:") for o in options if o.split()} - {"the", "a", "an", "let", "no", "he", "she", "they", "it", "his", "her"} - {x.lower() for x in people}      # "Lunde - a Norwegian face": what Lunde wants is story
    paras = [M.sentences(p) for p in text.split("\n") if p.strip()]
    flat = [(i, j) for i, p in enumerate(paras) for j, s in enumerate(p) if (s.split() or [""])[0].lower().strip(",;:") in first]
    if len({paras[i][j].split()[0].lower() for i, j in flat}) < 2:
        return text, []
    i, j = flat[0]
    kept = [" ".join(p) for p in paras[:i]] + ([" ".join(paras[i][:j])] if j else [])
    if len(" ".join(kept).split()) < least or least and re.search(r"[\"“]", " ".join([*paras[i][j:], *(s for p in paras[i + 1:] for s in p)])):
        return text, []                                     # people go on talking after it
    return "\n\n".join(kept), [" ".join([*paras[i][j:], *(s for p in paras[i + 1:] for s in p)])]


def end_plainly(text: str, least: int = 95) -> tuple[str, list[str]]:
    """Takes the punch lines off: a list of the options at the end (the player sees them next), a flourish as the last sentence, as
    often as there is one and enough is left, and a few clipped words at the end of any other paragraph. Speech stays."""
    cut = []
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    for i, p in enumerate(paras[1:], 1):                    # "Two roads lie before him." and then a paragraph for each option
        first = M.sentences(p)[0]
        if len(first.split()) < 14 and LISTING.search(first) and len(" ".join(paras[:i]).split()) >= least:
            cut.append(" ".join(paras[i:]))
            paras = paras[:i]
            break
    s = M.sentences(paras[-1])
    at = next((i for i, x in enumerate(s) if LISTING.search(" ".join(s[i:i + 2]))), None)
    if at is not None and len(" ".join(paras[:-1] + s[:at]).split()) >= least:
        cut.append(" ".join(s[at:]))
        paras = paras[:-1] + ([" ".join(s[:at])] if at else [])
    for i, p in enumerate(paras[:-1]):
        s = M.sentences(p)
        if len(s) > 2 and len(s[-1].split()) < 7 and not re.search(r"[\"“”]", s[-1]) and len(" ".join(paras).split()) - len(s[-1].split()) >= least:
            cut.append(s[-1])
            paras[i] = " ".join(s[:-1])
    text = "\n\n".join(paras)
    while len(cut) < 4:
        paras = [p for p in text.split("\n") if p.strip()]
        s = M.sentences(paras[-1])
        alone = len(s) == 1 and len(paras) > 1 and len(s[0].split()) < 18 and not re.search(r"[\"“”]", s[0])
        if re.search(r"[\"”]\s*$", s[-1]) and len(s[-1].split()) > 7 or not (closer(s[-1]) or alone):
            break
        rest = "\n\n".join(paras[:-1] + ([" ".join(s[:-1])] if s[:-1] else []))
        if len(rest.split()) < least or rest.count('"') % 2:
            break
        cut.append(s[-1])
        text = rest
    return text, cut


def verdict(text: str) -> tuple[float, list[str]]:
    """(how far it is from the real events, what to tell the designer). 0 is a text that could stand among them."""
    m, t = M.manner(text), tells(text)
    paras = [M.sentences(p) for p in text.split("\n") if p.strip()]
    stops = sum(1 for p in paras if len(p) > 1 and len(p[-1].split()) < 6)
    bad = 1.0 * len(t) * 250 / max(150, m["words"])
    # people talk in short sentences: 900 real conversations have 14 words a sentence and a fifth of them short, the told events 20 and none
    talk = min(1.0, m["said"] / 0.25)
    short, per = 0.2 + 0.18 * talk, 14.5 - 5 * talk
    bad += max(0, m["props"] - 8) / 4 + max(0, m["body"] - 7) / 4 + max(0, m["short"] - short) * 12 + max(0, per - m["per"]) / 1.5 + (1 - talk) * max(0, stops - 1)
    bad += max(0, 150 - m["words"]) / 20 + 3 * bool(LISTING.search(text))
    bad += 1.5 * closer(M.sentences(text)[-1]) + max(0, m["like"] - 4) / 4
    said = list(t)
    if (r := same_again(text)) > 0.034:
        bad += (r - 0.034) * 60
        said.append("the same wording again and again")
    if len(COUNTED.findall(text)) > 1:
        bad += 4
        said.append("counts its points like an essay")
    if twice(text):
        bad += 3
        said.append(f"says it twice: \"{twice(text)}\"")
    if m["props"] > 14:
        said.append("many objects to look at")
    if m["short"] > short + 0.1 or m["per"] < per - 3:
        said.append("choppy sentences")
    return round(bad, 1), said


def copied(text: str, shown: list[str], run: int = 8) -> str:
    """Words in a row that come out of an example (their writers' sentences are theirs)."""
    w = re.findall(r"\w+", text.lower())
    have = set()
    for x in shown:
        y = re.findall(r"\w+", x.lower())
        have |= {tuple(y[i:i + run]) for i in range(len(y) - run + 1)}
    for i in range(len(w) - run + 1):
        if tuple(w[i:i + run]) in have:
            return " ".join(w[i:i + run])
    return ""


def parroted(text: str, notes: str, run: int = 7) -> float:
    """How much of the text is only the notes again, word for word (0 to 1)."""
    w, y = re.findall(r"\w+", text.lower()), re.findall(r"\w+", notes.lower())
    have = {tuple(y[i:i + run]) for i in range(len(y) - run + 1)}
    hit = set()
    for i in range(len(w) - run + 1):
        if tuple(w[i:i + run]) in have:
            hit |= set(range(i, i + run))
    return len(hit) / max(1, len(w))


NAMES = re.compile(r"(?<![.!?:]\s)(?<![\"“”\n])(?<!^)\b([A-ZÄÖÜÉ][\wäöüéèß’'-]{3,})")


def common(evs: list[dict]) -> set:
    """Names half the events have in them (Americans, Europe, Reich): no sign that one of them was copied."""
    if not hasattr(common, "kept"):
        n: dict[str, int] = {}
        for e in evs:
            for x in set(NAMES.findall(e["text"])):
                n[x] = n.get(x, 0) + 1
        common.kept = {x for x, k in n.items() if k >= 40}
    return common.kept


def strangers(text: str, shown: list[str], allowed: str, usual: set = frozenset()) -> list[str]:
    """Names that came over from an example's story and mean nothing in this game's scene."""
    low = allowed.lower()
    there = set(NAMES.findall("\n".join(shown)))
    return [n for n in dict.fromkeys(NAMES.findall(text)) if n in there and n not in usual and re.sub(r"['’]s?$", "", n).lower() not in low]


CODE = re.compile(r"`|\b\w+_\w+\b|\.cs\b|\.yarn\b|\b(?:Content|LeaderContent|WorldContent)\b|\bcounters?\b|\bflags?\b|\bturns?\b later|\bevery \d+ turns\b", re.I)
RULES = re.compile(r"\b(?:the player|for an? [\w ]{0,20}player|the game|coin toss|when the scene ends|at the end of the scene|\d+ or (?:more|less|fewer)|starts the (?:War|Civil)|this brings the|locked|unlocks?|the ending)\b", re.I)
SCORES = re.compile(r"\s*\((?=[^()]*(?:[+-]\d|\d\+|\w_\w))[^()]*\)")


def story_only(text: str, strict: bool = False) -> str:
    """Notes without what is for the programmer: scores in brackets, and sentences about flags, counters and files. The model goes on in
    the manner of all it sees, so "(Militarism -2, Fuel +2)" would turn up in the scene. strict: a sentence that names a flag or a file
    in brackets goes as a whole (in the scene's own notes that is always one about how the game works)."""
    out = []
    for l in str(text).split("\n"):
        if re.match(r"\s*Design note\b", l):                 # about the tree and its triggers
            continue
        if strict:
            l = re.sub(r"\b(?:The )?[Ww]riters? should [^.:]{0,60}:\s*(\w)", lambda m: m.group(1).upper(), l)       # "Writers should keep both facts in view: he is ..."
            l = re.sub(r"^\s*Writer['’]s note\s*[-–:]\s*(\w?)", lambda m: m.group(1).upper(), l)
            l = " ".join(s for s in M.sentences(l) if not CODE.search(s) and not RULES.search(s)) if CODE.search(l) or RULES.search(l) else l
        l = SCORES.sub("", l)
        keep = [s for s in M.sentences(l) if not CODE.search(s) and not re.search(r"(?<!\w)[+-]\d\b", s)] if CODE.search(l) or re.search(r"(?<!\w)[+-]\d\b", l) else [l]
        if keep or not l.strip():
            out.append(" ".join(keep))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


META = re.compile(r"\b(?:the|this) (?:scene|event)(?:'s notes| is\b| should| will| shows| ends| opens)|\b(?:first|next|last) scene of\b|\b(?:the )?writers? (?:should|must)\b|\bthe player\b|\b(?:designer|developer)(?:'s)?\b"
                  r"|\b(?:the|your) notes\b[^.]{0,20}(?:say|specify)|\bpath\. What comes\b|^Notes?:", re.I | re.M)
YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")


# ---- the examples ----------------------------------------------------------------------------------------------------------------
def _key(e: dict) -> str:
    return hashlib.sha1((e["title"] + e["text"]).encode("utf-8")).hexdigest()[:16]


def notes_for(evs: list[dict], ask, emit) -> list[str]:
    """What the notes for each of these events could have looked like, so that they stand to their text as the designer's notes
    stand to the scene. Written by the model once per event and kept in cache/."""
    f = M.HERE / "cache" / "event_notes.pickle"
    try:
        kept = pickle.loads(f.read_bytes())
    except Exception:  # noqa: BLE001 - none yet
        kept = {}
    new = [e for e in evs if _key(e) not in kept]
    if new:
        emit({"type": "status", "message": f"Reading {len(new)} real event{'s' if len(new) > 1 else ''} for this scene..."})
    for e in new:
        got = ask([{"role": "system", "content": "You write short working notes for a game's writers."},
                   {"role": "user", "content": f"This event text is finished:\n\n{e['title']}\n\n{e['text']}\n\nWrite the designer's notes it was made from: two or three plain sentences in the present "
                                               "tense that say who is in it, what the matter is and what is going on. Nothing about style or mood. Only the notes."}], 130, 0.3)
        kept[_key(e)] = re.sub(r"\s+", " ", got).strip().strip('"') or e["title"]
    if new:
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(pickle.dumps(kept))
    return [kept[_key(e)] for e in evs]


def head(title: str, note: str, words: float, said: float) -> str:
    """What stands above each text of the document, the real ones and the one to write."""
    return (f"### {title}\nNotes: {note}\nLength: {round(words / 10) * 10} words\nSpeech: {'none' if said < 0.03 else 'a little' if said < 0.25 else 'a conversation'}\nText:")


def document(plan, sc: dict, shots: list[tuple[str, dict]], seen: list[tuple[str, list[dict]]], brief: str, words: int, said: float) -> str:
    """One long document of finished events that breaks off where this scene's text begins. The model only has to go on with it."""
    facts = "\n\n".join(f"{t}\n{x}" for _p, t, x in sorted(plan.sections, key=lambda s: -s[0]) if x)
    people = "\n\n".join(p["text"] for _n, ps in seen for p in ps)
    out = ["Background for the writers\n\n" + facts]
    if people:
        out.append("How the people in it have been written before\n\n" + people)
    out.append("---\nThe events")
    for note, e in shots:
        m = M.manner(e["text"])
        out.append(head(e["title"], note, m["words"], m["said"]) + " " + e["text"])
    opts = [re.sub(r"\s*<<.*$", "", o).strip().rstrip(".") for o in sc["options"]]
    note = " ".join([f"{G.month(plan.turn)}.", *sc["notes"], brief.strip(), f"Not decided yet: {'; '.join(o[0].lower() + o[1:] if o[1:2].islower() and o.split()[0].lower() in PLAIN_START else o for o in opts)}." if opts else ""]).strip()
    return "\n\n".join(out) + "\n\n" + head(plan.path_title or sc["title"], re.sub(r"\s+", " ", note), words, said)


PLAIN_START = set("accept agree allow arrest ask back ban build buy call change close cut decide demand do end give have hold ignore invite keep leave let make more move no nothing offer open pay press promise refuse rest rule say sell send sign slow stay stop take tell try turn wait warn withdraw work".split())
STOPS = ["Not decided", "Undecided", "\n###", "###", "\nNotes:", "\n>", "\n---", "\nLength:", "\nSpeech:"]


# A model that thinks before it answers (Hemmingway) opens a <think> in the middle of a bare document and plans the scene there, or
# plans out loud ("The notes say ..."). Handed the document as its own answer, already begun and the thinking behind it, it goes on.
BEGUN = "<|im_start|>user\nWrite the events file.<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
THINKERS = {"hemmingway"}


def go_on(client, doc: str, tokens: int, temp: float, cancel, stops: list[str], extra: dict) -> str:
    """client.go_on, in the form the loaded model needs. A model that turns out to think in the text gets the other form from then on."""
    name = str(getattr(client, "model_name", "") or "").lower()
    begun = getattr(client, "begun", None) or any(k in name for k in THINKERS)
    if not begun:
        x = client.go_on(doc, tokens, temp, cancel, stops, extra)
        if "<think>" not in x:
            return x
        client.begun = True
    # measured with Hemmingway (Dec 2026, 6 texts each, median distance): bare document 4.8, begun 4.8, begun and tighter 1.6 to 2.6
    return client.go_on(BEGUN + doc, tokens, max(0.5, temp - 0.1), cancel, [*stops, "<|im_end|>"], {**extra, "min_p": max(0.1, extra.get("min_p", 0))})


def tidy(text: str, labels: str = "") -> str:
    """The bare text. labels: the notes and the title; a first line that only says one of them again goes."""
    text = re.sub(r"(?s)<think>.*?(?:</think>|\Z)", "", text)        # also one it never came out of
    text = re.sub(r"(?m)^\s*(?:#+ .*|\*\*[^*\n]+\*\*|Title:.*|-{3,})\s*$", "", text).replace("*", "")
    text = re.sub(r"(?m)^\s*(?:->|>|Options?:|OPTION).*$", "", text)
    text = re.sub(r"(?m)^\s*[-•]\s+", "", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    # a title, a date or a place on lines of their own above the text ("August 1961", "The National Palace, Mexico City")
    rows = [x.strip() for x in text.split("\n") if x.strip()]
    while len(rows) > 1 and len(rows[0].split()) < 10 and rows[0][-1] not in ".!?:;,\"”…)—" and rows[1][:1].isupper():
        rows.pop(0)
    text = "\n\n".join(rows)
    paras: list[str] = []
    for p in text.split("\n"):                            # a line that breaks off in the middle of a sentence goes on in the next
        if p.strip() and paras and paras[-1][-1] not in ".!?:;\"”…)":
            paras[-1] += " " + p.strip()
        elif p.strip():
            paras.append(p.strip())
    # speech that was never closed: the quotation mark goes to the end of its paragraph
    paras = [p + '"' if p.count('"') % 2 and re.search(r'(?:^|\s)"\w[^"]*$', p) else p for p in paras]
    bare = lambda s: " ".join(re.findall(r"\w+", s.lower()))  # noqa: E731
    while len(paras) > 1 and re.match(r"(?:the )?(?:designer|developer|writer)'?s?'? notes?\b|(?:notes|event|speech|length|text)\s*:", paras[0], re.I) and len(paras[0].split()) < 16:
        paras.pop(0)                                      # "Designer's Notes Event: 1965, the SS State."
    while labels and len(paras) > 2 and len(paras[0].split()) < 7 and bare(paras[0]) in bare(labels):
        paras.pop(0)
    text = re.sub(r"\bBerlin\b(?! Wall| Airlift)", "Germania", "\n\n".join(paras))      # the one real place name the model can't let go of
    if text and text[-1] not in ".!?\"”…":                  # cut off by the length limit
        text = re.sub(r"(?s)^(.*[.!?\"”]).*$", r"\1", text)
    return text


OWN = ["DE_Hitler_Lebensraum", "DE_Hitler_Succession"]       # scenes the designer wrote by hand, outcomes and all ("own_scenes" in the config)


def outcomes(ws, title: str, client, cancel, options: list[str] | None = None, when: str = "", facts: str = ""):
    """What follows each option, written on from the designer's own scenes: they are the only real ones that go on after the choice."""
    import scene_card as C
    plain_ = lambda ls: "\n".join(s for l in ls if (s := l.strip()) and not s.startswith(("<<", "//")))  # noqa: E731
    known = []
    for t in ws.cfg.get("own_scenes") or OWN:
        try:
            sc = C.scene(ws.ix, t) if t != title else None
        except ValueError:
            sc = None
        if sc and sc["options"] and not sc["notes"]:
            known.append(f"### {t}\nText: " + " ".join(plain_(sc["part"].lead).split("\n")[-5:]) + "\n" + "\n".join(f"Chosen: {o.text}\nWhat followed: {' '.join(plain_(o.body).split())}" for o in sc["part"].options))
    options = options or C.scene(ws.ix, title)["options"]

    def write(prose: str, gone: list[int], effects: list[str]) -> dict[int, str]:
        out = {}
        doc = "What followed each decision, told plainly in two or three sentences: what was done, by whom, and what came of it in the weeks after.\n\n" + (facts + "\n\n" if facts else "") + "\n\n".join(known) + f"\n\n### {title}{f' ({when})' if when else ''}\nText: {' '.join(prose.split())}\n"
        for i, o in enumerate(options, 1):
            here = doc + f"Chosen: {re.sub(r'<<.*$', '', o).strip()}\nWhat followed:"        # each on its own: with the last one in view, the next echoes it
            if i in gone:
                best = None
                for turn in range(4):
                    x = tidy(go_on(client, here, 130, 0.8 + 0.04 * turn, cancel, ["\n", "Chosen:", "###"], {"dry_multiplier": 0.4, "dry_allowed_length": 5, "dry_penalty_last_n": 900, "min_p": 0.05}).replace("\n", " "))
                    s = M.sentences(x) if x else []
                    while len(s) > 1 and (closer(s[-1]) or FLOURISH.search(" ".join(s[-1].split()[-10:])) or len(" ".join(s).split()) > 75):
                        s = s[:-1]
                    x = " ".join(s)
                    bad = 5 * (len(x.split()) < 15) + 3 * len(tells(x)) + 3 * bool(re.search(r"\d+ ?(?:points?|%)|[+-]\d", x)) + 4 * bool(copied(x, known, 7)) + 4 * bool(copied(x, [*out.values(), prose], 5)) + 2 * any(x.split()[:3] == y.split()[:3] for y in out.values()) + 5 * any(y not in prose + facts + when for y in YEAR.findall(x)) + (closer(s[-1]) if s else 5)
                    if best is None or bad < best[0]:
                        best = (bad, x)
                    if not bad:
                        break
                if len(best[1].split()) >= 8:
                    out[i] = best[1]
        return out
    return write


def told_after(ws, title: str, client, cancel, options: list[str] | None = None):
    """outcomes() with the month and the people of the scene filled in."""
    import scene_prompts as SP
    plan = C.background(ws, title)
    who = "\n".join(f"- {SP.name_of(ws.ix, a)}: {SP.person_line(ws.ix, a, plan.turn)}" for a in plan.cast)
    world = next((x for _p, t, x in plan.sections if "starting leader" in t), "")
    return outcomes(ws, title, client, cancel, options, G.month(plan.turn), story_only(f"{world}\n{who}"))


# ---- the two jobs -----------------------------------------------------------------------------------------------------------------
def mixed_up(notes: list[str], prose: str, people: set, run: int = 5) -> str:
    """The sentence that gives one person's act to somebody else: the same words as in the notes, but with another name in front.
    (Asked, the model finds nothing wrong with its own mix-ups: 0 of 1 found, 12 texts called fine.)"""
    def sides(text: str) -> list[tuple[str, list[str], set]]:
        return [(s, re.findall(r"\w+", s.lower()), {x for x in re.findall(r"\b[A-ZÄÖÜÉ][\w-]+", s) if x in people}) for s in M.sentences(text)]
    known = [x for n in notes for x in sides(n)]
    for s, w, _all in sides(prose):
        who = {x for x in re.findall(r"[\w-]+", s)[:3] if x in people}          # whom the sentence is about
        for _n, v, others in known:
            if not who or not others or who & others:
                continue
            runs = {tuple(v[i:i + run]) for i in range(len(v) - run + 1)}
            if any(tuple(w[i:i + run]) in runs for i in range(len(w) - run + 1)):
                return s
    return ""


def few(ps: list[dict], words: int = 260) -> list[dict]:
    """The best passages about somebody, about this many words in all."""
    out = []
    for p in ps:
        if len(p["text"].split()) <= words:
            words -= len(p["text"].split())
            out.append(p)
    return out[:4]


def prepare(ws, title: str, brief: str):
    import scene_prompts as SP
    sc = C.scene(ws.ix, title)
    plan = C.background(ws, title, brief)
    names = [SP.name_of(ws.ix, a) for a in plan.cast]
    evs = M.events()
    if not any(e["good"] for e in evs):
        raise ValueError("there are no events to learn from in the reference folder yet. Run  python mod_events.py  in the writer's folder once (it copies them out of the mods in Steam).")
    seen = [(n, M.passages(evs, n, 900, 12)) for n in names[:3]]
    # Somebody whom real writers have written is shown, not described: the description's quirks turn into a costume.
    known = {n for n, ps in seen if len(ps) >= 2}
    plan.sections = [s for s in plan.sections if not s[1].startswith("The people of this scene") and "real history" not in s[1].lower()] + [
        (10, "The people of this event", "\n".join(f"- {n}: {SP.person_line(ws.ix, a, plan.turn)}" if n in known else G.voice_card(a, n, plan.turn, 0) or f"- {n}: {SP.person_line(ws.ix, a, plan.turn)}"
                                                  for a, n in zip(plan.cast, names)))]
    plan.sections = [(p, t, x) for p, t, x0 in plan.sections if not t.startswith("What the numbers behind") and (x := story_only(x0))]
    sc["notes"] = [x for n in sc["notes"] if (x := story_only(n, True))] or sc["notes"]
    path = ws.ix.paths.get(title) or {}
    told = story_only(str(path.get("description") or ""))
    if told and parroted(told, " ".join(sc["notes"]), 5) < 0.4:      # what the player reads on the tree: often the facts that thin notes leave out
        sc["notes"].insert(0, told)
    plan.path_title = str(path.get("name") or path.get("title") or "")
    return sc, plan, names, evs, seen


def run(ws, job: dict, client, st: dict, emit, cancel) -> dict:
    """job: {title, op: 'drafts' | 'finish', brief, prose, temperature, round, talk}."""
    import bns_writer as B
    title, op, brief = str(job.get("title") or ""), job.get("op"), str(job.get("brief") or "")
    if op == "finish":
        return C.finish(ws, {**job, "style": NAME}, client, st, emit, cancel, after=told_after(ws, title, client, cancel))
    if op != "drafts":
        raise ValueError(f"unknown step {op}")
    sc, plan, names, evs, seen = prepare(ws, title, brief)
    samplers = {"dry_multiplier": 0.4, "dry_allowed_length": 5, "dry_penalty_last_n": 1400, "min_p": 0.05}

    def ask(msgs: list[dict], tokens: int, temp: float) -> str:
        return client.stream_chat(msgs, tokens, temp, cancel=cancel)[0]
    about = " ".join([plan.path_title, *sc["notes"], brief])
    lasts = tuple(n.split()[-1] for n in names[:3] if len(n.split()[-1]) > 3)
    out, held, tried, rnd = [], [], [], int(job.get("round") or 0)
    temp = float(job.get("temperature") or 0.8) + 0.05      # measured: colder, the model falls back into its own staged manner; hotter, it gets choppy
    allowed = " ".join([about, *(x for _p, _t, x in plan.sections), *names, *(p["name"] for p in ws.ix.people.values())])
    surnames = {p["name"].split()[-1] for p in ws.ix.people.values() if p["name"]}
    room = (st["ctx"] or 16384) - 700

    def lay_out(talk: bool):
        """The document for the told drafts (its examples have no speech in them, or it creeps in) or for the one with a conversation."""
        if talk:
            picks = [e for e in M.nearest(evs, about, 40, names=lasts, least=170, said=0.6) if M.manner(e["text"])["said"] > 0.2][SHOTS * rnd:SHOTS * (rnd + 1)]
        else:
            picks = M.nearest(evs, about, SHOTS + 1, names=lasts, skip=rnd, least=170, said=0.03)
        picks = picks or M.nearest(evs, about, SHOTS, names=lasts, least=170)
        shots = list(zip(notes_for(picks, ask, emit), picks))[::-1]          # the nearest one last, where it counts most
        ps = [(n, few([p for p in x if talk or not re.search(r"[\"“]", p["text"])])) for n, x in seen]
        size = min(260, max(200, int(sum(len(e["text"].split()) for e in picks) / len(picks))))
        while True:
            doc = document(plan, sc, shots, ps, brief, size, SPEECH[2] if talk else 0.0)
            if len(shots) < 3 or client.count_tokens(doc) <= room:
                return doc, [e for _n, e in shots], ps
            shots.pop(0)
    doc, picks, ps = lay_out(False)
    emit({"type": "prompt", "model": st["model"], "ctx": st["ctx"], "prompt_tokens": client.count_tokens(doc), "used": plan.used, "trimmed": [],
          "examples": [e["title"] for e in picks], "kind": "scene_event", "scene_base": None})
    for k in range(DRAFTS):
        if k == DRAFTS - 1:
            doc, picks, ps = lay_out(True)
        shown = [e["text"] for e in picks] + [p["text"] for _n, x in ps for p in x]
        best = None
        silent = False
        for turn in range(TRIES):
            emit({"type": "status", "message": f"Writing draft {k + 1} of {DRAFTS}" + (" again (the last try read like AI)" if turn else "") + "..."})
            # a conversation in which nobody spoke: the next try opens with somebody's words
            prose = tidy(('"' if silent else "") + go_on(client, doc + (' "' if silent else ""), 520, temp, cancel, STOPS, samplers).lstrip(" " if silent else ""), f"{plan.path_title} {title} {G.month(plan.turn)} {' '.join(sc['notes'])}")
            if len(prose.split()) < 70:
                continue
            prose, listed = without_options(prose, sc["options"], people=surnames)
            prose, cut = end_plainly(prose)
            cut = listed + cut
            bad, why = verdict(prose)
            if without_options(prose, sc["options"], 0, surnames)[1]:         # too short to cut them off
                bad, why = bad + 2, why + ["it goes through the options, which the player sees next"]
            if k < DRAFTS - 1 and M.manner(prose)["said"] > 0.15:
                bad += 2                                   # a told draft that turned into a conversation
            if k == DRAFTS - 1 and M.manner(prose)["said"] < 0.12:
                bad, why, silent = bad + 4, why + ["nobody says anything in it"], True
            if copied(prose, shown):
                bad, why = bad + 6, why + ["a line from one of the examples"]
            if META.search(prose):
                bad, why = bad + 8, why + [f"it talks about the scene instead of telling it: \"{META.search(prose).group(0)}\""]
            told = covered(" ".join(sc["notes"]), prose)
            least = 0.45 if k < DRAFTS - 1 else 0.35         # real events tell about half of their brief, 9 in 10 more than 0.44
            if told < least:
                bad, why = bad + 20 * (least - told), why + [f"it tells only {int(100 * told)}% of your notes"]
            again = parroted(prose, " ".join(sc["notes"]))
            if again > 0.25:
                bad, why = bad + 1 + 8 * (again - 0.25), why + [f"{int(100 * again)}% of it is your notes again, word for word"]
            swapped = mixed_up(sc["notes"], prose, surnames)
            if swapped:
                bad, why = bad + 4, why + [f"in your notes somebody else does this: \"{swapped[:110]}\""]
            years = [y for y in dict.fromkeys(YEAR.findall(prose)) if y not in allowed]
            if years:
                bad, why = bad + 1.5 * len(years), why + [f"a year your notes don't have: {', '.join(years)}"]
            odd = strangers(prose, shown, allowed, common(evs))
            if odd:
                bad, why = bad + 2 * len(odd), why + [f"a name from another story: {', '.join(odd[:4])}"]
            tried.append(f"draft {k + 1}, try {turn + 1}: {bad:.1f} {why}")
            if best is None or bad < best["bad"]:
                best = {"prose": prose, "bad": bad, "issues": why, "cut": cut}
            if bad <= 1:
                break
        if best is None:
            continue
        m = M.manner(best["prose"])
        done = {"prose": best["prose"], "words": m["words"], "speech": int(100 * m["said"]), "issues": best["issues"], "label": LABELS[k], "bad": best["bad"], "cut": best["cut"],
                "from": [f"{e['title']} ({e['mod']})" for e in picks]}
        if best["bad"] > SHOWN:                               # every try read like AI: better two drafts than one of those
            held.append(done)
            emit({"type": "status", "message": f"Left out draft {k + 1} ({LABELS[k]}): none of its {TRIES} tries was good enough."})
            continue
        out.append(done)
        emit({"type": "draft", "draft": done, "n": len(out) - 1})
    if not out and held:                                       # nothing better: the best of them, with what is wrong with it
        out.append(min(held, key=lambda d: d["bad"]))
        emit({"type": "draft", "draft": out[0], "n": 0})
    if not out:
        raise RuntimeError("the model wrote nothing; try again")
    for n, d in enumerate(out):                             # last: another kind of prompt, which makes the model forget the long one
        before = len(d["issues"])
        if sc["options"]:
            C.set_decided(plan, d["prose"], sc["options"])
            hit = C.decided(ask([{"role": "user", "content": plan.task}], 80, 0.1), d["prose"])
            if hit:
                d["issues"].append(f"it decides for the player: \"{hit[:90]}\"")
        if len(d["issues"]) > before:
            emit({"type": "draft_issues", "n": n, "issues": d["issues"]})
    return {"kind": "scene_event", "op": op, "title": title, "drafts": out, "held": len(held) if out and out[0] not in held else 0, "tried": tried}
