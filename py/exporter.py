"""Turns checked drafts into the project's own content pipeline.

Export writes two generated files that BloodandSoil > Build Country Content reads:
  Assets/Editor/Story/LeaderContent.Writer.cs   paths (trees) and decisions
  Assets/Editor/Story/WorldContent.Writer.cs    events
and puts each drafted path's scene into its leader's Yarn file (only scenes that don't exist yet,
unless asked to overwrite). LeaderContent.cs and WorldContent.cs get one hook each
(AddWriterDrafts) the first time. Every file it changes is copied to WriterDrafts/.history first.

Scene apply replaces one node in its .yarn file with a draft (also backed up first).
"""
from __future__ import annotations

import datetime as _dt
import re
import shutil
import subprocess
from pathlib import Path

import drafts as D
from project_index import ProjectIndex, split_nodes

LEADER_FILE = "LeaderContent.Writer.cs"
WORLD_FILE = "WorldContent.Writer.cs"
HOOK = "AddWriterDrafts"


def cs(s: str) -> str:
    """A C# string literal."""
    s = (s or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "\\n").replace("\t", " ")
    return f'"{s}"'


def T(turn: int) -> str:
    return f"T({1961 + (turn - 1) // 12}, {(turn - 1) % 12 + 1})"


class Emitter:
    """Writes conditions and effects as C# for one of the two partial classes."""

    def __init__(self, world: bool, block_id: str):
        self.world = world
        self.block_id = block_id
        self.rolls = 0

    # conditions
    def cond(self, e: tuple) -> str:
        w, tag = self.world, e[0]
        if tag == "or":
            return f"Any({', '.join(self.cond(x) for x in e[1])})"
        if tag == "and":
            return f"WrAll({', '.join(self.cond(x) for x in e[1])})"
        if tag == "flag":
            return (("Flag" if w else "IsSet") if e[2] else ("NotFlag" if w else "NotSet")) + f"({cs(e[1])})"
        if tag == "cmp":
            key, op, n = e[1], e[2], e[3]
            if op == ">":
                op, n = ">=", n + 1
            elif op == "<":
                op, n = "<=", n - 1
            if op == ">=":
                return f"AtLeast({cs(key)}, {n})"
            if op == "<=":
                return f"AtMost({cs(key)}, {n})"
            return f"WrAll(AtLeast({cs(key)}, {n}), AtMost({cs(key)}, {n}))"
        if tag == "path":
            if e[2]:
                return f"{'PathDone' if w else 'Done'}({cs(e[1])})"
            return f"WrPathNotDone({cs(e[1])})"
        if tag == "decision":
            return f"DecisionDone({cs(e[1])})" if e[2] else f"WrDecisionNotDone({cs(e[1])})"
        if tag == "fired":
            return f"{'Fired' if e[2] else 'NotFired'}({cs(e[1])})"
        if tag == "since":
            return f"WrAfter({cs(e[1])}, {e[2]})"
        if tag == "war_active":
            return f"WarActive({cs(e[1])})" if e[2] else f"WrWarNotActive({cs(e[1])})"
        if tag == "war_over":
            return f"WarOver({cs(e[1])})"
        if tag == "war_won":
            return f"WrWarWon({cs(e[1])}, {e[2]})"
        if tag == "white_peace":
            return f"WrWhitePeace({cs(e[1])})"
        if tag == "leader":
            return f"{'Leads' if e[3] else 'WrNotLeads'}({cs(e[1])}, {cs(e[2])})"
        if tag == "exists":
            return f"Exists({cs(e[1])})" if e[2] else f"WrGone({cs(e[1])})"
        if tag == "at_war":
            return f"WrAtWar({cs(e[1])}, {'true' if e[2] else 'false'})"
        if tag == "member":
            return f"{'Member' if e[3] else 'NotMember'}({cs(e[1])}, {cs(e[2])})"
        if tag == "playing":
            return f"WrPlaying({cs(e[1])}, {'true' if e[2] else 'false'})"
        if tag == "chance":
            self.rolls += 1
            roll = e[2] or f"{self.block_id}_Roll{self.rolls}"
            return f"WrChance({cs(roll)}, {e[1]})"
        if tag == "pulp":
            return "PulpOnly()" if e[1] else "NotPulp()"
        if tag == "won":
            if e[3]:
                return f"Won({cs(e[1])}, {cs(e[2])})"
            return f"{'DidNotWin' if w else 'WrNotWon'}({cs(e[1])}, {cs(e[2])})"
        if tag == "from":
            return f"WrFromTurn({T(e[1])})"
        raise ValueError(f"can't export condition {e!r}")

    # effects
    def eff(self, e: tuple) -> str:
        w, tag = self.world, e[0]
        if tag == "set_flag":
            return f"{'SetFlag' if w else 'Flag'}({cs(e[1])})"
        if tag == "clear_flag":
            return f"ClearFlag({cs(e[1])})" if w else f"Flag({cs(e[1])}, false)"
        if tag == "add":
            return f"Counter({cs(e[1])}, {e[2]})"
        if tag == "trigger":
            return f"Trigger({cs(e[1])}{', true' if len(e) > 2 and e[2] else ''})"
        if tag == "set":
            return f"WrSetCounter({cs(e[1])}, {e[2]})"
        if tag == "war_progress":
            return f"Progress({cs(e[1])}, {e[2]}, {e[3]})"
        if tag == "declare":
            return f"Declare({cs(e[1])})"
        if tag == "end_war":
            return f"WrEndWar({cs(e[1])}, {e[2]})"
        if tag == "leader":
            return f"{'Leader' if w else 'WrLeader'}({cs(e[1])}, {cs(e[2])})"
        if tag == "join_faction":
            rank = e[3] if len(e) > 3 else "dependent"
            if rank == "dependent":
                return f"JoinFaction({cs(e[1])}, {cs(e[2])})"
            return f"JoinFaction({cs(e[1])}, {cs(e[2])}, BaseCountry.FactionMembershipType.{rank.title()})"
        if tag == "leave_faction":
            return f"WrLeaveFaction({cs(e[1])})"
        if tag == "unify":
            return f"WrUnify({cs(e[1])}, {cs(e[2])})"
        if tag == "scene":
            return f"WrScene({cs(e[1])})"
        if tag == "if":
            effs = ", ".join(self.eff(x) for x in e[2])
            cond = self.cond(e[1])
            return f"When(new[] {{ {cond} }}, {effs})" if w else f"When({cond}, {effs})"
        raise ValueError(f"can't export effect {e!r}")

    def effects(self, items: list, ix: ProjectIndex) -> list[str]:
        out = []
        for _ln, v in items:
            for part in D.split_effects(v):
                out.append(self.eff(D.parse_effect(part, ix)))
        return out

    def outcomes(self, outcomes: list, ix: ProjectIndex) -> str | None:
        if not outcomes:
            return None
        parts = []
        for _ln, weight, msg, effs in outcomes:
            inner = [self.eff(D.parse_effect(x, ix)) for x in D.split_effects(effs)]
            parts.append(f"Outcome({weight:g}f, {cs(msg)}{''.join(', ' + x for x in inner)})")
        return "Random(" + ", ".join(parts) + ")"

    def conds(self, items: list, ix: ProjectIndex) -> list[str]:
        return [self.cond(D.parse_condition(v, ix)) for _ln, v in items if v]

    def ast_effects(self, effs: tuple) -> list[str]:
        """Effects already parsed (edits.py's canonical form, random outcomes included)."""
        out = []
        for e in effs:
            if e[0] == "random":
                parts = [f"Outcome({w:g}f, {cs(msg)}{''.join(', ' + self.eff(x) for x in inner)})" for w, msg, inner in e[1]]
                out.append("Random(" + ", ".join(parts) + ")")
            else:
                out.append(self.eff(e))
        return out


