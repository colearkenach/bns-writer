"""The game's Yarn commands and functions (Dec 2026): what a scene can call, with each argument's kind.

Read from the game's own scripts ([YarnCommand] / [YarnFunction] methods and VNController's AddCommandHandler calls), so
a command added to the game is known here at once: the checker, the page's autocomplete and its Insert button all use
this list. The checker used to carry its own copy, which had fallen behind (set_fate, council_*, can_lead()... came out
as "unknown command", 200+ false errors over the game's scenes).

KNOWN / KNOWN_FUNCTIONS add what the scripts don't say: a group and a short help line for the Insert button, and what each
argument is (a character, a flag, one of a few words...), so it can be checked and picked from a list. They also stand in
for the scripts where those aren't loaded (the hosted page). A command that is only in the scripts gets its kinds from its
parameters' names and its help from its comment.

Kinds: slot, slot_all, portrait (character asset), iso, war, side, event, path, node, flag, counter, battle, bool, int,
number, text, choice (one of `choices`), any (free; the page suggests what other scenes use there).
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import filecache as fc

FATES = ["free", "dead", "prison", "exile"]
BATTLES = ["Assault", "Landing", "Urban", "Breakthrough", "Hold", "Raid"]


def A(name: str, kind: str = "any", *, opt: bool = False, choices: list | None = None, hint: str = "", default: str = "") -> dict:
    out = {"name": name, "kind": kind, "optional": opt}
    if choices:
        out["choices"] = choices
    if hint:
        out["hint"] = hint
    if default:
        out["default"] = default
    return out


# name -> (group, help, arguments)
KNOWN: dict[str, tuple[str, str, list]] = {
    # Story
    "set_flag": ("Story", "Remembers something happened. Later scenes, events and paths can ask for it.",
                 [A("flag", "flag"), A("value", "bool", opt=True, hint="Leave empty for true")]),
    "clear_flag": ("Story", "Takes a flag back.", [A("flag", "flag")]),
    "add_counter": ("Story", "Raises or lowers a counter (a country stat, a leader's loyalty...).",
                    [A("counter", "counter"), A("amount", "int", hint="Negative lowers it", default="1")]),
    "set_counter": ("Story", "Sets a counter to a number, whatever it was.", [A("counter", "counter"), A("value", "int")]),
    "set_fate": ("Story", "Someone is dead, in prison or in exile and can't take power any more, or is free again. It doesn't "
                 "replace them if they govern.", [A("character", "portrait"), A("fate", "choice", choices=FATES)]),
    "trigger_event": ("Story", "Fires an event after the scene.",
                      [A("event", "event"), A("show to player", "bool", opt=True, hint="true: shown even if another country owns it")]),
    # War
    "war_progress": ("War", "Moves a war towards one side.", [A("war", "war"), A("side", "side"), A("amount", "int")]),
    "end_war": ("War", "Ends a war. Side -1 is a white peace.", [A("war", "war"), A("winning side", "side")]),
    "battle": ("War", "Fights a battle; the scene goes on when it ends. Afterwards flag(\"Battle_Won\") says how it went.",
               [A("enemy", "iso"), A("type", "battle"), A("place", "any", opt=True), A("enemy strength", "number", opt=True),
                A("war", "war", opt=True)]),
    "end_game": ("War", "Ends the game: the nuclear ending, or your own title and text.",
                 [A("title", "text", opt=True), A("text", "text", opt=True)]),
    # Stage
    "show_portrait": ("Stage", "Puts a character on the stage. Their portrait lights up when they speak.",
                      [A("side", "slot"), A("character", "portrait")]),
    "hide_portrait": ("Stage", "Takes whoever is on that side off the stage.", [A("side", "slot_all")]),
    "clear_portraits": ("Stage", "Empties the stage.", []),
    "wait": ("Stage", "A pause, in seconds.", [A("seconds", "number", default="1")]),
    "fade_out": ("Stage", "Fades the stage to black.", [A("seconds", "number", opt=True)]),
    "fade_in": ("Stage", "Fades the stage back in.", [A("seconds", "number", opt=True)]),
    "play_bgm": ("Stage", "Plays music (a clip under Resources).",
                 [A("track", "any"), A("volume", "number", opt=True), A("fade seconds", "number", opt=True)]),
    "stop_bgm": ("Stage", "Stops the scene's music.", [A("fade seconds", "number", opt=True)]),
    "play_sfx": ("Stage", "Plays a sound (a clip under Resources, or a sound bank ID).", [A("sound", "any"), A("volume", "number", opt=True)]),
    "set_background": ("Stage", "Backgrounds are switched off in the game for now: this does nothing.", [A("picture", "any")]),
    "clear_background": ("Stage", "Backgrounds are switched off in the game for now: this does nothing.", []),
    # Country panels
    "introduce_bill": ("Country panels", "US: sends a Landmark Bill to Congress.", [A("bill", "any"), A("version", "any", opt=True)]),
    "ledger_bloc": ("Country panels", "Germany: a bloc's goodwill in the Ledger.", [A("bloc", "any"), A("amount", "number")]),
    "ledger_pool": ("Country panels", "Germany: thousands of people added to one of the Ledger's pools.",
                    [A("pool", "choice", choices=["Reich", "Camps", "East", "Service"]), A("thousands", "number")]),
    "sphere_card": ("Country panels", "Japan: changes a Sphere card (* is every active one).",
                    [A("country", "any", hint="An ISO, or *"),
                     A("what", "choice", choices=["rule", "consent", "unrest", "language", "names", "faith"]), A("amount", "number")]),
    "imperial_withdraw": ("Country panels", "Japan: the Emperor steps down from government.",
                          [A("prince", "choice", choices=["0", "1", "2"], hint="0 recalls the Diet, 1 Higashikuni, 2 Takamatsu")]),
    "reveal_plot": ("Country panels", "Japan: shows the officers' plot while the Ringi hides it.", []),
    "reveal_underground": ("Country panels", "Burgundy: shows the Underground's strength while the Sippenbuch hides it.", []),
    "council_motion": ("Country panels", "Italy: puts a Duce's motion to the Grand Council.", [A("motion", "any")]),
    "council_course": ("Country panels", "Italy: moves a tally of the Grand Council's Course.",
                       [A("tally", "choice", choices=["reform", "continuity", "democracy"]), A("amount", "int")]),
    "council_goodwill": ("Country panels", "Italy: a Grand Council faction's goodwill.", [A("faction", "any"), A("amount", "int")]),
    "council_resolve": ("Country panels", "Italy: the Crown's Resolve.", [A("amount", "int")]),
    "realm_region": ("Country panels", "Britain: a region's Loyalty, German units and cells.",
                     [A("region", "any"), A("loyalty", "int"), A("garrison", "int"), A("cells", "int")]),
    "diarchy_propose": ("Country panels", "Iberia: puts the next step of the Pact track to the Union Council.",
                        [A("direction", "choice", choices=["one", "separation"])]),
    "diarchy_strain": ("Country panels", "Iberia: the Diarchy's Strain.", [A("amount", "int")]),
    "diarchy_standing": ("Country panels", "Iberia: a Caudillo's Standing.",
                         [A("who", "choice", choices=["madrid", "lisbon", "head", "co"]), A("amount", "int")]),
    "land_hold": ("Country panels", "Russian warlords: a land's Hold.",
                  [A("land", "any", hint="KO, VK... or all, lowest, highest"), A("amount", "int")]),
    "land_mark": ("Country panels", "Russian warlords: puts a mark on a land, or takes it off with false.",
                  [A("land", "any", hint="KO, VK... or all, lowest, highest"), A("mark", "any"), A("on", "bool", opt=True)]),
    "kt_fleet": ("Country panels", "Kamchatka: Japan buys the Fleet, or every second ship leaves.",
                 [A("what", "choice", choices=["sell", "scatter"])]),
    # Yarn's own
    "jump": ("Scene", "Goes on in another scene.", [A("scene", "node")]),
    "stop": ("Scene", "Ends the scene here.", []),
}
BUILTIN = {"jump", "stop", "wait"}        # Yarn's own commands, not in the game's scripts

# name -> (help, arguments, returns). What a condition can ask: <<if flag("KEY")>>
KNOWN_FUNCTIONS: dict[str, tuple[str, list, str]] = {
    "flag": ("A flag is set.", [A("flag", "flag")], "bool"),
    "counter": ("A counter's value.", [A("counter", "counter")], "number"),
    "path_completed": ("A path has been done.", [A("path", "path")], "bool"),
    "event_fired": ("An event has happened.", [A("event", "event")], "bool"),
    "turn": ("The turn number (1 = January 1961).", [], "number"),
    "war_active": ("A war is being fought.", [A("war", "war")], "bool"),
    "war_ended": ("A war is over.", [A("war", "war")], "bool"),
    "at_war": ("A country is at war.", [A("country", "iso")], "bool"),
    "at_war_with": ("Two countries are at war with each other.", [A("country", "iso"), A("other country", "iso")], "bool"),
    "in_faction": ("A country is in a faction.", [A("country", "iso"), A("faction", "faction")], "bool"),
    "can_lead": ("Someone isn't dead, in prison or in exile.", [A("character", "portrait")], "bool"),
    "is_dead": ("Someone is dead.", [A("character", "portrait")], "bool"),
    "realm": ("Britain's Realm runs for the player.", [], "bool"),
    "realm_loyalty": ("Britain: a region's Loyalty, -5 to 5.", [A("region", "any")], "number"),
    "hold_in": ("Russian warlords: a land's Hold, 0 to 5 (-1: not held).", [A("land", "any")], "number"),
    "diarchy": ("Iberia's Diarchy runs for the player.", [], "bool"),
    "dice": ("A random whole number from 1 to this many.", [A("sides", "int")], "number"),
    "random_range": ("A random number between two.", [A("from", "int"), A("to", "int")], "number"),
}
# Yarn's own functions: name -> (fewest, most arguments). In YarnSpinner 2.4's standard library.
YARN_FUNCTIONS = {"visited": (1, 1), "visited_count": (1, 1), "random": (0, 0), "random_range": (2, 2), "dice": (1, 1),
                  "round": (1, 1), "round_places": (2, 2), "floor": (1, 1), "ceil": (1, 1), "inc": (1, 1), "dec": (1, 1),
                  "decimal": (1, 1), "int": (1, 1), "string": (1, 1), "number": (1, 1), "bool": (1, 1)}

_PARAM_KIND = {"iso": "iso", "enemyiso": "iso", "otheriso": "iso", "countryiso": "iso", "warid": "war", "eventid": "event",
               "pathid": "path", "character": "portrait", "charactername": "portrait", "slot": "slot", "key": "flag",
               "winningside": "side", "side": "side", "factiontag": "faction"}
_ATTR = re.compile(r'((?:^[ \t]*///[^\n]*\n)*)^[ \t]*\[Yarn(Command|Function)\(\s*"(\w+)"\s*\)\][^\n]*\n'
                   r'(?:[ \t]*(?:\[[^\n]*|//[^\n]*)?\n)*[ \t]*public\s+static\s+([\w<>\[\].]+)\s+(\w+)\s*\(([^)]*)\)', re.M)
_HANDLER = re.compile(r'AddCommandHandler(?:<[^>]*>)?\(\s*"(\w+)"\s*,\s*(?:\([^;]*?>\)\s*)?(?:\(Action\)\s*)?(\w+)\s*\)')
_FILES = fc.FileCache()


def _params(text: str, command: str = "") -> list[dict]:
    out = []
    for raw in (p.strip() for p in text.split(",")):
        if not raw:
            continue
        decl, _, default = raw.partition("=")
        bits = decl.split()
        if len(bits) < 2:
            continue
        typ, name = bits[-2], bits[-1]
        kind = {"int": "int", "float": "number", "double": "number", "bool": "bool"}.get(typ)
        if name.lower() in _PARAM_KIND and (kind in (None, "int")):
            kind = _PARAM_KIND[name.lower()]
        words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower()
        a = A(words, kind or "any", opt=bool(default.strip()))
        if a["optional"]:                                # what the game uses when it is left out, for when a later one is given
            a["fill"] = re.sub(r"(?<=\d)f$", "", default.strip()).strip('"')
        out.append(a)
    return out


def _help(comment: str, name: str) -> str:
    """The method's summary, if it is about this command (one summary in the game sits over the wrong method)."""
    text = re.sub(r"^[ \t]*///[ \t]?", "", comment, flags=re.M)
    text = re.sub(r"</?(?:summary|c|para|see)[^>]*>", "", text).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    text = " ".join(text.split())
    if name not in text:
        return ""
    return re.split(r"(?<=[.)])\s+(?=[A-Z])", text)[0][:240]


