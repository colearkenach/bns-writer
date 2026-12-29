"""Reads the Blood and Soil Unity project: countries, leaders, path trees, events, decisions, wars,
factions, the story variable registry, every Yarn node and the design docs.

Assets are read from disk (Assets/Resources/...), so the index covers every country, including
the older ones whose generators were removed. Conditions and effects are turned into the same
short wording the draft format uses ("flag TR_X", "add TR_Army 1"), so existing content can be
shown to the model as examples. The result is cached in cache/ and rebuilt when files change.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import filecache as fc
import unity_yaml as uy

HERE = Path(__file__).resolve().parent
CACHE_VERSION = 8    # 6: super events told by their script; 7: events' headline, Unified Names; 8: people (Dec 2026)

# The folders under Assets/Resources the index reads, and the design docs it keeps (Docs/Countries/*.md and these).
ROOTS = ("Paths", "Events", "Decisions", "Wars", "Characters", "Factions", "Countries", "Story", "Dialogue",
         "UnifiedNames")
CORE_DOCS = ("Country_Content.md", "Leaders.md", "TNO_Port.md", "Gameplay.md", "TNO_Base_Content.md")

# Parsed assets, .meta guids and Yarn files, kept across rebuilds of the index: a rebuild parses only what changed.
_FILES = fc.FileCache()


def _meta_guid(meta: str) -> str:
    with open(meta, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("guid:"):
                return line.split(":", 1)[1].strip()
    return ""


def _yarn_nodes(path: str) -> list[dict]:
    """A Yarn file's nodes: title, where they are and how much they hold ("file" is filled in by the index)."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    out = []
    for node in split_nodes(text):
        body = node["body"]
        dev = sum(1 for l in body if l.strip().startswith("Dev Note:"))
        prose = sum(1 for l in body if l.strip() and not l.strip().startswith(("Dev Note:", "<<", "->", "//")))
        out.append({"title": node["title"], "file": "", "start": node["start"], "end": node["end"],
                    "dev_notes": dev, "prose": prose, "lines": len(body)})
    return out

FIRST_YEAR = 1961


def turn_to_date(turn: int) -> str:
    """Turn 1 = January 1961."""
    turn = max(1, int(turn))
    return f"{FIRST_YEAR + (turn - 1) // 12}-{(turn - 1) % 12 + 1:02d}"


def date_to_turn(text: str) -> int | None:
    m = re.match(r"^\s*(\d{4})\s*[-/.]\s*(\d{1,2})\s*$", text or "")
    if not m:
        m2 = re.match(r"^\s*(\d{4})\s*$", text or "")
        if not m2:
            return None
        return (int(m2.group(1)) - FIRST_YEAR) * 12 + 1
    year, month = int(m.group(1)), int(m.group(2))
    if not 1 <= month <= 12:
        return None
    return (year - FIRST_YEAR) * 12 + month


OPS = {"0": "==", "1": "!=", "2": ">", "3": "<", "4": ">=", "5": "<="}