HELPERS_COMMON = """
    // Conditions and effects the country files don't have helpers for (generated with the drafts).
    private static Func<Context, Condition> WrAll(params Func<Context, Condition>[] conditions) => c =>
    {
        var group = new ConditionGroup { any = false };
        group.items.AddRange(conditions.Select(x => x(c)).Where(x => x != null));
        return group;
    };
    private static Func<Context, Condition> WrFromTurn(int turn) => c => new TurnCondition { op = CompareOp.GreaterOrEqual, turn = turn };
    private static Func<Context, Condition> WrAtWar(string iso, bool atWar) => c => new AtWarCondition { countryISO = iso, expected = atWar };
    private static Func<Context, Condition> WrPathNotDone(string pathId) => c => new PathCompletedCondition { path = c.Path(pathId), expected = false };
    private static Func<Context, Condition> WrDecisionNotDone(string id) => c => new DecisionCompletedCondition { decision = c.Decision(id), expected = false };
    private static Func<Context, Condition> WrWarNotActive(string warId) => c => new WarActiveCondition { war = c.War(warId), expected = false };
    private static Func<Context, Condition> WrAfter(string eventId, int turns) => c => new TurnsSinceEventCondition { evt = c.Event(eventId), op = CompareOp.GreaterOrEqual, turns = turns };
    private static Func<Context, Condition> WrWarWon(string warId, int side) => c => new WarEndedCondition { war = c.War(warId), outcome = WarEndedCondition.Outcome.SideWon, side = side };
    private static Func<Context, Condition> WrWhitePeace(string warId) => c => new WarEndedCondition { war = c.War(warId), outcome = WarEndedCondition.Outcome.WhitePeace };
    private static Func<Context, Condition> WrGone(string iso) => c => new CountryExistsCondition { countryISO = iso, expected = false };
    private static Func<Context, Condition> WrPlaying(string iso, bool playing) => c => new PlayerCountryCondition { countryISO = iso, expected = playing };
    private static Func<Context, Condition> WrChance(string rollId, int percent) => c => new ChanceOnceCondition { rollId = rollId, chancePercent = percent };
    private static Func<Context, EventEffect> WrEndWar(string warId, int winningSide) => c => new EndWarEffect { war = c.War(warId), winningSide = winningSide };
    private static Func<Context, EventEffect> WrLeaveFaction(string iso) => c => new LeaveFactionEffect { countryISO = iso };
    private static Func<Context, EventEffect> WrScene(string node) => c => new PlayYarnSceneEffect { node = node };
    private static Func<Context, EventEffect> WrSetCounter(string key, int value) => c => new SetCounterEffect { key = key, value = value };
    private static Func<Context, EventEffect> WrUnify(string iso, string names) => c => new UnifyCountryEffect { countryISO = iso, names = UnityEditor.AssetDatabase.LoadAssetAtPath<UnifiedNames>($"Assets/Resources/{UnifiedNames.Folder}/{names}.asset") };
"""

HELPERS_LEADER = """    private static Func<Context, Condition> WrNotLeads(string iso, string leader) => c => new LeaderIsCondition { countryISO = iso, leader = c.Leader(leader), expected = false };
    private static Func<Context, EventEffect> WrLeader(string iso, string leader) => c => new RegimeChangeEffect { countryISO = iso, leader = c.Leader(leader) };
    private static Func<Context, Condition> WrNotWon(string electionId, string leader) => c => new ElectionWonCondition { electionId = electionId, leader = c.Leader(leader), expected = false };
"""

HELPERS_WORLD = """    private static Func<Context, Condition> WrNotLeads(string iso, string leaderPath) => DoesNotLead(iso, leaderPath);
"""


def _header(kind: str, sources: list[str]) -> list[str]:
    stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    out = [
        "#if UNITY_EDITOR",
        "using System;",
        "using System.Collections.Generic;",
        "using System.Linq;",
        "",
        f"// {kind} drafted with the B&S Writer (LocalAI\\tools\\bns-writer), exported {stamp}.",
        "// GENERATED from the drafts in WriterDrafts/Content: don't edit this file by hand. Change the drafts and export",
        "// again. BloodandSoil > Build Country Content only creates assets that are missing, so to rebuild an asset from a",
        "// changed draft, delete the asset first.",
    ]
    if sources:
        out.append("// Drafts: " + ", ".join(sources))
    return out


