// Writing aids for a Yarn scene in a plain <textarea> (Dec 2026): who is speaking and whether they are a character in the
// game, who is on the stage, autocomplete, indenting keys, and the Insert panel (pick a command, fill in its variables,
// it goes on a new line). Shared by the B&S Writer and the DivSyn Writer: keep the two copies of this file identical;
// what differs between the games comes in through attach()'s options.
//
// attach(textarea, game, { host }) -> { strip, status, insertPanel, toggleInsert, insertLines, refresh, destroy }
//   game.indent       one step of indentation ('\t' or four spaces)
//   game.commands()   [{ name, group, help, args: [{ name, kind, optional, choices?, hint?, default?, fill? }] }]
//                     (default: what the form starts with; fill: what is written for one left out before one that is given)
//   game.functions()  [{ name, help, args, returns: 'bool' | 'number' | 'text' }]
//   game.items(kind, ctx)      what an argument of that kind can be: [{ value, label?, show?, detail?, badge?, cls?, icon?, rank? }]
//   game.stage(cmd, args, slots)   a command's effect on the stage; slots: Map(slot -> Set of character ids)
//   game.person(id)            { id, name, badge, cls, icon, detail, noStage? } of a character, or null (noStage: speaks without a portrait as a rule)
//   game.openSlots            a portrait slot can have any name (else it is one of items('slot'))
//   game.searchHint           the Insert panel's search box, e.g. 'Find a command, e.g. flag, music' (optional)
//   game.offStage              what it means that a speaker isn't on the stage, for the hints (optional)
//   game.resolve(label, onStage, inScene)   who a speaker label is: { person, how: 'stage' | 'name' | 'scene' | 'guess' | 'none', guesses };
//                             inScene: ids seen elsewhere in the scene, the latest first (a short name can mean one of them)
//   game.slots                 the two portrait sides, the main character's first: turns on the portrait corrections (optional), with
//     game.main()              the id of the scene's main character, who keeps their side while others take turns on the other one
//     game.matches(label, person)   whether the game would light up that person's portrait for that label
//     game.showLine(slot, person)   the command that puts them there
//     game.scene()             the scene's id, and game.skipped() / game.skip(id, on): people who speak without a portrait on purpose
//                             (a person's pic: false: they have no picture yet, so nothing is offered)
//   game.speakers(onStage)     items for the start of a line: { value: the label to write, ... }
//   game.actions(entry, tools)     extra buttons for someone picked in the cast strip: [{ label, title, run }]

const el = (tag, attrs = {}, ...children) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
        if (v === undefined || v === null || v === false) continue;
        if (k === 'class') e.className = v;
        else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
        else if (k === 'text') e.textContent = v;
        else if (k === 'value') e.value = v;
        else e.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) e.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return e;
};