class ProjectIndex:
    def __init__(self, repo: Path, walked: tuple | None = None):
        """walked: what check() returned, so the folders aren't walked twice."""
        self.repo = Path(repo)
        self.assets = self.repo / "Assets"
        self.res = self.assets / "Resources"
        self.dialogue = self.res / "Dialogue"
        self.docs_dir = self.repo / "Docs"
        self.problems: list[str] = []
        self.signature, self._files, self._stats = walked or self._walk()
        data = self._load_cached()
        self.__dict__.update(data)
        self._derive()

    # ---- caching -----------------------------------------------------------------
    def _walk(self) -> tuple[str, dict, dict]:
        """(signature, {root folder: [(path, stamp)...]}, {path: stamp}) for every file the index reads. The signature
        changes when any of them is added, removed or saved. It used to be each folder's file count and newest time,
        over all of Docs too, so notes written in Docs/Build rebuilt the index (Dec 2026)."""
        files, stats = {}, {}
        for d in ROOTS:
            root = self.res / d
            files[root] = fc.walk(root, (".asset", ".yarn", ".meta"))
            stats.update(files[root])
        files[self.docs_dir / "Countries"] = fc.walk(self.docs_dir / "Countries", (".md",))
        stats.update(files[self.docs_dir / "Countries"])
        for p in [self.docs_dir / n for n in CORE_DOCS] + [self.assets / "Editor" / "Story" / "LeaderContent.cs"]:
            try:
                st = os.stat(p)
            except OSError:
                continue
            stats[str(p)] = (st.st_mtime_ns, st.st_size)
        h = hashlib.sha1(str(CACHE_VERSION).encode())
        h.update("\n".join(f"{p}|{m}|{s}" for p, (m, s) in stats.items()).encode("utf-8", "surrogatepass"))
        return h.hexdigest()[:16], files, stats

    def check(self) -> tuple | None:
        """A fresh walk of the project (for ProjectIndex(repo, walked)) when anything the index reads changed since
        it was built, else None. ~0.1 s."""
        walked = self._walk()
        return walked if walked[0] != self.signature else None

    def warm(self) -> None:
        """Parses every file into the per-file cache (in the background after a start that found the index in cache/
        and so parsed nothing), so the first change afterwards re-reads only the files that changed."""
        try:
            self._scan()
        except Exception:  # noqa: BLE001 - only a head start; a real rebuild reports its own problems
            pass

    def _load(self, f) -> dict:
        """An asset's YAML, parsed again only when the file changed."""
        return _FILES.get(str(f), self._stats.get(str(f)), uy.load_file)

    def _load_cached(self) -> dict:
        sig = self.signature
        cache_dir = HERE / "cache"
        f = cache_dir / f"index-{sig}.json"
        if f.exists():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                pass
        data = self._scan()
        cache_dir.mkdir(exist_ok=True)
        for old in cache_dir.glob("index-*.json"):
            try:
                old.unlink()
            except OSError:
                pass
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    # ---- scanning ------------------------------------------------------------------
    def _assets(self, root: Path):
        """The .asset files under one of ROOTS, in the order the walk found them."""
        for p, _st in self._files.get(root, []):
            if p.endswith(".asset"):
                yield Path(p)

    def _guid(self, asset: Path) -> str:
        meta = str(asset) + ".meta"
        try:
            return _FILES.get(meta, self._stats.get(meta), _meta_guid)
        except OSError:
            return ""

    def _scan(self) -> dict:
        problems: list[str] = []
        guids: dict[str, list] = {}           # guid -> [kind, key]
        raw: dict[str, list] = {"path": [], "list": [], "event": [], "decision": [], "war": [], "leader": [],
                                "character": [], "unified": []}

        def read(kind: str, f: Path, key: str):
            g = self._guid(f)
            if g:
                guids[g] = [kind, key]
            try:
                raw[kind].append((key, f, self._load(f)))
            except Exception as e:  # noqa: BLE001
                problems.append(f"could not read {f.relative_to(self.repo)}: {e}")

        for f in self._assets(self.res / "Paths"):
            if f.parent.name == "Path Lists":
                read("list", f, f.stem)
            else:
                read("path", f, f.stem)
        for f in self._assets(self.res / "Events"):
            read("event", f, f.stem)
        for f in self._assets(self.res / "Decisions"):
            read("decision", f, f.stem)
        for f in self._assets(self.res / "Wars"):
            read("war", f, f.stem)
        leader_root = self.res / "Characters" / "Leaders"
        for f in self._assets(self.res / "Characters"):
            if leader_root in f.parents:
                read("leader", f, f"{f.parent.relative_to(leader_root).as_posix()}/{f.stem}")
            else:
                read("character", f, f.stem)
        # Unified Names (Dec 2026): the names a whole country takes once one of its parts unifies it (Russia, the US)
        for f in self._assets(self.res / "UnifiedNames"):
            read("unified", f, f.stem)

        def ref_name(value, kind: str | None = None) -> str:
            g = uy.guid_of(value)
            if not g:
                return ""
            hit = guids.get(g)
            if not hit or (kind and hit[0] != kind):
                return f"?{g[:8]}"
            return hit[1]

        # Leaders
        leaders = {}
        for key, f, d in raw["leader"]:
            leaders[key] = {
                "key": key, "asset": f.stem, "folder": key.split("/")[0], "iso": d.get("countryISO", ""),
                "name": d.get("characterName", "") or f.stem, "ideology": d.get("characterIdeologyName", ""),
                "description": d.get("characterDescription", ""), "country_name": d.get("countryNewName", ""),
                "path_list": ref_name(d.get("characterPathList"), "list"),
            }
        characters = sorted({k for k, _f, _d in raw["character"]})
        # Everyone a scene can put on the stage, by asset name: leaders and the others (Characters/Non-Leaders)
        people = {}
        for k, f, d in raw["character"] + raw["leader"]:
            people[f.stem] = {"asset": f.stem, "name": d.get("characterName", "") or f.stem, "iso": d.get("countryISO", "") or "",
                              "leader": k in leaders}

        # Paths
        paths = {}
        for key, f, d in raw["path"]:
            r = uy.refs(d)
            prereq = []
            for group in d.get("prerequisites") or []:
                if isinstance(group, dict):
                    ids = [ref_name(x, "path") for x in group.get("anyOf") or []]
                    ids = [i for i in ids if i]
                    if ids:
                        prereq.append(ids)
            for x in d.get("requiredPaths") or []:
                n = ref_name(x, "path")
                if n:
                    prereq.append([n])
            pos = d.get("treePosition") or {}
            rel = f.parent.relative_to(self.res / "Paths").as_posix()
            paths[key] = {
                "id": key, "name": d.get("pathName", ""), "description": d.get("pathDescription", ""),
                "scene": d.get("yarnSceneName", "") or key, "turn": _int(d.get("minimumTurnCount"), 1),
                "x": _int(pos.get("x") if isinstance(pos, dict) else 0), "y": _int(pos.get("y") if isinstance(pos, dict) else 0),
                "needs": prereq, "excludes": [n for n in (ref_name(x, "path") for x in d.get("mutuallyExclusiveWith") or []) if n],
                "conditions": [describe_condition(c, r, ref_name) for c in d.get("conditions") or []],
                "deadline": _int(d.get("deadlineTurn")), "expiry": "fail" if str(d.get("onExpiry")) == "0" else "bypass",
                "effects": [describe_effect(e, r, ref_name) for e in d.get("completionEffects") or []],
                "notes": d.get("designNotes", ""), "folder": rel,
            }

        # Path lists
        path_lists = {}
        for key, f, d in raw["list"]:
            path_lists[key] = {
                "id": key, "leader": ref_name(d.get("pathCharacter"), "leader"), "iso": d.get("pathCountryISO", ""),
                "paths": [n for n in (ref_name(x, "path") for x in d.get("paths") or []) if n],
            }

        # Events. A super event is one whose script (m_Script) is BaseSuperEvent's, which is what Unity goes by. Its
        # m_EditorClassIdentifier ("Assembly-CSharp::BaseSuperEvent") was all this used to read, but Unity left it blank on
        # some older assets: 17 super events in Events/SUPER (Fall Schwarz, the Kennedy assassinations...) were taken
        # for plain events (Dec 2026). The script's guid is learned from the events that do have the identifier.
        def event_class(d: dict) -> str:
            return (d.get("m_EditorClassIdentifier") or "").split("::")[-1]
        super_scripts = {g for _k, _f, d in raw["event"] if event_class(d) == "BaseSuperEvent"
                         for g in [uy.guid_of(d.get("m_Script"))] if g}
        events = {}
        for key, f, d in raw["event"]:
            r = uy.refs(d)
            trig = d.get("trigger") if isinstance(d.get("trigger"), dict) else {}
            options = []
            for o in d.get("options") or []:
                if not isinstance(o, dict):
                    continue
                options.append({"text": o.get("text", ""), "ai": _float(o.get("aiWeight"), 1.0),
                                "show_if": [describe_condition(c, r, ref_name) for c in o.get("showIf") or []],
                                "effects": [describe_effect(e, r, ref_name) for e in o.get("effects") or []]})
            cls = event_class(d)
            is_super = cls == "BaseSuperEvent" or (not cls and uy.guid_of(d.get("m_Script")) in super_scripts)
            events[key] = {
                "id": key, "super": is_super, "title": d.get("eventName", ""),
                "text": d.get("eventFlavorText", ""), "owner": d.get("countryOwner", ""),
                "silent": str(d.get("silent")) == "1", "pulp": str(d.get("pulp")) == "1",
                "headline": str(d.get("headline")) == "1",
                "mode":{"0": "once", "1": "repeatable", "2": "triggered"}.get(str(trig.get("mode", "0")), "once"),
                "first": _int(trig.get("firstTurn"), 1), "last": _int(trig.get("lastTurn")),
                "cooldown": _int(trig.get("cooldownTurns"), 1), "chance": _int(trig.get("chancePercent"), 100),
                "conditions": [describe_condition(c, r, ref_name) for c in trig.get("conditions") or []],
                "options": options, "quote": d.get("quote", ""), "quote_by": d.get("quoteAuthor", ""),
                "folder": f.parent.relative_to(self.res / "Events").as_posix() if f.parent != self.res / "Events" else "",
            }

        # Decisions
        decisions = {}
        for key, f, d in raw["decision"]:
            r = uy.refs(d)
            approaches = []
            for a in d.get("approaches") or []:
                if not isinstance(a, dict):
                    continue
                approaches.append({
                    "name": a.get("name", ""), "text": a.get("text", ""),
                    "conditions": [describe_condition(c, r, ref_name) for c in a.get("conditions") or []],
                    "costs": [[c.get("counter", ""), _int(c.get("amount"))] for c in a.get("costs") or [] if isinstance(c, dict)],
                    "upkeep": [[c.get("counter", ""), _int(c.get("amount"))] for c in a.get("upkeep") or [] if isinstance(c, dict)],
                    "duration": _int(a.get("durationTurns")),
                    "start": [describe_effect(e, r, ref_name) for e in a.get("startEffects") or []],
                    "done": [describe_effect(e, r, ref_name) for e in a.get("completionEffects") or []],
                    "cancel": [describe_effect(e, r, ref_name) for e in a.get("cancelEffects") or []],
                    "fail_if": [describe_condition(c, r, ref_name) for c in a.get("failConditions") or []],
                    "fail": [describe_effect(e, r, ref_name) for e in a.get("failEffects") or []],
                    "start_node": a.get("startNode", ""), "completion_node": a.get("completionNode", ""),
                })
            decisions[key] = {
                "id": key, "title": d.get("title", ""), "description": d.get("description", ""),
                "category": d.get("category", ""), "iso": d.get("ownerISO", ""),
                "leader": ref_name(d.get("leader"), "leader"), "first": _int(d.get("firstTurn"), 1),
                "last": _int(d.get("lastTurn")), "conditions": [describe_condition(c, r, ref_name) for c in d.get("conditions") or []],
                "repeatable": str(d.get("repeatable")) == "1", "cooldown": _int(d.get("cooldownTurns")),
                "show_unavailable": str(d.get("showWhenUnavailable", "1")) == "1", "approaches": approaches,
            }

        # Wars
        wars = {}
        for key, f, d in raw["war"]:
            sides = []
            for s in d.get("sides") or []:
                if isinstance(s, dict):
                    sides.append({"name": s.get("sideName", ""), "countries": [c for c in s.get("countries") or [] if c]})
            wars[key] = {"id": key, "name": d.get("warName", "") or key, "description": d.get("description", ""),
                         "goal": d.get("warGoal", ""), "sides": sides, "civil": str(d.get("isCivilWar")) == "1"}

        # Factions
        factions = {}
        for f in self._assets(self.res / "Factions"):
            try:
                d = self._load(f)
            except Exception:  # noqa: BLE001
                continue
            tag = d.get("factionTag", "")
            if tag:
                factions[tag] = d.get("factionName", "") or f.stem

        # Unified Names: who can unify which whole country (for the unify country effect and the Countries tab)
        unified = {}
        for key, f, d in raw["unified"]:
            unified[key] = {"id": key, "whole": d.get("wholeCountry", "") or key, "iso": d.get("countryISO", "") or "",
                            "unifiers": [u for u in d.get("unifiers") or [] if u],
                            "default_name": d.get("defaultName", "") or ""}

        # Countries
        countries = {}
        folder_map = self._country_folders()
        for f in self._assets(self.res / "Countries"):
            try:
                d = self._load(f)
            except Exception:  # noqa: BLE001
                continue
            iso = f.stem
            countries[iso] = {"iso": iso, "name": d.get("defaultName", "") or iso, "tag": folder_map.get(iso, iso),
                              "starting_leader": ref_name(d.get("startingLeader"), "leader")}
        for iso, tag in folder_map.items():
            countries.setdefault(iso, {"iso": iso, "name": iso, "tag": tag, "starting_leader": ""})

        # Story variable registry
        variables, categories = {}, {}
        reg_file = self.res / "Story" / "StoryVariableRegistry.asset"
        if reg_file.exists():
            reg = self._load(reg_file)
            for c in reg.get("categories") or []:
                if isinstance(c, dict) and c.get("id"):
                    categories[c["id"]] = {"id": c["id"], "label": c.get("label", ""), "iso": c.get("countryISO", ""),
                                           "leader": ref_name(c.get("leader"), "leader")}
            for v in reg.get("variables") or []:
                if isinstance(v, dict) and v.get("key"):
                    variables[v["key"]] = {
                        "key": v["key"], "type": "counter" if str(v.get("type")) == "1" else "flag",
                        "label": v.get("label", ""), "category": v.get("category", ""),
                        "description": v.get("description", ""), "min": _int(v.get("min")), "max": _int(v.get("max")),
                        "default": _int(v.get("defaultValue")), "shown": str(v.get("showInStatView")) == "1",
                    }
        else:
            problems.append("no StoryVariableRegistry.asset found")

        # Yarn
        yarn_files, nodes = [], {}
        if self.dialogue.exists():
            for f in sorted(Path(p) for p, _st in self._files.get(self.dialogue, []) if p.endswith(".yarn")):
                rel = f.relative_to(self.dialogue).as_posix()
                try:
                    summary = _FILES.get(str(f), self._stats.get(str(f)), _yarn_nodes)
                except OSError:
                    continue
                titles = []
                for n in summary:
                    t = n["title"]
                    titles.append(t)
                    if t in nodes:
                        problems.append(f"Yarn node {t} is defined twice ({nodes[t]['file']} and {rel})")
                    nodes[t] = {**n, "file": rel}
                yarn_files.append({"file": rel, "tag": rel.split("/")[0], "nodes": titles})

        # Docs
        docs = {}
        cdir = self.docs_dir / "Countries"
        if cdir.exists():
            for f in sorted(cdir.glob("*.md")):
                docs[f.name] = f.read_text(encoding="utf-8", errors="replace")
        core_docs = {}
        for name in ("Country_Content.md", "Leaders.md", "TNO_Port.md", "Gameplay.md", "TNO_Base_Content.md"):
            p = self.docs_dir / name
            if p.exists():
                core_docs[name] = p.read_text(encoding="utf-8", errors="replace")

        return {
            "leaders": leaders, "characters": characters, "people": people, "paths": paths, "path_lists": path_lists, "events": events,
            "decisions": decisions, "wars": wars, "factions": factions, "countries": countries, "unified": unified,
            "variables": variables, "categories": categories, "yarn_files": yarn_files, "nodes": nodes,
            "docs": docs, "core_docs": core_docs, "problems": problems,
        }

    def _country_folders(self) -> dict[str, str]:
        """ISO -> Yarn tag / folder, from LeaderContent.CountryFolder."""
        f = self.assets / "Editor" / "Story" / "LeaderContent.cs"
        out = {}
        if f.exists():
            text = f.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"CountryFolder\(string iso\)\s*=>\s*iso switch\s*\{(.*?)\};", text, re.S)
            if m:
                for iso, tag in re.findall(r'"(\w+)"\s*=>\s*"(\w+)"', m.group(1)):
                    out[iso] = tag
        return out

    # ---- derived lookups -------------------------------------------------------------
    def _derive(self) -> None:
        self.tag_to_iso = {}
        for iso, c in self.countries.items():
            self.tag_to_iso.setdefault(c["tag"], iso)
        # Leader -> path ids (by list)
        self.leader_paths: dict[str, list[str]] = {}
        lists_by_leader = {}
        for lst in self.path_lists.values():
            if lst["leader"]:
                lists_by_leader.setdefault(lst["leader"], []).append(lst)
        for key, ldr in self.leaders.items():
            lst = self.path_lists.get(ldr["path_list"]) if ldr.get("path_list") else None
            if not lst:
                lst = self.path_lists.get(ldr["asset"])
            if not lst and key in lists_by_leader:
                lst = lists_by_leader[key][0]
            if lst:
                self.leader_paths[key] = [p for p in lst["paths"] if p in self.paths]
        self.path_leader = {}
        for key, ids in self.leader_paths.items():
            for p in ids:
                self.path_leader.setdefault(p, key)
        self.leader_by_asset = {}
        for key, ldr in self.leaders.items():
            self.leader_by_asset.setdefault(ldr["asset"], key)
        self.portrait_names = set(self.leader_by_asset) | set(self.characters)
        self.leader_names = {ldr["name"] for ldr in self.leaders.values() if ldr["name"]}
        self.yarn_sets: dict[str, set] = {"flag": set(), "counter": set()}
        # Breakaway and rebel states use their leader's asset name as ISO (e.g. RO_Mutesa).
        self.isos = set(self.countries) | {l["iso"] for l in self.leaders.values() if l["iso"]} | \
            {lst["iso"] for lst in self.path_lists.values() if lst["iso"]}

    def scan_yarn_keys(self) -> None:
        """Flags and counters the Yarn scenes set (needs the files; done on demand)."""
        rx = re.compile(r"<<\s*(set_flag|clear_flag|add_counter|set_counter)\s+([A-Za-z0-9_]+)")
        for yf in self.yarn_files:
            try:
                text = (self.dialogue / yf["file"]).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for cmd, key in rx.findall(text):
                self.yarn_sets["flag" if cmd.endswith("flag") else "counter"].add(key)

    # ---- queries ---------------------------------------------------------------------
    def iso_of_leader(self, leader_key: str) -> str:
        ldr = self.leaders.get(leader_key)
        if not ldr:
            return leader_key.split("/")[0]
        for lst in self.path_lists.values():
            if lst["leader"] == leader_key and lst["iso"]:
                return lst["iso"]
        return ldr["iso"] or ldr["folder"]

    def resolve_leader(self, text: str) -> str | None:
        """'TR/TR_Inonu', 'TR_Inonu' or 'İsmet İnönü' -> 'TR/TR_Inonu'."""
        t = (text or "").strip().strip("`\"'")
        if not t:
            return None
        if t in self.leaders:
            return t
        if t in self.leader_by_asset:
            return self.leader_by_asset[t]
        low = t.lower()
        for key, ldr in self.leaders.items():
            if ldr["name"].lower() == low:
                return key
        return None

    def country_leaders(self, iso: str) -> list[str]:
        out = []
        for key, ldr in self.leaders.items():
            if ldr["iso"] == iso or ldr["folder"] == iso or key.startswith(iso + "/"):
                out.append(key)
        # Breakaway leaders live in their origin's folder; keep the ones whose own ISO is another country out.
        return sorted(set(out), key=lambda k: (k not in self.leader_paths, k))

    def leader_tree(self, leader_key: str) -> list[dict]:
        return [self.paths[p] for p in self.leader_paths.get(leader_key, []) if p in self.paths]

    def leader_folder(self, leader_key: str) -> tuple[str, str]:
        """(country folder under Paths, leader subfolder) where this leader's paths live."""
        counts: dict[str, int] = {}
        for p in self.leader_tree(leader_key):
            counts[p["folder"]] = counts.get(p["folder"], 0) + 1
        if counts:
            folder = max(counts, key=counts.get)
            parts = folder.split("/", 1)
            return parts[0], parts[1] if len(parts) > 1 else ""
        iso = self.iso_of_leader(leader_key)
        tag = self.countries.get(iso.split("_")[0], {}).get("tag", iso)
        asset = leader_key.split("/")[-1]
        return tag, asset.split("_", 1)[1] if "_" in asset else asset

    def leader_category(self, leader_key: str) -> tuple[str, str]:
        for c in self.categories.values():
            if c["leader"] == leader_key:
                return c["id"], c["label"]
        asset = leader_key.split("/")[-1]
        iso = self.iso_of_leader(leader_key)
        short = asset.split("_", 1)[1] if "_" in asset else asset
        name = self.leaders.get(leader_key, {}).get("name", short)
        return f"{iso.lower()}_{short.lower()}", name.split(" ")[-1] if name else short

    def leader_yarn_file(self, leader_key: str) -> str:
        """Dialogue-relative .yarn file for a leader's path scenes."""
        tree = self.leader_tree(leader_key)
        counts: dict[str, int] = {}
        for p in tree:
            n = self.nodes.get(p["scene"])
            if n:
                counts[n["file"]] = counts.get(n["file"], 0) + 1
        if counts:
            return max(counts, key=counts.get)
        tag, sub = self.leader_folder(leader_key)
        return f"{tag}/Leaders/{sub or leader_key.split('/')[-1]}.yarn"

    def country_events(self, iso: str) -> list[dict]:
        out = []
        for e in self.events.values():
            if e["folder"].split("/")[0] == iso or e["owner"] == iso or e["id"].startswith(iso + "_"):
                out.append(e)
        return sorted(out, key=lambda e: (e["first"], e["id"]))

    def country_decisions(self, iso: str) -> list[dict]:
        return sorted((d for d in self.decisions.values() if d["iso"] == iso), key=lambda d: d["id"])

    def country_wars(self, iso: str) -> list[dict]:
        return [w for w in self.wars.values() if any(iso in s["countries"] for s in w["sides"]) or w["id"].startswith(iso + "_")]

    def country_variables(self, iso: str) -> list[dict]:
        cats = {c["id"] for c in self.categories.values() if c["iso"] == iso}
        out = [v for v in self.variables.values() if v["category"] in cats or v["key"].startswith(iso + "_")]
        return sorted(out, key=lambda v: (v["type"] != "counter", not v["shown"], v["key"]))

    def country_docs(self, iso: str) -> list[tuple[str, str]]:
        """(title, text) chunks about a country: its design note (or its section of a regional note)."""
        c = self.countries.get(iso) or {}
        name = c.get("name", "")
        out = []
        base = iso.split("_")[0]
        for fname, text in self.docs.items():
            hit_table = re.search(r"\|\s*ISO[^|]*\|\s*`" + re.escape(base) + r"`", text)
            sections = re.split(r"(?m)^(?=## )", text)
            sec_hit = [s for s in sections if re.match(r"## .*\(" + re.escape(base) + r"\)", s)]
            if sec_hit:
                intro = sections[0]
                out.append((f"{fname[:-3]}: intro", intro.strip()))
                for s in sec_hit:
                    out.append((f"{fname[:-3]}: {s.splitlines()[0][3:].strip()}", s.strip()))
            elif hit_table:
                out.append((fname[:-3], text.strip()))
        if not out and name:
            # By name, whole: the note's title (up to " - ") has to be the country's name or part of it. Comparing first
            # words alone gave Britain the American civil war, and every Reichskommissariat all the others (Dec 2026).
            alias = {"US": "United States", "DE": "Germany", "JP": "Japan", "BR": "Burgundy", "IT": "Italy", "UK": "Britain",
                     "FR": "French State", "CH": "China"}.get(base, "")
            for fname, text in self.docs.items():
                topic = fname[:-3].split(" - ")[0].lower()
                if topic == alias.lower() or (topic not in ("minor", "breakaway trees") and
                                              re.search(rf"(?<!\w){re.escape(topic)}(?!\w)", name.lower())):
                    out.append((fname[:-3], text.strip()))
            out.sort(key=lambda t: "(Pulp)" in t[0])
        return out

    def leader_notes(self, asset: str, name: str, limit: int = 3000) -> str:
        """The sections of the design notes that are about one leader (their name or asset is in the heading), without
        the tables."""
        last = re.escape(name.split()[-1]) if name.split() and len(name.split()[-1]) > 3 else re.escape(asset)
        out = []
        for text in self.docs.values():
            for s in re.split(r"(?m)^(?=#{2,4} )", text):
                head = s.split("\n", 1)[0]
                if re.search(rf"(?<!\w)(?:{last}|{re.escape(asset)})(?!\w)", head):
                    out.append(re.sub(r"\n{3,}", "\n\n", re.sub(r"(?m)^\s*\|.*\n?", "", s)).strip())
        return "\n\n".join(out)[:limit]

    def node_text(self, title: str) -> str | None:
        n = self.nodes.get(title)
        if not n:
            return None
        lines = (self.dialogue / n["file"]).read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n").split("\n")
        return "\n".join(lines[n["start"]:n["end"] + 1])

    def file_header_comments(self, rel: str) -> str:
        f = self.dialogue / rel
        if not f.exists():
            return ""
        out = []
        for line in f.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if line.startswith("//"):
                out.append(line)
            elif line.strip().startswith("title:"):
                break
        return "\n".join(out)