def _block_logic(b: D.Block) -> tuple[list, list]:
    """(condition texts, effect texts) anywhere in a block, outcomes included."""
    conds = [v for _ln, v in b.all("if") + b.all("requires")]
    effs = [v for _ln, v in b.all("on done")] + [e for _ln, _w, _m, e in b.outcomes]
    for o in b.options:
        conds += [v for _ln, v in o.show_if]
        effs += [v for _ln, v in o.effects] + [e for _ln, _w, _m, e in o.outcomes]
    for a in b.approaches:
        conds += [v for _ln, v in a.fields.get("if", []) + a.fields.get("fails if", [])]
        for k in ("on start", "on done", "on cancel", "on fail"):
            effs += [v for _ln, v in a.fields.get(k, [])]
        effs += [e for _ln, _w, _m, e in a.outcomes]
    return conds, effs


def new_keys(blocks: list[D.Block], ix: ProjectIndex) -> dict[str, tuple[str, str]]:
    """Flags and counters the drafts use outside Yarn scenes that the registry doesn't know: key -> (type, block id).
    The build's validator wants every key an event, decision or path effect uses to be registered. (Keys that only
    a path's scene sets are registered by the build itself, from the Leaders Yarn files.)"""
    out: dict[str, tuple[str, str]] = {}
    for b in blocks:
        conds, effs = _block_logic(b)
        exprs = []
        for t in conds:
            try:
                exprs.append(D.parse_condition(t, ix))
            except ValueError:
                pass
        for t in effs:
            for part in D.split_effects(t):
                try:
                    exprs.append(D.parse_effect(part, ix))
                except ValueError:
                    pass
        for e in exprs:
            for kind, key in D.expr_refs(e):
                if kind in ("flag", "counter") and key not in ix.variables and key not in out:
                    out[key] = (kind, b.id)
    return out


def key_category(ix: ProjectIndex, key: str) -> str:
    best = ""
    for cat in ix.categories.values():
        asset = cat["leader"].split("/")[-1] if cat["leader"] else ""
        if asset and key.startswith(asset + "_") and len(asset) > len(best):
            best, found = asset, cat["id"]
    if best:
        return found
    iso = key.split("_")[0]
    for cat in ix.categories.values():
        if cat["iso"] == iso and not cat["leader"]:
            return cat["id"]
    return "global"


def _labelize(key: str, ix: ProjectIndex) -> str:
    parts = key.split("_")[1:]
    if len(parts) > 1 and any(key.startswith(a + "_") for a in ix.leader_by_asset):
        parts = parts[1:]
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", " ".join(parts)) or key


def variables_cs(keys: dict[str, tuple[str, str]], ix: ProjectIndex) -> list[str]:
    out = []
    for key, (kind, where) in sorted(keys.items()):
        if kind == "flag":
            out.append(f"        data.Variables.Add(new StoryVariable {{ key = {cs(key)}, type = StoryVarType.Flag, min = 0, max = 1, "
                       f"label = {cs(_labelize(key, ix))}, category = {cs(key_category(ix, key))}, showInStatView = false, "
                       f"description = {cs('Used by ' + where + ' (B&S Writer draft).')} }});")
        else:
            out.append(f"        data.Variables.Add(new StoryVariable {{ key = {cs(key)}, type = StoryVarType.Counter, min = -10, max = 10, "
                       f"label = {cs(_labelize(key, ix))}, category = {cs(key_category(ix, key))}, showInStatView = false, "
                       f"description = {cs('Used by ' + where + ' (B&S Writer draft).')} }});")
    return out