// ---- reading a scene -------------------------------------------------------------------------------------------
export const splitArgs = text => (String(text).match(/"[^"]*"|\S+/g) || []).map(a => a.replace(/^"|"$/g, ''));
const width = ws => { let n = 0; for (const c of ws) n += c === '\t' ? 4 - (n % 4) : 1; return n; };
const COMMAND = /^<<\s*(\w+)\s*(.*?)\s*>>/;
const SPEAKER = /^([^:"<>#[\]{}]{1,60}?):(?:\s+(.*))?$/;

// Every line: { n (from 1), raw, indent (columns), kind: head | blank | comment | end | cmd | option | say | text, ... }.
// Text without a --- line (a path's own scene box) is all body.
export function parseLines(text) {
    const lines = String(text).replace(/\r\n/g, '\n').split('\n');
    let body = !lines.some(l => l.trim() === '---');
    return lines.map((raw, i) => {
        const s = raw.replace(/(\s+#[\w:.\-]+)+\s*$/, '').trim();
        const l = { n: i + 1, raw, indent: width(raw.match(/^\s*/)[0]), s };
        if (!body) { l.kind = s === '---' ? (body = true, 'head') : s ? 'head' : 'blank'; return l; }
        if (!s) l.kind = 'blank';
        else if (s.startsWith('//')) l.kind = 'comment';
        else if (s.startsWith('===')) { l.kind = 'end'; body = false; }
        else if (s.startsWith('<<')) {
            const m = s.match(COMMAND);
            Object.assign(l, { kind: 'cmd', cmd: m ? m[1] : '', rest: m ? m[2] : '', args: m ? splitArgs(m[2]) : [] });
        } else if (s.startsWith('->')) {
            l.kind = 'option';
            l.text = s.slice(2).replace(/<<.*$/, '').trim();
        } else {
            const m = s.match(SPEAKER);
            if (m) Object.assign(l, { kind: 'say', speaker: m[1].trim(), text: m[2] || '' });
            else Object.assign(l, { kind: 'text', text: s });
        }
        return l;
    });
}

// Goes through the scene with who may be on the stage: Map(slot -> Set of character ids, with NOBODY when the slot may be
// empty). Each option and each branch of an if starts from the stage as it was before the menu or the if; after them, whoever
// any of them left there counts, except a branch that left the scene (jump, stop). visit(line, stage) may change the stage.
const NOBODY = '';
const inSlot = (stage, slot) => { const v = stage.get(slot); return v && v.size ? v : new Set([NOBODY]); };
function walkStage(lines, visit) {
    const copy = m => Object.assign(new Map([...m].map(([k, v]) => [k, new Set(v)])), { gone: m.gone });
    const join = maps => {
        const open = maps.filter(m => !m.gone), from = open.length ? open : maps;
        const out = new Map();
        for (const k of new Set(from.flatMap(m => [...m.keys()]))) out.set(k, new Set(from.flatMap(m => [...inSlot(m, k)])));
        out.gone = !open.length;
        return out;
    };
    let cur = new Map();
    const stack = [];
    const closeOptions = indent => {
        while (stack.length && stack[stack.length - 1].option && stack[stack.length - 1].indent >= indent) {
            const f = stack.pop();
            cur = join([...f.ends, cur]);
        }
    };
    return lines.map(l => {
        if (l.kind === 'option') {
            closeOptions(l.indent + 1);
            const f = stack[stack.length - 1];
            if (f?.option && f.indent === l.indent) { f.ends.push(cur); cur = copy(f.start); }
            else stack.push({ option: true, indent: l.indent, start: copy(cur), ends: [] });
        } else if (['cmd', 'say', 'text', 'end'].includes(l.kind)) {
            closeOptions(l.indent);
            const f = stack[stack.length - 1];
            if (l.cmd === 'if') stack.push({ start: copy(cur), ends: [], all: false });
            else if ((l.cmd === 'elseif' || l.cmd === 'else') && f && !f.option) { f.ends.push(cur); cur = copy(f.start); f.all = f.all || l.cmd === 'else'; }
            else if (l.cmd === 'endif' && f && !f.option) { stack.pop(); cur = join([...f.ends, cur, ...(f.all ? [] : [f.start])]); }
            else if (l.cmd === 'jump' || l.cmd === 'stop') cur.gone = true;
            else if (l.kind === 'cmd' || l.kind === 'say') visit(l, cur);
        }
        return copy(cur);
    });
}
// Who may be on the stage at each line: an array of Map(slot -> Set of character ids); its .maybe: the slots that may be empty.
export function stageByLine(lines, onCommand) {
    return walkStage(lines, (l, cur) => { if (l.kind === 'cmd') onCommand(l.cmd, l.args, cur); }).map(m => {
        const out = new Map([...m].map(([k, v]) => [k, new Set([...v].filter(x => x !== NOBODY))]).filter(([, v]) => v.size));
        out.maybe = new Set([...m].filter(([, v]) => v.size > 1 && v.has(NOBODY)).map(([k]) => k));
        return out;
    });
}
export const onStageOf = slots => [...new Set([...slots.values()].flatMap(s => [...s]))];

const devNote = l => l.kind === 'say' && /^dev\s*note$/i.test(l.speaker);
// Who speaks on each line: game.resolve()'s answer per line (null when nobody speaks). A short name means whoever it fits on
// the stage, else elsewhere in the scene, the latest first: "Kennedy:" stays John F. Kennedy after someone took his place.
// picks: Map(label in lower case -> id), what the writer said a label means.
export function speakersOf(lines, stages, game, picks = new Map()) {
    const all = [...new Set(stages.flatMap(onStageOf))], recent = [];
    const seen = id => { const i = recent.indexOf(id); if (i >= 0) recent.splice(i, 1); recent.unshift(id); };
    let before = [];
    return lines.map((l, i) => {
        const here = onStageOf(stages[i]);
        for (const id of here) if (!before.includes(id)) seen(id);
        before = here;
        if (l.kind !== 'say' || devNote(l)) return null;
        let r = game.resolve(l.speaker, here, [...new Set([...recent, ...all, game.main?.()].filter(Boolean))]);
        const id = r.how !== 'stage' && r.how !== 'name' && picks.get(l.speaker.toLowerCase()), pick = id && game.person(id);
        if (pick) r = { person: pick, how: 'scene' };
        if (r.person && r.how !== 'guess') seen(r.person.id);
        return r;
    });
}

// The portrait changes a scene still needs, in order. Someone with a picture who speaks without being on the stage goes back to
// the side they had, else to a free side, else in place of whoever isn't the main character. Every change counts for the lines
// after it: when the Aide takes Kennedy's side, Kennedy's next line needs one too.
// [{ line, person, slot, out: who they replace, back: they were there before, maybe: it depends on the choices before,
//    then: only needed after the changes above, guess: their label could mean someone else, options }]
export function portraitPlan(lines, stages, who, game, { sides = new Map() } = {}) {
    if (!game.slots) return [];
    const [first, second] = game.slots, skipped = new Set(game.skipped?.() || []);
    const shown = p => p && !p.noStage && p.pic !== false;
    const means = new Map();         // a label that fits several people: the one assumed, for the whole scene
    const speaker = i => {
        const r = who[i], label = lines[i].speaker?.toLowerCase();
        if (!r) return null;
        if (r.person && r.how !== 'guess') return { person: r.person };
        if (!means.has(label)) means.set(label, (r.guesses || []).filter(g => shown(g) && game.matches(lines[i].speaker, g)));
        const options = means.get(label);
        return options.length ? { person: options[0], options, guess: options.length > 1 } : null;
    };
    const speaking = lines.map((l, i) => l.kind === 'say' ? speaker(i) : null);
    const there = new Set([...stages.flatMap(onStageOf), ...speaking.filter(Boolean).map(s => s.person.id)]);
    const lead = game.main?.();
    const opening = stages.find(m => m.get(first)?.size)?.get(first);
    const main = lead && there.has(lead) ? lead : opening ? [...opening][0] : speaking.find(s => s && shown(s.person))?.person.id;
    const last = new Map();          // the side each person had last
    const only = (cur, slot, id) => { const v = inSlot(cur, slot); return v.size === 1 && v.has(id); };
    const place = (id, cur) => {
        const free = [second, first].filter(s => only(cur, s, NOBODY));
        const held = s => id !== main && inSlot(cur, s).has(main);
        if (sides.has(id)) return sides.get(id);
        const now = game.slots.find(s => inSlot(cur, s).has(id));
        if (now) return now;
        const had = last.get(id) || (id === main ? first : null);
        if (had && only(cur, had, NOBODY)) return had;
        if (id === main && free.length) return free[0];
        if (had && !held(had)) return had;
        return free[0] || (held(second) ? first : second);
    };
    const plan = [];
    walkStage(lines, (l, cur) => {
        if (l.kind === 'cmd') game.stage(l.cmd, l.args, cur);
        else {
            const s = speaking[l.n - 1];
            if (s && !cur.gone && shown(s.person) && !skipped.has(s.person.id) && !game.slots.some(x => only(cur, x, s.person.id))) {
                const id = s.person.id, slot = place(id, cur), now = stages[l.n - 1];
                const out = [...inSlot(cur, slot)].filter(x => x !== id && x !== NOBODY);
                plan.push({ line: l.n, person: s.person, slot, out, back: last.get(id) === slot, options: s.options || null, guess: !!s.guess,
                    maybe: game.slots.some(x => inSlot(cur, x).has(id)),
                    then: game.slots.some(x => now.get(x)?.size === 1 && now.get(x).has(id) && !now.maybe.has(x)) });
                for (const x of game.slots) if (x !== slot && inSlot(cur, x).has(id)) cur.set(x, new Set([...inSlot(cur, x)].map(v => v === id ? NOBODY : v)));
                cur.set(slot, new Set([id]));
            }
        }
        for (const x of game.slots) for (const id of inSlot(cur, x)) if (id !== NOBODY && only(cur, x, id)) last.set(id, x);
    });
    return plan;
}

// All of it for a scene's text: { lines, stages, who, cast, plan }
export function readScene(text, game, { picks, sides } = {}) {
    const lines = parseLines(text);
    const stages = stageByLine(lines, (c, a, slots) => game.stage(c, a, slots));
    const who = speakersOf(lines, stages, game, picks);
    return { lines, stages, who, cast: castOf(lines, stages, game, who), plan: portraitPlan(lines, stages, who, game, { sides }) };
}

// Everyone who speaks or stands on the stage, in order: [{ key, label(s), person, how, lines, first, offStage, guesses }]
export function castOf(lines, stages, game, who = speakersOf(lines, stages, game)) {
    const cast = new Map();
    const add = (key, more) => {
        if (!cast.has(key)) cast.set(key, { key, labels: new Set(), person: null, how: 'none', lines: 0, first: 0, offStage: 0, offLine: 0, guesses: [], ...more });
        return cast.get(key);
    };
    lines.forEach((l, i) => {
        const here = onStageOf(stages[i]);
        for (const id of here) {
            const p = game.person(id);
            if (p) { const c = add('p:' + p.id, { person: p }); c.staged = true; c.first = c.first || l.n; }
        }
        const r = who[i];
        if (!r) return;
        const sure = r.person && r.how !== 'guess';
        const c = add(sure ? 'p:' + r.person.id : 'l:' + l.speaker.toLowerCase(), sure ? { person: r.person } : {});
        if (!sure) { c.guesses = (r.guesses || []).slice(0, 2); c.known = r.known; }
        c.labels.add(l.speaker);
        c.lines++;
        c.first = c.first || l.n;
        if (sure && r.how !== 'stage' && !r.person.noStage) { c.offStage++; c.offLine = c.offLine || l.n; }
    });
    return [...cast.values()].sort((a, b) => a.first - b.first);
}

// ---- changing the text (kept in the browser's undo) --------------------------------------------------------------
export function replaceRange(ta, from, to, text) {
    ta.focus();
    ta.setSelectionRange(from, to);
    let ok = false;
    try { ok = text === '' ? (from === to || document.execCommand('delete')) : document.execCommand('insertText', false, text); } catch { ok = false; }
    if (!ok) {
        ta.setRangeText(text, from, to, 'end');
        ta.dispatchEvent(new Event('input', { bubbles: true }));
    }
}
const lineAt = (ta, pos = ta.selectionStart) => {
    const v = ta.value;
    const start = v.lastIndexOf('\n', pos - 1) + 1;
    const nl = v.indexOf('\n', pos);
    const end = nl < 0 ? v.length : nl;
    return { start, end, text: v.slice(start, end), n: v.slice(0, start).split('\n').length };
};

// Where a new line goes when the cursor is at `pos`: after the cursor's line (or over it when it is blank), as deep as
// that line, one step deeper under an option or an if. Outside the scene's body: at the body's end.
export function insertPoint(text, pos, indent, { option = false } = {}) {
    const lines = parseLines(text);
    const starts = [0];
    for (const l of lines) starts.push(starts[starts.length - 1] + l.raw.length + 1);
    let i = lines.length - 1;
    while (i > 0 && starts[i] > pos) i--;
    const inBody = l => l.kind !== 'head' && l.kind !== 'end';
    const bodyLines = lines.filter(inBody);
    const firstBody = lines.findIndex((l, k) => k > 0 && lines[k - 1].s === '---');
    const outside = !inBody(lines[i]) || (firstBody > 0 && i < firstBody);
    if (outside) {
        const end = lines.findIndex(l => l.kind === 'end');
        if (lines[i].s === '---' && firstBody > 0) return { at: starts[i] + lines[i].raw.length, to: starts[i] + lines[i].raw.length, lead: '\n', tail: '', ws: '' };
        if (end >= 0) return { at: starts[end], to: starts[end], lead: '', tail: '\n', ws: '' };
        if (!bodyLines.length) return { at: text.length, to: text.length, lead: text && !text.endsWith('\n') ? '\n' : '', tail: '', ws: '' };
        i = lines.indexOf(bodyLines[bodyLines.length - 1]);
    }
    const wsOf = l => l.raw.match(/^\s*/)[0];
    let ref = lines[i];
    if (option) {
        // A new option goes after the whole option the cursor is in, next to it.
        let k = i;
        while (k >= 0 && !(lines[k].kind === 'option' && lines[k].indent <= (lines[i].kind === 'blank' ? Infinity : lines[i].indent))) {
            if (lines[k].kind !== 'blank' && lines[k].indent === 0 && lines[k].kind !== 'option') { k = -1; break; }
            k--;
        }
        if (k >= 0) {
            const at = lines[k].indent;
            let last = k;
            for (let j = k + 1; j < lines.length && inBody(lines[j]) && (lines[j].kind === 'blank' || lines[j].indent > at); j++) if (lines[j].kind !== 'blank') last = j;
            const e = starts[last] + lines[last].raw.length;
            return { at: e, to: e, lead: '\n', tail: '', ws: wsOf(lines[k]) };
        }
    }
    if (ref.kind === 'blank') {
        let ws = ref.raw;
        if (!ws) {
            let k = i - 1;
            while (k >= 0 && lines[k].kind === 'blank') k--;
            if (k >= 0 && inBody(lines[k])) ws = wsOf(lines[k]) + (opens(lines[k]) ? indent : '');
        }
        return { at: starts[i], to: starts[i] + ref.raw.length, lead: '', tail: '', ws };
    }
    const e = starts[i] + ref.raw.length;
    return { at: e, to: e, lead: '\n', tail: '', ws: wsOf(ref) + (opens(ref) ? indent : '') };
}
const opens = l => l.kind === 'option' || ['if', 'elseif', 'else'].includes(l.cmd);

// ---- the look (each writer's own colours, with these as fallbacks) ----------------------------------------------
const CSS = `
.yt { --yt-bg: var(--yw-field, var(--bg, #17171a)); --yt-panel: var(--panel, #1f1f23); --yt-panel2: var(--panel2, #2a2a30); --yt-line: var(--yw-border, var(--line, #3a3a42));
  --yt-text: var(--yw-fg, var(--text, #e6e4df)); --yt-sub: var(--yw-muted, var(--sub, #a3a09a)); --yt-accent: var(--yw-accent, var(--accent2, #d9a441)); --yt-warn: var(--yw-warning, var(--warn, #d9a441)); }
.yt-strip { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.yt-strip:empty { display: none; }
.yt-chip { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; background: var(--yt-panel); color: var(--yt-text); border: 1px solid var(--yt-line); border-radius: 8px; padding: 3px 8px 3px 4px; font: inherit; font-size: 13px; cursor: pointer; text-align: left; }
.yt-chip:hover { border-color: var(--yt-sub); }
.yt-chip.on { border-color: var(--yt-accent); background: var(--yt-panel2); }
.yt-chip.here { box-shadow: inset 0 -2px 0 var(--yt-accent); }
.yt-chip img, .yt-chip .noimg { width: 24px; height: 32px; object-fit: cover; object-position: top; border-radius: 3px; flex: none; background: var(--yt-panel2); }
.yt-chip .noimg { display: inline-grid; place-items: center; color: var(--yt-sub); font-size: 13px; border: 1px dashed var(--yt-line); }
.yt-chip .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.yt-chip .ct { color: var(--yt-sub); font-size: 12px; white-space: nowrap; }
.yt-chip .ct.warn { color: var(--yt-warn); }
.yt-badge { font-size: 10.5px; line-height: 1.5; padding: 0 6px; border-radius: 999px; border: 1px solid var(--yt-line); color: var(--yt-sub); white-space: nowrap; flex: none; }
.yt-badge.leader { color: #f0b9ab; border-color: #7a4437; background: #3a221d; }
.yt-badge.other { color: #a9c9ea; border-color: #3c566f; background: #1c2833; }
.yt-badge.none { color: var(--yt-sub); border-style: dashed; }
.yt-acts { flex-basis: 100%; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 13px; color: var(--yt-sub); }
.yt-btn { background: var(--yt-panel2); color: var(--yt-text); border: 1px solid var(--yt-line); border-radius: 6px; padding: 4px 9px; cursor: pointer; font: inherit; font-size: 12.5px; }
.yt-btn:hover:not(:disabled) { border-color: var(--yt-sub); }
.yt-btn:disabled { opacity: .45; cursor: default; }
.yt-btn.primary { background: var(--accent, var(--yt-accent)); border-color: transparent; color: var(--yt-onaccent, #fff); font-weight: 600; }
.yt-status { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; font-size: 12.5px; color: var(--yt-sub); min-height: 20px; }
.yt-status b { color: var(--yt-text); font-weight: 600; }
.yt-status .sp { flex: 1; }
.yt-foot { display: flex; flex-direction: column; gap: 6px; flex: none; }
.yt-slot { display: inline-flex; align-items: center; gap: 5px; border: 1px solid var(--yt-line); border-radius: 6px; padding: 1px 7px 1px 5px; max-width: 220px; }
.yt-slot i { font-style: normal; font-size: 11px; }
.yt-slot .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--yt-text); }
.yt-slot.empty .nm { color: var(--yt-sub); }
.yt-slot.speaks { border-color: var(--yt-accent); }
.yt-slot img, .yt-fix img { width: 18px; height: 24px; object-fit: cover; object-position: top; border-radius: 2px; flex: none; }
.yt-status .off { color: var(--yt-warn); }
.yt-btn.want { border-color: var(--yt-accent); color: var(--yt-text); }
.yt-fixes { background: var(--yt-panel); border: 1px solid var(--yt-line); border-radius: 8px; padding: 8px 10px; display: flex; flex-direction: column; gap: 5px; max-height: 30vh; overflow-y: auto; font-size: 13px; color: var(--yt-sub); }
.yt-fixes .hd { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.yt-fixes .hd b { color: var(--yt-text); }
.yt-fixes .sp { flex: 1; }
.yt-fix { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; border-top: 1px solid var(--yt-line); padding-top: 5px; }
.yt-fix b { color: var(--yt-text); }
.yt-stage { display: inline-flex; gap: 6px; flex-wrap: wrap; }
.yt .yt-fix select { width: auto; max-width: 100%; margin: 0; flex: none; background: var(--yt-bg); color: var(--yt-text); border: 1px solid var(--yt-line); border-radius: 6px; padding: 3px 6px; font: inherit; font-size: 12.5px; }
.yt-fix .go { background: none; border: 0; padding: 2px 0; color: var(--yt-sub); font: inherit; font-size: 12.5px; cursor: pointer; text-decoration: underline; min-width: 52px; text-align: left; }
.yt-pop { position: fixed; z-index: 100001; background: var(--panel, #1f1f23); color: var(--yt-text); border: 1px solid var(--yt-line); border-radius: 7px; box-shadow: 0 8px 28px rgba(0,0,0,.5); max-height: 264px; width: max-content; max-width: min(520px, calc(100vw - 16px)); min-width: 220px; overflow-y: auto; font-size: 13px; }
.yt-it { display: flex; gap: 8px; align-items: center; padding: 4px 9px; cursor: pointer; min-height: 28px; }
.yt-it.on { background: var(--yt-panel2); box-shadow: inset 2px 0 0 var(--yt-accent); }
.yt-it img { width: 18px; height: 24px; object-fit: cover; object-position: top; border-radius: 2px; flex: none; }
.yt-it .v { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.yt-it .d { color: var(--yt-sub); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex: 1; min-width: 40px; }
.yt-tip { padding: 5px 9px; color: var(--yt-sub); font-size: 12px; border-top: 1px solid var(--yt-line); position: sticky; bottom: 0; background: var(--panel, #1f1f23); }
.yt-insert { background: var(--yt-panel); border: 1px solid var(--yt-line); border-radius: 8px; padding: 10px; display: flex; flex-direction: column; gap: 9px; max-height: 46vh; overflow-y: auto; flex: none; }
.yt-insert .hd { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.yt-insert input, .yt-insert select { background: var(--yt-bg); color: var(--yt-text); border: 1px solid var(--yt-line); border-radius: 6px; padding: 6px 8px; font: inherit; font-size: 13.5px; width: 100%; min-width: 0; box-sizing: border-box; }
.yt-insert .hd input { flex: 1; min-width: 160px; width: auto; }
.yt-insert .gr { font-size: 11.5px; color: var(--yt-sub); text-transform: uppercase; letter-spacing: .05em; margin-bottom: 4px; }
.yt-cmds { display: flex; flex-wrap: wrap; gap: 5px; }
.yt-cmds .yt-btn { font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px; }
.yt-cmds .yt-btn.word { font-family: inherit; font-size: 12.5px; }
.yt-fields { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 8px 12px; align-items: start; }
.yt-fields label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--yt-sub); min-width: 0; }
.yt-fields label.wide { grid-column: 1 / -1; }
.yt-fields .hint { font-size: 11.5px; line-height: 1.35; min-height: 0; }
.yt-out { font-family: "Cascadia Mono", Consolas, monospace; font-size: 12.5px; background: var(--yt-bg); border: 1px solid var(--yt-line); border-radius: 6px; padding: 6px 9px; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--yt-text); margin: 0; }
.yt-help { font-size: 13px; color: var(--yt-sub); line-height: 1.4; }
`;
function addCss() {
    if (!document.getElementById('yt-css')) document.head.append(el('style', { id: 'yt-css', text: CSS }));
}
const badge = p => p?.badge ? el('span', { class: 'yt-badge ' + (p.cls || ''), text: p.badge }) : null;

// ---- a list under the cursor or a field ---------------------------------------------------------------------------
function rankItems(items, typed, limit = 60) {
    const q = typed.trim().toLowerCase();
    const words = q.split(/[\s_]+/).filter(Boolean);
    const out = [];
    for (const it of items) {
        const v = it.value.toLowerCase(), l = (it.label || '').toLowerCase();
        let r;
        if (!q) r = 3;
        else if (v === q || l === q) r = 0;
        else if (v.startsWith(q) || l.startsWith(q)) r = 1;
        else if (words.every(w => v.split(/[\s_.\-/]+/).some(x => x.startsWith(w)) || l.split(/[\s\-]+/).some(x => x.startsWith(w)))) r = 2;
        else if (q.length > 1 && words.every(w => v.includes(w) || l.includes(w) || (it.detail || '').toLowerCase().includes(w))) r = 4;
        else continue;
        out.push([r * 10 + (it.rank ?? 5), out.length, it]);
    }
    return out.sort((a, b) => a[0] - b[0] || a[1] - b[1]).slice(0, limit).map(x => x[2]);
}

class Popup {
    constructor(host) { this.host = host; this.box = null; this.items = []; this.active = -1; }
    get open() { return !!this.box; }
    show(items, active, place, onPick, tip) {
        this.close();
        this.items = items; this.active = active; this.onPick = onPick;
        this.rows = items.map((it, i) => el('div', { class: 'yt-it', role: 'option', onmousedown: e => { e.preventDefault(); this.pick(i); } },
            it.icon ? el('img', { src: it.icon, alt: '', loading: 'lazy', onerror: e => { e.target.style.visibility = 'hidden'; } }) : null, el('span', { class: 'v', text: it.show || it.value }),
            el('span', { class: 'd', text: [it.show ? '' : it.label && it.label !== it.value ? it.label : '', it.detail].filter(Boolean).join(' · ') }), badge(it)));
        this.box = el('div', { class: 'yt yt-pop', role: 'listbox' }, this.rows, tip ? el('div', { class: 'yt-tip', text: tip }) : null);
        this.host.append(this.box);
        const h = this.box.offsetHeight, w = this.box.offsetWidth;
        const below = place.bottom + 4 + h <= innerHeight || place.top - 4 - h < 0;
        this.box.style.left = `${Math.max(8, Math.min(place.left, innerWidth - w - 8))}px`;
        this.box.style.top = `${below ? Math.min(place.bottom + 4, Math.max(8, innerHeight - h - 8)) : place.top - 4 - h}px`;
        this.mark();
    }
    mark() {
        this.rows.forEach((r, i) => r.classList.toggle('on', i === this.active));
        this.rows[this.active]?.scrollIntoView({ block: 'nearest' });
    }
    move(d) { this.active = this.active < 0 ? (d > 0 ? 0 : this.items.length - 1) : (this.active + d + this.items.length) % this.items.length; this.mark(); }
    pick(i = this.active) { const it = this.items[i], f = this.onPick; this.close(); if (it) f(it); }
    close() { this.box?.remove(); this.box = null; }
}

// The cursor's place on the screen: the text up to it laid out again in a hidden copy of the textarea.
function caretRect(ta, pos) {
    const cs = getComputedStyle(ta);
    const m = el('div');
    for (const p of ['boxSizing', 'width', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth',
        'borderStyle', 'fontFamily', 'fontSize', 'fontWeight', 'fontStyle', 'letterSpacing', 'lineHeight', 'tabSize', 'textIndent', 'whiteSpace', 'overflowWrap', 'wordBreak']) m.style[p] = cs[p];
    Object.assign(m.style, { position: 'absolute', visibility: 'hidden', top: '0', left: '-9999px', height: 'auto', overflow: 'hidden', width: `${ta.clientWidth + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth)}px`, boxSizing: 'border-box' });
    m.textContent = ta.value.slice(0, pos);
    const mark = el('span', { text: '\u200b' });
    m.append(mark);
    document.body.append(m);
    const r = ta.getBoundingClientRect(), lh = parseFloat(cs.lineHeight) || 20;
    const top = r.top + mark.offsetTop - ta.scrollTop + parseFloat(cs.borderTopWidth);
    const left = r.left + mark.offsetLeft - ta.scrollLeft + parseFloat(cs.borderLeftWidth);
    m.remove();
    return { left, top, bottom: top + lh };
}

// ---- the aids themselves ------------------------------------------------------------------------------------------
export function attach(ta, game, { host = document.body, onInsertToggle = null } = {}) {
    addCss();
    const pop = new Popup(host);
    const strip = el('div', { class: 'yt yt-strip' });
    const status = el('div', { class: 'yt-status', 'aria-live': 'off' });
    const fixes = el('div', { class: 'yt-fixes', style: 'display:none' });
    const foot = el('div', { class: 'yt yt-foot' }, status, fixes);
    const insertPanel = el('div', { class: 'yt yt-insert', style: 'display:none' });
    const off = [];
    const on = (t, ev, f, o) => { t.addEventListener(ev, f, o); off.push(() => t.removeEventListener(ev, f, o)); };
    const quote = v => /[\s"]/.test(v) || v === '' ? `"${v.replace(/"/g, '')}"` : v;
    let S = { lines: [], stages: [], who: [], cast: [], plan: [] };
    const told = { scene: null, picks: new Map(), sides: new Map() };         // who a label means and which side, as chosen in this scene
    let fixesOpen = false;
    let picked = null, released = false, busy = false;

    function read() {
        const scene = game.scene?.() ?? null;
        if (told.scene !== scene) { Object.assign(told, { scene, picks: new Map(), sides: new Map() }); fixesOpen = false; }
        S = readScene(ta.value, game, told);
    }
    const caretLine = () => S.lines[lineAt(ta).n - 1];

    // ---- cast strip and status line
    function drawStrip() {
        if (picked && !S.cast.some(c => c.key === picked)) picked = null;
        const now = caretLine();
        strip.replaceChildren(...S.cast.map(c => {
            const p = c.person;
            const label = p ? p.name : [...c.labels][0];
            const speaking = now?.kind === 'say' && c.labels.has(now.speaker);
            const why = !p ? (c.guesses.length ? `Not the exact name of anyone in the game. Did you mean ${c.guesses.map(g => g.name).join(' or ')}?` : c.known ? 'Used in other scenes, but there is no character with this name in the game' : 'Not a character in the game: only a name on the text box')
                : c.offStage ? `Speaks without being on the stage (first on line ${c.offLine})${game.offStage ? ', ' + game.offStage : ''}` : p.detail || '';
            return el('button', { type: 'button', class: 'yt-chip' + (c.key === picked ? ' on' : '') + (speaking ? ' here' : ''), title: why, onclick: () => { picked = picked === c.key ? null : c.key; drawStrip(); } },
                p?.icon ? el('img', { src: p.icon, alt: '', loading: 'lazy', onerror: e => { e.target.style.visibility = 'hidden'; } }) : el('span', { class: 'noimg', text: p ? '·' : '?' }),
                el('span', { class: 'nm', text: label }), p ? badge(p) : el('span', { class: 'yt-badge none', text: c.guesses.length ? `${c.guesses[0].name}?` : 'not in the game' }),
                el('span', { class: 'ct' + (p && c.offStage ? ' warn' : ''), text: !c.lines ? 'silent' : `${c.lines} line${c.lines === 1 ? '' : 's'}${p && c.offStage ? ', not on stage' : ''}` }));
        }));
        const c = S.cast.find(x => x.key === picked);
        if (c && !ta.readOnly) {
            const say = game.speakers([]).find(i => i.id && i.id === c.person?.id)?.value || (c.person ? c.person.name : [...c.labels][0]);
            const btn = (label, title, run) => el('button', { type: 'button', class: 'yt-btn', title, onclick: run, text: label });
            strip.append(el('div', { class: 'yt-acts' }, c.person ? el('span', { text: c.person.detail || c.person.id }) : null,
                btn('Write a line', 'A new line of theirs after the cursor', () => insertLines([`${say}: `])),
                c.first ? btn('First line', 'Go to where they first appear', () => goTo(c.labels.size ? S.lines.find(l => l.kind === 'say' && c.labels.has(l.speaker)).n : c.first)) : null,
                ...c.guesses.map(g => btn(`Use ${g.name}`, `Rename "${[...c.labels][0]}" to the game's ${g.name} on every line`, () => renameSpeaker([...c.labels][0], g.name))),
                ...(game.actions ? game.actions(c, { insertLines, insertAbove, S, line: caretLine() }) : []).map(a => btn(a.label, a.title, a.run))));
        }
    }
    function describe(l) {
        if (!l) return [];
        const st = S.stages[l.n - 1];
        if (l.kind === 'say') {
            if (/^dev\s*note$/i.test(l.speaker)) return [el('span', {}, el('b', { text: 'Dev note' }), ' (still to be written)')];
            const r = S.who[l.n - 1], f = S.plan.find(x => x.line === l.n && !x.then);
            if (f && !ta.readOnly) {
                const out = [...(st.get(f.slot) || [])].filter(x => x !== f.person.id);          // there now, without the changes above it
                return [el('span', {}, el('b', { text: f.person.name + (f.guess ? '?' : '') }), ' speaks'), badge(f.person), el('span', { class: 'off', text: f.maybe ? 'on stage only after some of the choices' : 'not on stage' }),
                    el('button', { type: 'button', class: 'yt-btn want', title: `${game.showLine(f.slot, f.person)} above this line (Ctrl+.)`, onclick: () => addFix(f), text: `Put on the ${f.slot}${out.length ? `, in place of ${names(out)}` : ''}` }),
                    el('button', { type: 'button', class: 'yt-btn', title: 'Put them on the other side instead', onclick: () => addFix(f, game.slots.find(s => s !== f.slot)), text: `Or ${game.slots.find(s => s !== f.slot)}` }),
                    f.guess && !fixesOpen ? el('button', { type: 'button', class: 'yt-btn', title: `\u201c${l.speaker}\u201d could be ${f.options.map(p => p.name).join(', ')}`, onclick: () => openFixes(true), text: 'Someone else?' }) : null];
            }
            if (r.person && r.how !== 'guess') {
                const slot = [...st].find(([, v]) => v.has(r.person.id))?.[0];
                if (!slot && game.slots && (game.skipped?.() || []).includes(r.person.id)) {
                    return [el('span', {}, el('b', { text: r.person.name }), ' speaks'), badge(r.person), el('span', { text: 'without a portrait, as you chose' }),
                        ta.readOnly ? null : el('button', { type: 'button', class: 'yt-btn', onclick: () => { game.skip(r.person.id, false); refresh(); }, text: 'Offer it again' })];
                }
                return [el('span', {}, el('b', { text: r.person.name }), ' speaks'), badge(r.person), el('span', { text: r.person.detail || '' }),
                    el('span', { text: slot ? `on stage (${slot})` : r.person.noStage ? '' : r.person.pic === false ? 'not on stage (no picture of them yet)' : `not on stage${game.offStage ? ', ' + game.offStage : ''}` })];
            }
            return [el('span', {}, el('b', { text: l.speaker }), ' speaks'), el('span', { class: 'yt-badge none', text: 'not in the game' }),
                el('span', { text: r.guesses?.length ? `did you mean ${r.guesses.slice(0, 2).map(g => g.name).join(' or ')}?` : r.known ? 'used in other scenes' : 'a minor part: only a name on the text box' })];
        }
        if (l.kind === 'cmd') {
            const c = game.commands().find(x => x.name === l.cmd);
            return [el('b', { text: l.cmd || 'unfinished command' }), el('span', { text: c ? c.help : l.cmd && !FLOW.includes(l.cmd) ? 'not one of the game\u2019s commands' : '' }),
                c?.args.length && !ta.readOnly ? el('button', { type: 'button', class: 'yt-btn', onclick: () => openCommand(c, l), text: 'Change\u2026' }) : null];
        }
        return [el('b', { text: { option: 'Option', text: 'Narration', comment: 'Comment (not in the game)', head: 'Header', end: 'End of the scene' }[l.kind] || '' })];
    }
    function drawStatus() {
        const l = caretLine();
        const st = l ? S.stages[l.n - 1] : null;
        const stage = st ? [...st].filter(([, v]) => v.size).map(([slot, v]) => `${slot}: ${names(v)}`) : [];
        const speaker = l && S.who[l.n - 1]?.person?.id;
        status.replaceChildren(l ? el('span', { text: `Line ${l.n}` }) : '', ...describe(l).filter(Boolean), el('span', { class: 'sp' }),
            ...(game.slots ? (l && l.kind !== 'head' ? [el('span', { class: 'yt-stage' }, game.slots.map(s => {
                const v = st.get(s), p = v?.size === 1 ? game.person([...v][0]) : null;
                return el('span', { class: 'yt-slot' + (v ? '' : ' empty') + (speaker && v?.has(speaker) ? ' speaks' : ''), title: `The ${s} portrait at this line` }, el('i', { text: s }),
                    p?.icon ? el('img', { src: p.icon, alt: '', onerror: e => { e.target.style.display = 'none'; } }) : null, el('span', { class: 'nm', text: v ? names(v) + (st.maybe.has(s) ? ', or nobody' : '') : 'nobody' }));
            }))] : []) : [el('span', { text: stage.length ? `Stage \u2014 ${stage.join(', ')}` : l && l.kind !== 'head' ? 'Stage empty' : '' })]),
            S.plan.length && !ta.readOnly ? el('button', { type: 'button', class: 'yt-btn' + (fixesOpen ? '' : ' want'), title: 'People who speak while their portrait isn\u2019t on the stage', onclick: () => openFixes(!fixesOpen),
                text: `${S.plan.length} portrait change${S.plan.length === 1 ? '' : 's'} ${fixesOpen ? '\u25b4' : '\u25be'}` }) : '');
    }

    // ---- portrait corrections: one line's (in the status line, Ctrl+.), or the scene's list
    const names = ids => [...ids].map(id => game.person(id)?.name || id).join(' or ');
    function openFixes(open) { fixesOpen = open; drawStatus(); drawFixes(); if (open) fixes.scrollIntoView({ block: 'nearest' }); }
    function addFix(f, slot = f.slot) { insertAbove(f.line, [game.showLine(slot, f.person)]); ta.focus({ preventScroll: true }); }
    function addAllFixes() {
        if (ta.readOnly || !S.plan.length) return;
        const at = n => S.lines.slice(0, n - 1).reduce((a, l) => a + l.raw.length + 1, 0);
        const from = at(S.plan[0].line), to = at(S.plan[S.plan.length - 1].line), marks = [ta.selectionStart, ta.selectionEnd], top = ta.scrollTop;
        let text = '', pos = from;
        const moved = [...marks];
        for (const f of S.plan) {
            const p = at(f.line), add = S.lines[f.line - 1].raw.match(/^\s*/)[0] + game.showLine(f.slot, f.person) + '\n';
            text += ta.value.slice(pos, p) + add;
            pos = p;
            marks.forEach((m, i) => { if (m >= p) moved[i] += add.length; });
        }
        busy = true;
        replaceRange(ta, from, to, text);
        busy = false;
        ta.setSelectionRange(...moved);
        ta.scrollTop = top;
        refresh();
    }
    function drawFixes() {
        if (!S.plan.length || ta.readOnly) fixesOpen = false;
        fixes.style.display = fixesOpen ? '' : 'none';
        if (!fixesOpen) { fixes.replaceChildren(); return; }
        const again = () => { refresh(); };
        const n = S.plan.length;
        fixes.replaceChildren(el('div', { class: 'hd' }, el('b', { text: 'Portraits' }), el('span', { text: 'These people have a portrait and speak while it isn\u2019t on the stage.' }), el('span', { class: 'sp' }),
            el('button', { type: 'button', class: 'yt-btn primary', onclick: addAllFixes, text: n === 1 ? 'Add it' : `Add all ${n}` })),
            ...S.plan.map(f => {
                const label = S.lines[f.line - 1].speaker, why = f.maybe ? 'on stage only after some of the choices' : f.then ? 'after the change above' : '';
                return el('div', { class: 'yt-fix' }, el('button', { type: 'button', class: 'go', title: S.lines[f.line - 1].s, onclick: () => goTo(f.line), text: `Line ${f.line}` }),
                    f.person.icon ? el('img', { src: f.person.icon, alt: '', onerror: e => { e.target.style.visibility = 'hidden'; } }) : null,
                    f.options?.length > 1 ? el('select', { title: `Who \u201c${label}\u201d is`, onchange: e => { told.picks.set(label.toLowerCase(), e.target.value); again(); } }, f.options.map(p => el('option', { value: p.id, selected: p.id === f.person.id, text: p.name })))
                        : el('b', { text: f.person.name }), badge(f.person),
                    el('span', { text: f.back ? 'back on the' : 'on the' }),
                    el('select', { title: 'Their side in this scene', onchange: e => { told.sides.set(f.person.id, e.target.value); again(); } }, game.slots.map(s => el('option', { value: s, selected: s === f.slot, text: s }))),
                    el('span', { text: [f.out.length ? `in place of ${names(f.out)}` : '', why].filter(Boolean).join(', ') }), el('span', { class: 'sp' }),
                    f.then ? null : el('button', { type: 'button', class: 'yt-btn', title: game.showLine(f.slot, f.person), onclick: () => addFix(f), text: 'Add' }),
                    game.skip ? el('button', { type: 'button', class: 'yt-btn', title: `${f.person.name} speaks without a portrait in this scene (a voice on the phone, say): don\u2019t offer it`, onclick: () => { game.skip(f.person.id, true); again(); }, text: 'No portrait' }) : null);
            }));
    }
    let timer = null;
    function refresh(soon = false) {
        clearTimeout(timer);
        if (soon) { timer = setTimeout(() => refresh(), 140); return; }
        read();
        drawStrip();
        drawStatus();
        drawFixes();
        if (panel.draw) panel.draw();
    }
    function goTo(n) {
        const at = S.lines.slice(0, n - 1).reduce((a, l) => a + l.raw.length + 1, 0);
        ta.focus();
        ta.setSelectionRange(at, at + (S.lines[n - 1]?.raw.length || 0));
        ta.scrollTop = Math.max(0, caretRect(ta, at).top - ta.getBoundingClientRect().top + ta.scrollTop - ta.clientHeight / 3);
        drawStatus();
    }
    function renameSpeaker(from, to) {
        const rx = new RegExp(`^(\\s*)${from.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?=:)`, 'gim');
        const at = ta.selectionStart;
        replaceRange(ta, 0, ta.value.length, ta.value.replace(rx, `$1${to}`));
        ta.setSelectionRange(at, at);
        picked = null;
        refresh();
    }

    // Puts lines after the cursor's line, as deep as the place asks for. A line's own leading steps are kept; '\u0001' marks
    // where the cursor goes (else the end of the last line). Returns the first new line's number.
    function insertLines(block, { option = false } = {}) {
        if (ta.readOnly) return 0;
        const p = insertPoint(ta.value, ta.selectionStart, game.indent, { option });
        let text = p.lead + block.map(l => p.ws + l).join('\n') + p.tail;
        let caret = text.indexOf('\u0001');
        text = text.replace('\u0001', '');
        if (caret < 0) caret = text.length - p.tail.length;
        busy = true;
        replaceRange(ta, p.at, p.to, text);
        busy = false;
        ta.setSelectionRange(p.at + caret, p.at + caret);
        refresh();
        return ta.value.slice(0, p.at + p.lead.length).split('\n').length;
    }

    // Puts lines above line n, as deep as it.
    function insertAbove(n, block) {
        const at = S.lines.slice(0, n - 1).reduce((a, l) => a + l.raw.length + 1, 0), ws = S.lines[n - 1].raw.match(/^\s*/)[0];
        const text = block.map(l => ws + l + '\n').join(''), top = ta.scrollTop;
        const keep = [ta.selectionStart, ta.selectionEnd].map(p => p >= at ? p + text.length : p);        // the cursor stays in its text
        busy = true;
        replaceRange(ta, at, at, text);
        busy = false;
        ta.setSelectionRange(...keep);
        ta.scrollTop = top;
        refresh();
    }

    // ---- autocomplete
    const FLOW = ['if', 'elseif', 'else', 'endif', 'set', 'declare'];
    const FLOW_ITEMS = [{ value: 'if', detail: 'only when something is true' }, { value: 'elseif', detail: 'otherwise, when this is true' }, { value: 'else', detail: 'otherwise' }, { value: 'endif', detail: 'ends an if' }]
        .map(i => ({ ...i, rank: 6 }));
    function findCompletion(force) {
        if (ta.readOnly || ta.selectionStart !== ta.selectionEnd) return null;
        const pos = ta.selectionStart, line = lineAt(ta, pos);
        const before = ta.value.slice(line.start, pos), after = ta.value.slice(pos, line.end);
        const here = S.stages[line.n - 1] ? onStageOf(S.stages[line.n - 1]) : [];
        const ctx = { onStage: here, slots: S.stages[line.n - 1] || new Map(), line: line.n };
        const open = before.lastIndexOf('<<');
        if (open >= 0 && !before.slice(open).includes('>>')) {
            const inside = before.slice(open + 2);
            let m = inside.match(/^\s*(\w*)$/);
            if (m) {
                const cmds = game.commands();
                return { from: pos - m[1].length, typed: m[1], hard: true, items: [...cmds.map(c => ({ value: c.name, detail: c.help, rank: c.rank, args: c.args })), ...FLOW_ITEMS],
                    done: it => {
                        const args = it.args || (['if', 'elseif'].includes(it.value) ? [{}] : []);
                        const tail = after.startsWith('>>') ? '' : args.length ? '' : '>>';
                        return { text: it.value + (args.some(a => !a.optional) ? ' ' : '') + tail, again: args.some(a => !a.optional) };
                    } };
            }
            m = inside.match(/^\s*(\w+)\s+(.*)$/s);
            if (!m) return null;
            if (FLOW.includes(m[1])) {
                const q = m[2].match(/(\w+)\s*\(([^()]*)$/);
                if (q) {                                       // inside a function's brackets: flag("CH_
                    const f = game.functions().find(x => x.name === q[1]);
                    const parts = q[2].split(',');
                    const arg = f?.args[parts.length - 1];
                    const part = parts[parts.length - 1].replace(/^\s*/, '');
                    if (!arg || ['int', 'number'].includes(arg.kind)) return null;
                    const typed = part.replace(/^"/, '');
                    if (typed.includes('"')) return null;
                    const last = parts.length >= f.args.length;
                    return { from: pos - part.length, typed, hard: true, items: game.items(arg.kind, { ...ctx, name: q[1], index: parts.length - 1, fn: true }),
                        done: it => ({ text: `"${it.value}"${last ? (after.startsWith('"') || after.startsWith(')') ? '' : ')') : ', '}`, skip: after.startsWith('"') ? 1 : 0, again: !last }) };
                }
                const w = m[2].match(/(\w*)$/)[1];
                if (/"[^"]*$/.test(m[2].replace(/"[^"]*"/g, ''))) return null;
                if (!w && !force && !/^\s*$/.test(m[2]) && !/(and|or|not|!|&&|\|\|)\s*$/.test(m[2])) return null;
                return { from: pos - w.length, typed: w, hard: !!w, items: game.functions().map(f => ({ value: f.name, detail: f.help, args: f.args })),
                    done: it => ({ text: it.args.length ? `${it.value}(` : `${it.value}()`, again: !!it.args.length }) };
            }
            const c = game.commands().find(x => x.name === m[1]);
            if (!c) return null;
            const cur = m[2].match(/(?:"[^"]*|\S*)$/)[0];
            const done = splitArgs(m[2].slice(0, m[2].length - cur.length));
            const arg = c.args[done.length];
            if (!arg) return null;
            const items = itemsOf(arg, { ...ctx, name: c.name, index: done.length, args: done });
            if (!items.length) return null;
            const lastNeeded = !c.args.slice(done.length + 1).some(a => !a.optional);
            return { from: pos - cur.length, typed: cur.replace(/^"/, ''), hard: true, items, tip: arg.hint,
                done: it => ({ text: quote(it.value) + (lastNeeded ? (after.includes('>>') ? '' : '>>') : ' '), again: !lastNeeded }) };
        }
        const m = before.match(/^(\s*)([^\s:<>#[\]{}"\-/][^:<>#[\]{}"]{0,40})?$/);
        if (!m || after.trim()) return null;
        const typed = m[2] || '';
        if (!force && (typed.length < 2 || typed.split(/\s+/).length > 4 || !/^\p{Lu}/u.test(typed))) return null;
        if (S.lines[line.n - 1]?.kind === 'head') return null;
        const items = rankItems(game.speakers(here), typed, 400).filter(i => force || typed.split(/\s+/).every((w, k, all) =>
            `${i.value} ${i.label || ''}`.toLowerCase().split(/[\s\-]+/).some(x => k < all.length - 1 ? x === w.toLowerCase() : x.startsWith(w.toLowerCase()))));
        return { from: pos - typed.length, typed, hard: false, items, tip: 'Tab writes the name. Enter still starts a new line.', done: it => ({ text: `${it.value}: ` }) };
    }
    const itemsOf = (arg, ctx) => arg.choices ? arg.choices.map(v => ({ value: v })) : arg.kind === 'bool' ? [{ value: 'true' }, { value: 'false' }] : game.items(arg.kind, ctx);

    let comp = null;
    function complete(force = false) {
        pop.close();
        read();
        comp = findCompletion(force);
        if (!comp) return;
        comp.pos = ta.selectionStart;
        const items = rankItems(comp.items, comp.typed);
        if (!items.length || (items.length === 1 && items[0].value === comp.typed && comp.hard)) { comp = null; return; }
        pop.show(items, comp.hard || force ? 0 : -1, caretRect(ta, comp.from), accept, comp.tip);
    }
    function accept(it) {
        const c = comp;
        if (!c || ta.selectionStart !== c.pos) return;          // the cursor went elsewhere meanwhile
        const pos = ta.selectionStart, r = c.done(it);
        busy = true;
        replaceRange(ta, c.from, pos + (r.skip || 0), r.text);
        busy = false;
        comp = null;
        refresh();
        if (r.again) complete();
    }

    // ---- keys
    function editLines(fn) {
        const a = lineAt(ta, ta.selectionStart), b = lineAt(ta, Math.max(ta.selectionStart, ta.selectionEnd - (ta.selectionEnd > ta.selectionStart && ta.value[ta.selectionEnd - 1] === '\n' ? 1 : 0)));
        const s = ta.selectionStart, e = ta.selectionEnd;
        const old = ta.value.slice(a.start, b.end).split('\n'), neu = old.map(fn);
        if (old.join('\n') === neu.join('\n')) return;
        replaceRange(ta, a.start, b.end, neu.join('\n'));
        const d0 = neu[0].length - old[0].length, d = neu.join('\n').length - old.join('\n').length;
        ta.setSelectionRange(Math.max(a.start, s + d0), Math.max(a.start, e + (s === e ? d0 : d)));
        refresh(true);
    }
    const outdent = l => l.startsWith('\t') ? l.slice(1) : l.replace(/^ {1,4}/, '');
    function moveLines(d) {
        const a = lineAt(ta, ta.selectionStart), b = lineAt(ta, ta.selectionEnd), v = ta.value;
        const s = ta.selectionStart, e = ta.selectionEnd;
        if (d < 0) {
            if (!a.start) return;
            const up = lineAt(ta, a.start - 1);
            replaceRange(ta, up.start, b.end, `${v.slice(a.start, b.end)}\n${up.text}`);
            ta.setSelectionRange(s - up.text.length - 1, e - up.text.length - 1);
        } else {
            if (b.end >= v.length) return;
            const dn = lineAt(ta, b.end + 1);
            replaceRange(ta, a.start, dn.end, `${dn.text}\n${v.slice(a.start, b.end)}`);
            ta.setSelectionRange(s + dn.text.length + 1, e + dn.text.length + 1);
        }
        refresh(true);
    }
    on(ta, 'keydown', e => {
        if (ta.readOnly || e.isComposing) return;
        const mod = e.ctrlKey || e.metaKey;
        if (pop.open) {
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); pop.move(e.key === 'ArrowDown' ? 1 : -1); return; }
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); pop.close(); return; }
            if (e.key === 'Tab' && !e.shiftKey && comp?.pos === ta.selectionStart) { e.preventDefault(); e.stopPropagation(); pop.pick(Math.max(0, pop.active)); return; }
            if (e.key === 'Enter' && !mod && !e.shiftKey && pop.active >= 0) { e.preventDefault(); pop.pick(); return; }
            pop.close();
        }
        if (mod && (e.key === ' ' || e.code === 'Space')) { e.preventDefault(); complete(true); return; }
        if (mod && e.key === '.' && game.slots) {        // the cursor line's portrait, or on to the next line that needs one
            e.preventDefault();
            refresh();
            const n = caretLine()?.n || 0, open = S.plan.filter(f => !f.then), f = open.find(x => x.line === n);
            if (f) addFix(f); else if (open.length) goTo((open.find(x => x.line > n) || open[0]).line);
            return;
        }
        if (mod && e.key === '/') {
            e.preventDefault();
            editLines(l => !l.trim() ? l : /^\s*\/\//.test(l) ? l.replace(/^(\s*)\/\/ ?/, '$1') : l.replace(/^(\s*)/, '$1// '));
            return;
        }
        if (e.altKey && !mod && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) { e.preventDefault(); moveLines(e.key === 'ArrowUp' ? -1 : 1); return; }
        if (e.key === 'Escape') { released = true; return; }          // then Tab leaves the box, as on any page
        if (e.key === 'Tab' && !mod && !e.altKey) {
            if (released) { released = false; return; }
            e.preventDefault();
            e.stopPropagation();
            editLines(e.shiftKey ? outdent : l => (l.trim() || ta.selectionStart === ta.selectionEnd ? game.indent + l : l));
            return;
        }
        if (e.key === 'Enter' && !mod && !e.shiftKey && !e.altKey && ta.selectionStart === ta.selectionEnd) {
            const l = lineAt(ta), before = ta.value.slice(l.start, ta.selectionStart);
            const ws = before.match(/^\s*/)[0], s = before.trim();
            const deeper = s.startsWith('->') && s.length > 2 || /^<<\s*(if|elseif|else)\b.*>>$/.test(s);
            if (!ws && !deeper) return;
            e.preventDefault();
            replaceRange(ta, ta.selectionStart, ta.selectionStart, '\n' + ws + (deeper ? game.indent : ''));
        }
    });
    on(ta, 'input', e => {
        released = false;
        if (busy) return;
        refresh(true);
        if (/^(history|insertFromPaste|insertFromDrop)/.test(e.inputType || '')) pop.close();      // undo, redo, paste: no list
        else complete();
    });
    const moved = () => { if (document.activeElement === ta) { drawStatus(); drawStrip(); } };
    on(ta, 'click', () => { released = false; pop.close(); moved(); });
    on(ta, 'keyup', e => { if (/^(Arrow|Home|End|Page)/.test(e.key) && !pop.open) moved(); });
    on(ta, 'blur', () => { released = false; setTimeout(() => pop.close(), 120); });
    on(ta, 'scroll', () => pop.close());

    // ---- the Insert panel: pick a command, fill in its variables, it goes on a new line after the cursor
    const panel = { view: 'list', filter: '' };
    const NEW = { flag: 'flag', counter: 'counter', choice_key: 'choice', option: 'option', slot: 'slot' };       // kinds a scene can make up
    const STRUCTURE = [
        { name: 'Someone speaks', word: true, group: 'Lines', help: 'A line of dialogue.', args: [{ name: 'who', kind: 'speaker' }, { name: 'line', kind: 'line', optional: true }],
            build: v => [`${v[0] || 'Name'}: ${v[1] || ''}`] },
        { name: 'Option', word: true, group: 'Lines', option: true, help: 'A choice for the player. It goes next to the option the cursor is in.', args: [{ name: 'text', kind: 'line' }],
            build: v => [`-> ${v[0] || ''}`, `${game.indent}\u0001`] },
        { name: 'Comment', word: true, group: 'Lines', help: 'A note to yourself. It is never shown in the game.', args: [{ name: 'note', kind: 'line' }], build: v => [`// ${v[0] || ''}`] },
    ];
    const OPS = [['>=', 'is at least'], ['<=', 'is at most'], ['==', 'is exactly'], ['>', 'is more than'], ['<', 'is less than'], ['!=', 'is not']];
    const conditions = () => game.functions().map(f => ({
        name: f.name, group: 'Only if\u2026', fn: true, help: f.help,
        args: [...f.args, f.returns === 'bool' ? { name: 'when it', kind: 'choice', labels: { yes: 'is true', no: 'is not true' }, choices: ['yes', 'no'], default: 'yes', extra: true }
            : f.returns === 'number' ? { name: 'compare', kind: 'choice', labels: Object.fromEntries(OPS), choices: OPS.map(o => o[0]), default: '>=', extra: true } : { name: 'compare', kind: 'choice', labels: { '==': 'is', '!=': 'is not' }, choices: ['==', '!='], default: '==', extra: true },
            ...(f.returns === 'bool' ? [] : [{ name: 'value', kind: f.returns === 'number' ? 'number' : 'text', default: f.returns === 'number' ? '1' : '', extra: true }]),
            { name: 'use it for', kind: 'choice', choices: ['if', 'ifelse', 'option'], labels: { if: 'the lines that follow', ifelse: 'these lines, else others', option: 'this option only' }, default: 'if', extra: true }],
        build: v => {
            const n = f.args.length;
            const call = `${f.name}(${f.args.map((a, i) => ['int', 'number'].includes(a.kind) ? v[i] || '0' : `"${v[i] || ''}"`).join(', ')})`;
            const cond = f.returns === 'bool' ? (v[n] === 'no' ? '!' : '') + call : `${call} ${v[n]} ${f.returns === 'number' ? v[n + 1] || '0' : `"${v[n + 1] || ''}"`}`;
            const how = v[f.returns === 'bool' ? n + 1 : n + 2];
            if (how === 'option') return { onOption: `<<if ${cond}>>` };
            return [`<<if ${cond}>>`, `${game.indent}\u0001`, ...(how === 'ifelse' ? ['<<else>>', game.indent] : []), '<<endif>>'];
        },
    }));
    const commandLine = (c, v) => {
        let n = c.args.length;
        while (n > 0 && c.args[n - 1].optional && !v[n - 1]) n--;
        return `<<${[c.name, ...c.args.slice(0, n).map((a, i) => v[i] === '' || v[i] === undefined ? (a.optional ? a.fill || '""' : `(${a.name})`) : a.kind === 'text' ? `"${v[i].replace(/"/g, '')}"` : quote(v[i]))].join(' ')}>>`;
    };
    function drawList() {
        const q = panel.filter.trim().toLowerCase();
        const all = [...STRUCTURE, ...game.commands().map(c => ({ ...c, cmd: true })), ...conditions()];
        const hit = all.filter(c => !q || `${c.name} ${c.help} ${c.group}`.toLowerCase().includes(q));
        const groups = new Map();
        const late = c => ['Country panels', 'Other'].includes(c.group) ? 1 : 0;       // rarely needed: after the conditions
        for (const c of hit.sort((a, b) => late(a) - late(b))) { if (!groups.has(c.group)) groups.set(c.group, []); groups.get(c.group).push(c); }
        panel.body.replaceChildren(...(hit.length ? [...groups].map(([g, list]) => el('div', {}, el('div', { class: 'gr', text: g }),
            el('div', { class: 'yt-cmds' }, list.map(c => el('button', { type: 'button', class: 'yt-btn' + (c.word ? ' word' : ''), title: c.help, onclick: () => openForm(c), text: c.name })))))
            : [el('div', { class: 'yt-help', text: 'Nothing matches.' })]));
    }
    function openForm(c, values = null, editing = null) {
        panel.view = 'form';
        const v = c.args.map((a, i) => values?.[i] ?? a.default ?? '');
        const fields = el('div', { class: 'yt-fields' });
        const out = el('pre', { class: 'yt-out' });
        const note = el('span', { class: 'yt-help' });
        const lines = () => c.build ? c.build(v) : [commandLine(c, v)];
        const missing = () => c.args.findIndex((a, i) => !a.optional && !a.extra && !String(v[i]).trim());
        const add = el('button', { type: 'button', class: 'yt-btn primary', text: editing ? `Change line ${editing}` : 'Add on a new line' });
        panel.draw = () => {
            const b = lines(), l = caretLine();
            const onOption = !Array.isArray(b);
            out.textContent = (onOption ? `-> \u2026 ${b.onOption}` : b.join('\n')).replace('\u0001', '');
            add.disabled = ta.readOnly || missing() >= 0 || (onOption && l?.kind !== 'option');
            if (onOption && l?.kind !== 'option') note.textContent = 'Put the cursor on the option it is for.';
            else if (missing() >= 0) note.textContent = `Still needs: ${c.args[missing()].name}.`;
            else if (!panel.said) note.textContent = editing || onOption || !l ? '' : l.kind === 'head' || l.kind === 'end' ? 'Goes at the end of the scene.' : `Goes under line ${l.n}: ${l.s.length > 48 ? l.s.slice(0, 46) + '\u2026' : l.s || '(blank)'}`;
        };
        const say = t => { panel.said = true; note.textContent = t; setTimeout(() => { panel.said = false; }, 0); };
        add.addEventListener('click', () => {
            const b = lines();
            if (editing) {
                const l = S.lines[editing - 1], at = S.lines.slice(0, editing - 1).reduce((a, x) => a + x.raw.length + 1, 0);
                const ws = l.raw.match(/^\s*/)[0], tag = l.raw.match(/(\s+#[\w:.\-]+)*\s*$/)[0].trimEnd();
                busy = true;
                replaceRange(ta, at, at + l.raw.length, ws + b[0] + tag);
                busy = false;
                refresh();
                toggleInsert(false);
                return;
            }
            if (!Array.isArray(b)) {
                const l = lineAt(ta), body = l.text.replace(/\s*(<<\s*if\b.*?>>)?((?:\s+#[\w:.\-]+)*)\s*$/, (_, _c, tags) => ` ${b.onOption}${tags || ''}`);
                busy = true;
                replaceRange(ta, l.start, l.end, body);
                busy = false;
                refresh();
                say(`Added to the option on line ${l.n}.`);
                return;
            }
            const n = insertLines(b, { option: !!c.option });
            // Ready for the next one: the cursor is on the new line, so another goes under it.
            say(`Added on line ${n}. Add again puts another under it.`);
            if (c.word || c.fn) { toggleInsert(false); ta.focus(); }
        });
        c.args.forEach((a, i) => fields.append(argField(a, i, c, v, () => panel.draw())));
        panel.body.replaceChildren(el('div', { class: 'hd' }, el('button', { type: 'button', class: 'yt-btn', onclick: () => showList(), text: '\u2190 All' }),
            el('b', { text: c.name }), el('span', { class: 'yt-help', text: c.help })),
        fields, out, el('div', { class: 'hd' }, add, note));
        panel.head.style.display = 'none';
        panel.draw();
        // Straight to the first field (or, with nothing to fill in, the button). Enter in a field adds the line.
        (fields.querySelector('input, select') || add).focus();
        fields.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.defaultPrevented && e.target.tagName === 'INPUT') { e.preventDefault(); if (!add.disabled) add.click(); } });
    }
    function argField(a, i, c, v, changed) {
        const label = el('span', { text: a.name + (a.optional ? ' (optional)' : '') });
        const hint = el('span', { class: 'hint', text: a.hint || '' });
        const ctx = () => ({ name: c.name, index: i, args: v.slice(0, i), onStage: onStageOf(S.stages[(caretLine()?.n || 1) - 1] || new Map()), slots: S.stages[(caretLine()?.n || 1) - 1] || new Map(), fn: !!c.fn });
        const choices = () => a.choices ? a.choices.map(x => [x, a.labels?.[x] || x]) : a.kind === 'bool' ? [['true', 'true'], ['false', 'false']]
            : ['slot', 'slot_all', 'side'].includes(a.kind) && !(a.kind === 'slot' && game.openSlots) ? game.items(a.kind, ctx()).map(x => [x.value, x.label ? `${x.value} \u2014 ${x.label}` : x.value]) : null;
        const list = choices();
        if (list && list.length) {
            const sel = el('select');
            const fill = () => {
                const now = choices();
                sel.replaceChildren(...(a.optional || !a.default ? [el('option', { value: '', text: a.optional ? '(leave out)' : '(pick one)' })] : []), ...now.map(([x, t]) => el('option', { value: x, text: t })));
                if (v[i] && !now.some(([x]) => x === v[i])) sel.append(el('option', { value: v[i], text: v[i] }));
                sel.value = v[i];
            };
            fill();
            sel.addEventListener('focus', () => { if (a.kind === 'side') fill(); });      // a war's sides, once the war is picked
            sel.addEventListener('change', () => { v[i] = sel.value; changed(); });
            const w = el('label', {}, label, sel, hint);
            w.refill = fill;
            return w;
        }
        const num = ['int', 'number'].includes(a.kind);
        const inp = el('input', { type: num ? 'number' : 'text', step: a.kind === 'number' ? 'any' : num ? '1' : null, value: v[i], autocomplete: 'off', spellcheck: a.kind === 'line' || a.kind === 'text' ? 'true' : 'false' });
        const about = () => {
            if (a.kind === 'line' || a.kind === 'text' || num) return;
            const it = game.items(a.kind, ctx()).find(x => x.value.toLowerCase() === inp.value.trim().toLowerCase());
            hint.replaceChildren(...(it ? [badge(it), ' ', [it.label !== it.value ? it.label : '', it.detail].filter(Boolean).join(' \u00b7 ')].filter(Boolean)
                : [inp.value.trim() && a.kind !== 'any' ? (NEW[a.kind] ? `A new ${NEW[a.kind]}: nothing in the game uses this name yet` : 'Not in the game') : a.hint || '']));
        };
        const suggest = () => {
            if (a.kind === 'line' || a.kind === 'text' || num) return;
            const items = rankItems(game.items(a.kind, ctx()), inp.value);
            const r = inp.getBoundingClientRect();
            if (items.length && !(items.length === 1 && items[0].value === inp.value)) {
                pop.show(items, inp.value ? 0 : -1, r, it => {
                    inp.value = it.value; v[i] = it.value; about(); changed();
                    for (const w of fieldsOf(inp)) w.refill?.();
                    const all = [...fieldsOf(inp)].flatMap(w => [...w.querySelectorAll('input, select')]);
                    (all[all.indexOf(inp) + 1] || inp).focus();
                });
            } else pop.close();
        };
        inp.addEventListener('input', () => { v[i] = num ? inp.value : inp.value.trimStart(); about(); changed(); suggest(); });
        inp.addEventListener('focus', () => { if (!inp.value) suggest(); });
        inp.addEventListener('blur', () => setTimeout(() => pop.close(), 120));
        inp.addEventListener('keydown', e => {
            if (!pop.open) return;
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); pop.move(e.key === 'ArrowDown' ? 1 : -1); }
            else if (e.key === 'Enter' && pop.active >= 0) { e.preventDefault(); pop.pick(); }
            else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); pop.close(); }
        });
        about();
        return el('label', { class: a.kind === 'line' ? 'wide' : '' }, label, inp, hint);
    }
    const fieldsOf = inp => inp.closest('.yt-fields')?.children || [];
    function showList() {
        panel.view = 'list';
        panel.draw = null;
        panel.head.style.display = '';
        drawList();
    }
    function openCommand(c, l) {
        if (insertPanel.style.display === 'none') toggleInsert(true);
        openForm({ ...c, cmd: true }, l.args, l.n);
    }
    function toggleInsert(show = insertPanel.style.display === 'none') {
        pop.close();
        if (show) {
            if (!panel.body) {
                panel.search = el('input', { type: 'search', placeholder: game.searchHint || 'Find a command\u2026', oninput: () => { panel.filter = panel.search.value; drawList(); } });
                panel.head = el('div', { class: 'hd' }, panel.search, el('button', { type: 'button', class: 'yt-btn', onclick: () => toggleInsert(false), text: 'Close' }));
                panel.body = el('div', { style: 'display:flex;flex-direction:column;gap:9px' });
                insertPanel.append(panel.head, panel.body);
                insertPanel.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); toggleInsert(false); ta.focus(); } });
                panel.search.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); panel.body.querySelector('.yt-cmds .yt-btn')?.click(); } });
            }
            insertPanel.style.display = '';
            showList();
            panel.search.focus();
        } else {
            insertPanel.style.display = 'none';
            panel.draw = null;
        }
        onInsertToggle?.(show);
    }

    refresh();
    return { strip, status: foot, insertPanel, toggleInsert, insertLines, insertAbove, refresh, goTo, state: () => S, read: text => readScene(text, game, told), addFix, addAllFixes,
        destroy() { clearTimeout(timer); pop.close(); for (const f of off) f(); strip.remove(); foot.remove(); insertPanel.remove(); } };
}
