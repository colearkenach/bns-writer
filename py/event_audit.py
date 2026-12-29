"""What every event in the project does, who can ever read it, what fires it and what depends on it (the Event audit tab).

Reads the project only; nothing here writes to it. An event's text says nothing about whether it matters, so this works it out
from the assets, the Yarn scenes and the C# code, by the game's own rules (EventController.cs):

- An event shows a pop-up only to its own country's player, or to everyone when it has no owner. For any other country the AI
  picks an option at once and nobody reads it (one line of news if it's ticked Headline). A silent one never shows.
- It comes by itself (its fire rules), or something sets it off: another event, a path, a decision, a war, a Yarn scene, a
  national panel (named in its setup asset) or the code.
- What it does is its options' effects. A flag or stat only matters if something reads it: a condition, a score, a scene,
  a setup asset or the code.

It is a reading of the files, not a playthrough: a condition that can't be judged that way (a war's outcome, a stat's value)
counts as "can happen". Where the code builds names out of parts (iso + "_Claim") anything that ends that way counts as used.
So "never comes" and "nothing reads it" err on the side of keeping an event.
"""
from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from pathlib import Path

import filecache as fc
import project_index as PI
import unity_yaml as uy

LAST_TURN = 144            # TurnController.ScopeEndTurn: December 1972
NEVER_TURN = 9000          # a first turn this late (9999) means "a panel deals it", not a date
_FILES = fc.FileCache()

# ---- what an effect is about -----------------------------------------------------------------------------------------
WAR = {"DeclareWarEffect", "EndWarEffect", "JoinWarEffect", "WarProgressEffect", "SupportWarSideEffect", "CivilWarEffect",
       "CivilWarResolutionEffect", "DiarchyStartWarEffect", "MoskowienWarEffect", "FightBattleEffect", "GatheringRisingEffect",
       "OccupiedRisingEffect", "RealmRisingEffect", "AddCasusBelliEffect", "SpainStrikeEffect", "MercenaryCompanyEffect",
       "EndGameEffect", "RetakeMemberEffect", "OccupiedFloodEffect"}
MAP = {"BalkanizeEffect", "AnnexNationEffect", "AnnexProvincesEffect", "RestoreCountryEffect", "RenameCountryEffect",
       "UnifyCountryEffect", "GuineaIndependenceEffect", "KolymaLandsEffect", "KazanLandsEffect", "LandHoldEffect",
       "LandMarkEffect", "BuryatLandsHoldEffect", "AdmitStateEffect", "AdmitLandsEffect", "KamchatkaHomeProvincesEffect",
       "KamchatkaRiseWhereEffect", "TokyoHoldWhereEffect"}
LEADER = {"RegimeChangeEffect", "OwnRegimeChangeEffect", "SetFateEffect", "RestorePreviousLeaderEffect", "ElectionEffect",
          "BiggestPartyEffect", "InaugurationEffect", "StrongmanDeposedEffect", "StrongmanNextEffect", "DiarchyHandOverEffect",
          "DiarchySalazarSuccessionEffect", "ItalyKilledEffect", "SwitchPlayerCountryEffect", "SubideologyLabelEffect"}
BLOC = {"JoinFactionEffect", "LeaveFactionEffect", "CreateFactionEffect", "AbolishFactionEffect", "ReleaseFactionMembersEffect",
        "FactionRankEffect", "JoinFactionAsBreakawayEffect", "OfferFactionToBreakawaysEffect", "DiarchyDissolveEffect"}
CHAIN = {"TriggerEventEffect", "PlayYarnSceneEffect"}
FLAGS = {"SetFlagEffect"}
STATS = {"AddCounterEffect", "SetCounterEffect"}
WRITES = FLAGS | STATS
CONTAINERS = {"ConditionalEffect", "RandomEffect", "ScoredOutcomeEffect", "ChosenOutcomeEffect", "OncePerYearEffect"}  # what counts is inside
NOTHING = {"NoteEffect", ""}

# generated lists of what moves a stat: they repeat the writes, so being named there isn't being read
GENERATED = {"StatMovers.asset", "YarnOptionIndex.asset", "StoryVariableRegistry.asset"}
STRUCTURED = ("Events", "Paths", "Decisions", "Wars")
PLAIN_ROOTS = ("NationMechanics", "Goals", "Story", "Characters", "Factions", "Countries", "UnifiedNames", "Ideologies",
               "Operations", "People", "Help")


def kind_of_effect(cls: str) -> str:
    for kind, group in (("war", WAR), ("map", MAP), ("leader", LEADER), ("bloc", BLOC), ("chain", CHAIN), ("flag", FLAGS), ("stat", STATS)):
        if cls in group:
            return kind
    return "" if cls in CONTAINERS or cls in NOTHING else "panel"


# ---- plain files: setup assets and code ------------------------------------------------------------------------------
_WORD = re.compile(r"[A-Za-z]\w{2,}")
_GUID = re.compile(r"guid: ([0-9a-f]{32})")
_CS = re.compile(r'//[^\n]*|/\*.*?\*/|\$?@?"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])\'', re.S)


def _asset_words(path: str) -> tuple[set, set, set]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return set(_WORD.findall(text)), set(_GUID.findall(text)), set(re.findall(r": (_\w{4,})\s*$", text, re.M))