def split_nodes(text: str) -> list[dict]:
    """Yarn nodes in a file: title, header lines, body lines, start/end line indexes (end = the === line)."""
    lines = text.replace("\r\n", "\n").split("\n")
    out = []
    i = 0
    while i < len(lines):
        m = re.match(r"^title:\s*(\S+)", lines[i])
        if not m:
            i += 1
            continue
        start = i
        title = m.group(1)
        j = i + 1
        while j < len(lines) and lines[j].strip() != "---":
            j += 1
        k = j + 1
        while k < len(lines) and not lines[k].strip().startswith("==="):
            k += 1
        out.append({"title": title, "start": start, "end": min(k, len(lines) - 1),
                    "header": lines[start:j], "body": lines[j + 1:k]})
        i = k + 1
    return out


# ---- describing conditions and effects in the draft wording ------------------------------
def _int(v, default: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _float(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _yes(v) -> bool:
    return str(v) == "1"


def describe_condition(item, refs: dict, ref_name) -> str:
    rid = str(item.get("rid")) if isinstance(item, dict) else ""
    ref = refs.get(rid)
    if not ref:
        return "(missing condition)"
    cls, d = ref["class"], ref["data"]
    exp = _yes(d.get("expected", "1"))
    if cls == "FlagCondition":
        return f"flag {d.get('key')}" if exp else f"not flag {d.get('key')}"
    if cls == "CounterCondition":
        return f"{d.get('key')} {OPS.get(str(d.get('op')), '>=')} {d.get('value')}"
    if cls == "PathCompletedCondition":
        return ("" if exp else "not ") + f"path done {ref_name(d.get('path'), 'path')}"
    if cls == "EventFiredCondition":
        return ("" if exp else "not ") + f"fired {ref_name(d.get('evt'), 'event')}"
    if cls == "TurnsSinceEventCondition":
        return f"turns since {ref_name(d.get('evt'), 'event')} {OPS.get(str(d.get('op')), '>=')} {d.get('turns')}"
    if cls == "WarActiveCondition":
        return ("" if exp else "not ") + f"war active {ref_name(d.get('war'), 'war')}"
    if cls == "WarEndedCondition":
        w = ref_name(d.get("war"), "war")
        o = str(d.get("outcome", "0"))
        if o == "1":
            return f"war won {w} side {d.get('side')}"
        if o == "2":
            return f"white peace {w}"
        return f"war over {w}"
    if cls == "DecisionCompletedCondition":
        return ("" if exp else "not ") + f"decision done {ref_name(d.get('decision'), 'decision')}"
    if cls == "LeaderIsCondition":
        return ("" if exp else "not ") + f"leader {d.get('countryISO')} {ref_name(d.get('leader'), 'leader')}"
    if cls == "FactionMemberCondition":
        return ("" if exp else "not ") + f"member {d.get('countryISO')} {d.get('factionTag')}"
    if cls == "CountryExistsCondition":
        return f"exists {d.get('countryISO')}" if exp else f"gone {d.get('countryISO')}"
    if cls == "AtWarCondition":
        return f"at war {d.get('countryISO')}" if exp else f"not at war {d.get('countryISO')}"
    if cls == "PlayerCountryCondition":
        return f"playing {d.get('countryISO')}" if exp else f"not playing {d.get('countryISO')}"
    if cls == "ChanceOnceCondition":
        roll = d.get("rollId") or ""
        return f"chance {d.get('chancePercent')}%" + (f" ({roll})" if roll else "")
    if cls == "PulpModeCondition":
        return "pulp" if exp else "not pulp"
    if cls == "TurnCondition":
        op = OPS.get(str(d.get("op")), ">=")
        t = _int(d.get("turn"), 1)
        return f"from {turn_to_date(t)}" if op == ">=" else f"turn {op} {turn_to_date(t)}"
    if cls == "ElectionWonCondition":
        return ("not " if not exp else "") + f"won election {d.get('electionId')} {ref_name(d.get('leader'), 'leader')}"
    if cls == "ConditionGroup":
        parts = [describe_condition(x, refs, ref_name) for x in d.get("items") or []]
        joiner = " or " if _yes(d.get("any", "0")) else " and "
        return "(" + joiner.join(parts) + ")"
    return f"({cls})"


def describe_effect(item, refs: dict, ref_name) -> str:
    rid = str(item.get("rid")) if isinstance(item, dict) else ""
    ref = refs.get(rid)
    if not ref:
        return "(missing effect)"
    cls, d = ref["class"], ref["data"]
    if cls == "AddCounterEffect":
        return f"add {d.get('key')} {d.get('amount')}"
    if cls == "SetCounterEffect":
        return f"set {d.get('key')} {d.get('value')}"
    if cls == "SetFlagEffect":
        return f"set flag {d.get('key')}" if _yes(d.get("value", "1")) else f"clear flag {d.get('key')}"
    if cls == "TriggerEventEffect":
        return f"trigger {ref_name(d.get('evt'), 'event')}" + (" show" if _yes(d.get("forceShowToPlayer", "0")) else "")
    if cls == "PlayYarnSceneEffect":
        return f"scene {d.get('node')}"
    if cls == "WarProgressEffect":
        return f"war progress {ref_name(d.get('war'), 'war')} {d.get('side')} {d.get('amount')}"
    if cls == "DeclareWarEffect":
        return f"declare war {ref_name(d.get('war'), 'war')}"
    if cls == "EndWarEffect":
        return f"end war {ref_name(d.get('war'), 'war')} {d.get('winningSide')}"
    if cls == "JoinFactionEffect":
        rank = {"0": "none", "1": "leader", "2": "partner", "3": "dependent", "4": "slave"}.get(str(d.get("membership", "3")), "dependent")
        return f"join faction {d.get('factionTag')} {d.get('countryISO')}" + ("" if rank == "dependent" else f" as {rank}")
    if cls == "LeaveFactionEffect":
        return f"leave faction {d.get('countryISO')}"
    if cls == "RegimeChangeEffect":
        return f"leader {d.get('countryISO')} {ref_name(d.get('leader'), 'leader')}"
    if cls == "UnifyCountryEffect":
        return f"unify country {d.get('countryISO')} {ref_name(d.get('names'), 'unified')}"
    if cls == "ConditionalEffect":
        conds = " and ".join(describe_condition(c, refs, ref_name) for c in d.get("conditions") or [])
        effs = "; ".join(describe_effect(e, refs, ref_name) for e in d.get("effects") or [])
        return f"if {conds} => {effs}"
    if cls == "RandomEffect":
        parts = []
        for o in d.get("outcomes") or []:
            if isinstance(o, dict):
                effs = "; ".join(describe_effect(e, refs, ref_name) for e in o.get("effects") or [])
                parts.append(f"{_float(o.get('weight')):g}%: {o.get('message', '')} => {effs}")
        return "random: " + " | ".join(parts)
    if cls == "AnnexNationEffect":
        return f"(annex {d.get('targetISO')} into {d.get('annexerISO')})"
    if cls == "ElectionEffect":
        return f"(election {d.get('electionId', '')})"
    if cls == "CivilWarEffect":
        return "(civil war)"
    return f"({cls.replace('Effect', '')})"