def _read_file(path: str) -> dict:
    """{"commands": {name: {...}}, "functions": {...}} of one script; {} for the ones that have none."""
    raw = Path(path).read_bytes()
    if b"YarnCommand(" not in raw and b"YarnFunction(" not in raw and b"AddCommandHandler" not in raw:
        return {}
    src = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    out = {"commands": {}, "functions": {}}
    for m in _ATTR.finditer(src):
        comment, what, name, returns, _method, params = m.groups()
        item = {"args": _params(params), "help": _help(comment, name)}
        if what == "Command":
            out["commands"][name] = item
        else:
            item["returns"] = "bool" if returns == "bool" else "text" if returns == "string" else "number"
            out["functions"][name] = item
    for name, method in _HANDLER.findall(src):
        m = re.search(r"((?:^[ \t]*///[^\n]*\n)*)^[ \t]*(?:public|private|internal)\s+[\w<>\[\].]+\s+" + method + r"\s*\(([^)]*)\)", src, re.M)
        if m:
            out["commands"].setdefault(name, {"args": _params(m.group(2)), "help": _help(m.group(1), name)})
    return out




_LAST: dict = {}


def load(assets: Path) -> dict:
    """{"commands": {name: {"name", "group", "help", "args"}}, "functions": {name: {..., "returns"}}, "from_code": bool}"""
    root = Path(assets) / "Scripts"
    if _LAST.get("root") == str(root) and time.time() - _LAST["checked"] < 5:       # a check of many scenes asks many times
        return _LAST["out"]
    files = fc.walk(root, (".cs",))
    if _LAST.get("root") == str(root) and _LAST.get("files") == files:
        _LAST["checked"] = time.time()
        return _LAST["out"]
    commands, functions = {}, {}
    for p, st in files:
        try:
            r = _FILES.get(p, st, _read_file)
        except OSError:
            continue
        commands.update(r.get("commands") or {})
        functions.update(r.get("functions") or {})
    from_code = len(commands) >= 5 and "set_flag" in commands
    out = {"commands": {}, "functions": {}, "from_code": from_code}
    names = [n for n in KNOWN if not from_code or n in commands or n in BUILTIN] + [n for n in commands if n not in KNOWN]
    for n in names:
        group, text, args = KNOWN.get(n) or ("Other", commands[n]["help"], commands[n]["args"])
        code = commands.get(n)
        if n in KNOWN and code:
            args = _merge(args, code["args"])
        out["commands"][n] = {"name": n, "group": group, "help": text, "args": args}
    fnames = [n for n in KNOWN_FUNCTIONS if not from_code or n in functions or n in YARN_FUNCTIONS] + \
        [n for n in functions if n not in KNOWN_FUNCTIONS]
    for n in fnames:
        known = KNOWN_FUNCTIONS.get(n)
        code = functions.get(n)
        text, args, returns = known or (code["help"], code["args"], code["returns"])
        if known and code:
            args = _merge(args, code["args"])
        out["functions"][n] = {"name": n, "help": text, "args": args, "returns": returns}
    _LAST.update(root=str(root), files=files, out=out, checked=time.time())
    return out


def _merge(known: list, code: list) -> list:
    """The described arguments, corrected by the script when the method has since got more, fewer or optional ones."""
    out = []
    for i, c in enumerate(code):
        out.append({**known[i], "optional": c["optional"], **({"fill": c["fill"]} if "fill" in c else {})} if i < len(known) else c)
    return out