def _code_words(path: str) -> tuple[set, set]:
    """(words inside string literals, endings that are stuck onto something: iso + "_Claim", $"{iso}_Claim")"""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    words, endings = set(), set()
    for m in _CS.finditer(text):
        s = m.group(0)
        if '"' not in s or s.startswith(("//", "/*", "'")):
            continue
        body = s[s.index('"') + 1:-1]
        words.update(_WORD.findall(body))
        if re.match(r"_\w{4,}$", body) or re.match(r"\w{5,}$", body) and re.search(r"\+\s*$", text[max(0, m.start() - 12):m.start()]):
            endings.add(body)
        if s.startswith("$"):
            endings.update(e for e in re.findall(r"\}(_\w{4,})", body))
    return words, endings


_YARN_NODE = re.compile(r"^title:\s*(\S+)", re.M)
_YARN_WRITE = re.compile(r"<<\s*(?:set_flag|clear_flag|add_counter|set_counter)\s+\"?(\w+)")
_YARN_READ = re.compile(r"\b(flag|counter|event_fired)\(\s*\"([^\"]+)\"")
_YARN_TRIGGER = re.compile(r"<<\s*trigger_event\s+\"?(\w+)\"?\s*(\w+)?")


def _yarn_words(path: str) -> list[tuple]:
    """[(node, keys written, keys read, events asked about, [(event, shown)])]"""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    out = []
    starts = [m for m in _YARN_NODE.finditer(text)]
    for i, m in enumerate(starts):
        body = text[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        reads = _YARN_READ.findall(body)
        out.append((m.group(1), set(_YARN_WRITE.findall(body)), {k for f, k in reads if f != "event_fired"},
                    {k for f, k in reads if f == "event_fired"},
                    [(e, s.lower() == "true") for e, s in _YARN_TRIGGER.findall(body)]))
    return out


# ---- walking an asset's [SerializeReference] objects -----------------------------------------------------------------
def _reach(node, refs: dict, seen: set | None = None):
    """Every (class, data) that node leads to, following the rids inside them."""
    seen = set() if seen is None else seen
    if isinstance(node, dict):
        if set(node) == {"rid"}:
            rid = str(node["rid"])
            ref = refs.get(rid)
            if ref and rid not in seen:
                seen.add(rid)
                yield ref["class"], ref["data"]
                yield from _reach(ref["data"], refs, seen)
            return
        for v in node.values():
            yield from _reach(v, refs, seen)
    elif isinstance(node, list):
        for v in node:
            yield from _reach(v, refs, seen)


def _strings(node):
    """The strings in an object itself (not in the objects its rids point to)."""
    if isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif isinstance(node, str):
        yield node


def _resolved(node, refs: dict, depth: int = 0):
    """The same with rids replaced by what they point to, to compare two options."""
    if isinstance(node, dict):
        if set(node) == {"rid"}:
            ref = refs.get(str(node["rid"]))
            return [ref["class"], _resolved(ref["data"], refs, depth + 1)] if ref and depth < 30 else None
        return {k: _resolved(v, refs, depth) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolved(v, refs, depth) for v in node]
    return node


class Audit:
    def __init__(self, ix: PI.ProjectIndex):
        self.ix = ix
        self.docs: dict[str, dict[str, dict]] = {k: {} for k in STRUCTURED}
        self.files: dict[str, str] = {}                     # event id -> its file, under Resources
        self.by_guid: dict[str, tuple[str, str]] = {}       # guid -> (folder, id)
        self.refs: dict[tuple[str, str], dict] = {}
        self._load()
        self._scan_words()
        self._links()
        self._who()

    # ---- reading
    def _load(self) -> None:
        ix = self.ix
        for kind in STRUCTURED:
            for f in ix._assets(ix.res / kind):
                if f.parent.name == "Path Lists":
                    continue
                try:
                    d = ix._load(f)
                except Exception:  # noqa: BLE001 - the index lists the files it can't read
                    continue
                self.docs[kind][f.stem] = d
                self.refs[(kind, f.stem)] = uy.refs(d)
                g = ix._guid(f)
                if g:
                    self.by_guid[g] = (kind, f.stem)
                if kind == "Events":
                    self.files[f.stem] = f.relative_to(ix.res).as_posix()
        self.people = {}
        for f in ix._assets(ix.res / "Characters"):
            g = ix._guid(f)
            if g:
                self.people[g] = f.stem

    def _scan_words(self) -> None:
        """Words and guids in the setup assets, words in the code's strings, keys in the scenes."""
        ix = self.ix
        self.asset_words: dict[str, list[str]] = defaultdict(list)   # word -> the assets it stands in
        self.asset_guids: dict[str, list[str]] = defaultdict(list)
        self.endings: set[str] = set()
        for root in PLAIN_ROOTS:
            for path, stamp in fc.walk(ix.res / root, (".asset",)):
                name = Path(path).name
                if name in GENERATED:
                    continue
                words, guids, endings = _FILES.get(path, stamp, _asset_words)
                self.endings |= endings
                for w in words:
                    self.asset_words[w].append(name[:-6])
                for g in guids:
                    self.asset_guids[g].append(name[:-6])
        self.code_words: dict[str, str] = {}
        for path, stamp in fc.walk(ix.assets / "Scripts", (".cs",)):
            if "/Debug/" in path.replace("\\", "/"):
                continue
            words, endings = _FILES.get(path, stamp, _code_words)
            for w in words:
                self.code_words.setdefault(w, Path(path).name)
            self.endings |= endings
        self.yarn: list[tuple] = []
        for path, stamp in fc.walk(ix.dialogue, (".yarn",)):
            self.yarn += _FILES.get(path, stamp, _yarn_words)

    def _by_ending(self, word: str) -> bool:
        return any(word.endswith(word[-n:]) and word[-n:] in self.endings for n in range(5, len(word)))

    def _event(self, value, me: str) -> str:
        """The event a reference points to, or "". A fileID without a guid is the asset it stands in: the event itself."""
        hit = self.by_guid.get(uy.guid_of(value))
        if hit:
            return hit[1] if hit[0] == "Events" else ""
        return me if isinstance(value, dict) and str(value.get("fileID", "0")) != "0" and not value.get("guid") else ""

    # ---- what reads, writes and sets off what
    def _links(self) -> None:
        events = self.docs["Events"]
        lower = {e.lower(): e for e in events}
        self.readers: dict[str, set] = defaultdict(set)     # flag or stat -> {(kind, id)}
        self.writers: dict[str, set] = defaultdict(set)
        self.fired_by: dict[str, list] = defaultdict(list)  # event -> [(kind, id, shown to the player whoever they are)]
        self.waits: dict[str, set] = defaultdict(set)       # event -> what asks whether it has come
        for kind in STRUCTURED:
            for id_, d in self.docs[kind].items():
                me, refs = (kind, id_), self.refs[(kind, id_)]
                body = {k: v for k, v in d.items() if k != "references"}
                for cls, data in [("", body)] + [(r["class"], r["data"]) for r in refs.values()]:
                    if cls in WRITES:
                        self.writers[str(data.get("key"))].add(me)
                        continue
                    if cls == "TriggerEventEffect":
                        hit = self._event(data.get("evt"), id_)
                        if hit:
                            self.fired_by[hit].append((kind, id_, str(data.get("forceShowToPlayer")) == "1"))
                        continue
                    if cls in ("EventFiredCondition", "TurnsSinceEventCondition"):
                        hit = self._event(data.get("evt"), id_)
                        if hit:
                            self.waits[hit].add(me)
                        continue
                    for s in _strings(data):
                        if len(s) < 200:
                            if re.fullmatch(r"\w+", s):
                                self.readers[s].add(me)
                                if cls and s.lower() in lower and lower[s.lower()] != id_:
                                    self.waits[lower[s.lower()]].add(me)
                        for key in re.findall(r"\{(\w+)\}", s):
                            self.readers[key].add(me)       # a stat's value printed in a text
        for node, writes, reads, asks, triggers in self.yarn:
            for k in writes:
                self.writers[k].add(("Scenes", node))
            for k in reads:
                self.readers[k].add(("Scenes", node))
            for e in asks:
                if e.lower() in lower:
                    self.waits[lower[e.lower()]].add(("Scenes", node))
            for e, shown in triggers:
                if e.lower() in lower:
                    self.fired_by[lower[e.lower()]].append(("Scenes", node, shown))
        guid_of = {hit[1]: g for g, hit in self.by_guid.items() if hit[0] == "Events"}
        self.named: dict[str, list] = {}                    # event -> the setup assets and code that name it
        for id_ in events:
            hits = [("Setup", n) for n in dict.fromkeys(self.asset_words.get(id_, []) + self.asset_guids.get(guid_of.get(id_, "-"), []))]
            if id_ in self.code_words:
                hits.append(("Code", self.code_words[id_]))
            elif not hits and self._by_ending(id_):
                hits.append(("Code", "a name the code puts together"))
            if hits:
                self.named[id_] = hits

    def key_readers(self, key: str, but: str = "") -> list:
        """What reads a flag or stat, apart from the event itself and events that never come."""
        out = [r for r in self.readers.get(key, ()) if r != ("Events", but) and not (r[0] == "Events" and r[1] in self.dead)]
        out += [("Setup", n) for n in self.asset_words.get(key, [])]
        if key in self.code_words:
            out.append(("Code", self.code_words[key]))
        elif not out and self._by_ending(key):
            out.append(("Code", "a name the code puts together"))
        return out

    def _own_key(self, key: str, id_: str) -> bool:
        """Whether the event itself reads a flag or stat, e.g. one it clears once it has come."""
        return ("Events", id_) in self.readers.get(key, ())

    def _key_set(self, key: str) -> bool:
        return bool(self.writers.get(key)) or key in self.asset_words or key in self.code_words or self._by_ending(key)

    # ---- who it can come for
    def _met(self, cond, refs: dict, player: str, me: str) -> bool | None:
        """Whether a condition can be met in a game where player leads that country: True, False, or None (it depends)."""
        ref = refs.get(str(cond.get("rid"))) if isinstance(cond, dict) else None
        if not ref or not ref["class"]:
            return True
        cls, d = ref["class"], ref["data"]
        expected = str(d.get("expected", "1")) == "1"
        if cls == "PlayerCountryCondition":
            return (str(d.get("countryISO")) == player) == expected
        if cls == "NeverCondition":
            return False
        if cls == "FlagCondition":
            return None if self._key_set(str(d.get("key"))) else not expected
        if cls in ("EventFiredCondition", "TurnsSinceEventCondition"):
            hit = self._event(d.get("evt"), me)
            if not hit:
                return False
            if hit == me:                                   # "it hasn't come yet"
                return None
            never = hit in self.dead
            return (False if expected or cls == "TurnsSinceEventCondition" else True) if never else None
        if cls == "PathCompletedCondition":
            return None if self.by_guid.get(uy.guid_of(d.get("path"))) else False
        if cls == "ConditionGroup":
            each = [self._met(c, refs, player, me) for c in d.get("items") or []]
            if not each:
                return True
            if str(d.get("any", "0")) == "1":
                return True if True in each else None if None in each else False
            return False if False in each else None if None in each else True
        return None

    def _own(self, id_: str) -> tuple[set, str]:
        """(the players in whose game it comes by itself, why it never does). "*" stands for every country it doesn't name."""
        d, refs = self.docs["Events"][id_], self.refs[("Events", id_)]
        trig = d.get("trigger") if isinstance(d.get("trigger"), dict) else {}
        if not [o for o in d.get("options") or [] if isinstance(o, dict)]:
            return set(), "it has no options, so the game skips it"
        if str(trig.get("mode", "0")) == "2":
            return set(), "it only comes when something sets it off, and nothing does"
        if PI._int(trig.get("firstTurn"), 1) > NEVER_TURN:
            return set(), "its first turn is 9999 (a panel's card) and no panel names it"
        if PI._int(trig.get("firstTurn"), 1) > LAST_TURN:
            return set(), "its first month is after December 1972"
        conds = trig.get("conditions") or []
        ask = {str(r["data"].get("countryISO")) for r in refs.values() if r["class"] == "PlayerCountryCondition"} | {"*"}
        if d.get("countryOwner"):
            ask.add(d["countryOwner"])
        ok = {p for p in ask if all(self._met(c, refs, p, id_) is not False for c in conds)}
        if ok:
            return ok, ""
        for c in conds:
            if all(self._met(c, refs, p, id_) is False for p in ask):
                ref = refs.get(str(c.get("rid"))) or {"class": "", "data": {}}
                if ref["class"] == "NeverCondition":
                    return set(), f"switched off: {ref['data'].get('note') or 'a condition that is never met'}"
                return set(), "a condition can never be met: " + PI.describe_condition(c, refs, self.ref_name)
        return set(), "its conditions rule each other out"

    def ref_name(self, value, kind: str | None = None) -> str:
        g = uy.guid_of(value)
        hit = self.by_guid.get(g)
        return hit[1] if hit else self.people.get(g, "nothing" if not g else "something deleted")

    def _who(self) -> None:
        events = self.docs["Events"]
        self.dead: set[str] = set()
        while True:                                         # an event waiting for one that never comes never comes either
            own = {e: self._own(e) for e in events}
            reach = {e: set(own[e][0]) for e in events}
            shown: dict[str, set] = {e: set() for e in events}   # players it is shown to whoever owns it
            changed = True
            while changed:
                changed = False
                for e in events:
                    now, force = set(reach[e]), set(shown[e])
                    if not [o for o in events[e].get("options") or [] if isinstance(o, dict)]:
                        continue
                    for kind, id_, show in self.fired_by.get(e, ()):
                        if kind == "Events":
                            players = set(reach.get(id_, ()))
                            owner = events[e].get("countryOwner")
                            if owner and "*" in players and owner not in self._asked(id_):
                                players.add(owner)      # "*" covers it: the parent doesn't ask about that country
                        elif kind == "Decisions":           # only the player takes decisions
                            players = {self.docs["Decisions"][id_].get("ownerISO") or "*"}
                        else:                               # a path, a scene or a war: in anyone's game (the AI takes paths too)
                            players = {"*", events[e].get("countryOwner") or "*"}
                        now |= players
                        if show:
                            force |= players
                    if e in self.named:                     # a panel or the code: in the game of the country it belongs to
                        now.add(events[e].get("countryOwner") or ("*" if self._worldwide(e) else "panel"))
                    if now != reach[e] or force != shown[e]:
                        reach[e], shown[e], changed = now, force, True
            dead = {e for e in events if not reach[e]}
            if dead == self.dead:
                break
            self.dead = dead
        self.own, self.reach, self.shown = own, reach, shown

    # ---- one event
    def seen_by(self, id_: str) -> set:
        """The players who get its pop-up. "*": everyone it doesn't name; "panel": whoever's national panel brings it."""
        d = self.docs["Events"][id_]
        if str(d.get("silent")) == "1":
            return set()
        owner = d.get("countryOwner") or ""
        return {p for p in self.reach[id_] if p == owner} | self.shown[id_] if owner else set(self.reach[id_])

    def _asked(self, id_: str) -> set:
        """Countries whose player was looked at by name (so "*" doesn't cover them)."""
        d = self.docs["Events"][id_]
        return {str(r["data"].get("countryISO")) for r in self.refs[("Events", id_)].values()
                if r["class"] == "PlayerCountryCondition"} | {d.get("countryOwner") or "*"}

    def _worldwide(self, id_: str) -> bool:
        """An event nobody owns that isn't filed under one country (Events/SUPER, Events/UNIVERSAL): the crises, for one."""
        folder = self.files[id_].split("/")
        return len(folder) < 3 or folder[1] not in self.ix.countries

    def country(self, id_: str) -> str:
        """The country an event is about: its owner (a breakaway's counts as the country it left), its folder, or its name."""
        known = self.ix.countries
        owner = self.docs["Events"][id_].get("countryOwner") or ""
        for iso in (owner, owner.split("_")[0], (self.files[id_].split("/") + ["", ""])[1], id_.split("_")[0]):
            if iso in known:
                return iso
        return ""

    def describe(self, id_: str) -> dict:
        ix, d, refs = self.ix, self.docs["Events"][id_], self.refs[("Events", id_)]
        owner = d.get("countryOwner") or ""
        trig = d.get("trigger") if isinstance(d.get("trigger"), dict) else {}
        options = [o for o in d.get("options") or [] if isinstance(o, dict)]
        # what it does
        does, unread, read = set(), [], []
        shapes = []
        for o in options:
            effects = o.get("effects") or []
            shapes.append(json.dumps(_resolved(effects, refs), sort_keys=True, default=str))
            for cls, data in _reach(effects, refs):
                if not cls.endswith("Effect"):
                    continue
                kind = kind_of_effect(cls)
                if not kind:
                    continue
                if kind in ("flag", "stat"):
                    key = str(data.get("key"))
                    by = self.key_readers(key, id_)
                    if by:
                        read.append(key)
                        does.add(kind)
                    else:
                        if not self._own_key(key, id_):
                            unread.append(key)
                        does.add("unread")                  # it changes nothing for anything else, either way
                else:
                    does.add(kind)
        world = does & {"war", "map", "leader", "bloc"}
        impact = ("world" if world else "story" if does & {"chain", "flag"} else "panel" if "panel" in does
                  else "stats" if "stat" in does else "unread" if "unread" in does else "nothing")
        # what kind of choice it is
        if len(options) <= 1:
            choice = "one button"
        elif len(set(shapes)) == 1:
            choice = "same either way"
        elif all(o.get("showIf") for o in options):
            choice = "depends"                              # which buttons are there depends on what happened
        else:
            choice = "real"
        # who reads it
        reach, seen = self.reach[id_], self.seen_by(id_)
        headline = str(d.get("headline")) == "1" and bool(owner) and str(d.get("silent")) != "1"
        if not reach:
            who = "never"
        elif not seen or (seen == {owner} and not self.playable.get(owner, True)):
            who = "nobody"
        else:
            who = "everyone" if "*" in seen else "one"
        waits = sorted(w for w in self.waits.get(id_, ()) if w != ("Events", id_))
        named = self.named.get(id_, [])
        if who == "never":
            kind = "never"
        elif who == "nobody":
            kind = "engine"
        elif impact in ("nothing", "unread"):
            kind = "marker" if waits else "info"
        else:
            kind = "choice" if choice in ("real", "depends") else "news"
        how = []
        if self.own[id_][0]:
            how.append("timer")
        if any(k != "Scenes" for k, _i, _s in self.fired_by.get(id_, ())):
            how.append("chain")
        if any(k == "Scenes" for k, _i, _s in self.fired_by.get(id_, ())):
            how.append("scene")
        if named:
            how.append("panel")
        text = d.get("eventFlavorText") or ""
        leaders = sorted({self.ref_name(r["data"].get("leader")) for r in refs.values() if r["class"] == "LeaderIsCondition"
                          and str(r["data"].get("expected", "1")) == "1" and str(r["data"].get("countryISO")) == owner})
        first = PI._int(trig.get("firstTurn"), 1)
        return {
            "id": id_, "title": d.get("eventName") or "", "text": text, "owner": owner, "country": self.country(id_),
            "words": len(text.split()), "kind": kind, "does": sorted(does), "impact": impact, "who": who, "players": sorted(seen - {"*"}),
            "background": bool(owner) and "*" in reach, "choice": choice, "how": how or ["never"],
            "why_never": self.own[id_][1] if not reach else "",
            "super": bool(ix.events.get(id_, {}).get("super")), "silent": str(d.get("silent")) == "1", "headline": headline,
            "pulp": str(d.get("pulp")) == "1", "repeat": str(trig.get("mode")) == "1" and bool(self.own[id_][0]),
            "picture": bool(uy.guid_of(d.get("eventImage"))), "first": first if first <= LAST_TURN else 0,
            "leaders": leaders, "unread": sorted(set(unread)), "read": len(set(read)),
            "waits": [f"{k}: {i}" for k, i in waits],
            "fired_by": sorted({f"{k}: {i}" for k, i, _s in self.fired_by.get(id_, ())}) + [f"{k}: {i}" for k, i in named],
            "file": self.files[id_],
        }

    # ---- in words, for the page
    def _key(self, key: str) -> str:
        v = self.ix.variables.get(str(key))
        return (v or {}).get("label") or str(key)

    def _iso(self, iso) -> str:
        c = self.ix.countries.get(str(iso or ""))
        if c:
            return c["name"]
        who = self.ix.leader_by_asset.get(str(iso or ""))            # a breakaway goes by its leader's asset name
        return (self.ix.leaders[who]["country_name"] or self.ix.leaders[who]["name"]) if who else str(iso or "its country")

    def _person(self, value) -> str:
        asset = self.ref_name(value)
        return (self.ix.people.get(asset) or {}).get("name") or asset

    def _titled(self, value, me: str = "") -> str:
        id_ = self._event(value, me)
        return f"\u201c{self.docs['Events'][id_].get('eventName') or id_}\u201d" if id_ else "an event that was deleted"

    def _war(self, value) -> str:
        id_ = self.ref_name(value)
        return (self.ix.wars.get(id_) or {}).get("name") or id_

    def _any(self, cls: str, d: dict) -> str:
        """An effect or condition without words of its own: its class and what is filled in."""
        name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"(Effect|Condition)$", "", cls))
        parts = []
        for k, v in d.items():
            if k == "expected" or v in ("", "0", None, [], {}) or isinstance(v, (list, dict)) and not uy.guid_of(v):
                continue
            parts.append(f"{k} {self.ref_name(v) if isinstance(v, dict) else self._iso(v) if k.endswith('ISO') else v}")
        no = "not: " if str(d.get("expected", "1")) == "0" else ""
        return no + name + (f" ({', '.join(parts)})" if parts else "")

    def say_condition(self, item, refs: dict, me: str) -> str:
        ref = refs.get(str(item.get("rid"))) if isinstance(item, dict) else None
        if not ref or not ref["class"]:
            return ""
        cls, d = ref["class"], ref["data"]
        yes = str(d.get("expected", "1")) == "1"
        op = PI.OPS.get(str(d.get("op")), ">=")
        if cls == "FlagCondition":
            return ("" if yes else "not yet: ") + self._key(d.get("key"))
        if cls == "CounterCondition":
            return f"{self._key(d.get('key'))} {op} {d.get('value')}"
        if cls == "EventFiredCondition":
            if self._event(d.get("evt"), me) == me:
                return "it has already come" if yes else "it hasn't come yet"
            return ("after " if yes else "only if this hasn't come: ") + self._titled(d.get("evt"), me)
        if cls == "TurnsSinceEventCondition":
            return f"months since {self._titled(d.get('evt'), me)} {op} {d.get('turns')}"
        if cls == "TurnCondition":
            return f"the date {op} {PI.turn_to_date(PI._int(d.get('turn'), 1))}"
        if cls == "LeaderIsCondition":
            return f"{self._person(d.get('leader'))} {'leads' if yes else 'doesn’t lead'} {self._iso(d.get('countryISO'))}"
        if cls == "CountryExistsCondition":
            return f"{self._iso(d.get('countryISO'))} {'is on the map' if yes else 'isn’t on the map'}"
        if cls == "PlayerCountryCondition":
            return f"you {'play' if yes else 'don’t play'} {self._iso(d.get('countryISO'))}"
        if cls == "FactionMemberCondition":
            return f"{self._iso(d.get('countryISO'))} {'is' if yes else 'isn’t'} in the {self.ix.factions.get(d.get('factionTag'), d.get('factionTag'))}"
        if cls == "AtWarCondition":
            other = f" with {self._iso(d['withISO'])}" if d.get("withISO") else ""
            return f"{self._iso(d.get('countryISO'))} is at {'war' if yes else 'peace'}{other}"
        if cls == "WarActiveCondition":
            return f"{self._war(d.get('war'))} is {'' if yes else 'not '}being fought"
        if cls == "WarEndedCondition":
            how = {"1": f"was won by side {PI._int(d.get('side')) + 1}", "2": "ended in a white peace"}.get(str(d.get("outcome", "0")), "is over")
            return f"{self._war(d.get('war'))} {how}"
        if cls == "FateCondition":
            fate = str(d.get("fate", "0"))
            if fate == "0":
                return f"{self._person(d.get('who'))} is {'free to act' if yes else 'dead, in prison or in exile'}"
            return f"{self._person(d.get('who'))} is {'' if yes else 'not '}{ {'1': 'dead', '2': 'in prison', '3': 'in exile'}.get(fate, fate)}"
        if cls == "ProvinceHeldCondition":
            return f"{self._iso(d.get('countryISO'))} {'holds' if yes else 'doesn’t hold'} {d.get('province')}"
        if cls == "ChanceOnceCondition":
            return f"a {d.get('chancePercent')}% chance, rolled once"
        if cls == "PulpModeCondition":
            return "pulp mode is on" if yes else "pulp mode is off"
        if cls == "NeverCondition":
            return f"never by itself ({d.get('note') or 'switched off'})"
        if cls == "PathCompletedCondition":
            id_ = self.ref_name(d.get("path"))
            return ("" if yes else "not ") + f"path taken: {(self.ix.paths.get(id_) or {}).get('name') or id_}"
        if cls == "ConditionGroup":
            parts = [x for x in (self.say_condition(c, refs, me) for c in d.get("items") or []) if x]
            return (" or " if str(d.get("any", "0")) == "1" else " and ").join(parts) if len(parts) < 2 else \
                "(" + (" or " if str(d.get("any", "0")) == "1" else " and ").join(parts) + ")"
        return self._any(cls, d)

    def say_effects(self, items, refs: dict, me: str, depth: int = 0) -> list[dict]:
        """[{t: words, d: how deep, unread: nothing reads it}], one line each."""
        out = []

        def line(text: str, **more):
            out.append({"t": text, "d": depth, **more})
        for item in items or []:
            ref = refs.get(str(item.get("rid"))) if isinstance(item, dict) else None
            if not ref or not ref["class"]:
                continue
            cls, d = ref["class"], ref["data"]
            if cls in WRITES:
                key = str(d.get("key"))
                n = PI._int(d.get("amount") if cls == "AddCounterEffect" else d.get("value"), 1 if cls == "SetFlagEffect" else 0)
                text = (f"{self._key(key)} {'+' if n >= 0 else '\u2212'}{abs(n)}" if cls == "AddCounterEffect"
                        else f"{self._key(key)} = {n}" if cls == "SetCounterEffect"
                        else f"{'Remembers' if n else 'Forgets'}: {self._key(key)}")
                line(text, key=key, unread="" if self.key_readers(key, me) else "only this event reads it" if self._own_key(key, me) else "nothing reads this")
            elif cls == "TriggerEventEffect":
                line(f"Sets off {self._titled(d.get('evt'), me)}", go=self._event(d.get("evt"), me))
            elif cls == "PlayYarnSceneEffect":
                line(f"Plays the scene {d.get('node')}")
            elif cls == "RegimeChangeEffect":
                line(f"{self._person(d.get('leader'))} takes power in {self._iso(d.get('countryISO'))}")
            elif cls == "SetFateEffect":
                line(f"{self._person(d.get('who'))}: { {'0': 'free again', '1': 'dead', '2': 'in prison', '3': 'in exile'}.get(str(d.get('fate')), d.get('fate'))}")
            elif cls == "BalkanizeEffect":
                line(f"{d.get('newCountryName') or 'A new state'} breaks away from {self._iso(d.get('originISO'))} under {self._person(d.get('leader'))}")
            elif cls == "CivilWarEffect":
                line(f"Civil war in {self._iso(d.get('countryISO'))}: {d.get('newCountryName') or 'the rebels'} under {self._person(d.get('rebelLeader'))}")
            elif cls == "AnnexNationEffect":
                line(f"{self._iso(d.get('annexerISO'))} annexes {self._iso(d.get('targetISO'))}")
            elif cls == "AnnexProvincesEffect":
                n = len(d.get("provinces") or [])
                line(f"{self._iso(d.get('receiverISO'))} takes {n} province{'' if n == 1 else 's'} from {self._iso(d.get('loserISO'))}")
            elif cls in ("DeclareWarEffect", "EndWarEffect"):
                side = PI._int(d.get("winningSide"), -1)
                line((f"War begins: {self._war(d.get('war')) if uy.guid_of(d.get('war')) else d.get('warName')}") if cls == "DeclareWarEffect"
                     else f"{self._war(d.get('war'))} ends: " + ("white peace" if side < 0 else f"side {side + 1} wins"))
            elif cls == "WarProgressEffect":
                line(f"{self._war(d.get('war'))}: side {PI._int(d.get('side')) + 1} gains {d.get('amount')}")
            elif cls in ("JoinWarEffect", "SupportWarSideEffect"):
                line(f"{self._iso(d.get('countryISO'))} {'joins' if cls == 'JoinWarEffect' else 'backs a side in'} {self._war(d.get('war'))} (side {PI._int(d.get('side')) + 1})")
            elif cls == "JoinFactionEffect":
                line(f"{self._iso(d.get('countryISO'))} joins the {self.ix.factions.get(d.get('factionTag'), d.get('factionTag'))}")
            elif cls == "LeaveFactionEffect":
                line(f"{self._iso(d.get('countryISO'))} leaves its bloc")
            elif cls == "ConditionalEffect":
                line("If " + (" and ".join(x for x in (self.say_condition(c, refs, me) for c in d.get("conditions") or []) if x) or "always") + ":")
                out += self.say_effects(d.get("effects"), refs, me, depth + 1)
            elif cls in ("RandomEffect", "ScoredOutcomeEffect", "ElectionEffect"):
                many = [o for o in d.get("outcomes") or d.get("candidates") or [] if isinstance(o, dict)]
                line({"RandomEffect": "One of these, by chance:", "ScoredOutcomeEffect": "One of these, by the highest score:"}.get(
                    cls, f"Election ({d.get('electionName') or d.get('electionId')}), won by the highest score:"))
                for o in many:
                    name = o.get("label") or (self._person(o["leader"]) if uy.guid_of(o.get("leader")) else "")
                    chance = f"{PI._float(o.get('weight')):g}%" if cls == "RandomEffect" else ""
                    out.append({"t": " \u00b7 ".join(x for x in (chance, name, o.get("message") or "") if x) or "nothing", "d": depth + 1})
                    out += self.say_effects(o.get("effects"), refs, me, depth + 2)
            else:
                line(self._any(cls, d))
                for v in d.values():                        # effects inside one this doesn't know
                    if isinstance(v, list) and v and all(isinstance(x, dict) and set(x) == {"rid"} for x in v):
                        if any((refs.get(str(x["rid"])) or {}).get("class", "").endswith("Effect") for x in v):
                            out += self.say_effects(v, refs, me, depth + 1)
        return out

    def _what(self, ref: str) -> dict:
        """"Events: DE_FallSchwarz" with its title, for a link."""
        kind, id_ = ref.split(": ", 1)
        ix = self.ix
        name = {"Events": lambda: ix.events[id_]["title"], "Paths": lambda: ix.paths[id_]["name"],
                "Decisions": lambda: ix.decisions[id_]["title"], "Wars": lambda: ix.wars[id_]["name"]}.get(kind, lambda: "")
        try:
            return {"kind": kind, "id": id_, "name": name()}
        except KeyError:
            return {"kind": kind, "id": id_, "name": ""}

    def detail(self, id_: str) -> dict:
        """Everything the page shows about one event."""
        d, refs = self.docs["Events"][id_], self.refs[("Events", id_)]
        it = self.items[id_]
        trig = d.get("trigger") if isinstance(d.get("trigger"), dict) else {}
        timing = []
        if self.own[id_][0]:
            first, last, chance = PI._int(trig.get("firstTurn"), 1), PI._int(trig.get("lastTurn")), PI._int(trig.get("chancePercent"), 100)
            timing.append("by itself" + (f", every {trig.get('cooldownTurns')} months at most" if str(trig.get("mode")) == "1" else ", once"))
            if first > 1:
                timing.append(f"from {PI.turn_to_date(first)}")
            if last:
                timing.append(f"until {PI.turn_to_date(last)}")
            if chance < 100:
                timing.append(f"a {chance}% chance each month")
        conds = [c for c in (self.say_condition(c, refs, id_) for c in trig.get("conditions") or []) if c]
        return {**it, "waits": [self._what(w) for w in it["waits"]], "fired_by": [self._what(w) for w in it["fired_by"]],
                "timing": timing, "conditions": conds,
                "others": [{"text": o.get("text") or "", "when": [self.say_condition(c, refs, id_) for c in o.get("conditions") or []]}
                           for o in d.get("otherTexts") or [] if isinstance(o, dict)],
                "quote": d.get("quote") or "", "quote_by": d.get("quoteAuthor") or "",
                "options": [{"text": o.get("text") or "", "ai": PI._float(o.get("aiWeight"), 1.0),
                             "show_if": [x for x in (self.say_condition(c, refs, id_) for c in o.get("showIf") or []) if x],
                             "effects": self.say_effects(o.get("effects"), refs, id_)}
                            for o in d.get("options") or [] if isinstance(o, dict)]}

    def build(self) -> dict:
        self.playable = {iso: str(self.ix._load(f).get("playable", "1")) != "0"
                         for f in self.ix._assets(self.ix.res / "Countries") for iso in [f.stem]}
        items = [self.describe(e) for e in sorted(self.docs["Events"], key=str.lower)]
        texts = defaultdict(list)
        for it in items:
            t = re.sub(r"\W+", " ", it["text"]).strip().lower()
            if len(t) > 40:
                texts[t].append(it["id"])
        twins = {i: [x for x in ids if x != i] for ids in texts.values() if len(ids) > 1 for i in ids}
        for it in items:
            it["twins"] = twins.get(it["id"], [])
        self.items = {it["id"]: it for it in items}
        # the list the page filters: how many things wait for an event, not which (detail() has them)
        short = [{**{k: v for k, v in it.items() if k not in ("waits", "fired_by", "unread", "twins", "file", "why_never", "read")},
                  "waits": len(it["waits"]), "unread": len(it["unread"]), "twins": len(it["twins"])} for it in items]
        return {"events": short, "names": {iso: c["name"] for iso, c in self.ix.countries.items()}}