def generate_leader_cs(blocks: list[tuple[D.Block, str]], ix: ProjectIndex) -> str:
    keys = new_keys([b for b, _s in blocks], ix)               # edits' keys too: they are registered here
    blocks = [(b, s) for b, s in blocks if not b.edit]          # edits are fixes, in WorldContent.Writer.cs
    out = _header("Paths and decisions", sorted({s for _b, s in blocks}))
    out += ["public static partial class LeaderContent", "{", f"    static partial void {HOOK}(Data data)", "    {"]
    if keys:
        out.append("        // Flags and counters the drafts use that the registry doesn't have yet")
        out += variables_cs(keys, ix)
        out.append("")
    # Paths grouped by leader, one tree each
    by_leader: dict[str, list[tuple[D.Block, str]]] = {}
    for b, src in blocks:
        if b.kind == "PATH":
            by_leader.setdefault(ix.resolve_leader(b.get("leader")), []).append((b, src))
    for leader, items in by_leader.items():
        iso = ix.iso_of_leader(leader)
        _tag, sub = ix.leader_folder(leader)
        cat, label = ix.leader_category(leader)
        prefix = leader.split("/")[-1] + "_"
        out.append(f"        // {leader}: {', '.join(sorted({s for _b, s in items}))}")
        out.append(f"        data.Trees.Add(Tree({cs(iso)}, {cs(leader)}, {cs(sub)}, {cs(prefix)}, {cs(cat)}, {cs(label)},")
        paths = []
        for b, _src in items:
            em = Emitter(False, b.id)
            chain = [f"P({cs(b.id)}, {cs(b.get('name'))}, {cs(b.get('description'))})"]
            m = re.match(r"^\(?\s*(-?\d+)\s*[, ]\s*(-?\d+)", b.get("position"))
            chain.append(f".At({m.group(1)}, {m.group(2)})")
            turn = D.date_to_turn(re.split(r"[,(]", b.get("available"))[0].strip())
            chain.append(f".From({T(turn)})")
            for _ln, v in b.all("needs"):
                ids = D._path_list(v)
                chain.append(".Needs(" + ", ".join(cs(i) for i in ids) + ")")
            for _ln, v in b.all("excludes"):
                chain.append(".Excludes(" + ", ".join(cs(i) for i in D._path_list(v)) + ")")
            conds = em.conds(b.all("if"), ix)
            if conds:
                chain.append(".If(" + ", ".join(conds) + ")")
            dl = b.get("deadline")
            if dl:
                dturn = D.date_to_turn(dl.split(",")[0].strip())
                mode = "Fail" if "fail" in dl.lower() else "Bypass"
                chain.append(f".Until({T(dturn)}, PathExpiry.{mode})")
            effs = em.effects(b.all("on done"), ix)
            rnd = em.outcomes(b.outcomes, ix)
            if rnd:
                effs.append(rnd)
            if effs:
                chain.append(".OnDone(" + ", ".join(effs) + ")")
            note = b.get("note")
            note = (note + " " if note else "") + "(Drafted with the B&S Writer.)"
            chain.append(f".Note({cs(note)})")
            paths.append("            " + chain[0] + "\n                " + "".join(chain[1:]))
        out.append(",\n".join(paths) + "));")
        out.append("")
    # Decisions
    for b, src in blocks:
        if b.kind != "DECISION":
            continue
        em = Emitter(False, b.id)
        ldr = b.get("leader")
        leader = ix.resolve_leader(ldr) if ldr and ldr.lower() not in ("any", "none", "-", "all", "any leader") else None
        out.append(f"        // {src}")
        line = (f"        data.Decisions.Add(D({cs(b.id)}, {cs(b.get('country'))}, {cs(leader) if leader else 'null'}, "
                f"{cs(b.get('category') or 'General')}, {cs(b.get('title'))}, {cs(b.get('text'))})")
        chain = []
        first = D.date_to_turn(b.get("from")) if b.get("from") else None
        last = D.date_to_turn(b.get("until")) if b.get("until") and b.get("until").lower() not in ("-", "none", "no") else None
        if first or last:
            chain.append(f".Turns({T(first) if first else 1}, {T(last) if last else 0})")
        rep = b.get("repeat").lower()
        m = re.search(r"(\d+)", rep)
        if rep and m and not rep.startswith(("no", "never", "once")):
            chain.append(f".Repeat({m.group(1)})")
        if b.get("hidden").lower() in ("yes", "true", "y", "1"):
            chain.append(".Hidden()")
        conds = em.conds(b.all("if"), ix)
        if conds:
            chain.append(".If(" + ", ".join(conds) + ")")
        apps = []
        for a in b.approaches:
            f = a.fields
            text = f.get("text", [(0, "")])[0][1]
            ac = [f"A({cs(a.name)}, {cs(text)})"]
            ic = em.conds(f.get("if", []), ix)
            if ic:
                ac.append(".If(" + ", ".join(ic) + ")")
            for key, method in (("cost", "Cost"), ("per turn", "PerTurn")):
                for _ln, v in f.get(key, []):
                    for part in re.split(r"\s*[;,]\s*", v):
                        mm = re.match(r"^([A-Za-z]\w*)\s+(-?\d+)$", part.strip())
                        if mm:
                            ac.append(f".{method}({cs(mm.group(1))}, {mm.group(2)})")
            tk = f.get("takes")
            if tk:
                ac.append(f".Takes({re.match(r'(\d+)', tk[0][1]).group(1)})")
            for key, method in (("on start", "OnStart"), ("on cancel", "OnCancel"), ("on fail", "OnFail")):
                effs = em.effects(f.get(key, []), ix)
                if effs:
                    ac.append(f".{method}(" + ", ".join(effs) + ")")
            done = em.effects(f.get("on done", []), ix)
            rnd = em.outcomes(a.outcomes, ix)
            if rnd:
                done.append(rnd)
            if done:
                ac.append(".OnDone(" + ", ".join(done) + ")")
            fc = em.conds(f.get("fails if", []), ix)
            if fc:
                ac.append(".FailsIf(" + ", ".join(fc) + ")")
            start = f.get("start scene", [(0, "")])[0][1]
            comp = f.get("done scene", [(0, "")])[0][1]
            if start or comp:
                ac.append(f".Scene({cs(start) if start else 'null'}, {cs(comp) if comp else 'null'})")
            apps.append("                " + "".join(ac))
        chain.append(".With(\n" + ",\n".join(apps) + ")")
        out.append(line + "\n            " + "\n            ".join(chain) + ");")
        out.append("")
    out += ["    }", HELPERS_COMMON.rstrip("\n"), HELPERS_LEADER.rstrip("\n"), "}", "#endif", ""]
    return "\n".join(out)


HELPERS_EDIT = """
    // For edits: a fix writes a field only when the asset differs, so building again changes nothing.
    private static string WrSig(object o, int depth = 0)
    {
        if (o == null) return "null";
        if (o is UnityEngine.Object uo) return uo ? uo.name : "null";
        if (o is string s) return "\\"" + s + "\\"";
        var t = o.GetType();
        if (t.IsPrimitive || t.IsEnum) return Convert.ToString(o, System.Globalization.CultureInfo.InvariantCulture);
        if (depth > 12) return "...";
        var sb = new System.Text.StringBuilder();
        if (o is System.Collections.IEnumerable list)
        {
            sb.Append('[');
            foreach (var x in list) sb.Append(WrSig(x, depth + 1)).Append(',');
            return sb.Append(']').ToString();
        }
        sb.Append(t.Name).Append('{');
        foreach (var f in t.GetFields(System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance))
            sb.Append(f.Name).Append('=').Append(WrSig(f.GetValue(o), depth + 1)).Append(';');
        return sb.Append('}').ToString();
    }
    private static List<Condition> WrConds(Context c, params Func<Context, Condition>[] items) =>
        items.Select(x => x(c)).Where(x => x != null).ToList();
    private static List<EventEffect> WrEffs(Context c, params Func<Context, EventEffect>[] items) =>
        items.Select(x => x(c)).Where(x => x != null).ToList();
    private static List<PathPrerequisite> WrNeeds(Context c, params string[][] groups) =>
        groups.Select(g => new PathPrerequisite { anyOf = g.Select(id => c.Path(id)).Where(p => p != null).ToList() })
              .Where(p => p.anyOf.Count > 0).ToList();
    private static List<BasePath> WrPaths(Context c, params string[] ids) => ids.Select(id => c.Path(id)).Where(p => p != null).ToList();
    private static List<DecisionCost> WrCosts(params (string key, int amount)[] costs) =>
        costs.Select(x => new DecisionCost { counter = x.key, amount = x.amount }).ToList();
"""