_lock = threading.Lock()
_last: tuple[str, Audit, dict] | None = None


def _now(ix: PI.ProjectIndex) -> tuple[str, Audit, dict]:
    """The audit of the project as it is now; kept until the project's files change."""
    global _last
    with _lock:
        if _last is None or _last[0] != ix.signature:
            a = Audit(ix)
            _last = (ix.signature, a, a.build())
        return _last


def audit(ws) -> dict:
    return {**_now(ws.ix)[2], "marks": marks(ws)}


def detail(ws, id_: str) -> dict:
    a = _now(ws.ix)[1]
    if id_ not in a.items:
        raise FileNotFoundError(f"no event called {id_}")
    return {**a.detail(id_), "edit_in": ws.edit_draft_of(id_)}


# ---- the user's own marks: WriterDrafts/event_review.json ------------------------------------------------------------
MARKS = ("keep", "rewrite", "headline", "cut", "unsure")
ABOUT = ("Marks from the B&S Writer's Event audit tab, by event id: keep, rewrite, headline (make it a line of news), cut or unsure, "
         "with a note. Nothing in the game reads this file.")
_marks_lock = threading.Lock()


def marks_file(ws) -> Path:
    return Path(ws.drafts_dir) / "event_review.json"


def marks(ws) -> dict:
    f = marks_file(ws)
    if not f.exists():
        return {}
    return dict(json.loads(f.read_text(encoding="utf-8")).get("events") or {})


def set_marks(ws, ids: list, mark: str | None = None, note: str | None = None) -> dict:
    """Marks events and/or notes something about them (None leaves that part as it is, "" clears it). A file that can't be
    read stops it: writing over it would lose the marks in it."""
    if mark not in (None, "", *MARKS):
        raise ValueError(f"unknown mark {mark!r}")
    known = ws.ix.events
    with _marks_lock:
        try:
            all_ = marks(ws)
        except (OSError, ValueError) as e:
            raise ValueError(f"could not read {marks_file(ws)}, so nothing was saved: {e}") from e
        for id_ in ids:
            if id_ not in known:
                raise ValueError(f"no event called {id_}")
            m = dict(all_.get(id_) or {})
            for k, v in (("mark", mark), ("note", note)):
                if v is not None:
                    m[k] = v.strip()
                    if not m[k]:
                        del m[k]
            if m:
                all_[id_] = m
            else:
                all_.pop(id_, None)
        f = marks_file(ws)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"about": ABOUT, "events": dict(sorted(all_.items(), key=lambda kv: kv[0].lower()))},
                                  ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(f)
    return {i: all_.get(i) or {} for i in ids}