def _set(target: str, value: str, label: str, compare: str | None = None) -> str:
    cond = compare or f"{target} != {value}"
    return f"            if ({cond}) {{ {target} = {value}; changed.Add({cs(label)}); }}"


def _set_list(target: str, build: str, label: str, extra: str = "") -> str:
    return (f"            {{ var v = {build}; if (WrSig({target}) != WrSig(v){extra}) {{ {target} = v; changed.Add({cs(label)}); }} }}")


def edit_fix_cs(b: D.Block, src: str, changes: list, ix: ProjectIndex) -> str:
    """One fix: the changes of one EDIT block, each written only if the asset differs."""
    em = Emitter(True, b.id)
    kind = b.kind
    var = {"PATH": "p", "EVENT": "e", "DECISION": "d"}[kind]
    getter = {"PATH": "c.Path", "EVENT": "c.Event", "DECISION": "c.Decision"}[kind]
    body = [f"            var {var} = {getter}({cs(b.id)});",
            f"            if ({var} == null) {{ log.Add({cs(f'  note: edit of {kind.lower()} {b.id}: not found')}); return; }}",
            "            var changed = new List<string>();"]
    conds = lambda v: f"WrConds(c{''.join(', ' + x for x in [em.cond(e) for e in v])})"  # noqa: E731
    effs = lambda v: f"WrEffs(c{''.join(', ' + x for x in em.ast_effects(v))})"  # noqa: E731
    order = sorted(changes, key=lambda ch: (0 if ch.field.endswith(".count") else 1))
    for ch in order:
        f, v, label = ch.field, ch.value, ch.label
        if kind == "PATH":
            simple = {"name": "pathName", "description": "pathDescription", "notes": "designNotes"}
            if f in simple:
                body.append(_set(f"p.{simple[f]}", cs(v), label))
            elif f == "position":
                body.append(_set("p.treePosition", f"new UnityEngine.Vector2Int({v[0]}, {v[1]})", label))
            elif f == "turn":
                body.append(_set("p.minimumTurnCount", T(v), label))
            elif f == "deadline":
                turn, exp = v
                body.append(f"            if (p.deadlineTurn != {T(turn) if turn else 0} || p.onExpiry != PathExpiry.{exp.title()}) "
                            f"{{ p.deadlineTurn = {T(turn) if turn else 0}; p.onExpiry = PathExpiry.{exp.title()}; changed.Add({cs(label)}); }}")
            elif f == "needs":
                groups = "".join(", new[] { " + ", ".join(cs(i) for i in g) + " }" for g in v)
                body.append(_set_list("p.prerequisites", f"WrNeeds(c{groups})", label,
                                      " || (p.requiredPaths != null && p.requiredPaths.Count > 0)"))
                body[-1] = body[-1].replace(f"p.prerequisites = v;", "p.prerequisites = v; p.requiredPaths = new List<BasePath>();")
            elif f == "excludes":
                body.append(_set_list("p.mutuallyExclusiveWith", f"WrPaths(c{''.join(', ' + cs(i) for i in v)})", label))
            elif f == "conditions":
                body.append(_set_list("p.conditions", conds(v), label))
            elif f == "effects":
                body.append(_set_list("p.completionEffects", effs(v), label))
        elif kind == "EVENT":
            simple = {"title": "e.eventName", "text": "e.eventFlavorText", "owner": "e.countryOwner"}
            if f in simple:
                body.append(_set(simple[f], cs(v), label))
            elif f in ("silent", "pulp", "headline"):
                body.append(_set(f"e.{f}", "true" if v else "false", label))
            elif f in ("quote", "quote_by"):
                fld = "quote" if f == "quote" else "quoteAuthor"
                body.append(f"            if (e is BaseSuperEvent s && s.{fld} != {cs(v)}) {{ s.{fld} = {cs(v)}; changed.Add({cs(label)}); }}")
            elif f in ("fires", "first", "last", "chance", "conditions"):
                body.append("            if (e.trigger == null) e.trigger = new EventFireRules();")
                if f == "fires":
                    mode = {"once": "FireMode.Once", "repeatable": "FireMode.Repeatable", "triggered": "FireMode.OnlyWhenTriggered"}[v[0]]
                    body.append(_set("e.trigger.mode", mode, label))
                    if v[0] == "repeatable":
                        body.append(_set("e.trigger.cooldownTurns", str(max(1, v[1] or 1)), label))
                elif f == "first":
                    body.append(_set("e.trigger.firstTurn", T(max(1, v)), label))
                elif f == "last":
                    body.append(_set("e.trigger.lastTurn", T(v) if v else "0", label))
                elif f == "chance":
                    body.append(_set("e.trigger.chancePercent", str(v), label))
                else:
                    body.append(_set_list("e.trigger.conditions", conds(v), label))
            elif f == "options.count":
                body.append("            if (e.options == null) e.options = new List<EventOption>();")
                body.append(f"            while (e.options.Count < {v}) {{ e.options.Add(new EventOption()); changed.Add(\"options\"); }}")
                body.append(f"            if (e.options.Count > {v}) {{ e.options.RemoveRange({v}, e.options.Count - {v}); changed.Add(\"options\"); }}")
            elif f.startswith("option."):
                _o, i, part = f.split(".")
                o = f"e.options[{i}]"
                if part == "text":
                    body.append(_set(f"{o}.text", cs(v), label))
                elif part == "ai":
                    body.append(_set(f"{o}.aiWeight", f"{v:g}f", label, f"System.Math.Abs({o}.aiWeight - {v:g}f) > 0.0001f"))
                elif part == "show_if":
                    body.append(_set_list(f"{o}.showIf", conds(v), label))
                elif part == "effects":
                    body.append(_set_list(f"{o}.effects", effs(v), label))
        else:  # DECISION
            simple = {"title": "d.title", "description": "d.description", "category": "d.category"}
            if f in simple:
                body.append(_set(simple[f], cs(v), label))
            elif f == "leader":
                body.append(_set("d.leader", f"LoadLeader({cs(v)})" if v else "null", label))
            elif f == "first":
                body.append(_set("d.firstTurn", T(max(1, v)), label))
            elif f == "last":
                body.append(_set("d.lastTurn", T(v) if v else "0", label))
            elif f == "conditions":
                body.append(_set_list("d.conditions", conds(v), label))
            elif f == "repeat":
                body.append(_set("d.repeatable", "true" if v[0] else "false", label))
                body.append(_set("d.cooldownTurns", str(v[1]), label))
            elif f == "show_unavailable":
                body.append(_set("d.showWhenUnavailable", "true" if v else "false", label))
            elif f == "approaches.count":
                body.append("            if (d.approaches == null) d.approaches = new List<DecisionApproach>();")
                body.append(f"            while (d.approaches.Count < {v}) {{ d.approaches.Add(new DecisionApproach()); changed.Add(\"approaches\"); }}")
                body.append(f"            if (d.approaches.Count > {v}) {{ d.approaches.RemoveRange({v}, d.approaches.Count - {v}); changed.Add(\"approaches\"); }}")
            elif f.startswith("approach."):
                _a, i, part = f.split(".")
                a = f"d.approaches[{i}]"
                if part in ("name", "text", "start_node", "completion_node"):
                    fld = {"name": "name", "text": "text", "start_node": "startNode", "completion_node": "completionNode"}[part]
                    body.append(_set(f"{a}.{fld}", cs(v), label, f"({a}.{fld} ?? \"\") != {cs(v)}"))
                elif part in ("costs", "upkeep"):
                    items = "".join(f"{', ' if k else ''}({cs(key)}, {n})" for k, (key, n) in enumerate(v))
                    body.append(_set_list(f"{a}.{part}", f"WrCosts({items})", label))
                elif part == "duration":
                    body.append(_set(f"{a}.durationTurns", str(v), label))
                elif part in ("conditions", "fail_if"):
                    fld = "conditions" if part == "conditions" else "failConditions"
                    body.append(_set_list(f"{a}.{fld}", conds(v), label))
                elif part in ("start", "done", "cancel", "fail"):
                    fld = {"start": "startEffects", "done": "completionEffects", "cancel": "cancelEffects", "fail": "failEffects"}[part]
                    body.append(_set_list(f"{a}.{fld}", effs(v), label))
    body.append(f"            if (changed.Count > 0) {{ UnityEditor.EditorUtility.SetDirty({var}); "
                f"log.Add({cs(f'edit  {kind.lower()} {b.id}: ')} + string.Join(\", \", changed.Distinct())); }}")
    return (f"        // EDIT {kind} {b.id} ({src})\n        data.Fixes.Add((c, log) =>\n        {{\n" + "\n".join(body) +
            "\n        });")


def generate_world_cs(blocks: list[tuple[D.Block, str]], ix: ProjectIndex, edits: list | None = None) -> str:
    edits = edits or []
    out = _header("Events and edits", sorted({s for _b, s in blocks}))
    out += ["public static partial class WorldContent", "{", f"    static partial void {HOOK}(Data data)", "    {"]
    for b, src, changes in edits:
        out.append(edit_fix_cs(b, src, changes, ix))
        out.append("")
    for b, src in blocks:
        if b.kind != "EVENT" or b.edit:
            continue
        em = Emitter(True, b.id)
        iso = b.get("country")
        super_ = b.get("super").lower() in ("yes", "true", "y", "1")
        owner = b.get("owner") or ("" if super_ else iso)
        if owner.lower() in ("none", "-", "nobody"):
            owner = ""
        fires = D.parse_fires(b.get("fires")) or ("once", 1)
        mode = {"once": "FireMode.Once", "repeatable": "FireMode.Repeatable", "triggered": "FireMode.OnlyWhenTriggered"}[fires[0]]
        fields = [f"Id = {cs(b.id)}", f"Folder = {cs(iso.split('_')[0])}", f"Owner = {cs(owner)}"]
        if super_:
            fields.append("Super = true")
        if b.get("silent").lower() in ("yes", "true", "1"):
            fields.append("Silent = true")
        if b.get("headline").lower() in ("yes", "true", "1"):
            fields.append("Headline = true")
        if b.get("pulp").lower() in ("yes", "true", "1"):
            fields.append("Pulp = true")
        fields.append(f"Mode = {mode}")
        if fires[0] == "repeatable":
            fields.append(f"Cooldown = {fires[1]}")
        if b.get("from"):
            fields.append(f"FirstTurn = {T(D.date_to_turn(b.get('from')))}")
        if b.get("until") and b.get("until").lower() not in ("-", "none", "no"):
            fields.append(f"LastTurn = {T(D.date_to_turn(b.get('until')))}")
        if b.get("chance"):
            fields.append(f"Chance = {int(re.match(r'(\d+)', b.get('chance')).group(1))}")
        fields.append(f"Title = {cs(b.get('title'))}")
        fields.append(f"Text = {cs(b.get('text'))}")
        if b.get("quote"):
            fields.append(f"Quote = {cs(b.get('quote'))}, QuoteAuthor = {cs(b.get('quote by'))}")
        reqs = em.conds(b.all("requires"), ix)
        body = ["            " + ", ".join(fields[:3]) + ","]
        body += [f"            {f}," for f in fields[3:]]
        if reqs:
            body.append("            Requires = { " + ", ".join(reqs) + " },")
        opts = []
        for o in b.options:
            effs = em.effects(o.effects, ix)
            rnd = em.outcomes(o.outcomes, ix)
            if rnd:
                effs.append(rnd)
            weight = f", {o.ai:g}f" if o.ai != 1 else ""
            opts.append(f"                Option({cs(o.text)}{weight}{''.join(', ' + e for e in effs)}),")
        body.append("            Options =\n            {\n" + "\n".join(opts) + "\n            },")
        out.append(f"        // {src}")
        out.append("        data.Events.Add(new EventSpec\n        {\n" + "\n".join(body) + "\n        });")
        out.append("")
    out += ["    }", HELPERS_COMMON.rstrip("\n"), HELPERS_WORLD.rstrip("\n"), HELPERS_EDIT.rstrip("\n"), "}", "#endif", ""]
    return "\n".join(out)


# ---- the project side -----------------------------------------------------------------------
class Exporter:
    def __init__(self, ix: ProjectIndex, drafts_dir: Path):
        self.ix = ix
        self.repo = ix.repo
        self.story = ix.assets / "Editor" / "Story"
        self.drafts_dir = drafts_dir
        self.history = drafts_dir / ".history"

    def backup(self, f: Path) -> Path | None:
        if not f.exists():
            return None
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        rel = f.relative_to(self.repo)
        dest = self.history / "project" / rel.parent / f"{rel.stem}.{stamp}{rel.suffix}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
        return dest

    @staticmethod
    def _write(f: Path, text: str, crlf: bool, bom: bool = False) -> None:
        body = text.replace("\r\n", "\n")
        if crlf:
            body = body.replace("\n", "\r\n")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(("\ufeff" if bom else "").encode("utf-8") + body.encode("utf-8"))

    def ensure_hooks(self, log: list[str]) -> None:
        for name in ("LeaderContent.cs", "WorldContent.cs"):
            f = self.story / name
            text, bom = read_keep(f)
            if f"static partial void {HOOK}(Data data);" in text and f"{HOOK}(data);" in text:
                continue
            crlf = "\r\n" in text
            nl = "\r\n" if crlf else "\n"
            decls = list(re.finditer(r"^(\s*)static partial void Add\w+\(Data data\);[^\n]*\n", text, re.M))
            if not decls:
                raise RuntimeError(f"can't find the Add... hook declarations in {name}")
            last = decls[-1]
            indent = last.group(1).lstrip("\r\n")
            insert = f"{indent}// Paths, decisions and events drafted with the B&S Writer ({name.replace('.cs', '.Writer.cs')}){nl}" \
                     f"{indent}static partial void {HOOK}(Data data);{nl}"
            text = text[:last.end()] + insert + text[last.end():]
            m = re.search(r"(private static Data Collect\(\)\s*\{.*?)(\n([ \t]*)return data;)", text, re.S)
            if not m:
                raise RuntimeError(f"can't find Collect() in {name}")
            pos = m.start(2) + 1          # just after the line break before "return data;"
            text = text[:pos] + f"{m.group(3)}{HOOK}(data);{nl}" + text[pos:]
            self.backup(f)
            f.write_bytes(("\ufeff" if bom else "").encode("utf-8") + text.encode("utf-8"))
            log.append(f"added the {HOOK} hook to Assets/Editor/Story/{name}")

    def export(self, items: list[tuple[D.Block, str]], *, overwrite_scenes: bool = False) -> dict:
        """items: checked blocks without errors, with their draft file names."""
        log: list[str] = []
        self.ensure_hooks(log)
        import edits as E
        edit_items, unchanged = [], []
        for b, src in items:
            if not b.edit:
                continue
            d = E.diff(b, self.ix)
            if d is None or d.errors:
                continue
            if d.changes:
                edit_items.append((b, src, d.changes))
            else:
                unchanged.append(b.id)
        if unchanged:
            log.append(f"no changes to export in: {', '.join(unchanged)}")
        leader_cs = generate_leader_cs(items, self.ix)
        world_cs = generate_world_cs(items, self.ix, edit_items)
        crlf = "\r\n" in read_keep(self.story / "LeaderContent.cs")[0]
        for name, text in ((LEADER_FILE, leader_cs), (WORLD_FILE, world_cs)):
            f = self.story / name
            old = f.read_bytes().decode("utf-8") if f.exists() else None
            new = text.replace("\r\n", "\n")
            if old is not None and _strip_stamp(old.replace("\r\n", "\n")) == _strip_stamp(new):
                log.append(f"Assets/Editor/Story/{name}: unchanged")
                continue
            if old is not None:
                self.backup(f)
            self._write(f, text, crlf)
            log.append(f"wrote Assets/Editor/Story/{name}")
        n_paths = sum(1 for b, _ in items if b.kind == "PATH" and not b.edit)
        n_events = sum(1 for b, _ in items if b.kind == "EVENT" and not b.edit)
        n_dec = sum(1 for b, _ in items if b.kind == "DECISION" and not b.edit)
        for b, _src, changes in edit_items:
            log.append(f"edit {b.kind.lower()} {b.id}: " + ", ".join(dict.fromkeys(c.label for c in changes)))
        # Scenes for drafted paths (an edit never touches a scene)
        scenes = self.write_path_scenes([b for b, _ in items if b.kind == "PATH" and not b.edit],
                                        overwrite=overwrite_scenes, log=log)
        return {"log": log, "paths": n_paths, "events": n_events, "decisions": n_dec, "edits": len(edit_items),
                "unchanged": unchanged, "scenes": scenes,
                "files": [str(self.story / LEADER_FILE), str(self.story / WORLD_FILE)]}

    def scene_for(self, b: D.Block) -> str:
        leader = self.ix.resolve_leader(b.get("leader")) or ""
        body = b.scene
        if not body or not body.strip():
            asset = leader.split("/")[-1]
            body = (f"<<show_portrait left {asset}>>\n<<hide_portrait right>>\n"
                    f"Dev Note: {b.get('name')}. {b.get('description')}")
        lines = [l.rstrip() for l in body.replace("\r\n", "\n").strip("\n").split("\n")]
        while lines and lines[-1].strip() in ("===", ""):
            lines.pop()
        import scene_writer as SW
        import yarn_colons
        node, _notes = yarn_colons.fix_yarn(f"title: {b.id}\n---\n" + "\n".join(lines) + "\n===", SW.speaker_test(self.ix))
        return node

    def write_path_scenes(self, blocks: list[D.Block], *, overwrite: bool, log: list[str]) -> list[dict]:
        by_file: dict[str, list[D.Block]] = {}
        out = []
        for b in blocks:
            leader = self.ix.resolve_leader(b.get("leader"))
            existing = self.ix.nodes.get(b.id)
            rel = existing["file"] if existing else self.ix.leader_yarn_file(leader)
            by_file.setdefault(rel, []).append(b)
        for rel, items in by_file.items():
            f = self.ix.dialogue / rel
            text, bom = read_keep(f) if f.exists() else ("", False)
            crlf = "\r\n" in text
            text = text.replace("\r\n", "\n")
            changed = False
            for b in items:
                node = self.scene_for(b)
                nodes = {n["title"]: n for n in split_nodes(text)}
                if b.id in nodes:
                    n = nodes[b.id]
                    lines = text.split("\n")
                    current = "\n".join(lines[n["start"]:n["end"] + 1])
                    if current.strip() == node.strip():
                        out.append({"node": b.id, "file": rel, "status": "unchanged"})
                        continue
                    if not overwrite:
                        out.append({"node": b.id, "file": rel, "status": "kept (the project's node differs; tick "
                                    "'overwrite scenes' to replace it with the draft's)"})
                        continue
                    lines[n["start"]:n["end"] + 1] = node.split("\n")
                    text = "\n".join(lines)
                    out.append({"node": b.id, "file": rel, "status": "replaced"})
                else:
                    if not text:
                        text = (f"// Scenes for {b.get('leader')}: developer notes and drafts from the B&S Writer.\n"
                                "// Node titles are path ids.\n")
                    text = text.rstrip("\n") + "\n\n" + node + "\n"
                    out.append({"node": b.id, "file": rel, "status": "added"})
                changed = True
            if changed:
                self.backup(f)
                self._write(f, text if text.endswith("\n") else text + "\n", crlf, bom)
                log.append(f"wrote Assets/Resources/Dialogue/{rel}")
                if not Path(str(f) + ".meta").exists():
                    log.append(f"  (new file: Unity imports it and makes its .meta when it next opens)")
        return out

    def apply_node(self, title: str, node_text: str) -> dict:
        """Replaces one node in its .yarn file with a draft (scene mode)."""
        nodes = split_nodes(node_text)
        if not nodes or nodes[0]["title"] != title:
            raise ValueError(f"the draft is not a node called {title}")
        n = nodes[0]
        lines = node_text.replace("\r\n", "\n").split("\n")
        new_node = "\n".join(lines[n["start"]:n["end"] + 1]).rstrip()
        if not new_node.endswith("==="):
            new_node += "\n==="
        existing = self.ix.nodes.get(title)
        if not existing:
            raise ValueError(f"{title} is not in the project yet (export its path first, or add it to a .yarn file)")
        f = self.ix.dialogue / existing["file"]
        text, bom = read_keep(f)
        crlf = "\r\n" in text
        text = text.replace("\r\n", "\n")
        cur = {x["title"]: x for x in split_nodes(text)}.get(title)
        if not cur:
            raise ValueError(f"{title} is no longer in {existing['file']}")
        flines = text.split("\n")
        flines[cur["start"]:cur["end"] + 1] = new_node.split("\n")
        backup = self.backup(f)
        self._write(f, "\n".join(flines), crlf, bom)
        return {"file": str(f), "backup": str(backup) if backup else None}


def read_keep(f: Path) -> tuple[str, bool]:
    """A text file exactly as it is on disk (no newline translation). Returns (text without BOM, had BOM)."""
    raw = f.read_bytes().decode("utf-8", errors="replace")
    return (raw[1:], True) if raw.startswith("\ufeff") else (raw, False)


def _strip_stamp(text: str) -> str:
    return re.sub(r"exported \d{4}-\d\d-\d\d \d\d:\d\d", "", text)


def compile_check(repo: Path, log=print, timeout: int = 600) -> tuple[bool, str]:
    """Builds the editor assembly with the generated files (Unity must have generated the .csproj files).
    Writes a temporary copy of Assembly-CSharp-Editor.csproj, so Unity's own files are untouched."""
    src = repo / "Assembly-CSharp-Editor.csproj"
    if not src.exists():
        return False, "Assembly-CSharp-Editor.csproj not found (open the project in Unity once to generate it)"
    if shutil.which("dotnet") is None:
        return False, "the .NET SDK (dotnet) is not installed"
    text = read_keep(src)[0]
    extra = []
    for name in (LEADER_FILE, WORLD_FILE):
        inc = f'Assets\\Editor\\Story\\{name}'
        if (repo / "Assets" / "Editor" / "Story" / name).exists() and inc not in text:
            extra.append(f'    <Compile Include="{inc}" />')
    if extra:
        text = text.replace("<ItemGroup>\n    <Compile Include=", "<ItemGroup>\n" + "\n".join(extra) + "\n    <Compile Include=", 1) \
            if "<ItemGroup>\n    <Compile Include=" in text else \
            text.replace("<ItemGroup>\r\n    <Compile Include=", "<ItemGroup>\r\n" + "\r\n".join(extra) + "\r\n    <Compile Include=", 1)
    text = text.replace("<OutputPath>Temp\\bin\\Debug\\</OutputPath>", "<OutputPath>Temp\\bnswriter\\bin\\</OutputPath>")
    tmp = repo / "BnsWriterCheck.tmp.csproj"
    tmp.write_bytes(text.encode("utf-8"))
    try:
        log("Compiling the editor scripts with the exported files (about a minute)...")
        r = subprocess.run(["dotnet", "build", tmp.name, "-nologo", "-v", "q", "-clp:ErrorsOnly",
                            "-p:BaseIntermediateOutputPath=Temp\\bnswriter\\obj\\"],
                           cwd=str(repo), capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        out = (r.stdout + r.stderr).strip()
        errors = [l for l in out.splitlines() if ": error " in l]
        if r.returncode == 0:
            return True, "compiles"
        return False, "\n".join(dict.fromkeys(errors)) or out[-3000:]
    except subprocess.TimeoutExpired:
        return False, "the compile check took too long"
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
