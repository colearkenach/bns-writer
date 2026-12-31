// B&S Writer page (http://127.0.0.1:5057/, or through SillyTavern at /api/plugins/bns-writer/).
// All the work happens in the local helper (server.py); this file is only the interface.

export const VERSION = '1.0.0';

// The writing aids for Yarn scenes (yarn_tools.js, shared with the DivSyn Writer). A helper started before they were
// added doesn't serve that file: the page then works as it did, without them.
let YT = null;
try { YT = await import(new URL('./yarn_tools.js' + new URL(import.meta.url).search, import.meta.url).href); } catch { YT = null; }
// The Event audit tab (event_audit.js), the same way: a helper started before it was added doesn't serve it, and the tab isn't there.
let EA = null;
try { EA = await import(new URL('./event_audit.js' + new URL(import.meta.url).search, import.meta.url).href); } catch { EA = null; }

function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
        if (v === undefined || v === null || v === false) continue;
        if (k === 'class') el.className = v;
        else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
        else if (k === 'text') el.textContent = v;
        else if (k === 'value') el.value = v;
        else el.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat()) {
        if (c === null || c === undefined || c === false) continue;
        el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
}

function store(key, value) {
    try {
        if (value === undefined) return localStorage.getItem('bw.' + key);
        if (value === null) localStorage.removeItem('bw.' + key);
        else localStorage.setItem('bw.' + key, value);
    } catch { /* storage may be unavailable */ }
    return null;
}

function field(label, control, hint) {
    return h('div', { class: 'bw-field' }, h('label', { text: label }), control, hint ? h('div', { class: 'bw-sub', text: hint }) : null);
}

function options(select, items, keep) {
    const old = keep ?? select.value;
    select.replaceChildren(...items.map(it => it instanceof Node ? it : h('option', { value: it[0], text: it[1] })));
    if ([...select.querySelectorAll('option')].some(o => o.value === old)) select.value = old;
}

// hosted (Dec 2026): the GitHub Pages version (pages/hosted.js) passes { call, artUrl, bar }: requests go to its worker,
// pictures come from GitHub, and the tabs and buttons that need the model, Unity or this PC are left out.
export function mount(root, { baseUrl = '', hosted = null } = {}) {
    if (!document.getElementById('bw-css')) {
        document.head.append(h('link', { id: 'bw-css', rel: 'stylesheet', href: `${baseUrl}/ui/panel.css?v=${VERSION}` }));
    }
    const state = {
        tab: store('tab') || 'scenes', status: null, catalog: null, drafts: [], running: false,
        scene: { title: null, original: '', saved: '', view: 'draft' },
        content: { name: null, saved: '' },
    };

    // ---- helper calls ------------------------------------------------------------------
    // Opened through SillyTavern (baseUrl set), every POST needs SillyTavern's CSRF token. It changes when
    // SillyTavern restarts, so a refused POST fetches a fresh token and tries once more.
    let csrfToken = null;
    async function postHeaders(fresh = false) {
        const headers = { 'Content-Type': 'application/json' };
        if (!baseUrl) return headers;
        if (!csrfToken || fresh) {
            try { csrfToken = (await (await fetch('/csrf-token', { cache: 'no-store' })).json()).token; } catch { csrfToken = null; }
        }
        if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
        return headers;
    }
    async function post(path, body) {
        const send = async fresh => fetch(baseUrl + path, { method: 'POST', headers: await postHeaders(fresh), body: JSON.stringify(body) });
        let res = await send(false);
        if (res.status === 403 && baseUrl) res = await send(true);
        return res;
    }

    async function call(path, body) {
        if (hosted) return hosted.call(path, body);
        const res = body === undefined ? await fetch(baseUrl + path) : await post(path, body);
        const data = await res.json().catch(() => ({ error: res.status === 403 ? 'SillyTavern refused the request (403). Reload this page.' : `HTTP ${res.status}` }));
        if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
        return data;
    }

    async function stream(path, body, onEvent) {
        const res = await post(path, body);
        if (!res.ok) {
            const data = await res.json().catch(() => ({}));
            throw new Error(data.error || (res.status === 403 ? 'SillyTavern refused the request (403). Reload this page.' : `HTTP ${res.status}`));
        }
        const reader = res.body.getReader();
        const dec = new TextDecoder();
        let buf = '';
        for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += dec.decode(value, { stream: true });
            let i;
            while ((i = buf.indexOf('\n')) >= 0) {
                const line = buf.slice(0, i).trim();
                buf = buf.slice(i + 1);
                if (line) onEvent(JSON.parse(line));
            }
        }
        if (buf.trim()) onEvent(JSON.parse(buf));
    }

    // ---- shell -----------------------------------------------------------------------------
    const pillDot = h('span', { class: 'bw-dot' });
    const pillText = h('span', { text: 'checking…' });
    const pill = h('span', { class: 'bw-pill', title: 'KoboldCpp' }, pillDot, pillText);
    const TABS = [['scenes', 'Scenes'], ['paths', 'Paths'], ['events', 'Events'], ['audit', 'Event audit'], ['countries', 'Countries'], ['characters', 'Characters'], ['images', 'Images'], ['export', 'Export'], ['help', 'Help']].filter(([id]) => (id !== 'audit' || EA) && (!hosted || !['images', 'export', 'audit'].includes(id)));
    const tabBtns = {};
    const tabs = h('div', { class: 'bw-tabs' }, TABS.map(([id, label]) => (tabBtns[id] = h('button', { class: 'bw-tab', onclick: () => switchTab(id) }, label))));
    const side = h('aside', { class: 'bw-side' });
    const work = h('section', { class: 'bw-work' });
    const shell = h('div', { class: 'bw' },
        h('header', { class: 'bw-top' }, h('div', { class: 'bw-brand' }, 'Blood ', h('span', { text: '&' }), ' Soil Writer'), tabs, hosted ? hosted.bar : pill),
        h('div', { class: 'bw-main' }, side, work));

    const offline = h('div', { class: 'bw-offline' },
        h('strong', { text: 'The B&S Writer helper is not running.' }),
        h('div', { class: 'bw-sub' }, 'SillyTavern starts it automatically. To start it by hand, double-click ',
            h('code', { text: 'LocalAI\\tools\\bns-writer\\Start BnS Writer.bat' }), ', wait until it says it is ready, then press Retry.'),
        h('div', {}, h('button', { class: 'bw-btn primary', onclick: () => init() }, 'Retry')));

    // ---- AI or Human Made (human_made.py, Dec 2026) -----------------------------------------------
    // Every picture and every scene, path and event is AI until it's ticked Human Made. made.on: the helper knows it (one started
    // before this doesn't: then there are no badges, ticks or filters).
    const made = { on: false, images: new Set(), scenes: new Set(), paths: new Set(), events: new Set() };
    const madeFields = [];
    const MADE_WORDS = { ai: 'AI', human: 'Human Made' };
    function takeMade(r) { for (const k of ['images', 'scenes', 'paths', 'events']) made[k] = new Set(r[k] || []); }
    async function loadMade() {
        try { takeMade(await call('/api/made')); made.on = true; } catch { made.on = false; }
        for (const f of madeFields) f.el.style.display = made.on ? '' : 'none';
        if (!made.on) for (const f of madeFields) f.sel.value = '';
    }
    // A picture nobody made: none, a missing file, or a ZZ_ placeholder
    const noPicture = rel => !rel || rel.startsWith('?') || /(^|\/)ZZ_[^/]*$/.test(rel);
    // 'human', 'ai' or '' (no picture) for a picture; the same for several pieces of one thing: AI while any of them is
    const madeOf = (kind, key) => !made.on || !key || (kind === 'images' && noPicture(key)) ? '' : made[kind].has(key) ? 'human' : 'ai';
    const madeBoth = (...is) => is.includes('ai') ? 'ai' : is.includes('human') ? 'human' : '';
    const madeBadge = (is, title) => is ? h('span', { class: 'bw-badge made-' + is, title: title || (is === 'ai' ? 'Made with AI' : 'Made by people'), text: MADE_WORDS[is] }) : null;
    // A filter for a list; items: more choices than AI and Human Made
    function madeFilter(key, label, onChange, items = [['', 'AI and Human Made'], ['ai', 'AI'], ['human', 'Human Made']]) {
        const sel = h('select', { onchange: () => { store(key, sel.value); onChange(); } });
        options(sel, items, store(key) || '');
        const el = field(label, sel);
        el.style.display = 'none';
        madeFields.push({ el, sel });
        return { el, sel, get value() { return made.on ? sel.value : ''; } };
    }
    // The tick, saved at once
    function madeTick(kind, key, { label = 'Human Made', title = '', log, after } = {}) {
        if (!madeOf(kind, key)) return null;
        const cb = h('input', { type: 'checkbox', onchange: async () => {
            cb.disabled = true;
            try { takeMade(await call('/api/made', { kind, key, human: cb.checked })); }
            catch (e) { cb.checked = !cb.checked; if (log) logTo(log, 'Error: ' + e.message); }
            cb.disabled = false;
            madeChanged();
            after?.();
        } });
        cb.checked = made[kind].has(key);
        return h('label', { class: 'bw-row bw-sub bw-made', title: title || (kind === 'images' ? 'This picture was made by people, not with AI. It counts wherever the picture is used' : 'This text was written by people, not with AI') }, cb, label);
    }
    // What the open tab shows of the marks, again
    function madeChanged() {
        if (state.tab === 'scenes') { fillSceneNodes(); drawSceneMade(); }
        else if (state.tab === 'paths') { if (pa.paths) drawTree(pa.paths); }
        else if (state.tab === 'events') drawEventList();
        else if (state.tab === 'characters') { if (chr.loaded) drawCharList(); }
        else if (state.tab === 'countries') { if (co.loaded) drawCountryList(); }
        else if (state.tab === 'images') loadImTargets();
    }

    // ---- shared widgets ---------------------------------------------------------------------
    function problemList(box, problems, editor) {
        box.replaceChildren();
        if (box === sc.problems && problems) problems = withPortraits(problems);
        if (box === sc.problems) { sc.lastProblems = problems || []; renderScenePreview(); sc.aids?.refresh(); keepSoon('scene'); }
        if (!problems) return;
        if (!problems.length) {
            box.append(h('div', { class: 'bw-sub bw-ok', text: 'No problems found.' }));
            return;
        }
        const n = s => problems.filter(p => p.severity === s).length;
        box.append(h('div', { class: 'bw-sub' }, `${n('error')} error(s), ${n('warning')} warning(s), ${n('note')} note(s)`));
        for (const p of problems) {
            box.append(h('div', { class: `bw-prob ${p.severity}`, title: 'Click to go to the line', onclick: () => (editor === ct.editor && ct.view === 'form') ? gotoBlockLine(p.line) : editor === sc.editor ? sceneGoto(p.line) : gotoLine(editor, p.line) },
                h('span', { class: 'sev', text: p.severity }), h('span', { class: 'ln', text: p.line ? `line ${p.line}` : '' }),
                h('span', {}, p.block ? h('b', { text: p.block + ': ' }) : null, p.message),
                p.fix ? h('button', { class: 'bw-btn small', title: p.fix.title, onclick: e => { e.stopPropagation(); p.fix.run(); } }, p.fix.label) : null));
        }
    }
    // The portraits a scene still needs, among the checker's problems (yarn_tools.js works them out; each can be added from here).
    function withPortraits(problems) {
        const scene = sc.aids?.read(sceneText());
        if (!scene?.plan.length) return problems;
        const now = scene.plan.filter(f => !f.then), at = f => scene.lines[f.line - 1].speaker, short = new Set(scene.plan.map(at));
        const canFix = state.scene.view === 'draft' && !sc.editor.readOnly;
        const nm = id => aidPeople().person(id)?.name || id;
        const mine = now.map(f => ({ severity: 'warning', line: f.line,
            message: `${f.person.name}${f.guess ? ` (or whoever \u201c${at(f)}\u201d is)` : ''} speaks ${f.maybe ? 'and is on the stage only after some of the choices' : 'without being on the stage'}. They'd go on the ${f.slot}${f.out.length ? `, in place of ${f.out.map(nm).join(' or ')}` : ''}.`,
            fix: canFix ? { label: `Put on the ${f.slot}`, title: `<<show_portrait ${f.slot} ${f.person.id}>> above line ${f.line}`, run: () => { sc.aids.refresh(); const x = sc.aids.state().plan.find(y => y.person.id === f.person.id && !y.then); if (x) sc.aids.addFix(x); checkScene(); } } : null }));
        // A short name the plan knows ("Kennedy") isn't a stranger, whatever the checker says about it.
        const rest = problems.filter(p => ![...short].some(s => p.message.startsWith(`'${s}'`) && p.message.includes('isn\'t a character in the game')));
        return [...rest, ...mine];
    }

    function gotoLine(ta, line) {
        if (!line) return;
        const lines = ta.value.split('\n');
        let pos = 0;
        for (let i = 0; i < Math.min(line - 1, lines.length); i++) pos += lines[i].length + 1;
        ta.focus();
        ta.setSelectionRange(pos, pos + (lines[line - 1] || '').length);
        const lh = parseFloat(getComputedStyle(ta).lineHeight) || 20;
        ta.scrollTop = Math.max(0, (line - 4) * lh);
    }

    function showModal(title, text, extra = []) {
        const m = h('div', { class: 'bw-modal', onclick: e => { if (e.target === m) m.remove(); } },
            h('div', {}, h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: title }), ...extra,
                h('button', { class: 'bw-btn small', onclick: () => navigator.clipboard?.writeText(text) }, 'Copy'),
                h('button', { class: 'bw-btn small', onclick: () => m.remove() }, 'Close')),
            h('pre', { text })));
        document.body.append(m);
    }

    // A filter box over rows to tap or click ({value, text, label?} items with a picture of the game's at value): the
    // Images tab's Game flag... / Game portrait... and the Character Editor's portrait and flag. Not a <select size=8>:
    // phones show that as their own picker, where tapping a choice never reached the page, so only Enter with a single
    // match left could pick (Dec 2026: Flag_DE couldn't be picked on a phone because Flag_DE_Speer also matched).
    // Enter picks the highlighted row (arrow keys move it); a name typed out in full comes first.
    // toggles (optional): {options: [{value, label, test}], value, onChange}: checkboxes over the filter that narrow
    // the rows to those passing test, at most one ticked (ticking one unticks the others), e.g. Only leaders.
    function rowPicker({ items, placeholder, onPick, onClose, toggles }) {
        const filter = h('input', { type: 'search', placeholder });
        const list = h('div', { class: 'bw-pick', role: 'listbox' });
        let hits = [], active = -1;
        const boxes = (toggles?.options || []).map(o => {
            const cb = h('input', { type: 'checkbox' });
            cb.checked = toggles.value === o.value;
            return { o, cb };
        });
        for (const b of boxes) b.cb.addEventListener('change', () => {
            if (b.cb.checked) for (const x of boxes) if (x !== b) x.cb.checked = false;
            toggles.onChange?.(b.cb.checked ? b.o.value : '');
            fill();
        });
        const madeSel = made.on ? h('select', { 'aria-label': 'AI or Human Made', onchange: () => { store('pickMade', madeSel.value); fill(); } }) : null;
        if (madeSel) options(madeSel, [['', 'AI and Human Made'], ['ai', 'AI'], ['human', 'Human Made']], store('pickMade') || '');
        const pool = () => {
            const on = boxes.find(b => b.cb.checked), found = on ? items.filter(on.o.test) : items;
            return madeSel?.value ? found.filter(it => madeOf('images', it.value) === madeSel.value) : found;
        };
        const pick = it => { if (it) onPick(it); };
        const mark = () => [...list.children].forEach((el, n) => {
            el.classList.toggle('on', n === active);
            if (n === active) el.scrollIntoView({ block: 'nearest' });
        });
        const fill = () => {
            const q = filter.value.trim().toLowerCase();
            const words = q.split(/\s+/).filter(Boolean);
            const found = pool().filter(it => words.every(w => it.text.toLowerCase().includes(w)));
            const exact = found.filter(it => it.text.toLowerCase() === q || (it.label || '').toLowerCase() === q);
            hits = [...exact, ...found.filter(it => !exact.includes(it))].slice(0, 300);
            active = hits.length ? 0 : -1;
            list.replaceChildren(...(hits.length ? hits.map(it => h('button', { type: 'button', class: 'bw-pickitem', role: 'option', title: it.value, onclick: () => pick(it) },
                h('img', { src: artUrl(it.value), loading: 'lazy', alt: '' }), h('span', { class: 'grow', text: it.text }), madeBadge(madeOf('images', it.value))))
                : [h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Nothing matches.' })]));
            if (found.length > hits.length) list.append(h('div', { class: 'bw-sub', style: 'padding:8px', text: `…and ${found.length - hits.length} more: type more of the name.` }));
            mark();
        };
        filter.addEventListener('input', fill);
        filter.addEventListener('keydown', e => {
            if (e.key === 'ArrowDown' && hits.length) { e.preventDefault(); active = Math.min(active + 1, hits.length - 1); mark(); }
            else if (e.key === 'ArrowUp' && hits.length) { e.preventDefault(); active = Math.max(active - 1, 0); mark(); }
            else if (e.key === 'Enter') { e.preventDefault(); pick(hits[active]); }
            else if (e.key === 'Escape') onClose();
        });
        fill();
        const el = h('div', { class: 'bw-col', style: 'gap:4px;margin-top:4px' },
            boxes.length ? h('div', { class: 'bw-row', style: 'flex-wrap:wrap' }, ...boxes.map(b => h('label', { class: 'bw-row bw-sub' }, b.cb, b.o.label))) : null,
            madeSel, filter, list,
            h('div', { class: 'bw-row' }, h('button', { class: 'bw-btn small', onclick: onClose }, 'Close')));
        return { el, focus: () => filter.focus() };
    }

    function logTo(box, msg) {
        box.textContent += (box.textContent ? '\n' : '') + msg;
        box.scrollTop = box.scrollHeight;
    }

    function genControls(onGenerate, onPreview) {
        const gen = h('button', { class: 'bw-btn primary', onclick: onGenerate }, 'Generate');
        const stop = h('button', { class: 'bw-btn', disabled: true, onclick: () => call('/api/cancel', {}).catch(() => {}) }, 'Stop');
        const prev = h('button', { class: 'bw-btn', onclick: onPreview }, 'Preview prompt');
        return { gen, stop, prev, row: h('div', { class: 'bw-row' }, gen, stop, prev) };
    }
    const allGen = [];
    function setRunning(on) {
        state.running = on;
        for (const g of allGen) { g.gen.disabled = on; g.stop.disabled = !on; }
        exportBtn.disabled = on;
        publishBtn.disabled = on;
        sc.apply.disabled = on;
    }

    function tempInput(key) {
        const t = h('input', { type: 'number', min: '0', max: '2', step: '0.05', value: store(key) || '0.8' });
        t.addEventListener('change', () => store(key, t.value));
        return t;
    }

    // =============================== WRITING AIDS ==========================================
    // What yarn_tools.js needs to know about this game: the commands (from the game's scripts), the flags, counters,
    // events, wars... (/api/scene-kit) and the characters (the Characters tab's list). Read once, again after a save.
    const kit = { data: null, asked: null, peopleFrom: null, people: null, attached: [] };
    async function loadKit(force = false) {
        if (!YT || (kit.data && !force)) return;
        kit.asked ||= call('/api/scene-kit').then(d => { kit.data = d; }).catch(e => logTo(sc.log, 'The command list could not be read: ' + e.message)).finally(() => { kit.asked = null; });
        await kit.asked;
        refreshAids();
    }
    function refreshAids() {
        kit.attached = kit.attached.filter(a => a.ta === sc.editor || a.ta.isConnected);
        for (const a of kit.attached) a.aids.refresh();
    }
    let peopleWait = null;
    const peopleReady = () => (peopleWait ||= loadCharacters().finally(() => { peopleWait = null; }));

    const words = s => String(s).toLowerCase().split(/[\s\-]+/).filter(Boolean);
    const NOBODY = { byId: new Map(), list: [], person: () => null, resolve: () => ({ person: null, how: 'none', guesses: [] }), matches: () => false };
    // Who is who: by asset name, and by the name a line starts with (the same rule as the game's VNDialogueView: the
    // speaker's label is the name, or part of it, of someone on the stage).
    function aidPeople() {
        if (!chr.loaded) {
            if (!kit.peopleAsked) { kit.peopleAsked = true; peopleReady().then(() => { if (chr.loaded) refreshAids(); }); }
            return NOBODY;
        }
        if (kit.peopleFrom === chr.list) return kit.people;
        const byId = new Map(), byName = new Map();
        const list = chr.list.map(c => ({ id: c.asset, name: c.name, key: c.key, iso: c.iso, leader: c.leader, badge: c.leader ? 'Leader' : 'Non-leader', cls: c.leader ? 'leader' : 'other',
            icon: c.icon && !c.icon.startsWith('?') ? artUrl(c.icon) : '', pic: !!c.icon && !/ZZ_Unknown/i.test(c.icon), detail: [c.asset, c.country_name || state.catalog?.countries?.find(x => x.iso === c.iso)?.name].filter(Boolean).join(' \u00b7 ') }));
        for (const p of list) {
            byId.set(p.id.toLowerCase(), p);
            const n = p.name.toLowerCase();
            if (!byName.has(n)) byName.set(n, []);
            byName.get(n).push(p);
        }
        const person = id => byId.get(String(id).toLowerCase()) || null;
        const home = (p, iso) => !!iso && p.iso.split('_')[0] === iso;
        const matches = (label, p) => { const low = label.trim().toLowerCase(), n = p.name.trim().toLowerCase(); return !!n && !!low && (n.includes(low) || low.includes(n)); };
        const resolve = (label, onStage, iso, inScene = []) => {
            const low = label.trim().toLowerCase();
            for (const id of onStage) { const p = person(id); if (p && matches(label, p)) return { person: p, how: 'stage' }; }
            const same = byName.get(low);
            if (same) return { person: same.find(p => home(p, iso)) || same[0], how: 'name' };
            for (const id of inScene) { const p = person(id); if (p && matches(label, p)) return { person: p, how: 'scene' }; }
            const ws = words(low), last = ws[ws.length - 1];
            const near = list.filter(p => { const n = words(p.name); return ws.every(w => n.includes(w)) || (home(p, iso) && last.length > 3 && n[n.length - 1] === last); });
            const at = near.filter(p => home(p, iso));
            const guesses = [...at.filter(p => p.leader), ...at.filter(p => !p.leader), ...near.filter(p => !home(p, iso))];
            return { person: null, how: 'none', guesses: guesses.length > 6 && !home(guesses[0], iso) ? [] : at.length ? guesses.slice(0, Math.max(2, Math.min(6, at.length))) : guesses.slice(0, 2) };
        };
        kit.peopleFrom = chr.list;
        kit.people = { byId, list, person, resolve, matches };
        return kit.people;
    }

    // The aids on one text box. title(): the scene's or path's id, whose country and leader come first in every list.
    function attachAids(ta, title, onInsertToggle) {
        if (!YT) return null;
        const iso = () => (title() || '').split('_')[0];
        const near = v => { const t = (title() || '').split('_'); return t.length > 1 && v.startsWith(`${t[0]}_${t[1]}`) ? 0 : t[0] && v.startsWith(t[0] + '_') ? 2 : 6; };
        const pairs = list => (list || []).map(([value, label]) => ({ value, label, rank: near(value) }));
        const minor = () => (kit.data?.speakers || []).filter(([w]) => !aidPeople().resolve(w, [], iso()).person);
        const asSpeaker = here => {
            const on = new Set(here.map(i => String(i).toLowerCase()));
            return [...aidPeople().list.map(p => ({ ...p, value: p.name, detail: p.detail + (on.has(p.id.toLowerCase()) ? ' \u00b7 on stage' : ''), rank: on.has(p.id.toLowerCase()) ? 0 : p.iso.split('_')[0] === iso() ? 2 : 6 })),
                ...minor().map(([w, n]) => ({ value: w, badge: 'not in the game', cls: 'none', detail: `${n} line${n === 1 ? '' : 's'} in other scenes`, rank: 7 }))];
        };
        const slotOf = s => ({ 1: 'left', 2: 'right' }[s] || String(s).toLowerCase());
        const game = {
            indent: '\t',
            offStage: 'so neither portrait is picked out',
            slots: ['left', 'right'],
            main() {         // the leader the scene belongs to: US_Nixon for US_Nixon_FreedomRiders
                const t = (title() || '').split('_');
                for (let n = t.length; n > 1; n--) { const p = aidPeople().person(t.slice(0, n).join('_')); if (p) return p.id; }
                return null;
            },
            matches: (label, p) => aidPeople().matches(label, p),
            showLine: (slot, p) => `<<show_portrait ${slot} ${p.id}>>`,
            scene: () => title() || '',
            skipped: () => (store('voices.' + (title() || '')) || '').split(' ').filter(Boolean),
            skip(id, on) {
                const ids = new Set(this.skipped());
                if (on) ids.add(id); else ids.delete(id);
                store('voices.' + (title() || ''), [...ids].join(' ') || null);
            },
            searchHint: 'Find a command, e.g. fate, counter, war\u2026',
            commands: () => kit.data?.commands || [],
            functions: () => kit.data?.functions || [],
            person: id => aidPeople().person(id),
            resolve: (label, here, inScene) => {
                const r = aidPeople().resolve(label, here, iso(), inScene);
                return r.person ? r : { ...r, known: (kit.data?.speakers || []).some(([w]) => w.toLowerCase() === label.trim().toLowerCase()) };
            },
            speakers: asSpeaker,
            stage(cmd, args, slots) {
                if (cmd === 'show_portrait' && args.length > 1) slots.set(slotOf(args[0]), new Set([aidPeople().person(args[1])?.id || args[1]]));
                else if (cmd === 'hide_portrait') { if (slotOf(args[0] || 'all') === 'all') slots.clear(); else slots.delete(slotOf(args[0])); }
                else if (cmd === 'clear_portraits') slots.clear();
            },
            items(kind, ctx) {
                const d = kit.data;
                if (!d) return [];
                const there = s => [...(ctx.slots?.get(s) || [])].map(i => aidPeople().person(i)?.name || i).join(' or ');
                if (kind === 'slot' || kind === 'slot_all') return [...['left', 'right'].map(s => ({ value: s, label: there(s) ? `${there(s)} is there` : 'free' })), ...(kind === 'slot_all' ? [{ value: 'all', label: 'both' }] : [])];
                if (kind === 'portrait') return aidPeople().list.map(p => ({ ...p, value: p.id, label: p.name, show: p.name, rank: p.iso.split('_')[0] === iso() ? 2 : 6 }));
                if (kind === 'speaker') return asSpeaker(ctx.onStage || []);
                if (kind === 'flag') return pairs(d.flags);
                if (kind === 'counter') return d.counters.map(c => ({ value: c.key, label: c.label, detail: c.max !== undefined ? `${c.min} to ${c.max}` : '', rank: Math.max(0, near(c.key) - (c.shown ? 1 : 0)) }));
                if (kind === 'event') return pairs(d.events);
                if (kind === 'path') return pairs(d.paths);
                if (kind === 'node') return pairs(d.nodes);
                if (kind === 'iso') return d.countries.map(([value, label]) => ({ value, label, rank: value === iso() ? 0 : 5 }));
                if (kind === 'faction') return pairs(d.factions);
                if (kind === 'war') return d.wars.map(w => ({ value: w.id, label: w.name, detail: w.sides.join(' against '), rank: near(w.id) }));
                if (kind === 'side') {
                    const w = d.wars.find(x => (ctx.args || []).some(a => String(a).toLowerCase() === x.id.toLowerCase()));
                    return [...(w ? w.sides : ['', '']).map((n, i) => ({ value: String(i), label: n })), ...(ctx.name === 'end_war' ? [{ value: '-1', label: 'nobody wins' }] : [])];
                }
                return (d.used[ctx.name]?.[ctx.index] || []).map((value, i) => ({ value, rank: Math.min(9, i) }));
            },
            actions(c, tools) {
                const p = c.person;
                if (!p) return [{ label: 'Make a character', title: 'Opens a new character with this name in the Characters tab', run: () => { switchTab('characters'); peopleReady().then(() => newCharacter({ name: [...c.labels][0], iso: iso(), leader: false })); } }];
                const show = side => ({ label: `Put on stage ${side}`, title: c.offStage ? `Adds the line above their first line without a portrait (line ${c.offLine})` : 'Adds the line after the cursor',
                    run: () => c.offStage ? tools.insertAbove(c.offLine, [`<<show_portrait ${side} ${p.id}>>`]) : tools.insertLines([`<<show_portrait ${side} ${p.id}>>`]) });
                return [show('left'), show('right'), { label: 'Open character', title: 'In the Characters tab', run: () => { switchTab('characters'); openCharacter(p.key); } }];
            },
        };
        const aids = YT.attach(ta, game, { host: shell, onInsertToggle });
        kit.attached.push({ ta, aids });
        return aids;
    }

    // ---- unsaved text is kept in this browser (per scene and per draft) until it is saved
    const KEEP = {
        scene: { id: () => state.scene.streaming ? '' : state.scene.title, text: () => sceneText(), saved: () => state.scene.saved, box: () => sc.kept, from: () => state.scene.base,
            put: t => { if (state.scene.view !== 'draft') setSceneView('draft'); sc.editor.value = t; state.scene.base = state.scene.otherBase; drawAge(); checkScene(); } },
        content: { id: () => state.content.streaming || state.content.apart ? '' : state.content.name || '(new)', text: () => ct.editor.value, saved: () => state.content.saved, box: () => ct.kept,
            put: async t => { ct.editor.value = t; ct.cur = null; markUnsaved(); await refreshForm(); checkDraft(); } },
    };
    const mark = s => { let x = 5381; for (let i = 0; i < s.length; i++) x = (x * 33 ^ s.charCodeAt(i)) >>> 0; return `${s.length}.${x}`; };
    function keepNow(which) {
        const k = KEEP[which], id = k.id();
        clearTimeout(k.timer);
        if (!id) return false;
        const key = `buf.${which}.${id}`, text = k.text();
        if (text === k.saved()) { if (!k.offered) store(key, null); return true; }
        k.offered = false;
        const was = keptBuf(which, id), same = was && was.text === text && was.base === mark(k.saved());       // kept again unchanged: typed when it was
        const value = JSON.stringify({ text, base: mark(k.saved()), at: same ? was.at : Date.now(), from: k.from?.() || (same ? was.from : undefined) });
        store(key, value);
        return store(key) === value && id !== '(new)';
    }
    function keepSoon(which) { clearTimeout(KEEP[which].timer); KEEP[which].timer = setTimeout(() => keepNow(which), 500); }
    function unkeep(which, id) { clearTimeout(KEEP[which].timer); KEEP[which].offered = false; if (id) store(`buf.${which}.${id}`, null); keptNote_(which, null); }
    function keptBuf(which, id) { try { return JSON.parse(store(`buf.${which}.${id}`) || 'null'); } catch { return null; } }
    // {text: what to show, other: the version not shown, stale: the saved one changed since, at}
    function keptText(which, id, saved) {
        clearTimeout(KEEP[which].timer);
        KEEP[which].offered = false;
        const b = keptBuf(which, id);
        if (!b || b.text === saved) return null;
        const stale = b.base !== mark(saved);
        KEEP[which].offered = stale;
        return { text: stale ? saved : b.text, other: stale ? b.text : saved, stale, at: b.at, from: b.from };
    }
    function keptNote_(which, kept) {
        const k = KEEP[which], box = k.box();
        box.style.display = kept ? '' : 'none';
        if (!kept) { box.replaceChildren(); return; }
        const when = new Date(kept.at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
        box.replaceChildren(h('span', { class: 'grow', text: kept.stale ? `There is unsaved text from ${when}, from before the saved version changed.` : `Your unsaved text from ${when} is back.` }),
            h('button', { class: 'bw-btn small', onclick: () => { k.offered = false; box.style.display = 'none'; k.put(kept.other); } }, kept.stale ? 'Use the unsaved text' : 'Go back to the saved version'),
            h('button', { class: 'bw-btn small', onclick: () => { k.offered = false; box.style.display = 'none'; keepNow(which); } }, 'OK'));
    }

    // A draft that never got a name comes back with (new draft).
    function keptNew() {
        const kept = keptText('content', '(new)', '');
        if (kept) { ct.editor.value = kept.text; ct.cur = null; markUnsaved(); refreshForm(); }
        keptNote_('content', kept);
    }

    // ---- the Story panel beside a scene: what came before, what this scene sets, its developer notes
    // A draft to write in: the Draft view in Edit mode, starting from the project's version if there is none yet.
    function readyToWrite() {
        if (!state.scene.title) { logTo(sc.log, 'Pick a scene first.'); return false; }
        if (state.scene.view !== 'draft') setSceneView('draft');
        if (sc.mode !== 'edit') setSceneMode('edit');
        if (!sc.editor.value.trim()) {
            sceneFromProject(state.scene.original);
            logTo(sc.log, 'There was no draft yet, so it starts from the project\u2019s version.');
            checkScene();
        }
        sc.aids.refresh();
        return true;
    }
    function sceneInsert() { if (readyToWrite()) sc.aids.toggleInsert(); }
    function startFromNotes() {
        if (!state.scene.title) return;
        if (sceneText().trim() && !confirm('Replace the draft in the editor with the project\u2019s notes?')) return;
        setSceneView('draft');
        sceneFromProject(state.scene.original.split('\n').map(l => l.replace(/(\s+#line:\w+)+\s*$/, '').replace(/^(\s*)Dev Note:\s*/i, '$1// Note: ')).join('\n'));
        checkScene();
    }
    async function loadStory(title) {
        sc.notesBtn.style.display = /^\s*Dev Note:/im.test(state.scene.original) ? '' : 'none';
        if (!YT) return;
        if (sc.ctx?.title !== title) { sc.ctx = null; drawStory(); }
        try {
            const c = await call(`/api/scene-context?title=${encodeURIComponent(title)}`);
            if (state.scene.title === title) { sc.ctx = c; drawStory(); }
        } catch (e) { sc.story.replaceChildren(h('div', { class: 'bw-sub', text: e.message })); }
    }
    function drawStory() {
        sc.story.style.display = YT && sc.storyOn ? '' : 'none';
        sc.storyBtn.classList.toggle('on', sc.storyOn);
        if (!YT || !sc.storyOn) return;
        const c = sc.ctx, tab = store('sc.storyTab') === 'notes' ? 'notes' : 'story';
        const seg = h('div', { class: 'bw-seg' }, [['story', 'Story so far'], ['notes', 'Notes']].map(([id, label]) =>
            h('button', { class: id === tab ? 'on' : '', onclick: () => { store('sc.storyTab', id); drawStory(); } }, label)));
        const body = h('div', { class: 'bw-storybody' });
        sc.story.replaceChildren(seg, body);
        if (!state.scene.title) { body.append(h('div', { class: 'bw-sub', text: 'Pick a scene.' })); return; }
        if (tab === 'notes') {
            // The project's version, short: what still has to be written, and the options with what they do
            let any = false;
            for (const l of YT.parseLines(state.scene.original)) {
                if (l.kind === 'say' && /^dev\s*note$/i.test(l.speaker)) body.append(h('p', { style: `margin-left:${l.indent * 3}px`, text: l.text }));
                else if (l.kind === 'option') body.append(h('p', { class: 'opt', style: `margin-left:${l.indent * 3}px`, text: '\u25b8 ' + l.text }));
                else if (l.kind === 'cmd' && !['show_portrait', 'hide_portrait', 'clear_portraits', 'wait'].includes(l.cmd)) body.append(h('p', { class: 'fx', style: `margin-left:${l.indent * 3}px`, text: `${l.cmd} ${l.rest}` }));
                else continue;
                any = true;
            }
            if (!any) body.append(h('div', { class: 'bw-sub', text: 'The project\u2019s version has no developer notes.' }));
            return;
        }
        if (!c) { body.append(h('div', { class: 'bw-sub', text: 'Reading\u2026' })); return; }
        const link = p => p.scene ? h('button', { class: 'bw-link', title: `${p.id} \u00b7 ${p.date}`, onclick: () => gotoScene(p.scene) }, p.name || p.id) : h('span', { title: p.id, text: p.name || p.id });
        const st = p => h('span', { class: `bw-badge ${p.draft ? 'draft' : p.state}`, text: p.draft ? 'draft' : p.state === 'notes' ? 'dev notes' : p.state || 'no scene' });
        const row = p => h('div', { class: 'bw-storyrow' }, link(p), h('span', { class: 'bw-sub', text: p.date }), st(p));
        const ask = f => h('button', { class: 'bw-btn small', title: `Adds <<if flag("${f.key}")>> \u2026 <<endif>> at the cursor`, onclick: () => { if (readyToWrite()) sc.aids.insertLines([`<<if flag("${f.key}")>>`, '\t\u0001', '<<endif>>']); } }, '+ if');
        const head = t => h('h4', { text: t });
        if (c.path) {
            body.append(h('div', {}, h('b', { text: c.path.leader_name || c.path.leader }), h('span', { class: 'bw-sub', text: ` \u00b7 ${c.path.written} of ${c.path.total} scenes written` })),
                h('div', {}, h('button', { class: 'bw-btn small', onclick: () => gotoPath(c.path) }, 'Show in the tree')));
            body.append(head('Before this scene'));
            if (!c.before.length) body.append(h('div', { class: 'bw-sub', text: 'Nothing: this path has no prerequisites.' }));
            for (const p of c.before) body.append(row(p), ...(p.either ? [h('div', { class: 'bw-sub', text: 'Maybe: another path can be done instead.' })] : []),
                ...p.sets.flatMap(f => f.options.map(o => h('div', { class: 'bw-storyflag' }, h('div', { class: 'grow' }, h('div', { text: o || 'Always' }), h('code', { text: f.key })), ask(f)))));
        } else body.append(h('div', { class: 'bw-sub', text: 'Not a path\u2019s scene, so nothing is known about what comes before it.' }));
        body.append(head('What this scene sets'));
        if (!c.sets.length) body.append(h('div', { class: 'bw-sub', text: 'No flags.' }));
        for (const f of c.sets) {
            const by = f.readers.map(r => r.kind === 'scene' ? h('button', { class: 'bw-link', onclick: () => gotoScene(r.id) }, r.name || r.id) : h('span', { text: `${r.kind} ${r.name || r.id}` }));
            body.append(h('div', { class: 'bw-storyflag' }, h('div', { class: 'grow' }, h('code', { text: f.key }),
                h('div', { class: 'bw-sub' }, by.length ? 'Matters in: ' : 'Nothing asks for it yet.', ...by.flatMap((b, i) => i ? [', ', b] : [b])))));
        }
        if (c.after.length) body.append(head('After it'), ...c.after.map(row));
        if (c.excludes.length) body.append(head('Rules out'), ...c.excludes.map(row));
    }
    // A scene opened from the tree, a path's form or the Story panel, with the lists on the left set to it.
    async function gotoScene(title) {
        const c = state.catalog.scenes.find(x => x.files.some(f => f.nodes.some(n => n.title === title)));
        if (!c) { logTo(state.tab === 'scenes' ? sc.log : ct.log, `${title} has no scene in the project yet.`); return; }
        const f = c.files.find(x => x.nodes.some(n => n.title === title));
        switchTab('scenes');
        store('sc.country', c.tag);
        store('sc.file', f.file);
        sc.country.value = c.tag;
        fillSceneFiles();
        await openScene(title);
        sc.list.querySelector('.on')?.scrollIntoView({ block: 'nearest' });
    }
    function gotoPath(p) {
        pa.country.value = p.iso;
        store('pa.country', pa.country.value);
        options(pa.leader, leaderItems(pa.country.value, false), p.leader);
        store('pa.leader', pa.leader.value);
        pa.mark = p.id;
        switchTab('paths');
    }
    // The scene box of a new path, with the same aids.
    function pathSceneBox(m) {
        const ta = bindArea(m, 'scene', { rows: 12, class: 'mono', spellcheck: 'false', placeholder: 'The scene that opens when the path is done. Empty: the export writes a developer-note scene.' });
        const aids = attachAids(ta, () => m.id, on => btn.classList.toggle('primary', on));
        const btn = h('button', { class: 'bw-btn', title: 'Add a command, a line or a condition on a new line', onclick: () => aids.toggleInsert() }, '+ Insert');
        if (!aids) return [ta];
        loadKit();
        return [h('div', { class: 'bw-row' }, btn), aids.strip, aids.insertPanel, ta, aids.status];
    }

    // =============================== SCENES ================================================
    const sc = {};
    sc.country = h('select', { onchange: () => { store('sc.country', sc.country.value); fillSceneFiles(); } });
    sc.file = h('select', { onchange: () => { store('sc.file', sc.file.value); fillSceneNodes(); } });
    sc.onlyNotes = h('input', { type: 'checkbox', onchange: () => fillSceneNodes() });
    sc.onlyNotes.checked = store('sc.onlyNotes') === '1';
    sc.onlyNotes.addEventListener('change', () => store('sc.onlyNotes', sc.onlyNotes.checked ? '1' : '0'));
    sc.list = h('div', { class: 'bw-list' });
    sc.made = madeFilter('sc.made', 'Writing', () => fillSceneNodes());
    sc.madeBox = h('span');
    function drawSceneMade() { sc.madeBox.replaceChildren(madeTick('scenes', state.scene.title, { log: sc.log }) || ''); }
    sc.info = h('div', { class: 'bw-info', text: 'Pick a scene.' });
    sc.brief = h('textarea', { rows: 5, placeholder: 'Optional: what to emphasise, the mood, who else is in the room, how it should land. Ask for new options here too ("add an extreme option", "add a middle way to question 2"). The node, the path, the country\u2019s design note and its stats are sent automatically.' });
    // Two ways to write a scene (Dec 2026): plain narration in the third person, or a visual novel that is mostly dialogue. The
    // lengths mean different things in each, so their labels follow the style.
    const LENGTHS = {
        narration: { lines: ['Short (3-5 text boxes)', 'Medium (5-7 text boxes)', 'Long (9-11 text boxes)'], branches: ['Full (2 text boxes)', 'Long (3-4 text boxes)', 'Short (1 text box)'] },
        novel: { lines: ['Short (20-35 lines)', 'Medium (30-50 lines)', 'Long (50-80 lines)'], branches: ['Full (6-12 lines, with push-back)', 'Long (10-18 lines)', 'Short (1-3 lines, faster)'] },
    };
    // Two more, offered when the helper knows them (status.scene_modes): Build on my draft, for a scene that is written (the model
    // tags, the designer decides, the code puts it together), and Event, which writes from the notes with real events from the
    // reference folder as its examples (scene_event.py) and gives three drafts to pick from.
    const STYLES = [['build', 'Build on my draft (keeps your words)'], ['event', 'Event, told the way TNO and Red Flood tell theirs'], ['narration', 'Narration (third person, little or no dialogue)'], ['novel', 'Visual novel (mostly dialogue)']];
    sc.style = h('select', { title: 'Build on my draft: the model marks what to keep, trim or cut in what you wrote, you decide, and it only adds what is missing. Event: written from your notes, with real events from TNO and Red Flood in front of the model as examples; you pick one of three. Narration: tells what happened and what has to be decided, in plain third person. Visual novel: people talk, thirty lines or more.', onchange: () => { if (sc.style.value !== 'build') store('sc.style', sc.style.value); styleLabels(); } });
    sc.modes = null;
    // After the first status, and again when the helper was restarted with another version.
    function setStyles(modes) {
        if (sc.modes === modes.join()) return;
        sc.modes = modes.join();
        const keep = sc.style.value;
        sc.style.replaceChildren(...STYLES.filter(([v]) => !['build', 'event'].includes(v) || modes.includes(v)).map(([v, t]) => h('option', { value: v, text: t })));
        if ([...sc.style.options].some(o => o.value === keep)) sc.style.value = keep; else pickStyle();
        styleLabels();
    }
    // A written scene opens on Build, so that Generate never writes over the designer's text by itself; notes open on the style used last.
    function pickStyle() {
        const has = v => [...sc.style.options].some(o => o.value === v);
        const mine = state.scene.title ? (sceneText().trim() || state.scene.original || '') : '';
        sc.style.value = has('build') && proseLines(mine) >= 4 && !/Dev Note:/.test(mine) ? 'build' : has(store('sc.style')) ? store('sc.style') : 'narration';
        styleLabels();
    }
    const proseLines = text => String(text).split('\n').filter(l => l.trim() && !/^\s*(<<|->|\/\/|title:|---|===|Dev Note)/.test(l)).length;
    sc.planOther = h('div', { class: 'bw-sub', style: 'display:none', text: 'This plan was made for the other writing style. Press Clear, or Plan first for a new one.' });
    function styleLabels() {
        const v = sc.style.value, own = v === 'event' || v === 'build';
        if (sc.planBox) {
            for (const el of [sc.planBox, sc.linesBox, sc.branchBox, sc.newBox, sc.g.prev]) el.style.display = own ? 'none' : '';
            sc.eventBox.style.display = v === 'event' ? '' : 'none';
            sc.buildBox.style.display = v === 'build' ? '' : 'none';
            sc.thinkRow.style.visibility = own ? 'hidden' : '';
            sc.g.gen.textContent = v === 'event' ? 'Write three drafts' : v === 'build' ? 'Mark up my draft' : 'Generate';
        }
        if (own) return;
        const l = LENGTHS[v];
        [...sc.lines.options].forEach((o, i) => { o.textContent = l.lines[i]; });
        [...sc.branches.options].forEach((o, i) => { o.textContent = l.branches[i]; });
        planStyle();
    }
    // A plan with a POV line is a visual novel's, one with a SITUATION line is for narration.
    function planStyle() {
        if (!['narration', 'novel'].includes(sc.style.value)) return;
        const other = sc.style.value === 'narration' ? /^\s*POV\s*:/m : /^\s*SITUATION\s*:/m;
        sc.planOther.style.display = other.test(sc.plan.value) ? '' : 'none';
    }
    sc.lines = h('select', {}, [['20-35', 'Short (20-35 lines)'], ['30-50', 'Medium (30-50 lines)'], ['50-80', 'Long (50-80 lines)']].map(([v, t]) => h('option', { value: v, text: t })));
    sc.lines.value = store('sc.lines') || '30-50';
    sc.lines.addEventListener('change', () => store('sc.lines', sc.lines.value));
    sc.temp = tempInput('sc.temp');
    sc.allowNew = h('input', { type: 'checkbox', onchange: () => store('sc.allowNew', sc.allowNew.checked ? '1' : '0') });
    sc.allowNew.checked = store('sc.allowNew') === '1';
    // Shown while the loaded model can think (KoboldCpp started with --jinjathink false): slower, and the better scenes.
    sc.think = h('input', { type: 'checkbox', onchange: () => store('sc.think', sc.think.checked ? '1' : '0') });
    sc.think.checked = store('sc.think') !== '0';
    sc.thinkRow = h('label', { class: 'bw-row bw-sub', style: 'display:none', title: 'Before each part, the model thinks about who is in the room, what they want and what was already said. The scene holds together better and takes about twice as long.' },
        sc.think, 'Think before each part (better, about twice as slow)');
    sc.branches = h('select', { title: 'What is written under each option. Narration: what was done and what came of it. Visual novel: the others react to the choice, push back, argue, approve.' },
        [['full', 'Full (6-12 lines, with push-back)'], ['long', 'Long (10-18 lines)'], ['short', 'Short (1-3 lines, faster)']].map(([v, t]) => h('option', { value: v, text: t })));
    sc.branches.value = store('sc.branches') || 'full';
    sc.branches.addEventListener('change', () => store('sc.branches', sc.branches.value));
    sc.g = genControls(() => sc.style.value === 'build' ? openBuild() : sc.style.value === 'event' ? writeDrafts() : generateScene(), () => previewPrompt({ kind: 'scene', title: state.scene.title, brief: sc.brief.value, lines: sc.lines.value, style: sc.style.value, allow_new: sc.allowNew.checked, branches: sc.branches.value, plan: sc.plan.value }));
    allGen.push(sc.g);
    // People and world (Dec 2026): when the scene is set, how each person in it talks, and the notes on the world and the
    // country that go to the model with it. All of them are text files in the tool's guide folder, edited here.
    sc.guide = h('div', { class: 'bw-guide', style: 'display:none' });
    sc.plan = h('textarea', { rows: 7, spellcheck: 'false', placeholder: 'Empty: Generate plans the scene by itself. Press Plan first to see and change the plan before anything is written.' });
    sc.plan.addEventListener('input', () => keepPlan());
    sc.planFirst = h('button', { class: 'bw-btn small', title: 'Writes only the plan: what the scene is about, who wants which answer and why, what happens after each answer', onclick: () => planScene() }, 'Plan first');
    sc.planClear = h('button', { class: 'bw-btn small', title: 'Generate makes a new plan of its own', onclick: () => { sc.plan.value = ''; keepPlan(); } }, 'Clear');
    sc.planUsed = h('button', { class: 'bw-btn small', style: 'display:none', title: 'Puts the plan the last draft was written from in the box, to change and use again', onclick: () => { sc.plan.value = state.scene.usedPlan || ''; keepPlan(); } }, 'Show the plan it used');
    allGen.push({ gen: sc.planFirst, stop: { disabled: true } });
    const planBox = sc.planBox = h('div', { class: 'bw-field' }, h('label', { text: 'Plan (optional)' }), sc.plan, sc.planOther, h('div', { class: 'bw-row', style: 'flex-wrap:wrap' }, sc.planFirst, sc.planUsed, sc.planClear));
    sc.eventBox = h('div', { class: 'bw-sub', style: 'display:none', text: 'Written from your developer notes (and the brief, if you add one). The examples in front of the model are real events by the writers of TNO and Red Flood, from the text files in the writer\u2019s reference folder. You get up to three drafts to pick from (one that still reads like AI after four tries is left out). The one you use is then cut into short text boxes, a sentence or two each, and whatever is said in it goes to the person who says it. It is at its best when the notes have a scene and people in them; with only a sentence or two, Narration is the safer choice.' });
    sc.buildBox = h('div', { class: 'bw-sub', style: 'display:none', text: 'The model tags every sentence of your scene (keep, trim, move, cut). You change what you like and say what should be added, if anything. What you keep stays word for word, and nothing is replaced until you say so.' });
    sc.linesBox = h('div', { class: 'bw-row' }, h('div', { class: 'grow' }, field('Length', sc.lines)), h('div', { style: 'width:90px' }, field('Temp.', sc.temp)));
    sc.branchBox = field('What follows each option', sc.branches);
    sc.newBox = h('label', { class: 'bw-row bw-sub', title: 'Existing options always keep their flags and counters. New options are planned from your brief first (text, a flag of their own, counters on the scene\u2019s scale), then written into the scene after the existing ones, with their own aftermath. A brief that plainly asks for an option ("add an extreme option") does this even when unticked; tick it when your wording is less direct.' },
        sc.allowNew, 'Add the new options my brief asks for (each with its own flag and counters)');
    const sceneSide = hosted ? h('div', { class: 'bw-col' },
        field('Country', sc.country), field('File', sc.file),
        sc.made.el, h('label', { class: 'bw-row bw-sub' }, sc.onlyNotes, 'Only scenes that are still developer notes'),
        sc.list, sc.info) : h('div', { class: 'bw-col' },
        field('Country', sc.country), field('File', sc.file),
        sc.made.el, h('label', { class: 'bw-row bw-sub' }, sc.onlyNotes, 'Only scenes that are still developer notes'),
        sc.list, sc.info, sc.guide, field('Writing style', sc.style), field('Brief', sc.brief), planBox, sc.eventBox, sc.buildBox,
        sc.linesBox, sc.branchBox, sc.newBox,
        sc.thinkRow,
        sc.g.row);

    sc.title = h('div', { class: 'bw-sub', text: '' });
    sc.viewDraft = h('button', { class: 'on', onclick: () => setSceneView('draft') }, 'Draft');
    sc.viewOrig = h('button', { onclick: () => state.scene.streaming ? logTo(sc.log, 'The model is still writing. The project\u2019s version can be shown when it is done.') : setSceneView('original') }, 'Project');
    sc.editor = h('textarea', { class: 'bw-editor wrap', spellcheck: 'false', placeholder: hosted ? 'Press "Start from the project\u2019s version" to write this scene.' : 'Generate a draft, or press "Start from the project\u2019s version" to edit by hand.' });
    sc.problems = h('div', { class: 'bw-problems' });
    sc.log = h('div', { class: 'bw-log' });
    sc.save = h('button', { class: 'bw-btn', onclick: () => saveScene() }, 'Save draft');
    sc.check = h('button', { class: 'bw-btn', onclick: () => checkScene() }, 'Check');
    sc.apply = hosted
        ? h('button', { class: 'bw-btn primary', onclick: () => applyScene(), title: 'Writes this node into its .yarn file on your branch on GitHub (Cole takes it into the game when he merges your work).' }, 'Save into the game')
        : h('button', { class: 'bw-btn primary', onclick: () => applyScene(), title: 'Writes this node into its .yarn file in the project (backed up first). If Unity is open, it imports it straight away and reports Yarn errors.' }, 'Publish to Unity');
    sc.copy = h('button', { class: 'bw-btn', onclick: () => { setSceneView('draft'); sceneFromProject(state.scene.original); checkScene(); } }, 'Start from the project\u2019s version');
    // Preview (Dec 2026): the scene as it plays (portraits, who speaks, options, what each option does) instead of the
    // Yarn text, like the Divinity Syndrome Yarn Writer's. It shows whichever text Draft / Project shows.
    sc.mode = store('sc.mode') === 'preview' ? 'preview' : 'edit';
    sc.modeEdit = h('button', { class: sc.mode === 'edit' ? 'on' : '', onclick: () => setSceneMode('edit'), title: 'The scene as Yarn text' }, 'Edit');
    sc.modePreview = h('button', { class: sc.mode === 'preview' ? 'on' : '', onclick: () => setSceneMode('preview'), title: 'The scene as it plays: double-click a line to edit it' }, 'Preview');
    sc.preview = h('div', { class: 'bw-scpv', style: sc.mode === 'preview' ? '' : 'display:none' });
    if (sc.mode === 'preview') sc.editor.style.display = 'none';
    sc.lastProblems = [];
    // Writing aids (Dec 2026): who is speaking (Leader / Non-leader), autocomplete, + Insert, and the Story panel beside it.
    sc.aids = attachAids(sc.editor, () => state.scene.title, on => sc.insertBtn.classList.toggle('primary', on));
    sc.insertBtn = h('button', { class: 'bw-btn', title: 'Add a command, a line or a condition on a new line: pick it, fill in its variables', onclick: () => sceneInsert() }, '+ Insert');
    sc.notesBtn = h('button', { class: 'bw-btn', title: 'Start a draft from the project\u2019s version with its developer notes turned into // comments: write under each one (comments are never shown in the game)', onclick: () => startFromNotes() }, 'Notes as comments');
    sc.storyBtn = h('button', { class: 'bw-btn', title: 'What came before this scene, what it sets, and its developer notes', onclick: () => { sc.storyOn = !sc.storyOn; store('sc.story', sc.storyOn ? '1' : '0'); drawStory(); } }, 'Story');
    sc.storyOn = store('sc.story') !== '0' && innerWidth > 1100 || store('sc.story') === '1';
    sc.story = h('aside', { class: 'bw-story', style: YT && sc.storyOn ? null : 'display:none' });
    sc.kept = h('div', { class: 'bw-kept', style: 'display:none' });
    sc.age = h('div', { class: 'bw-kept bw-old', style: 'display:none' });
    sc.editor.addEventListener('input', () => keepSoon('scene'));
    const sceneWork = h('div', { class: 'bw-col', style: 'display:flex;flex-direction:column;gap:10px;flex:1;min-height:0' },
        h('div', { class: 'bw-toolbar' }, h('div', { class: 'bw-seg' }, sc.viewDraft, sc.viewOrig), h('div', { class: 'bw-seg' }, sc.modeEdit, sc.modePreview), sc.aids ? sc.insertBtn : null, sc.copy, sc.notesBtn, h('span', { class: 'sep' }), YT ? sc.storyBtn : null,
            sc.check, sc.save, sc.apply, hosted ? null : h('button', { class: 'bw-btn', onclick: () => call('/api/open-folder', { which: 'scenes' }) }, 'Open folder')),
        h('div', { class: 'bw-row' }, h('div', { class: 'grow' }, sc.title), sc.madeBox), sc.kept, sc.age,
        h('div', { class: 'bw-scrow' }, h('div', { class: 'bw-sccol' }, sc.aids?.strip, sc.aids?.insertPanel, sc.editor, sc.preview, sc.aids?.status), sc.story),
        sc.problems, sc.log);

    function fillSceneCountries() {
        const list = state.catalog.scenes;
        options(sc.country, list.map(c => [c.tag, `${c.name} (${c.tag})`]), store('sc.country') || 'TUR');
        fillSceneFiles();
    }
    function fillSceneFiles() {
        const c = state.catalog.scenes.find(x => x.tag === sc.country.value);
        if (!c) return;
        options(sc.file, c.files.map(f => {
            const notes = f.nodes.filter(n => n.state === 'notes').length;
            return [f.file, `${f.file.split('/').slice(1).join('/')} (${f.nodes.length} nodes, ${notes} still notes)`];
        }), store('sc.file'));
        fillSceneNodes();
    }
    function fillSceneNodes() {
        const c = state.catalog.scenes.find(x => x.tag === sc.country.value);
        const f = c && c.files.find(x => x.file === sc.file.value);
        sc.list.replaceChildren();
        if (!f) return;
        for (const n of f.nodes) {
            if (sc.onlyNotes.checked && n.state !== 'notes' && !n.draft) continue;
            const by = n.state === 'empty' ? '' : madeOf('scenes', n.title);
            if (sc.made.value && by !== sc.made.value) continue;
            const item = h('div', { class: 'bw-item' + (n.title === state.scene.title ? ' on' : ''), onclick: () => openScene(n.title) },
                h('span', { class: 'id', text: n.title }), h('span', { class: 'nm grow', text: n.name }),
                !n.draft ? null : n.old ? h('span', { class: 'bw-badge draft old', text: n.old === 'maybe' ? 'old draft?' : 'old draft', title: n.old === 'maybe' ? 'The project\u2019s version may be newer than this draft' : 'The project\u2019s version is newer than this draft' }) : h('span', { class: 'bw-badge draft', text: 'draft' }),
                h('span', { class: `bw-badge ${n.state}`, text: n.state === 'notes' ? 'dev notes' : n.state }), madeBadge(by));
            sc.list.append(item);
        }
    }
    function setSceneView(v) {
        if (v === state.scene.view) return;
        if (v === 'original') {
            state.scene.draftBuffer = sc.editor.value;
            sc.editor.value = state.scene.original;
            sc.editor.readOnly = true;
        } else {
            sc.editor.value = state.scene.draftBuffer ?? '';
            sc.editor.readOnly = false;
        }
        state.scene.view = v;
        sc.viewDraft.classList.toggle('on', v === 'draft');
        sc.viewOrig.classList.toggle('on', v === 'original');
        if (v === 'original') sc.aids?.toggleInsert(false);
        sc.aids?.refresh();
        drawAge();
        renderScenePreview();
    }

    function setSceneMode(m, { remember = true } = {}) {
        sc.mode = m;
        if (remember) store('sc.mode', m);
        sc.modeEdit.classList.toggle('on', m === 'edit');
        sc.modePreview.classList.toggle('on', m === 'preview');
        sc.editor.style.display = m === 'edit' ? '' : 'none';
        sc.preview.style.display = m === 'preview' ? '' : 'none';
        if (sc.aids) { sc.aids.status.style.display = m === 'edit' ? '' : 'none'; if (m === 'preview') sc.aids.toggleInsert(false); }
        renderScenePreview();
    }

    // Asset name (lower case) -> {name, icon}: who a <<show_portrait left AF_Shah>> puts on the stage. From the
    // Character Editor's list, read once (the first preview starts it and draws again when it arrives).
    function scenePeople() {
        if (!chr.loaded) {
            if (!sc.peopleAsked) {
                sc.peopleAsked = true;
                peopleReady().then(() => { if (chr.loaded) renderScenePreview(); });
            }
            return new Map();
        }
        if (sc.peopleFrom !== chr.list) {
            sc.peopleFrom = chr.list;
            sc.people = new Map(chr.list.map(c => [c.asset.toLowerCase(), { name: c.name, asset: c.asset, icon: c.icon && !c.icon.startsWith('?') ? c.icon : '' }]));
        }
        return sc.people;
    }

    function renderScenePreview() {
        if (sc.mode !== 'preview') return;
        const text = sc.editor.value;
        if (!text.trim()) {
            sc.preview.replaceChildren(h('div', { class: 'bw-sub', text: !state.scene.title ? 'Pick a scene.'
                : hosted ? 'No draft yet: press Project above to see the project’s version, or Start from the project’s version to write it.'
                    : 'No draft yet: press Project above to preview the project’s version, or Generate one.' }));
            return;
        }
        // The checker's line numbers are the draft's, so the Project view isn't outlined.
        const rank = ['error', 'warning', 'note'];
        const byLine = new Map();
        if (state.scene.view === 'draft') {
            for (const p of sc.lastProblems) {
                const prev = byLine.get(p.line);
                if (!prev || rank.indexOf(p.severity) < rank.indexOf(prev.severity)) byLine.set(p.line, p);
            }
        }
        const people = scenePeople();
        const slots = new Map();         // 'left' / 'right' -> asset name
        const scene = chr.loaded ? sc.aids?.read(text) : null;        // the same, following each option and if on its own
        const who = asset => people.get(String(asset).toLowerCase()) || { name: asset, asset, icon: '' };
        const face = (p, cls) => p.icon ? h('img', { class: 'bw-pv-face ' + (cls || ''), src: artUrl(p.icon), loading: 'lazy', alt: '', onerror: e => { e.target.style.display = 'none'; } }) : null;
        // A speaker on the stage: "Richard Nixon:", "Nixon:" or "Richard:" for US_Nixon (Richard Nixon).
        const onStage = (speaker, ln) => {
            if (scene) { const r = scene.who[ln - 1]; return r?.how === 'stage' ? who(r.person.id) : null; }
            const s = speaker.trim().toLowerCase();
            for (const asset of slots.values()) {
                const p = who(asset);
                const words = p.name.toLowerCase().split(/\s+/).filter(Boolean);
                if ([p.name.toLowerCase(), words[0], words[words.length - 1], (p.asset.split('_').pop() || '').toLowerCase()].includes(s)) return p;
            }
            return null;
        };
        const fxChip = (cmd, a) => {
            const n = v => { const x = parseFloat(v); return Number.isNaN(x) ? v : (x > 0 ? '+' : '') + x; };
            if (cmd === 'add_counter') return `${a[0]} ${n(a[1] ?? 1)}`;
            if (cmd === 'set_counter') return `${a[0]} = ${a[1] ?? ''}`;
            if (cmd === 'set_flag') return `⚑ ${a[0]}`;
            if (cmd === 'clear_flag') return `clear ⚑ ${a[0]}`;
            if (cmd === 'war_progress') return `${a[0]}: side ${a[1]} ${n(a[2])}`;
            return null;
        };
        const out = [];
        let inBody = false, fx = null;
        text.split('\n').forEach((raw, i) => {
            const ln = i + 1;
            const lead = raw.match(/^[\t ]*/)[0];
            const depth = (lead.match(/\t/g) || []).length + Math.floor(lead.replace(/\t/g, '').length / 4);
            const s = raw.replace(/(\s+#[\w:.\-]+)+\s*$/, '').trim();
            let el = null;
            if (!inBody) {
                if (s === '---') inBody = true;
                const m = s.match(/^title:\s*(\S+)/);
                if (m) el = h('h3', { class: 'bw-pv-title', text: m[1] });
            } else if (!s || s.startsWith('//')) {
                return;
            } else if (s.startsWith('===')) {
                el = h('div', { class: 'bw-pv-end', text: 'End of scene' });
                inBody = false;
            } else if (s.startsWith('<<')) {
                const m = s.match(/^<<\s*(\w+)\s*(.*?)\s*>>/);
                const cmd = m ? m[1] : '';
                const args = m ? m[2] : '';
                const a = args.split(/\s+/).filter(Boolean);
                const chip = fxChip(cmd, a);
                if (chip) {
                    // A run of flags and counters is one row of chips.
                    const c = h('span', { class: 'bw-pv-chip', text: chip, title: s });
                    c.dataset.line = ln;
                    const p = byLine.get(ln);
                    if (p) { c.classList.add('bw-pv-' + p.severity); c.title = `line ${ln} ${p.severity}: ${p.message}`; }
                    c.addEventListener('dblclick', e => { e.stopPropagation(); editSceneLine(ln); });
                    if (fx && fx.depth === depth) { fx.el.append(c); return; }
                    el = h('div', { class: 'bw-pv-fx' }, c);
                    fx = { el, depth };
                    el.dataset.line = ln;
                    el.style.marginLeft = `${depth * 18}px`;
                    el.addEventListener('dblclick', () => editSceneLine(ln));
                    out.push(el);
                    return;
                }
                if (cmd === 'show_portrait' && a.length >= 2) {
                    slots.set(a[0].toLowerCase(), a[1]);
                    const p = who(a[1]);
                    el = h('div', { class: 'bw-pv-stage' }, face(p), h('span', { text: `${p.name} appears (${a[0]})` }));
                } else if (cmd === 'hide_portrait') {
                    const slot = (a[0] || '').toLowerCase();
                    if (slot === 'all' || !slot) {
                        if (!slots.size) return;
                        slots.clear();
                        el = h('div', { class: 'bw-pv-stage small' }, h('span', { text: 'Everyone leaves' }));
                    } else {
                        const asset = slots.get(slot);
                        if (!asset) return;          // nobody there: <<hide_portrait right>> at the start of most scenes
                        slots.delete(slot);
                        el = h('div', { class: 'bw-pv-stage small' }, h('span', { text: `${who(asset).name} leaves` }));
                    }
                } else if (['if', 'elseif', 'else', 'endif'].includes(cmd)) {
                    el = h('div', { class: 'bw-pv-cond', text: cmd === 'endif' ? 'end if' : cmd === 'else' ? 'else' : `${cmd === 'elseif' ? 'else if' : 'if'} ${args}` });
                } else {
                    el = h('div', { class: 'bw-pv-cmd', text: s });
                }
            } else if (s.startsWith('->')) {
                const m = s.slice(2).match(/^(.*?)\s*(?:<<\s*if\s+(.*?)\s*>>)?\s*$/);
                el = h('div', { class: 'bw-pv-choice' }, h('span', { text: '▸ ' + (m ? m[1] : s.slice(2)).trim() }),
                    m && m[2] ? h('span', { class: 'bw-pv-if', text: `only if ${m[2]}` }) : null);
            } else {
                const m = s.match(/^([^:"<>#[\]{}]{1,40}?):\s*(.*)$/);
                if (m && /^dev\s*note$/i.test(m[1].trim())) {
                    el = h('div', { class: 'bw-pv-dev' }, h('span', { class: 'bw-pv-devtag', text: 'Dev note' }), h('span', { text: m[2] }));
                } else if (m) {
                    const p = onStage(m[1], ln);
                    const known = scene ? scene.who[i] : YT && aidPeople().resolve(m[1].trim(), [...slots.values()]);
                    const tag = !known || !chr.loaded ? null : known.person && known.how !== 'guess' ? h('span', { class: 'yt-badge ' + known.person.cls, text: known.person.badge }) : h('span', { class: 'yt-badge none', text: 'not in the game' });
                    el = h('div', { class: 'bw-pv-say' }, p ? face(p, 'tiny') : null,
                        h('div', {}, h('div', { class: 'bw-pv-name' }, m[1].trim(), ' ', tag), h('div', { text: m[2] })));
                } else {
                    el = h('div', { class: 'bw-pv-narr', text: s });
                }
            }
            if (!el) return;
            fx = null;
            el.dataset.line = ln;
            el.style.marginLeft = `${depth * 18}px`;
            const p = byLine.get(ln);
            if (p) { el.classList.add('bw-pv-' + p.severity); el.title = `line ${ln} ${p.severity}: ${p.message}`; }
            el.addEventListener('dblclick', () => editSceneLine(ln));
            out.push(el);
        });
        const top = sc.preview.scrollTop;
        sc.preview.replaceChildren(h('div', { class: 'bw-sub', style: 'font-size:12px', text: 'Double-click a line to edit it there.' + (state.scene.view === 'draft' ? ' Lines the checker flagged are outlined.' : ' This is the project’s version (read-only).') }), ...out);
        sc.preview.scrollTop = top;
    }

    function editSceneLine(ln) {
        setSceneMode('edit');
        gotoLine(sc.editor, ln);
    }

    // A problem clicked in the list: in Preview, the line's row (flashed); otherwise, or if the line has no row, the text.
    function sceneGoto(ln) {
        if (!ln) return;
        const el = sc.mode === 'preview' && sc.preview.querySelector(`[data-line="${ln}"]`);
        if (!el) return editSceneLine(ln);
        el.scrollIntoView({ block: 'center' });
        el.classList.remove('bw-pv-flash');
        void el.offsetWidth;
        el.classList.add('bw-pv-flash');
    }

    function sceneText() { return state.scene.view === 'draft' ? sc.editor.value : (state.scene.draftBuffer ?? ''); }
    function sceneDirty() { return state.scene.title && !state.scene.streaming && sceneText() !== state.scene.saved; }

    // ---- a draft older than the project's version (draft_age.py). state.scene.base: the project's text the draft in the
    // editor was made from (a mark, or 'newer' / 'maybe' when it was already behind); state.scene.age.now: the project's
    // text the page has. They differ when the project's scene changed after the draft was made.
    const plain = s => String(s || '').replace(/\r\n/g, '\n').split('\n').map(l => l.replace(/[ \t]+#line:\w+/g, '').trimEnd()).join('\n').trim();
    function sceneOld() {
        const s = state.scene;
        if (!s.title || !s.age || !s.base || s.base === s.age.now) return '';
        const text = plain(sceneText());
        return !text || text === plain(s.original) ? '' : s.base === 'maybe' ? 'maybe' : 'newer';
    }
    function sceneFromProject(text) { sc.editor.value = text; if (state.scene.age) state.scene.base = state.scene.age.now; drawAge(); }
    function drawAge() {
        const old = sceneOld(), s = state.scene;
        sc.age.style.display = old ? '' : 'none';
        if (!old) { sc.age.replaceChildren(); return; }
        const day = s.age.saved ? new Date(s.age.saved * 1000).toLocaleDateString([], { dateStyle: 'medium' }) : '';
        sc.age.replaceChildren(h('span', { class: 'grow' }, h('b', { text: old === 'maybe' ? 'The project\u2019s version may be newer than this draft. ' : 'The project\u2019s version is newer than this draft. ' }),
            `${old === 'maybe' ? 'The scene\u2019s file changed after the draft was made, or the draft came from another computer' : 'It changed after the draft was made'}${day ? ` (draft last saved ${day})` : ''}. Publishing would put the draft\u2019s older text in its place.`),
            s.view === 'draft' ? h('button', { class: 'bw-btn small', onclick: () => sc.viewOrig.click() }, 'See the project\u2019s version')
                : h('button', { class: 'bw-btn small', onclick: () => setSceneView('draft') }, 'Back to the draft'),
            h('button', { class: 'bw-btn small', title: 'Puts the project\u2019s text in the editor (the saved draft stays as it is until you save)', onclick: () => {
                if (sceneDirty() && !confirm('Replace the unsaved text in the editor with the project\u2019s version?')) return;
                setSceneView('draft'); sceneFromProject(state.scene.original); checkScene();
            } }, 'Use the project\u2019s version'),
            h('button', { class: 'bw-btn small', title: 'You\u2019ve checked it: no more warning, until the project\u2019s version changes again', onclick: () => draftIsFine() }, 'My draft is fine'));
    }
    async function draftIsFine() {
        const s = state.scene;
        s.base = s.age.now;
        if (s.otherSaved) s.otherBase = s.age.now;         // the saved draft, offered beside the unsaved text
        drawAge();
        if (sceneDirty()) keepNow('scene');
        try {
            if (s.saved) { await call('/api/draft-fine', { title: s.title, now: s.age.now }); refreshCatalog(); }
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
    }
    // The project's text, as the helper has it now.
    function setOriginal(s, text) {
        s.original = text;
        if (state.scene === s && s.view === 'original') { sc.editor.value = text; renderScenePreview(); }
    }
    // The helper's answer about the draft it just saved; the project's text is read again if it changed meanwhile.
    async function sceneAge(s, age) {
        if (!age) return;
        const changed = age.now !== s.age?.now;
        s.age = age;
        s.base = age.base;
        if (changed) {
            const d = await call(`/api/node?title=${encodeURIComponent(s.title)}`);
            setOriginal(s, d.original);
            if (d.age) { s.age = d.age; s.base = d.age.base; }
        }
        if (state.scene === s) drawAge();
    }
    // `text` is now the saved draft of scene s, which may no longer be the open one: an answer can take a while (Unity, the
    // model), and by then the editor and its unsaved text can belong to another scene. False if s isn't open any more.
    function sceneSaved(s, text) {
        s.saved = text;
        if (state.scene === s) {
            unkeep('scene', s.title);
            sc.title.textContent = sc.title.textContent.replace(/ \(no draft yet.*\)$/, ' (draft saved)');
            if (sceneDirty()) keepNow('scene');            // typed since
            return true;
        }
        if (keptBuf('scene', s.title)?.text === text) store(`buf.scene.${s.title}`, null);
        return false;
    }

    let opening = 0;
    async function openScene(title, { force = false } = {}) {
        // Unsaved text is kept in this browser and comes back with the scene; ask only where it can't be kept.
        if (!force && title !== state.scene.title && sceneDirty() && !keepNow('scene') && !confirm('The open scene draft has unsaved changes. Discard them?')) return;
        const turn = ++opening;
        try {
            const d = await call(`/api/node?title=${encodeURIComponent(title)}`);
            if (turn !== opening) return;               // another scene was clicked meanwhile
            if (!force && title !== state.scene.title && sceneDirty()) keepNow('scene');       // typed while it loaded
            state.scene = { title, original: d.original, saved: d.draft || '', view: 'draft', draftBuffer: undefined, file: d.file, age: d.age || null, base: d.age?.base };
            sc.viewDraft.classList.add('on'); sc.viewOrig.classList.remove('on');
            sc.editor.readOnly = false;
            const kept = keptText('scene', title, d.draft || '');
            sc.editor.value = kept ? kept.text : d.draft || '';
            if (kept) {         // the unsaved text has a base of its own: what the project's text was when it was typed
                const own = !d.age ? undefined : kept.from || ((kept.stale || !d.draft) && d.age.changed && kept.at < d.age.changed * 1000 ? 'maybe' : d.age.base);
                state.scene.base = kept.stale ? d.age?.base : own;
                state.scene.otherBase = kept.stale ? own : d.age?.base;
                state.scene.otherSaved = !kept.stale;
            }
            keptNote_('scene', kept);
            drawAge();
            sc.title.textContent = `${title} \u2014 Dialogue/${d.file}` + (d.draft ? ' (draft saved)' : ' (no draft yet: Generate, or start from the project\u2019s version)');
            const p = d.path;
            sc.info.replaceChildren(p ? h('div', {}, h('b', { text: p.name }), ` \u00b7 ${p.date}`, h('div', { class: 'bw-sub', text: p.description }),
                p.notes ? h('div', { class: 'bw-sub', style: 'margin-top:4px', text: 'Design note: ' + p.notes }) : null)
                : h('div', { class: 'bw-sub', text: 'Not a path scene (an intro or event scene).' }));
            problemList(sc.problems, d.problems, sc.editor);
            if (!d.draft && !kept) setSceneView('original'), setSceneView('draft');
            if (!hosted) {
                sc.plan.value = store(`plan.scene.${title}`) || '';
                pickStyle();
                keepPlan();
                loadGuide(title);
            }
            loadStory(title);
            loadKit();
            store('sc.title', title);
            fillSceneNodes();
            drawSceneMade();
            const listed = state.catalog.scenes.flatMap(c => c.files).flatMap(f => f.nodes).find(n => n.title === title);
            if (listed && d.draft && d.age && (listed.old || '') !== (['newer', 'maybe'].includes(d.age.state) ? d.age.state : '')) refreshCatalog();
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
    }

    async function saveScene() {
        const s = state.scene, text = sceneText();
        if (!s.title) return;
        if (s.streaming) return logTo(sc.log, 'The model is still writing this scene. It is saved by itself at the end; or press Stop.');
        try {
            const r = await call('/api/save', { kind: 'scene', title: s.title, text, base: s.base });
            sceneSaved(s, text);
            await sceneAge(s, r.age);
            if (state.scene === s) {
                loadKit(true);
                loadStory(s.title);
                problemList(sc.problems, r.problems, sc.editor);
            }
            logTo(sc.log, hosted ? `Saved ${shortPath(r.saved_to)} on your branch.` : `Saved ${r.saved_to}` + (r.backup ? ` (previous version kept)` : ''));
            refreshCatalog();
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
    }
    async function checkScene() {
        if (!state.scene.title) return;
        try {
            const r = await call('/api/check', { kind: 'scene', title: state.scene.title, text: sceneText() });
            problemList(sc.problems, r.problems, sc.editor);
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
    }
    async function applyScene() {
        const s = state.scene, text = sceneText(), old = sceneOld();
        if (!s.title) return;
        if (!text.trim()) return logTo(sc.log, 'Nothing to publish: the draft is empty.');
        let newerOk = '';
        if (old) {
            if (!confirm(`Careful: the project\u2019s version of ${s.title} ${old === 'maybe' ? 'may be' : 'is'} newer than this draft.\n\nPublishing puts the draft\u2019s older text in its place.${hosted ? '' : ' The current file is backed up to WriterDrafts/.history first.'}\n\nPublish the older draft anyway?`)) return;
            newerOk = s.age.now;
        } else if (!confirm(hosted ? `Save ${s.title} into Dialogue/${s.file} on your branch?`
            : `Publish: replace ${s.title} in Dialogue/${s.file} with this draft? The current file is backed up to WriterDrafts/.history first.`)) return;
        await publishScene(s, text, s.base || '', newerOk);
    }
    // Scene s can be left while Unity imports it: only what belongs to s is changed then.
    async function publishScene(s, text, base, newerOk, force = false) {
        try {
            const r = await call('/api/apply-scene', { title: s.title, text, force, base, newer_ok: newerOk });
            if (state.scene === s) problemList(sc.problems, r.problems, sc.editor);
            if (!r.applied && r.newer) {         // the project's version changed since this page read it
                if (s.age) s.age.now = r.now;
                setOriginal(s, r.original);
                if (state.scene === s) drawAge();
                refreshCatalog();
                logTo(sc.log, r.message);
                if (confirm(r.message + '\n\nPublish the older draft anyway?')) return publishScene(s, text, base, r.now, force);
                return;
            }
            if (!r.applied) {
                logTo(sc.log, r.message);
                if (confirm(`${s.title}: ${r.message}\n\nPublish anyway?`)) return publishScene(s, text, base, newerOk, true);
                return;
            }
            sceneSaved(s, text);
            if (hosted) logTo(sc.log, `Saved into ${String(r.file).replace(/^.*?Assets[\\/]/, 'Assets/').replace(/\\/g, '/')} on your branch.`);
            else logTo(sc.log, `Published to ${r.file}` + (r.backup ? `\nBackup: ${r.backup}` : ''));
            if (hosted) { /* no Unity here */ } else if (r.unity) {
                logTo(sc.log, 'Unity: ' + r.unity.message);
                for (const l of r.unity.errors || []) logTo(sc.log, l);
            } else {
                logTo(sc.log, r.unity_state && r.unity_state.open
                    ? 'Unity imports it when you switch to it (the bridge that reports back starts after Unity has picked it up once).'
                    : 'Unity imports it when it next opens.');
            }
            const d = await call(`/api/node?title=${encodeURIComponent(s.title)}`);
            setOriginal(s, d.original);
            if (d.age) { s.age = d.age; s.base = d.age.base; }
            if (state.scene === s) {
                drawAge();
                loadKit(true);
                loadStory(s.title);
            } else if (state.scene.title === s.title && !sceneDirty()) openScene(s.title, { force: true });       // left and opened again
            refreshCatalog();
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
    }

    function keepPlan() {
        const s = state.scene;
        if (s.title) store(`plan.scene.${s.title}`, sc.plan.value.trim() ? sc.plan.value : null);
        sc.planClear.style.display = sc.plan.value.trim() ? '' : 'none';
        sc.planUsed.style.display = s.usedPlan && s.usedPlan.trim() !== sc.plan.value.trim() ? '' : 'none';
        planStyle();
    }
    // A plan for a scene that was left meanwhile (or after a reload): into its box, unless its plan was changed since.
    function planArrived(title, plan, kept) {
        const mine = state.scene.title === title;
        if (store(`plan.scene.${title}`) !== kept || (mine && sc.plan.value.trim() !== (kept || '').trim())) {
            logTo(sc.log, `You changed the plan of ${title} meanwhile, so yours stays. The model's:\n${plan}`);
            return false;
        }
        store(`plan.scene.${title}`, plan);
        if (mine) { sc.plan.value = plan; keepPlan(); }
        return true;
    }
    async function planScene() {
        const s = state.scene;
        if (!s.title) return logTo(sc.log, 'Pick a scene first.');
        if (sc.plan.value.trim() && !confirm('Replace the plan in the box with a new one?')) return;
        const before = sc.plan.value, kept = store(`plan.scene.${s.title}`), here = () => state.scene === s;
        let done = false;
        setRunning(true);
        sc.log.textContent = '';
        sc.plan.value = '';
        try {
            await stream('/api/generate', { kind: 'scene', plan_only: true, title: s.title, brief: sc.brief.value, lines: sc.lines.value, style: sc.style.value, temperature: parseFloat(sc.temp.value), think: sc.think.checked, allow_new: sc.allowNew.checked }, e => {
                if (e.type === 'token' && here()) { sc.plan.value += e.text; sc.plan.scrollTop = sc.plan.scrollHeight; }
                else if (e.type === 'status') logTo(sc.log, e.message);
                else if (e.type === 'error') logTo(sc.log, 'Error: ' + e.message);
                else if (e.type === 'cancelled') logTo(sc.log, 'Stopped.');
                else if (e.type === 'done') {
                    done = true;
                    for (const f of e.fixes || []) logTo(sc.log, f);
                    if (here()) { sc.plan.value = e.plan; keepPlan(); } else if (!planArrived(s.title, e.plan, kept)) return;
                    logTo(sc.log, `Plan for ${s.title} written. Change what you like, then Generate.`);
                }
            });
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
        if (!done && here()) { sc.plan.value = before; keepPlan(); }
        setRunning(false);
    }

    let guideTurn = 0;
    async function loadGuide(title) {
        const turn = ++guideTurn;
        try {
            const g = await call(`/api/guide?title=${encodeURIComponent(title)}`);
            if (turn === guideTurn && state.scene.title === title) drawGuide(g);
        } catch { if (turn === guideTurn) sc.guide.style.display = 'none'; }        // an older helper
    }
    function drawGuide(g) {
        const again = () => loadGuide(g.title);
        const person = p => h('button', { class: 'bw-chip bw-voice' + (p.voice ? ' has' : ''), title: p.voice ? `${p.role || 'No post noted for this date'}\n\nClick to read or change how ${p.name} talks` : `No voice sheet yet: click to write one, or let the model draft it`,
            onclick: () => editGuide(`voices/${p.asset}.txt`, `How ${p.name} talks`, { asset: p.asset, name: p.name, title: g.title, after: again }) }, h('span', { class: 't', text: p.name }), p.voice ? null : h('span', { class: 'bw-novoice', text: 'no voice yet' }));
        const other = h('select', { onchange: () => { const p = g.others.find(x => x.asset === other.value); other.value = ''; if (p) person(p).click(); } },
            h('option', { value: '', text: 'Someone else\u2026' }), ...g.others.map(p => h('option', { value: p.asset, text: p.name + (p.voice ? '' : ' (no voice yet)') })));
        const date = h('input', { type: 'month', min: '1961-01', max: '1972-12', value: g.date, title: g.path ? 'The month the model is told the scene is set in' : 'This scene doesn\u2019t belong to a path, so it is taken as January 1961', disabled: !g.path });
        date.addEventListener('change', () => setGuideDate(g.title, date.value));
        const notes = (file, label) => h('button', { class: 'bw-btn small', onclick: () => editGuide(file, label, { after: again }) }, label);
        sc.guide.style.display = '';
        sc.guide.replaceChildren(...[
            h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: 'People and world' }), h('span', { class: 'bw-sub', text: 'Set in' }), date),
            g.path && g.tree_date !== g.date ? h('div', { class: 'bw-sub' }, `The path tree says ${g.tree_date}. ` + (g.set_by_you ? 'This date comes from the dates list. ' : 'Its leader or the paths before it come later. '),
                g.set_by_you ? h('button', { class: 'bw-btn small', onclick: () => setGuideDate(g.title, '') }, 'Take it out') : null) : null,
            h('div', { class: 'bw-chips' }, ...g.cast.map(person)), g.others.length ? other : null,
            h('div', { class: 'bw-row', style: 'flex-wrap:wrap' }, notes(`countries/${g.iso}.txt`, `${g.country}`), notes('world.txt', 'The world'), notes('not_here.txt', 'Not true here'), notes('dates.txt', 'Dates'))].filter(Boolean));
    }
    async function setGuideDate(title, date) {
        try {
            const g = await call('/api/guide/date', { title, date });
            if (state.scene.title === title) drawGuide(g);
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); loadGuide(title); }
    }
    const GUIDE_HELP = {
        'voices/': 'Goes to the model whenever this character is in a scene. One line per field. ROLE says who they are between two dates; LINES are samples of the manner, which the model is told not to reuse.',
        'countries/': 'What is true in this country, by date. A line starting with @ says which months the text below it is for: @ always, @ 1961-01..1964-06, @ 1964-07.. (to the end).',
        'world.txt': 'What is true everywhere, by date. A line starting with @ says which months the text below it is for: @ always, @ 1961-01..1964-06, @ 1964-07.. (to the end).',
        'not_here.txt': 'Real history that didn\u2019t happen in this game. The model is told, and the checker flags the words on the left in any scene. words / other form | what is true here | dates (optional) | countries (optional)',
        'dates.txt': 'When a leader\u2019s scenes can really happen, where the path tree only says January 1961. leader DE_Bormann = 1965-06, or path DE_Bormann_Struggle = 1964-07',
    };
    async function editGuide(file, title, { asset, name, title: scene, after } = {}) {
        let text;
        try { text = (await call(`/api/guide/file?file=${encodeURIComponent(file)}`)).text; } catch (e) { return logTo(sc.log, 'Error: ' + e.message); }
        const fresh = text === null || text === undefined;
        const ta = h('textarea', { class: 'bw-guideedit', spellcheck: 'true' });
        let saved = fresh ? '' : text;
        ta.value = fresh ? (asset ? `${name}\nROLE 1961-01..: \nTALKS: \nPRESSED: \nPEOPLE: \nHEAT: \nRETURNS TO: \nPUBLIC: \nINSIDE: \nNEVER: \nLINES:\n- \n` : '@ always\n') : text;
        const start = ta.value;
        const said = h('div', { class: 'bw-sub' });
        let busy = false;
        const close = () => {
            if (busy) return;
            if (ta.value !== saved && ta.value !== start && !confirm('Close without saving your changes?')) return;
            document.removeEventListener('keydown', esc);
            m.remove();
        };
        const esc = e => { if (e.key === 'Escape') close(); };
        const save = h('button', { class: 'bw-btn primary', onclick: async () => {
            const sent = ta.value;
            try {
                const r = await call('/api/guide/save', { file, text: sent });
                saved = sent;
                said.textContent = r.problems.length ? 'Saved. Not understood: ' + r.problems.join('; ') + '.' : 'Saved. The next scene uses it.';
                after?.();
            } catch (e) { said.textContent = 'Error: ' + e.message; }
        } }, 'Save');
        const draft = !asset ? null : h('button', { class: 'bw-btn', disabled: state.running, title: 'The local model writes a first version from what the game says about them. Nothing is saved until you press Save.', onclick: async () => {
            if (ta.value !== start && ta.value.trim() && !confirm('Replace the text in the box with the model\u2019s version? What is saved stays until you press Save.')) return;
            const before = ta.value;
            let done = false;
            busy = true; ta.readOnly = true; draft.disabled = save.disabled = true;
            setRunning(true);
            said.textContent = 'The model is writing\u2026';
            try {
                await stream('/api/generate', { kind: 'voice', asset, title: scene }, e => {
                    if (e.type === 'text') ta.value = e.text;
                    else if (e.type === 'token') { ta.value += e.text; ta.scrollTop = ta.scrollHeight; }
                    else if (e.type === 'error') said.textContent = 'Error: ' + e.message;
                    else if (e.type === 'cancelled') said.textContent = 'Stopped.';
                    else if (e.type === 'done') { done = true; ta.value = e.text; said.textContent = 'A first version, not saved yet. Read it, change it, Save.' + (e.fixes?.length ? ' Not understood: ' + e.fixes.join('; ') + '.' : ''); }
                });
            } catch (e) { said.textContent = 'Error: ' + e.message; }
            if (!done) ta.value = before;
            busy = false; ta.readOnly = false; draft.disabled = save.disabled = false;
            setRunning(false);
        } }, fresh ? 'Draft it with the model' : 'New version from the model');
        const help = Object.entries(GUIDE_HELP).find(([k]) => file.startsWith(k));
        const m = h('div', { class: 'bw-modal', onclick: e => { if (e.target === m) close(); } },
            h('div', {}, h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: title }), draft, save, h('button', { class: 'bw-btn', onclick: close }, 'Close')),
                h('div', { class: 'bw-sub', text: help ? help[1] : '' }), ta, said, h('div', { class: 'bw-sub' }, 'File: ', h('code', { text: `guide/${file}` }))));
        document.addEventListener('keydown', esc);
        document.body.append(m);
        ta.focus();
        ta.setSelectionRange(0, 0);
        ta.scrollTop = 0;
    }

    async function generateScene(job = null) {
        if (!state.scene.title) return logTo(sc.log, 'Pick a scene first.');
        if (sceneDirty() && !confirm('Generating replaces the unsaved draft in the editor. Continue?')) return;
        const s = state.scene, began = Date.now();
        let wrote = false;
        setSceneView('draft');
        const before = sc.editor.value;
        s.streaming = true;                   // the editor's text isn't the user's until this ends
        sc.editor.value = '';
        sc.log.textContent = '';
        const back = sc.mode === 'preview';
        if (back) setSceneMode('edit', { remember: false });       // the text as it streams in
        await runGeneration(job || { kind: 'scene', title: s.title, brief: sc.brief.value, lines: sc.lines.value, style: sc.style.value, temperature: parseFloat(sc.temp.value), think: sc.think.checked, allow_new: sc.allowNew.checked, branches: sc.branches.value, plan: sc.plan.value },
            sc.editor, sc.log, async res => {
                s.streaming = false;
                s.usedPlan = res.plan || '';
                if (state.scene === s) {
                    sceneSaved(s, res.text);
                    if (res.age) await sceneAge(s, res.age); else if (s.age) { s.base = s.age.now; drawAge(); }
                    problemList(sc.problems, res.problems, sc.editor);
                    keepPlan();
                } else {                      // another scene is open by now: its text stays as it is
                    logTo(sc.log, `${s.title} is written: its draft is saved.`);
                    if ((keptBuf('scene', s.title)?.at || began) < began) store(`buf.scene.${s.title}`, null);          // what it replaced
                    if (state.scene.title === s.title && !sceneDirty()) openScene(s.title, { force: true });
                }
                refreshCatalog();
            }, {
                here: () => state.scene === s,
                started: async base => {                 // from here on the editor has text written from the project's version
                    wrote = true;
                    if (!s.age) return;
                    s.base = base || s.age.now;
                    if (s.base !== s.age.now) { const d = await call(`/api/node?title=${encodeURIComponent(s.title)}`); setOriginal(s, d.original); s.age = d.age; }
                    if (state.scene === s) drawAge();
                },
            });
        if (s.streaming) {                    // stopped, or it failed: what was written so far is unsaved text
            s.streaming = false;
            if (state.scene === s) { if (!wrote) sc.editor.value = before; drawAge(); checkScene(); }
        }
        if (back) setSceneMode('preview', { remember: false });
    }

    // ---- Event and Build on my draft ---------------------------------------------------------------------------------------
    // One job of the two new kinds: its messages go to the scene's log. Returns the result, or null.
    async function sceneJob(job, { said = m => logTo(sc.log, m), on = () => {} } = {}) {
        let out = null;
        setRunning(true);
        try {
            await stream('/api/generate', job, e => {
                if (e.type === 'status') said(e.message);
                else if (e.type === 'error') said('Error: ' + e.message);
                else if (e.type === 'cancelled') said('Stopped.');
                else if (e.type === 'done') out = e;
                else on(e);
            });
        } catch (e) { said('Error: ' + e.message); }
        setRunning(false);
        return out;
    }
    // On a phone the window scrolls as one page, so a text box there is as tall as its text.
    const narrow = () => matchMedia('(max-width: 900px)').matches;
    function tall(ta) {
        const fit = () => { if (!ta.isConnected) return; ta.style.height = ''; if (narrow()) ta.style.height = ta.scrollHeight + 4 + 'px'; };
        ta.addEventListener('input', fit);
        addEventListener('resize', fit);
        requestAnimationFrame(fit);
        return ta;
    }
    async function writeDrafts() {
        const s = state.scene;
        if (!s.title) return logTo(sc.log, 'Pick a scene first.');
        let round = 0;
        const said = h('div', { class: 'bw-sub' }), cols = h('div', { class: 'bw-drafts' });
        const stop = h('button', { class: 'bw-btn', onclick: () => call('/api/cancel', {}).catch(() => {}) }, 'Stop');
        const more = h('button', { class: 'bw-btn', title: 'Three new ones, learned from other events (these go away)', onclick: () => go() }, 'Three more');
        const close = () => { if (state.running) call('/api/cancel', {}).catch(() => {}); m.remove(); };
        const m = h('div', { class: 'bw-modal' }, h('div', { class: 'bw-wide' }, h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: `${s.title}: pick a draft` }), more, stop, h('button', { class: 'bw-btn', onclick: close }, 'Close')),
            h('div', { class: 'bw-sub', text: 'Pick the one you like best. You can change its text here before you use it; it becomes text boxes and spoken lines when you do, and every word stays. A weak one is quicker to write again than to repair.' }), said, cols));
        const warns = [];
        const warn = (el, issues) => { el.textContent = issues.length ? 'Look at: ' + issues.join('; ') : ''; el.style.display = issues.length ? '' : 'none'; };
        const show = d => {
            const ta = h('textarea', { spellcheck: 'true' }), w = h('div', { class: 'bw-sub bw-warn' });
            ta.value = d.prose;
            warns.push(w); warn(w, d.issues);
            cols.append(h('div', { class: 'bw-draft' }, h('div', { class: 'bw-sub', title: 'It learned from: ' + (d.from || []).join(', ') }, `${d.label}, ${d.words} words`), w, tall(ta),
                h('button', { class: 'bw-btn primary', onclick: async () => {
                    if (state.running) return;
                    if (state.scene !== s) { said.textContent = `Open ${s.title} again first.`; return; }
                    m.remove();
                    await generateScene({ kind: 'scene_event', op: 'finish', title: s.title, prose: ta.value, brief: sc.brief.value });
                } }, 'Use this one')));
        };
        const go = async () => {
            cols.replaceChildren(); warns.length = 0;
            more.disabled = true; stop.disabled = false;
            await sceneJob({ kind: 'scene_event', op: 'drafts', title: s.title, brief: sc.brief.value, temperature: parseFloat(sc.temp.value), round }, { said: x => { said.textContent = x; }, on: e => { if (e.type === 'draft') show(e.draft); else if (e.type === 'draft_issues' && warns[e.n]) warn(warns[e.n], e.issues); } });
            round += 1;
            more.disabled = false; stop.disabled = true;
            if (/^Writing/.test(said.textContent)) said.textContent = '';
        };
        document.body.append(m);
        go();
    }

    // ---- Build on my draft (scene_build.py) -------------------------------------------------------------------------------
    const wordCount = s => (String(s).match(/[\p{L}\p{N}_'\u2019-]+/gu) || []).length;
    const TAG_HELP = { KEEP: 'stays word for word', TRIM: 'the shorter version is used', MOVE: 'told another way: a thought, or narration in place of speech', CUT: 'left out' };
    async function openBuild() {
        const s = state.scene;
        if (!s.title) return logTo(sc.log, 'Pick a scene first.');
        const text = sceneText().trim() ? sceneText() : s.original;
        if (proseLines(text) < 4) return logTo(sc.log, 'There is no draft to build on yet. Write the scene in the editor first, or pick another writing style to have one written.');
        const said = h('div', { class: 'bw-sub' }), body = h('div', { class: 'bw-build' }), foot = h('div', { class: 'bw-row', style: 'flex-wrap:wrap' });
        const stop = h('button', { class: 'bw-btn', disabled: true, onclick: () => call('/api/cancel', {}).catch(() => {}) }, 'Stop');
        const close = () => { if (state.running) call('/api/cancel', {}).catch(() => {}); m.remove(); };
        const m = h('div', { class: 'bw-modal' }, h('div', { class: 'bw-wide' }, h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: `Build on my draft: ${s.title}` }), stop, h('button', { class: 'bw-btn', title: 'Your tags stay until you change the scene\u2019s text', onclick: close }, 'Close')), said, body, foot));
        const job = async j => { stop.disabled = false; const r = await sceneJob(j, { said: x => { said.textContent = x; } }); stop.disabled = true; return r; };
        document.body.append(m);
        const mark = async () => {
            body.replaceChildren(); foot.replaceChildren();
            const r = await job({ kind: 'scene_build', op: 'mark', title: s.title, text });
            if (!r) return foot.append(h('button', { class: 'bw-btn primary', onclick: mark }, 'Try again'));
            s.build = { from: text, units: r.units, marks: r.marks, card: r.card, add: '', open: new Set(r.open), options: r.options, limit: r.limit, words: r.words };
            tags();
        };
        const tags = () => {
            const b = s.build, count = h('span', { class: 'grow' });
            const sum = () => {
                let n = 0, said = 0;                             // the names of the speakers count too, as in the checker
                const named = new Set();
                for (const u of b.units) {
                    const k = b.marks[u.n];
                    if (u.option || k.tag === 'CUT') continue;
                    const w = wordCount(k.tag === 'KEEP' ? u.text : k.new || u.text), talks = u.speaker && k.tag !== 'MOVE';
                    n += w;
                    if (talks) { said += w; if (!named.has(u.line)) { named.add(u.line); n += wordCount(u.speaker); } }
                }
                count.textContent = `Before the choice: ${b.words} words now, ${n} with these tags (at most ${b.limit}).` + (n > b.limit ? ` Still ${n - b.limit} too many.` : '') + (n && said / n > 0.4 ? ` ${Math.round(100 * said / n)}% of it is speech (better under 40%): trim or cut a spoken line.` : '');
                count.className = 'grow ' + (n > b.limit ? 'bw-warn' : 'bw-sub');
            };
            let at = null;
            const rows = b.units.flatMap(u => {
                const k = b.marks[u.n], next = h('textarea', { rows: 1, spellcheck: 'true', title: 'The version that is used' });
                next.value = k.new || u.text;
                const why = h('div', { class: 'bw-sub', text: k.why });
                const row = h('div', {});
                const sel = h('select', { onchange: () => { k.tag = sel.value; if (['TRIM', 'MOVE'].includes(k.tag)) k.new = next.value; draw(); sum(); } }, Object.entries(TAG_HELP).map(([v, tip]) => h('option', { value: v, title: tip, text: v[0] + v.slice(1).toLowerCase() })));
                const fit = () => { next.style.height = 'auto'; next.style.height = next.scrollHeight + 2 + 'px'; };
                next.addEventListener('input', () => { k.new = next.value; fit(); sum(); });
                const draw = () => { sel.value = k.tag; row.className = 'bw-unit ' + k.tag.toLowerCase(); next.style.display = ['TRIM', 'MOVE'].includes(k.tag) ? '' : 'none'; if (next.style.display === '') requestAnimationFrame(fit); };
                row.append(sel, h('div', {}, u.speaker ? h('span', { class: 'who', text: u.speaker + ': ' }) : null, h('span', { class: 'was', text: u.text }), next, why));
                draw();
                const head = u.option !== at ? h('div', { class: 'bw-label', style: 'margin-top:8px', text: u.option ? `After \u201c${b.options[u.option - 1]}\u201d` : 'Before the choice' }) : null;
                at = u.option;
                return head ? [head, row] : [row];
            });
            const add = h('textarea', { rows: 4, spellcheck: 'true', placeholder: 'Nothing, unless you say so. One thing a line, for example: Kasche asks for soldiers before he promises anything.' });
            add.value = b.add;
            add.addEventListener('input', () => { b.add = add.value; });
            const opts = b.options.flatMap((o, i) => {
                const name = h('input', { type: 'text', spellcheck: 'true', value: b.card[`OPTION ${i + 1}`] || o }), k = `OUTCOME ${i + 1}`;
                name.addEventListener('input', () => { b.card[`OPTION ${i + 1}`] = name.value; });
                if (b.units.some(u => u.option === i + 1)) return [name];
                const after = h('textarea', { rows: 2, spellcheck: 'true', placeholder: 'What happens then, in a few words, if you want to say. Empty: the model works it out.' });
                const on = h('input', { type: 'checkbox', onchange: () => { on.checked ? b.open.add(k) : b.open.delete(k); } });
                on.checked = b.open.has(k); after.value = b.card[k] || '';
                after.addEventListener('input', () => { b.card[k] = after.value; });
                return [name, h('label', { class: 'bw-row bw-sub' }, on, 'Nothing follows this one yet: write it'), after];
            });
            body.replaceChildren(h('div', { class: 'bw-units' }, rows), h('div', { class: 'bw-cardcol' }, h('b', { text: 'Add something? (optional)' }), add,
                ...(opts.length ? [h('b', { style: 'margin-top:8px', text: 'The options' }), ...opts] : [])));
            foot.replaceChildren(count, h('button', { class: 'bw-btn', title: 'The model reads the draft once more (your changes to the tags go away)', onclick: () => { if (confirm('Tag the draft again? Your changes here are replaced.')) mark(); } }, 'Tag again'),
                h('button', { class: 'bw-btn primary', onclick: build }, 'Build it'));
            said.textContent = 'Nothing is changed yet. Set each sentence the way you want it, then Build it.';
            sum();
        };
        const build = async () => {
            const b = s.build;
            foot.querySelectorAll('button').forEach(x => { x.disabled = true; });
            const r = await job({ kind: 'scene_build', op: 'build', title: s.title, text, marks: b.marks, card: b.card, add: b.add, open: [...b.open] });
            if (!r) return foot.querySelectorAll('button').forEach(x => { x.disabled = false; });
            result(r);
        };
        const result = r => {
            const p = r.report, added = new Set(p.added.map(a => a.text));
            const list = (title, items, open) => items.length ? h('details', { open: open || undefined }, h('summary', { text: `${title} (${items.length})` }), h('ul', {}, items.map(x => h('li', {}, x)))) : null;
            body.replaceChildren(h('div', { class: 'bw-units bw-result' }, r.text.split('\n').filter(l => l.trim() && !/^(title:|---|===)/.test(l)).map(l => h('div', { class: added.has(l.trim()) ? 'new' : /^\s*<</.test(l) ? 'cmd' : l.trim().startsWith('->') ? 'opt' : '', style: /^\s/.test(l) ? 'margin-left:20px' : '', text: l.trim() }))),
                h('div', { class: 'bw-cardcol' }, h('b', { text: 'What changed' }), h('div', { class: 'bw-sub', text: `${p.words[1]} words before the choice (your draft had ${p.words[0]}). ${p.yours}% of the text is yours, ${p.speech}% of it is speech. New lines are marked in green.` }),
                    list('Added', p.added.map(a => a.text), true), list('Options', p.options.map(o => `${o.new} (was: ${o.old})`), true), list('Please note', r.fixes, true),
                    list('Checker', r.problems.filter(x => x.severity !== 'note' || x.message.startsWith('style')).map(x => x.message), true),
                    list('Trimmed or moved', p.changed.map(c => `${c.new} (was: ${c.old})`)), list('Cut', p.cut.map(c => [c.text, ' ', h('span', { class: 'bw-sub', text: c.why })]))));
            said.textContent = 'Read it, then decide. Your draft is still as it was.';
            foot.replaceChildren(h('span', { class: 'grow' }), h('button', { class: 'bw-btn', onclick: tags }, 'Back to the sentences'), h('button', { class: 'bw-btn', title: 'New lines from the same tags', onclick: build }, 'Build again'),
                h('button', { class: 'bw-btn primary', title: 'Puts this text in the editor. The saved draft only changes when you press Save draft.', onclick: () => {
                    if (state.scene !== s) { said.textContent = `Open ${s.title} again first.`; return; }
                    if ((sceneText().trim() ? sceneText() : s.original) !== text && !confirm('The scene\u2019s text changed since you started. Replace it all the same?')) return;
                    const fresh = !sceneText().trim();
                    setSceneView('draft');
                    if (fresh) sceneFromProject(r.text); else sc.editor.value = r.text;
                    sc.editor.dispatchEvent(new Event('input'));
                    checkScene();
                    m.remove();
                    logTo(sc.log, `The build of ${s.title} is in the editor, not saved yet: Save draft keeps it.`);
                } }, 'Put it in the editor'));
        };
        if (s.build?.from === text) tags(); else mark();
    }

    // =============================== CONTENT (paths / events / decisions) ====================
    const ct = {};
    ct.draftSel = h('select', { onchange: () => openDraft(ct.draftSel.value) });
    ct.editor = h('textarea', { class: 'bw-editor wrap', spellcheck: 'false', placeholder: hosted ? 'Write paths and events here (press New for a fresh draft). Each item starts with ## PATH id or ## EVENT id (see Help).' : 'Generated paths and events appear here as a draft you can edit. Each item starts with ## PATH id or ## EVENT id (see Help).' });
    ct.problems = h('div', { class: 'bw-problems' });
    ct.log = h('div', { class: 'bw-log' });
    ct.include = h('input', { type: 'checkbox', onchange: () => setExportFlag() });
    ct.kept = h('div', { class: 'bw-kept', style: 'display:none' });
    // Form view (Dec 2026): the draft's paths and events as forms; Text is the draft as one block of text, as before.
    ct.view = store('ct.view') === 'text' ? 'text' : 'form';
    ct.viewBtns = { form: h('button', { onclick: () => setView('form'), title: 'Edit titles, texts and settings in forms' }, 'Form'),
        text: h('button', { onclick: () => setView('text'), title: 'The whole draft as text (see Help for the format)' }, 'Text') };
    ct.blocks = []; ct.parsedText = null; ct.cur = null; ct.lastProblems = [];
    ct.chips = h('div', { class: 'bw-chips' });
    ct.form = h('div', { class: 'bw-form' });
    ct.formBox = h('div', { class: 'bw-col', style: 'gap:10px' }, ct.chips, ct.form);
    ct.unsaved = h('span', { class: 'bw-sub bw-unsaved' });
    ct.editor.addEventListener('input', () => markUnsaved());
    const contentWork = h('div', { class: 'bw-col', style: 'display:flex;flex-direction:column;gap:10px;flex:1;min-height:0' },
        h('div', { class: 'bw-toolbar' },
            h('div', { class: 'grow', style: 'min-width:220px;flex:1' }, ct.draftSel),
            h('div', { class: 'bw-seg' }, ct.viewBtns.form, ct.viewBtns.text),
            h('button', { class: 'bw-btn', onclick: () => newDraft() }, 'New'),
            h('button', { class: 'bw-btn', onclick: () => renameDraft() }, 'Rename'),
            h('label', { class: 'bw-row bw-sub', title: 'Untick to keep this draft out of Export' }, ct.include, 'Export'),
            h('button', { class: 'bw-btn', onclick: () => checkDraft() }, 'Check'),
            h('button', { class: 'bw-btn primary', onclick: () => saveDraft() }, 'Save'),
            h('button', { class: 'bw-btn', onclick: () => removeDraft() }, 'Remove'),
            hosted ? null : h('button', { class: 'bw-btn', onclick: () => call('/api/open-folder', { which: 'content' }) }, 'Folder'),
            ct.unsaved),
        ct.kept, ct.editor, ct.formBox, ct.problems, ct.log);

    function draftsFor(kind) { return state.drafts; }
    function fillDraftSelect(keep) {
        const items = [h('option', { value: '', text: '(new draft)' })];
        for (const d of state.drafts) {
            const k = Object.entries(d.kinds).map(([kk, n]) => `${n} ${kk.toLowerCase()}${n > 1 ? 's' : ''}`).join(', ') || 'empty';
            items.push(h('option', { value: d.name, text: `${d.name}  \u2014  ${k}${d.export ? '' : ' (not exported)'}` }));
        }
        options(ct.draftSel, items, keep ?? state.content.name ?? '');
    }
    async function refreshDrafts(keep) {
        try {
            state.drafts = (await call('/api/drafts')).drafts;
            fillDraftSelect(keep);
            if (state.tab === 'export') fillExport();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    // While the model writes paths, events or new wording, the editor's text is that job's (state.content.streaming), not a
    // draft's: nothing saves or keeps it until the job ends, and another draft can be opened meanwhile.
    function contentDirty() { return !state.content.streaming && ct.editor.value !== state.content.saved; }
    function stillWriting() {
        if (!state.content.streaming) return false;
        logTo(ct.log, 'The model is still writing this. Wait until it is done, or press Stop.');
        return true;
    }
    // The job's own content; name: the draft whose wording is being rewritten (a new draft has none until it is saved).
    function startWriting(name = null) {
        const c = { name, saved: '', streaming: true, was: state.content, text: ct.editor.value, back: ct.view === 'form' };
        state.content = c;
        ct.cur = null;
        ct.problems.replaceChildren();
        ct.draftSel.value = name || '';
        keptNote_('content', null);
        ct.unsaved.textContent = '';
        ct.editor.readOnly = true;                              // until markUnsaved, at the end or when another draft is opened
        if (c.back) setView('text', { remember: false });       // the text as it streams in
        return c;
    }
    // It ended without a result. Text of a new draft stays, as unsaved text; otherwise the draft from before comes back.
    function stopWriting(c, wrote) {
        c.streaming = false;
        if (state.content !== c) return;
        if (wrote && !c.name) { c.apart = !!keptBuf('content', '(new)'); return; }       // apart: the browser already keeps another new draft's text
        state.content = c.was;
        ct.editor.value = c.text;
        ct.draftSel.value = c.was.name || '';
        noteAgain();
    }
    // The note about unsaved text from an earlier day, hidden while the model wrote.
    function noteAgain() {
        if (KEEP.content.offered) keptNote_('content', keptText('content', state.content.name || '(new)', state.content.saved));
    }
    // Another draft was opened meanwhile: back to the form view that the streaming text had replaced.
    function leaveWriting(c) {
        if (!c.streaming || !c.back) return;
        c.back = false;
        if (ct.view !== 'form') setView('form', { remember: false });
    }
    // A job's draft is saved (res: the helper's result). It opens here, unless another draft was opened meanwhile.
    async function contentWritten(c, res) {
        c.streaming = false;
        const mine = state.content === c;
        if (!mine) logTo(ct.log, `${res.draft} is written and saved. Pick it in the list of drafts to see it.`);
        if (mine || (state.content.name === res.draft && !contentDirty())) {
            state.content = { name: res.draft, saved: res.text };
            ct.editor.value = res.text;
            ct.include.checked = !res.text.includes('// export: no');
            ct.lastProblems = res.problems || [];
            problemList(ct.problems, res.problems, ct.editor);
            store('ct.draft', res.draft);
            noteAgain();
            if (!mine) { ct.cur = null; refreshForm(); }
        } else if (state.content.name === res.draft) logTo(ct.log, `${res.draft} is open with changes of yours that aren't saved: saving them replaces the new wording.`);
        await refreshDrafts();
        refreshTree();
    }
    let openingDraft = 0;               // which click on a draft is the last one: a slow answer to an earlier one is dropped
    async function openDraft(name, { force = false, keepForm = false, select = null } = {}) {
        if (!force && contentDirty() && !keepNow('content') && !confirm('The open draft has unsaved changes. Discard them?')) {
            ct.draftSel.value = state.content.name || '';
            return;
        }
        const turn = ++openingDraft;
        if (!name) {
            const left = state.content;
            state.content = { name: null, saved: '' }; ct.editor.value = ''; ct.problems.replaceChildren(); ct.include.checked = true;
            ct.cur = null; ct.lastProblems = []; keptNew(); markUnsaved(); leaveWriting(left); await refreshForm();
            return;
        }
        try {
            const d = await call(`/api/draft?name=${encodeURIComponent(name)}`);
            if (turn !== openingDraft) return;          // another draft, or New, was clicked meanwhile
            if (!force && contentDirty()) keepNow('content');       // typed while it loaded
            const left = state.content;
            state.content = { name: d.name, saved: d.text };
            const kept = keptText('content', d.name, d.text);
            ct.editor.value = kept ? kept.text : d.text;
            keptNote_('content', kept);
            ct.draftSel.value = d.name;
            ct.include.checked = !d.text.includes('// export: no');
            ct.lastProblems = d.problems || [];
            problemList(ct.problems, d.problems, ct.editor);
            store('ct.draft', d.name);
            markUnsaved();
            if (!keepForm) ct.cur = null;
            leaveWriting(left);
            if (!keepForm) await refreshForm(select);
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    function newDraft() {
        if (contentDirty() && !confirm('The open draft has unsaved changes. Discard them?')) return;
        openingDraft++;
        const left = state.content;
        state.content = { name: null, saved: '' };
        ct.editor.value = '';
        ct.draftSel.value = '';
        ct.problems.replaceChildren();
        ct.cur = null; ct.lastProblems = [];
        if (left.name || left.streaming || left.apart) keptNew();        // text of a new draft from before comes back
        markUnsaved();
        leaveWriting(left);
        refreshForm();
    }
    async function saveDraft() {
        if (stillWriting()) return;
        const c = state.content;
        let name = c.name;
        if (!name) {
            const taken = n => state.drafts.some(d => d.name.toLowerCase() === n.trim().replace(/\.txt$/i, '').toLowerCase() + '.txt');
            let free = 'My draft';
            for (let k = 2; taken(free); k++) free = `My draft ${k}`;
            name = prompt('Name for the new draft (saved in WriterDrafts/Content):', free);
            if (!name) return;
            if (taken(name) && !confirm(`There is already a draft called ${name.trim()}. Replace it with this text?`)) return;
        }
        try {
            const text = ct.editor.value;
            const r = await call('/api/save', { kind: 'content', name, text });
            if (state.content !== c) {            // another draft was opened meanwhile: only this one's record changes
                for (const id of [r.name, c.name || (c.apart ? '' : '(new)')]) if (id && keptBuf('content', id)?.text === text) store(`buf.content.${id}`, null);
                c.name = r.name; c.saved = text;
                logTo(ct.log, `Saved ${r.name}.`);
                await refreshDrafts();
                refreshTree();
                return;
            }
            unkeep('content', c.name || (c.apart ? '' : '(new)'));
            state.content = { name: r.name, saved: text };
            unkeep('content', r.name);
            keptNote_('content', null);
            ct.lastProblems = r.problems || [];
            problemList(ct.problems, r.problems, ct.editor);
            showBlockProblems();
            markUnsaved();
            logTo(ct.log, hosted ? `Saved ${shortPath(r.saved_to)} on your branch.` : `Saved ${r.saved_to}` + (r.backup ? ' (previous version kept)' : ''));
            await refreshDrafts(r.name);
            refreshTree();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    async function checkDraft() {
        if (state.content.streaming) return;
        try {
            const text = ct.editor.value;
            const r = await call('/api/check', { kind: 'content', name: state.content.name, text });
            if (text !== ct.editor.value) return;       // changed meanwhile: the next check shows it
            ct.lastProblems = r.problems || [];
            problemList(ct.problems, r.problems, ct.editor);
            showBlockProblems();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    async function renameDraft() {
        if (!state.content.name || stillWriting()) return;
        const nn = prompt('New name:', state.content.name.replace(/\.txt$/, ''));
        if (!nn) return;
        const c = state.content;
        try {
            const r = await call('/api/draft/rename', { old: c.name, new: nn });
            c.name = r.name;
            await refreshDrafts();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    async function removeDraft() {
        if (!state.content.name || stillWriting()) return;
        if (!confirm(hosted ? `Remove ${state.content.name} from the drafts on your branch? (GitHub keeps every earlier version in the branch\u2019s history.)`
            : `Move ${state.content.name} out of the drafts (into WriterDrafts/.history)? It won't be exported any more.`)) return;
        const c = state.content;
        try {
            const r = await call('/api/draft/delete', { name: c.name });
            logTo(ct.log, hosted ? `Removed ${c.name || 'the draft'} from your branch.` : `Moved to ${r.moved_to}`);
            if (state.content !== c) { store(`buf.content.${c.name}`, null); await refreshDrafts(); refreshTree(); return; }
            unkeep('content', c.name);
            state.content = { name: null, saved: '' };
            ct.editor.value = '';
            ct.cur = null;
            markUnsaved();
            refreshForm();
            await refreshDrafts('');
            refreshTree();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    async function setExportFlag() {
        if (!state.content.name) return;
        if (stillWriting()) { ct.include.checked = !ct.include.checked; return; }
        if (contentDirty()) await saveDraft();
        try {
            const c = state.content;
            await call('/api/draft/export-flag', { name: c.name, export: ct.include.checked });
            if (state.content === c) await openDraft(c.name, { force: true });
            await refreshDrafts();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }

    async function generateContent(job) {
        if (contentDirty() && !confirm('The open draft has unsaved changes. Generating opens a new draft. Discard the changes?')) return;
        ct.log.textContent = '';
        const c = startWriting();
        let wrote = false;
        ct.editor.value = '';
        await runGeneration(job, ct.editor, ct.log, res => contentWritten(c, res), { here: () => state.content === c, started: () => { wrote = true; } });
        if (c.streaming) stopWriting(c, wrote);
        markUnsaved();
        if (c.back) setView('form', { remember: false }); else refreshForm();
    }

    // Country / leader pickers
    function countryItems(withBreakaways) {
        const items = state.catalog.countries.map(c => h('option', { value: c.iso, text: `${c.name} (${c.iso})` }));
        if (withBreakaways && state.catalog.breakaways.length) {
            items.push(h('optgroup', { label: 'Breakaway and rebel states' }, state.catalog.breakaways.map(i => h('option', { value: i, text: i }))));
        }
        return items;
    }
    function leaderItems(iso, withAny) {
        const c = state.catalog.countries.find(x => x.iso === iso);
        const items = withAny ? [h('option', { value: 'any', text: 'Any leader' })] : [];
        for (const l of (c ? c.leaders : [])) items.push(h('option', { value: l.key, text: `${l.name} (${l.key}${l.paths ? `, ${l.paths} paths` : ''})` }));
        return items;
    }

    // ---- Paths side
    const pa = {};
    pa.country = h('select', { onchange: () => { store('pa.country', pa.country.value); fillLeaders(); } });
    pa.leader = h('select', { onchange: () => { store('pa.leader', pa.leader.value); refreshTree(); } });
    pa.tree = h('div', { class: 'bw-tree' });
    pa.made = madeFilter('pa.made', 'Writing', () => { if (pa.paths) drawTree(pa.paths); });
    // A path's own words (its name and description) and its scene: AI while either is
    const pathMade = p => madeBoth(madeOf('paths', p.id), p.scene ? madeOf('scenes', p.scene) : '');
    const pathMadeWhy = p => p.scene ? `Path text: ${MADE_WORDS[madeOf('paths', p.id)]}. Scene: ${MADE_WORDS[madeOf('scenes', p.scene)]}` : '';
    pa.brief = h('textarea', { rows: 5, placeholder: 'What the new branch is about: the situation, the choices, where it leads, what it should set up for later events.' });
    pa.count = h('input', { type: 'number', min: '1', max: '8', value: store('pa.count') || '3' });
    pa.count.addEventListener('change', () => store('pa.count', pa.count.value));
    pa.temp = tempInput('pa.temp');
    pa.g = genControls(
        () => generateContent({ kind: 'paths', leader: pa.leader.value, brief: pa.brief.value, count: +pa.count.value, temperature: parseFloat(pa.temp.value) }),
        () => previewPrompt({ kind: 'paths', leader: pa.leader.value, brief: pa.brief.value, count: +pa.count.value }));
    allGen.push(pa.g);
    pa.rw = rewriteButton(pa);
    pa.editTree = h('button', { class: 'bw-btn small', title: 'Copy every path of this leader into an edit draft', onclick: () => {
        const ids = (pa.paths || []).filter(p => !p.draft).map(p => p.id);
        if (!ids.length) return;
        if (ids.length > 8 && !confirm(`Copy all ${ids.length} of this leader's paths into an edit draft?`)) return;
        editItems(ids, 'paths');
    } }, 'Edit this tree');
    const pathsSide = h('div', { class: 'bw-col' },
        field('Country', pa.country), field('Leader', pa.leader), pa.made.el,
        h('div', { class: 'bw-field' }, h('div', { class: 'bw-row' }, h('div', { class: 'bw-label grow', text: 'Tree (drafts in gold; click a path to edit it, its dot to write its scene)' }), pa.editTree), pa.tree),
        ...(hosted ? [] : [field('Brief', pa.brief),
            h('div', { class: 'bw-row' }, h('div', { class: 'grow' }, field('How many paths', pa.count)), h('div', { style: 'width:90px' }, field('Temp.', pa.temp))),
            pa.g.row, pa.rw.row]));

    function fillLeaders() {
        options(pa.leader, leaderItems(pa.country.value, false), store('pa.leader'));
        refreshTree();
    }
    async function refreshTree() {
        if (!pa.leader.value) { pa.tree.replaceChildren(); return; }
        try {
            const t = await call(`/api/tree?leader=${encodeURIComponent(pa.leader.value)}`);
            drawTree(t.paths);
        } catch (e) { pa.tree.replaceChildren(h('div', { class: 'bw-sub', text: e.message })); }
    }
    function drawTree(paths) {
        pa.paths = paths;
        pa.tree.replaceChildren();
        if (!paths.length) { pa.tree.append(h('div', { class: 'bw-sub', text: 'No paths yet.' })); return; }
        const W = 112, H = 54;
        const minX = Math.min(...paths.map(p => p.x)), minY = Math.min(...paths.map(p => p.y));
        const maxX = Math.max(...paths.map(p => p.x)), maxY = Math.max(...paths.map(p => p.y));
        const grid = h('div', { class: 'bw-tree-grid', style: `width:${(maxX - minX + 1) * W}px;height:${(maxY - minY + 1) * H}px` });
        const pos = {};
        for (const p of paths) pos[p.id] = [(p.x - minX) * W, (p.y - minY) * H];
        const svgNS = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(svgNS, 'svg');
        svg.setAttribute('width', (maxX - minX + 1) * W); svg.setAttribute('height', (maxY - minY + 1) * H);
        for (const p of paths) for (const g of p.needs || []) for (const id of g) {
            if (!pos[id]) continue;
            const [x1, y1] = pos[id], [x2, y2] = pos[p.id];
            const ln = document.createElementNS(svgNS, 'line');
            ln.setAttribute('x1', x1 + 52); ln.setAttribute('y1', y1 + 42); ln.setAttribute('x2', x2 + 52); ln.setAttribute('y2', y2);
            ln.setAttribute('stroke', p.draft ? '#d9a441' : '#4a4a52'); ln.setAttribute('stroke-width', '1.5');
            if (g.length > 1) ln.setAttribute('stroke-dasharray', '4 3');
            svg.append(ln);
        }
        grid.append(svg);
        for (const p of paths) {
            const [x, y] = pos[p.id];
            const st = p.scene_draft ? 'draft' : p.scene_state;
            const dot = p.scene ? h('button', { class: 'bw-scdot ' + st, title: `Write its scene (${{ draft: 'a draft is saved', notes: 'still developer notes', written: 'written', empty: 'empty' }[st] || st})`, onclick: e => { e.stopPropagation(); gotoScene(p.scene); } }) : null;
            const by = pathMade(p);
            grid.append(h('div', { class: 'bw-node' + (p.draft ? ' draft' : '') + (p.id === pa.mark ? ' mark' : '') + (pa.made.value && by !== pa.made.value ? ' dim' : ''), style: `left:${x}px;top:${y}px`, title: `${p.id} (${p.x}, ${p.y}) ${p.date}${p.draft ? '\nin draft ' + p.draft : ''}`,
                onclick: () => p.draft ? openDraftAt(p.draft, p.id) : openItem(p.id) },
                dot, h('div', { text: p.name || p.id }), h('div', { class: 'd' }, madeBadge(by, pathMadeWhy(p)), by ? ' ' : '', `${p.x},${p.y} \u00b7 ${p.date}`)));
        }
        pa.tree.append(grid);
        if (pa.mark) { grid.querySelector('.mark')?.scrollIntoView({ block: 'nearest', inline: 'center' }); pa.mark = null; }
    }
    async function showItem(id) {
        try {
            const r = await call(`/api/item?id=${encodeURIComponent(id)}`);
            const edit = h('button', { class: 'bw-btn small primary', title: 'Copy it into an edit draft, where you (or the model) can change it',
                onclick: () => { document.querySelector('.bw-modal')?.remove(); editItems([id], r.kind + 's'); } }, 'Edit in a draft');
            showModal(`${r.kind}: ${id}`, r.text, [edit]);
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }

    // Copies existing items into an edit draft ('<ISO> edits.txt') and opens it.
    async function editItems(ids, tab) {
        if (contentDirty() && !confirm('The open draft has unsaved changes. Discard them?')) return;
        try {
            const r = await call('/api/edit-draft', { ids });
            if (tab && tab !== state.tab && ['paths', 'events'].includes(tab)) switchTab(tab);
            else if (!['paths', 'events'].includes(state.tab)) switchTab('paths');
            await refreshDrafts(r.name);
            await openDraft(r.name, { force: true, select: r.added[0] || ids[0] });
            if (r.added.length) logTo(ct.log, `Added ${r.added.join(', ')} to ${r.name}. Change any field; Check lists what will change. Export applies it.`);
            for (const [i, d] of Object.entries(r.already)) logTo(ct.log, `${i} is already being edited in ${d}.`);
            for (const i of r.missing) logTo(ct.log, `Nothing called ${i}.`);
            const first = r.added[0];
            if (first && ct.view === 'text') {
                const idx = ct.editor.value.search(new RegExp(`^## EDIT \\w+ ${first}\\b`, 'm'));
                if (idx >= 0) { ct.editor.focus(); ct.editor.setSelectionRange(idx, idx); }
            }
            refreshTree();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }

    // Rewrites the wording of the open draft's ## EDIT blocks with the model (the mechanics are kept as they are).
    function rewriteButton(side) {
        const b = h('button', { class: 'bw-btn', title: 'Uses the brief above. Only names, descriptions and texts are taken from the model.',
            onclick: () => rewriteEdits(side) }, 'Rewrite the open draft’s edits');
        const g = { gen: b, stop: h('button'), row: h('div', { class: 'bw-row' }, b) };
        allGen.push(g);
        return g;
    }
    async function rewriteEdits(side) {
        const n = (ct.editor.value.match(/^\s*#{1,4}\s*EDIT\s/gm) || []).length;
        if (!n) return logTo(ct.log, 'Open a draft with edits first: click an existing path or event and change something.');
        if (contentDirty() || !state.content.name) await saveDraft();
        if (!state.content.name) return;
        if (!confirm(`Rewrite the wording of the ${n} edit(s) in ${state.content.name} with the model?\n\nOnly names, descriptions and texts are taken from its answer; everything else stays as it is. The previous version is kept in WriterDrafts/.history.`)) return;
        ct.log.textContent = '';
        const keep = ct.cur && !ct.cur.virtual ? ct.cur.id : null;
        const c = startWriting(state.content.name);
        await runGeneration({ kind: 'rewrite', draft: c.name, brief: side.brief.value, temperature: parseFloat(side.temp.value) },
            ct.editor, ct.log, res => contentWritten(c, res), { here: () => state.content === c });
        if (c.streaming) stopWriting(c, true);
        markUnsaved();
        if (c.back) { setView('form', { remember: false }); if (keep) refreshForm(keep); } else refreshForm();
    }

    // ---- Form view (Dec 2026) ------------------------------------------------------------------------------
    // The open draft's paths and events as forms instead of one block of text. ct.editor's text stays the one copy that
    // Save, Check and Export use: each change in a form writes that item's block again (in the draft format the parser
    // reads) over its lines, and leaves the other items as they are. An existing item clicked in the Events list or the
    // tree opens as it is in the game; the first change copies it into '<ISO> edits.txt' as an ## EDIT block.
    const yes = v => /^(yes|true|y|1)$/i.test(String(v ?? '').trim());
    const fmtOutcome = ([w, msg, eff]) => `${+w}%: ${msg} => ${eff}`;
    const oneLine = v => String(v ?? '').replace(/\s+/g, ' ').trim();
    // Text fields: a blank line is a paragraph break; single line breaks become spaces (as in the game's assets).
    const paras = v => String(v ?? '').replace(/\r\n/g, '\n').split(/\n\s*\n/).map(p => p.replace(/\s*\n\s*/g, ' ').trim()).filter(Boolean).join('\n\n');
    const cap = k => k.replace(/^\w/, c => c.toUpperCase());
    const EVENT_FIELDS = ['country', 'owner', 'super', 'fires', 'from', 'until', 'chance', 'silent', 'headline', 'pulp', 'requires', 'title', 'text', 'quote', 'quote by', 'note'];
    const PATH_FIELDS = ['leader', 'name', 'position', 'available', 'deadline', 'needs', 'excludes', 'if', 'on done', 'description', 'note'];
    // A paragraph starting with one of these names and a colon would be read as that field.
    const FIELD_START = {
        EVENT: /^(country|owner|super|fires|from|until|chance|pulp|silent|headline|requires|if|title|text|quote|quote by|quote author|quoted by|author|option|note|notes)\s*:/i,
        PATH: /^(leader|name|position|available|from|deadline|until|needs|excludes|if|requires|on done|description|note|notes|scene)\s*:/i,
    };

    function toModel(b) {
        const f = k => (b.fields[k] || [])[0] ?? '';
        const all = k => (b.fields[k] || []).filter(v => v.trim());
        const known = b.kind === 'EVENT' ? EVENT_FIELDS : PATH_FIELDS;
        const extra = Object.entries(b.fields).filter(([k]) => !known.includes(k));
        if (b.kind === 'EVENT') {
            const fires = f('fires').toLowerCase();
            const rep = fires.match(/^repeat\w*(?:\s*,?\s*every\s+(\d+))?/);
            return {
                kind: 'EVENT', id: b.id, edit: b.edit, country: f('country'), owner: 'owner' in b.fields ? f('owner') : null,
                super: yes(f('super')), fires: rep ? 'repeatable' : /trigger/.test(fires) ? 'triggered' : 'once', every: rep ? String(rep[1] || 1) : '6',
                from: f('from'), until: f('until'), chance: f('chance').replace('%', '').trim(),
                silent: yes(f('silent')), hadSilent: 'silent' in b.fields, headline: yes(f('headline')), hadHeadline: 'headline' in b.fields, pulp: yes(f('pulp')), hadPulp: 'pulp' in b.fields,
                requires: all('requires'), title: f('title'), text: f('text'), quote: f('quote'), quoteBy: f('quote by'), note: f('note'),
                options: b.options.map(o => ({ text: o.text, ai: String(o.ai), showIf: o.show_if.slice(), effects: [...o.effects, ...o.outcomes.map(fmtOutcome)] })),
                extra,
            };
        }
        if (b.kind === 'PATH') {
            const dl = f('deadline');
            const pos = f('position').match(/^\(?\s*(-?\d+)\s*[, ]\s*(-?\d+)\s*\)?$/);
            return {
                kind: 'PATH', id: b.id, edit: b.edit, leader: f('leader'), name: f('name'),
                x: pos ? pos[1] : '', y: pos ? pos[2] : '', posRaw: pos || !f('position') ? '' : f('position'),
                available: f('available'), deadline: dl.split(',')[0].trim(), expiry: /fail/i.test(dl) ? 'fail' : 'bypass',
                needs: all('needs'), excludes: all('excludes').join(', '), conds: all('if'),
                effects: [...all('on done'), ...b.outcomes.map(fmtOutcome)], description: f('description'), note: f('note'),
                scene: b.scene, extra,
            };
        }
        return { kind: b.kind, id: b.id, edit: b.edit, title: f('title') };
    }

    // The block's text in the draft format (drafts.py parse() reads it; event_to_text / path_to_text write the same).
    function renderModel(m) {
        const out = [`## ${m.edit ? 'EDIT ' : ''}${m.kind} ${m.id}`];
        const put = (k, v) => { if (v !== '' && v !== null && v !== undefined) out.push(`${k}: ${v}`); };
        const extra = () => { for (const [k, vs] of m.extra || []) for (const v of vs) out.push(`${cap(k)}: ${v}`); };
        if (m.kind === 'EVENT') {
            put('Country', m.country);
            const def = m.super ? '' : m.country;
            const ow = m.owner === null ? def : /^(none|-|nobody)$/i.test(m.owner) ? '' : m.owner;
            if (ow !== def) out.push(`Owner: ${ow || 'none'}`);
            out.push(`Super: ${m.super ? 'yes' : 'no'}`);
            out.push(`Fires: ${m.fires === 'repeatable' ? `repeatable, every ${Math.max(1, parseInt(m.every, 10) || 1)} turns` : m.fires === 'triggered' ? 'when triggered' : 'once'}`);
            put('From', m.from.trim());
            put('Until', m.until.trim());
            const chance = String(m.chance).replace('%', '').trim();
            if (chance && chance !== '100') out.push(`Chance: ${chance}%`);
            if (m.silent) out.push('Silent: yes'); else if (m.hadSilent) out.push('Silent: no');
            if (m.headline) out.push('Headline: yes'); else if (m.hadHeadline) out.push('Headline: no');
            if (m.pulp) out.push('Pulp: yes'); else if (m.hadPulp) out.push('Pulp: no');
            for (const c of m.requires) put('Requires', oneLine(c));
            out.push(`Title: ${oneLine(m.title)}`);
            out.push(`Text: ${paras(m.text)}`);
            if (oneLine(m.quote) || oneLine(m.quoteBy)) { out.push(`Quote: ${paras(m.quote)}`); out.push(`Quote by: ${oneLine(m.quoteBy)}`); }
            put('Note', paras(m.note));
            extra();
            for (const o of m.options) {
                out.push(`Option: ${oneLine(o.text)}`);
                const ai = parseFloat(o.ai);
                if (!Number.isNaN(ai) && ai !== 1) out.push(`  AI weight: ${ai}`);
                for (const c of o.showIf) if (c.trim()) out.push(`  Show if: ${oneLine(c)}`);
                for (const e of o.effects) if (e.trim()) out.push(`  ${oneLine(e)}`);
            }
        } else if (m.kind === 'PATH') {
            put('Leader', m.leader);
            out.push(`Name: ${oneLine(m.name)}`);
            if (m.posRaw) out.push(`Position: ${m.posRaw}`);
            else if (String(m.x).trim() !== '' || String(m.y).trim() !== '') out.push(`Position: ${parseInt(m.x, 10) || 0}, ${parseInt(m.y, 10) || 0}`);
            put('Available', m.available.trim());
            if (m.deadline.trim()) out.push(`Deadline: ${m.deadline.trim()}, ${m.expiry}`);
            for (const g of m.needs) if (g.trim()) out.push(`Needs: ${oneLine(g)}`);
            if (m.excludes.trim()) out.push(`Excludes: ${oneLine(m.excludes)}`);
            for (const c of m.conds) if (c.trim()) out.push(`If: ${oneLine(c)}`);
            for (const e of m.effects) if (e.trim()) out.push(/^\s*[-*]?\s*\d+(?:\.\d+)?\s*%\s*[:-]/.test(e) ? oneLine(e) : `On done: ${oneLine(e)}`);
            out.push(`Description: ${paras(m.description)}`);
            put('Note', paras(m.note));
            extra();
            if (m.scene && m.scene.trim()) out.push('Scene:', ...m.scene.replace(/\r\n/g, '\n').replace(/\n+$/, '').split('\n'));
        }
        return out.join('\n');
    }

    function markUnsaved() { ct.editor.readOnly = !!state.content.streaming; ct.unsaved.textContent = contentDirty() ? '● unsaved changes' : ''; keepSoon('content'); }

    function setView(v, { remember = true } = {}) {
        ct.view = v;
        if (remember) store('ct.view', v);
        for (const [k, b] of Object.entries(ct.viewBtns)) b.classList.toggle('on', k === v);
        ct.editor.style.display = v === 'text' ? '' : 'none';
        ct.formBox.style.display = v === 'form' ? '' : 'none';
        if (v === 'form') refreshForm();
    }

    // The draft's blocks, parsed by the helper (drafts.parse) when the text changed outside the forms.
    async function parseDraft() {
        const text = ct.editor.value;
        if (text === ct.parsedText) return false;
        const r = await call('/api/parse', { text });
        if (ct.editor.value !== text) return parseDraft();
        ct.blocks = r.blocks;
        ct.parsedText = text;
        return true;
    }

    async function refreshForm(select) {
        if (ct.view !== 'form') return;
        try {
            const changed = await parseDraft();
            if (select) return selectBlock(select);
            if (ct.cur?.virtual) { renderChips(); renderForm(); return; }
            if (changed || !ct.cur || !curBlock()) return selectBlock(ct.cur?.id);
            renderChips();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }

    function curBlock() { return ct.cur && !ct.cur.virtual ? ct.blocks.find(b => b.id === ct.cur.id && b.kind === ct.cur.kind) : null; }

    function selectBlock(id) {
        const b = ct.blocks.find(x => x.id === id) || ct.blocks[0];
        ct.cur = b ? { id: b.id, kind: b.kind, model: b.model || (b.model = toModel(b)), virtual: false } : null;
        renderChips();
        renderForm();
        ct.formBox.scrollIntoView?.({ block: 'nearest' });
    }

    function gotoBlockLine(line) {
        const b = ct.blocks.find(x => line >= x.line && line < x.end_line);
        if (b) return selectBlock(b.id);
        setView('text');
        gotoLine(ct.editor, line);
    }

    function blockLabel(b) {
        const m = b.model;
        const f = k => (b.fields[k] || [])[0] || '';
        return (m ? (m.kind === 'PATH' ? m.name : m.title) : (f('title') || f('name'))) || b.id;
    }

    function renderChips() {
        const kindLetter = k => ({ EVENT: 'E', PATH: 'P', DECISION: 'D' })[k] || '?';
        const chips = [];
        const cur = ct.cur;
        if (cur?.virtual) {
            chips.push(h('button', { class: 'bw-chip on', title: `${cur.kind} ${cur.id}: as it is in the game` },
                h('span', { class: 'k ' + cur.kind.toLowerCase(), text: kindLetter(cur.kind) }),
                h('span', { class: 't', text: (cur.kind === 'PATH' ? cur.model.name : cur.model.title) || cur.id }),
                h('span', { class: 'bw-badge', text: 'not in a draft yet' })));
        }
        for (const b of ct.blocks) {
            chips.push(h('button', { class: 'bw-chip' + (!cur?.virtual && cur?.id === b.id && cur?.kind === b.kind ? ' on' : ''), title: `${b.edit ? 'EDIT ' : ''}${b.kind} ${b.id}`, onclick: () => selectBlock(b.id) },
                h('span', { class: 'k ' + b.kind.toLowerCase(), text: kindLetter(b.kind) }), h('span', { class: 't', text: blockLabel(b) }),
                b.edit ? h('span', { class: 'bw-badge', text: 'edit' }) : null));
        }
        if (!chips.length) {
            chips.push(h('div', { class: 'bw-sub' }, state.content.name
                ? 'This draft has no paths or events yet.'
                : hosted ? 'Click an event in the list or a path in the tree to edit it here, or press New and write new ones in Text (see Help for the format).'
                    : 'Click an event in the list or a path in the tree to edit it here, or write new ones with the brief on the left.'));
        }
        ct.chips.replaceChildren(...chips);
    }

    // Writes the block's new text over its lines and moves the blocks after it.
    function spliceBlock(b, text) {
        const lines = ct.editor.value.split('\n');
        const start = b.line - 1, end = Math.min(b.end_line - 1, lines.length);
        const old = lines.slice(start, end);
        let k = old.length;
        while (k > 0 && (!old[k - 1].trim() || old[k - 1].trim().startsWith('//'))) k--;
        const tail = old.slice(k).filter(l => l.trim().startsWith('//'));      // a comment introducing the next item
        const neu = [...text.split('\n'), '', ...tail];
        lines.splice(start, end - start, ...neu);
        const delta = neu.length - (end - start);
        for (const o of ct.blocks) if (o !== b && o.line > b.line) { o.line += delta; o.end_line += delta; }
        b.end_line = b.line + neu.length;
        ct.editor.value = lines.join('\n');
        ct.parsedText = ct.editor.value;
    }

    function commitForm() {
        const cur = ct.cur;
        if (!cur) return;
        if (cur.virtual) {
            if (!ct.materializing) ct.materializing = materialize(cur).finally(() => { ct.materializing = null; });
            return;
        }
        const b = curBlock();
        if (!b || stillWriting()) return;
        if (ct.editor.value !== ct.parsedText) { refreshForm(); return; }       // the blocks are from another text: read them again
        b.model = cur.model;
        spliceBlock(b, renderModel(cur.model));
        markUnsaved();
        scheduleCheck();
    }

    function scheduleCheck() {
        clearTimeout(ct.checkTimer);
        ct.checkTimer = setTimeout(() => checkDraft(), 900);
    }

    async function saveIfDirty() {
        if (!contentDirty()) return true;
        if (state.content.name) { await saveDraft(); return !contentDirty(); }
        return confirm('The open draft has never been saved. Discard it?');
    }

    // The first change to an item shown as it is in the game: copy it into its edit draft, then write the form over it.
    async function materialize(cur) {
        try {
            if (!(await saveIfDirty())) { logTo(ct.log, `${cur.id} wasn't added: save or discard the open draft first.`); return; }
            const r = await call('/api/edit-draft', { ids: [cur.id] });
            await refreshDrafts(r.name);
            await openDraft(r.name, { force: true, keepForm: true });
            await parseDraft();
            const b = ct.blocks.find(x => x.id === cur.id && x.kind === cur.kind && x.edit);
            if (!b) throw new Error(`${cur.id} isn't in ${r.name}`);
            cur.virtual = false;
            b.model = cur.model;
            spliceBlock(b, renderModel(cur.model));
            markUnsaved();
            if (ct.cur === cur) {
                renderChips();
                if (ct.where) ct.where.textContent = whereText(cur);
                if (ct.headBtns) ct.headBtns.style.display = '';
            } else refreshForm();
            logTo(ct.log, r.added.length ? `Copied ${cur.id} into ${r.name}. Save keeps your changes there; ${hosted ? 'Cole\u2019s Export applies them to the game once he merges your work' : 'Export applies them to the game'}.`
                : `${cur.id} is being edited in ${r.name}.`);
            scheduleCheck();
            if (cur.kind === 'PATH') refreshTree();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }

    // An existing path or event clicked in the tree or the Events list.
    async function openItem(id) {
        try {
            const r = await call(`/api/item?id=${encodeURIComponent(id)}`);
            if (r.kind === 'decision' || !r.block) return showItem(id);
            if (r.edit_in) return openDraftAt(r.edit_in, id);
            if (ct.materializing) await ct.materializing;
            ct.cur = { id, kind: r.block.kind, model: toModel(r.block), virtual: true, editDraft: r.edit_draft };
            if (ct.view !== 'form') setView('form');
            else { renderChips(); renderForm(); }
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }

    async function openDraftAt(name, id) {
        if (name !== state.content.name) {
            if (!(await saveIfDirty())) return;
            await openDraft(name, { force: true, select: id });
        }
        if (ct.view !== 'form') setView('form');
        await refreshForm(id);
    }

    function showAsText() {
        const b = curBlock();
        setView('text');
        if (b) gotoLine(ct.editor, b.line);
    }

    function removeBlock() {
        const b = curBlock();
        if (!b || stillWriting() || !confirm(`Take ${b.id} out of ${state.content.name || 'this draft'}? (Save to keep that; ${b.edit ? 'the game’s own item stays as it is' : 'nothing is exported for it'}.)`)) return;
        const lines = ct.editor.value.split('\n');
        const start = b.line - 1, end = Math.min(b.end_line - 1, lines.length);
        lines.splice(start, end - start);
        for (const o of ct.blocks) if (o.line > b.line) { o.line -= end - start; o.end_line -= end - start; }
        ct.blocks = ct.blocks.filter(o => o !== b);
        ct.editor.value = lines.join('\n');
        ct.parsedText = ct.editor.value;
        ct.cur = null;
        markUnsaved();
        selectBlock(ct.blocks[0]?.id);
        scheduleCheck();
    }

    function showBlockProblems() {
        if (!ct.headNote) return;
        const b = curBlock();
        const ps = b ? ct.lastProblems.filter(p => p.line >= b.line && p.line < b.end_line) : [];
        ct.headNote.replaceChildren(...ps.map(p => h('div', { class: `bw-prob ${p.severity}` }, h('span', { class: 'sev', text: p.severity }), h('span', {}, p.message))));
    }

    // ---- form controls bound to the model (every change writes the block again)
    function bindInput(m, key, attrs = {}, after) {
        const el = h('input', { type: 'text', ...attrs, value: m[key] ?? '' });
        el.addEventListener('input', () => { m[key] = el.value; after?.(); commitForm(); });
        return el;
    }
    function bindArea(m, key, attrs = {}, after) {
        const el = h('textarea', { rows: 3, ...attrs });
        el.value = m[key] ?? '';
        el.addEventListener('input', () => { m[key] = el.value; after?.(); commitForm(); });
        return el;
    }
    function bindLines(m, key, attrs = {}) {
        const el = h('textarea', { rows: Math.max(2, (m[key] || []).length), class: 'mono', spellcheck: 'false', ...attrs });
        el.value = (m[key] || []).join('\n');
        el.addEventListener('input', () => { m[key] = el.value.split('\n').map(v => v.trim()).filter(Boolean); commitForm(); });
        return el;
    }
    function bindCheck(m, key, label, attrs = {}, after) {
        const el = h('input', { type: 'checkbox', ...attrs });
        el.checked = !!m[key];
        el.addEventListener('change', () => { m[key] = el.checked; after?.(); commitForm(); });
        return h('label', { class: 'bw-check' }, el, label);
    }
    function bindSelect(m, key, items, after) {
        const el = h('select');
        options(el, items, m[key] ?? '');
        el.addEventListener('change', () => { m[key] = el.value; after?.(); commitForm(); });
        return el;
    }
    function bindDate(m, key) {
        const v = m[key] || '';
        const month = !v || /^\d{4}-\d{2}$/.test(v);        // anything else (e.g. "1962") stays a text box
        return bindInput(m, key, { type: month ? 'month' : 'text', placeholder: '1962-03' });
    }
    function readOnly(text, title) { return h('div', { class: 'bw-ro', text, title }); }
    function paraWarn(el, kind) {
        const warn = h('div', { class: 'bw-sub bw-warnline' });
        const check = () => {
            const bad = paras(el.value).split('\n\n').slice(1).find(p => FIELD_START[kind].test(p));
            warn.textContent = bad ? `A paragraph starting “${bad.split(':')[0]}:” would be read as the ${bad.split(':')[0].toLowerCase()} field. Reword its start.` : '';
        };
        el.addEventListener('input', check);
        check();
        return warn;
    }
    function details(summary, open, ...children) {
        return h('details', { open: open || undefined }, h('summary', { text: summary }), h('div', { class: 'bw-col', style: 'gap:8px;margin-top:8px' }, ...children));
    }

    function whereText(cur) {
        const kind = cur.kind === 'EVENT' ? 'event' : cur.kind === 'PATH' ? 'path' : 'decision';
        if (cur.virtual) return `The game’s ${kind}, as it is now. Your first change copies it into “${cur.editDraft || 'edits'}”, where Save keeps it and Export applies it.`;
        return cur.model.edit ? `A change to the game’s ${kind}, in ${state.content.name || 'this draft'}. Save keeps it; Export applies it.`
            : `A new ${kind} in ${state.content.name || 'this draft'}.`;
    }

    // Human Made: an event's text; a path's text, and its scene when it has one
    function madeTicks(m) {
        if (m.kind === 'EVENT') return madeTick('events', m.id, { log: ct.log });
        if (m.kind !== 'PATH') return null;
        const scene = state.catalog.scenes.some(c => c.files.some(f => f.nodes.some(n => n.title === m.id && n.state !== 'empty')));
        return h('div', { class: 'bw-row', style: 'gap:18px' }, madeTick('paths', m.id, { label: scene ? 'Path text Human Made' : 'Human Made', log: ct.log }),
            scene ? madeTick('scenes', m.id, { label: 'Scene Human Made', log: ct.log }) : null);
    }
    function formHead(m) {
        const cur = ct.cur;
        ct.where = h('div', { class: 'bw-sub', text: whereText(cur) });
        ct.headNote = h('div', { class: 'bw-col', style: 'gap:4px' });
        ct.headBtns = h('span', { class: 'bw-row', style: cur.virtual ? 'display:none' : '' },
            h('button', { class: 'bw-btn small', title: 'This item in the Text view', onclick: showAsText }, 'As text'),
            h('button', { class: 'bw-btn small', title: 'Take this item out of the draft', onclick: removeBlock }, 'Remove from draft'));
        const what = { EVENT: 'Event', PATH: 'Path', DECISION: 'Decision' }[m.kind];
        return h('div', { class: 'bw-formhead' },
            h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: `${what} ${m.id}` }), ct.headBtns),
            ct.where, madeTicks(m), ct.headNote);
    }

    function renderForm() {
        ct.headNote = null;
        const cur = ct.cur;
        if (!cur) { ct.form.replaceChildren(); return; }
        const m = cur.model;
        if (m.kind === 'EVENT') ct.form.replaceChildren(formHead(m), ...eventForm(m));
        else if (m.kind === 'PATH') ct.form.replaceChildren(formHead(m), ...pathForm(m));
        else ct.form.replaceChildren(formHead(m), h('div', { class: 'bw-sub', text: 'Decisions are edited as text.' }),
            h('div', {}, h('button', { class: 'bw-btn', onclick: showAsText }, 'Show it as text')));
        showBlockProblems();
    }

    function eventForm(m) {
        const cat = state.catalog;
        const countryName = iso => { const n = cat.countries.find(c => c.iso === iso)?.name; return n ? `${n} (${iso})` : iso; };
        const quoteBox = h('div', { class: 'bw-grid2' });
        const drawQuote = () => quoteBox.replaceChildren(...(m.super ? [
            field('Quote (super events show one)', bindArea(m, 'quote', { rows: 2, class: 'bw-prose small' })),
            field('Quote by', bindInput(m, 'quoteBy', { placeholder: 'Who said it' }))] : []));
        drawQuote();
        // Country and Super can't change on an existing event (edits.py refuses it), so they are only shown.
        const countryCtl = m.edit ? readOnly(countryName(m.country), 'The folder it is filed under; an existing event can’t move')
            : bindSelect(m, 'country', [['', '(pick one)'], ...countryItems(true)]);
        const superCtl = m.edit ? readOnly(m.super ? 'Yes' : 'No', 'An existing event can’t become a super event (or stop being one)')
            : bindCheck(m, 'super', 'Super event', {}, () => drawQuote());
        // Shown to: the event's Country Owner (by default the country it is filed under; a super event: everyone).
        const ownerNow = m.owner === null ? (m.super ? '' : m.country) : (/^(none|-|nobody)$/i.test(m.owner) ? '' : m.owner);
        const ownerItems = [['none', 'Everyone (no one country)'], ...cat.countries.map(c => [c.iso, `${c.name} (${c.iso})`]), ...cat.breakaways.map(i => [i, i])];
        if (ownerNow && !ownerItems.some(([v]) => v === ownerNow)) ownerItems.push([ownerNow, ownerNow]);
        const ownerSel = h('select');
        options(ownerSel, ownerItems, ownerNow || 'none');
        ownerSel.addEventListener('change', () => { m.owner = ownerSel.value; commitForm(); });
        const every = bindInput(m, 'every', { type: 'number', min: '1', style: 'width:72px' });
        const everyWrap = h('span', { class: 'bw-row', style: 'gap:6px;flex-wrap:nowrap' }, 'every', every, 'turns');
        const showEvery = () => { everyWrap.style.display = m.fires === 'repeatable' ? '' : 'none'; };
        const fires = bindSelect(m, 'fires', [['once', 'Once'], ['repeatable', 'Repeatable'], ['triggered', 'Only when triggered']], showEvery);
        showEvery();
        const textEl = bindArea(m, 'text', { rows: 8, class: 'bw-prose' });

        const optBox = h('div', { class: 'bw-col', style: 'gap:8px' });
        const drawOptions = () => {
            optBox.replaceChildren(...m.options.map((o, i) => optionCard(m, o, i, drawOptions)),
                h('div', {}, h('button', { class: 'bw-btn small', onclick: () => {
                    m.options.push({ text: '', ai: '1', showIf: [], effects: [] });
                    drawOptions();
                    commitForm();
                    optBox.querySelectorAll('.bw-opt input[type=text]')[m.options.length - 1]?.focus();
                } }, '+ Add option')));
        };
        drawOptions();

        return [
            field('Title', bindInput(m, 'title', { class: 'bw-big', placeholder: 'The event’s title' }, renderChips)),
            h('div', { class: 'bw-field' }, h('label', { text: 'Text' }), textEl,
                h('div', { class: 'bw-sub', text: 'A blank line starts a new paragraph.' }), paraWarn(textEl, 'EVENT')),
            quoteBox,
            h('div', { class: 'bw-field' }, h('label', { text: 'Options' }), optBox),
            h('div', { class: 'bw-grid' },
                field('Country', countryCtl), field('Super event', superCtl), field('Shown to', ownerSel),
                h('div', { class: 'bw-field' }, h('label', { text: 'Fires' }), h('div', { class: 'bw-col', style: 'gap:4px' }, fires, everyWrap)),
                field('From', bindDate(m, 'from')), field('Until', bindDate(m, 'until')),
                field('Chance %', bindInput(m, 'chance', { type: 'number', min: '1', max: '100', placeholder: '100' })),
                h('div', { class: 'bw-field' }, h('label', { text: 'Flags' }), h('div', { class: 'bw-row', style: 'gap:14px' },
                    bindCheck(m, 'silent', 'Silent', { title: 'Fires without a popup' }),
                    bindCheck(m, 'headline', 'World news', { title: 'When another country gets it (the AI picks its option), the player sees a one-line headline toast. Not for silent events.' }),
                    bindCheck(m, 'pulp', 'Pulp', { title: 'Pulp (over-the-top) content' })))),
            details(`Requires (${m.requires.length} condition${m.requires.length === 1 ? '' : 's'})`, false,
                bindLines(m, 'requires', { placeholder: 'One condition per line, e.g. exists DE' }),
                h('div', { class: 'bw-sub', text: 'All of them must be true for the event to fire. See Help for what conditions can say.' })),
            details('Design note', !!m.note, bindArea(m, 'note', { rows: 3, placeholder: 'For you and the model, not shown in the game' })),
        ];
    }

    function optionCard(m, o, i, redraw) {
        const move = d => {
            const j = i + d;
            if (j < 0 || j >= m.options.length) return;
            [m.options[i], m.options[j]] = [m.options[j], m.options[i]];
            redraw();
            commitForm();
        };
        const del = () => {
            if ((o.text.trim() || o.effects.length) && !confirm(`Remove option ${i + 1}${o.text ? ` (“${o.text.slice(0, 60)}”)` : ''}?`)) return;
            m.options.splice(i, 1);
            redraw();
            commitForm();
        };
        const sum = () => `What it does: ${o.effects.length} effect${o.effects.length === 1 ? '' : 's'}${o.showIf.length ? `, shown only if ${o.showIf.length} condition${o.showIf.length === 1 ? '' : 's'}` : ''}${parseFloat(o.ai) !== 1 ? `, AI weight ${o.ai}` : ''}`;
        const summary = h('summary', { text: sum() });
        const upd = () => { summary.textContent = sum(); };
        const effects = bindLines(o, 'effects', { placeholder: 'One effect per line, e.g. add stability 5\nA random outcome: 50%: It works. => set flag X' });
        const showIf = bindLines(o, 'showIf', { placeholder: 'One condition per line (leave empty to always show it)' });
        effects.addEventListener('input', upd);
        showIf.addEventListener('input', upd);
        return h('div', { class: 'bw-opt' },
            h('div', { class: 'bw-row', style: 'flex-wrap:nowrap' }, h('span', { class: 'bw-optn', text: String(i + 1) }),
                h('div', { class: 'grow' }, bindInput(o, 'text', { placeholder: 'What the player can choose' })),
                h('button', { class: 'bw-btn small', title: 'Move up', disabled: i === 0, onclick: () => move(-1) }, '↑'),
                h('button', { class: 'bw-btn small', title: 'Move down', disabled: i === m.options.length - 1, onclick: () => move(1) }, '↓'),
                h('button', { class: 'bw-btn small', title: 'Remove this option', onclick: del }, '✕')),
            h('details', {}, summary, h('div', { class: 'bw-col', style: 'gap:6px;margin-top:6px' },
                field('Effects', effects), field('Shown only if', showIf),
                field('AI weight', bindInput(o, 'ai', { type: 'number', step: '0.1', min: '0', style: 'width:110px' }, upd), 'How likely the AI is to pick it (1 = normal).'))));
    }

    const treeIds = {};
    async function pathIdList(leader) {
        if (!leader) return [];
        if (!treeIds[leader]) {
            try { treeIds[leader] = (await call(`/api/tree?leader=${encodeURIComponent(leader)}`)).paths; } catch { treeIds[leader] = []; }
        }
        return treeIds[leader];
    }

    function pathForm(m) {
        const list = h('datalist', { id: 'bw-pathids' });
        pathIdList(m.leader).then(ps => list.replaceChildren(...ps.filter(p => p.id !== m.id).map(p => h('option', { value: p.id, label: p.name }))));
        const descEl = bindArea(m, 'description', { rows: 5, class: 'bw-prose' });
        const needsBox = h('div', { class: 'bw-col', style: 'gap:6px' });
        const drawNeeds = () => needsBox.replaceChildren(...m.needs.map((g, i) => {
            const el = h('input', { type: 'text', list: 'bw-pathids', value: g, placeholder: 'A path id; several: A or B' });
            el.addEventListener('input', () => { m.needs[i] = el.value; commitForm(); });
            return h('div', { class: 'bw-row', style: 'flex-wrap:nowrap' }, h('div', { class: 'grow' }, el),
                h('button', { class: 'bw-btn small', title: 'Remove', onclick: () => { m.needs.splice(i, 1); drawNeeds(); commitForm(); } }, '✕'));
        }), h('div', {}, h('button', { class: 'bw-btn small', onclick: () => { m.needs.push(''); drawNeeds(); needsBox.querySelectorAll('input')[m.needs.length - 1]?.focus(); } }, '+ Add prerequisite')));
        drawNeeds();
        const pos = m.posRaw ? [field('Position', bindInput(m, 'posRaw', { placeholder: '3, 2' }))]
            : [field('Column', bindInput(m, 'x', { type: 'number' })), field('Row', bindInput(m, 'y', { type: 'number' }))];
        const expiry = bindSelect(m, 'expiry', [['bypass', 'then skip it'], ['fail', 'then it fails']]);
        return [
            list,
            field('Name', bindInput(m, 'name', { class: 'bw-big', placeholder: 'The path’s name' }, renderChips)),
            h('div', { class: 'bw-field' }, h('label', { text: 'Description' }), descEl,
                h('div', { class: 'bw-sub', text: 'A blank line starts a new paragraph.' }), paraWarn(descEl, 'PATH')),
            h('div', { class: 'bw-grid' },
                field('Leader', m.edit ? readOnly(m.leader, 'An existing path stays in its leader’s tree') : bindInput(m, 'leader', { placeholder: 'TR/TR_Inonu' })),
                ...pos,
                field('Available from', bindDate(m, 'available')),
                h('div', { class: 'bw-field' }, h('label', { text: 'Deadline' }), h('div', { class: 'bw-col', style: 'gap:4px' }, bindDate(m, 'deadline'), expiry))),
            h('div', { class: 'bw-field' }, h('label', { text: 'Needs' }), needsBox,
                h('div', { class: 'bw-sub', text: 'Each line must be done first; a line with “A or B” needs either one.' })),
            field('Excludes', bindInput(m, 'excludes', { placeholder: 'Paths it rules out, separated by commas' })),
            details(`Conditions (${m.conds.length})`, false, bindLines(m, 'conds', { placeholder: 'One condition per line' })),
            details(`When done (${m.effects.length} effect${m.effects.length === 1 ? '' : 's'})`, m.effects.length > 0,
                bindLines(m, 'effects', { placeholder: 'One effect per line, e.g. add stability 5\nA random outcome: 50%: It works. => set flag X' })),
            details('Design note', !!m.note, bindArea(m, 'note', { rows: 3, placeholder: 'For you and the model, not shown in the game' })),
            m.edit ? h('div', { class: 'bw-row' }, h('button', { class: 'bw-btn', onclick: () => gotoScene(m.id) }, 'Write its scene'),
                h('span', { class: 'bw-sub', text: 'Opens it in the Scenes tab.' }))
                : details('Scene (Yarn)', !!(m.scene && m.scene.trim()), ...pathSceneBox(m)),
        ];
    }

    // ---- Events side
    const ev = {};
    ev.country = h('select', { onchange: () => { store('ev.country', ev.country.value); fillCountryLists(ev); } });
    ev.list = h('div', { class: 'bw-list', style: 'max-height:26vh' });
    ev.made = madeFilter('ev.made', 'Writing', () => drawEventList());
    ev.brief = h('textarea', { rows: 5, placeholder: 'What happens: who, where, when, what the player must decide, and what it should lead to.' });
    ev.count = h('input', { type: 'number', min: '1', max: '5', value: store('ev.count') || '2' });
    ev.count.addEventListener('change', () => store('ev.count', ev.count.value));
    ev.temp = tempInput('ev.temp');
    ev.g = genControls(
        () => generateContent({ kind: 'events', iso: ev.country.value, brief: ev.brief.value, count: +ev.count.value, temperature: parseFloat(ev.temp.value) }),
        () => previewPrompt({ kind: 'events', iso: ev.country.value, brief: ev.brief.value, count: +ev.count.value }));
    allGen.push(ev.g);
    ev.rw = rewriteButton(ev);
    const eventsSide = h('div', { class: 'bw-col' },
        field('Country', ev.country), ev.made.el,
        h('div', { class: 'bw-field' }, h('div', { class: 'bw-label', text: 'Existing events (click one to edit it)' }), ev.list),
        ...(hosted ? [] : [field('Brief', ev.brief),
            h('div', { class: 'bw-row' }, h('div', { class: 'grow' }, field('How many events', ev.count)), h('div', { style: 'width:90px' }, field('Temp.', ev.temp))),
            ev.g.row, ev.rw.row]));

    // (The Decisions tab was removed in Dec 2026. A draft that still has a ## DECISION block opens, checks and exports
    // as before; the form view shows it as text.)

    async function fillCountryLists(side) {
        const iso = side.country.value;
        side.list.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:6px', text: 'Loading…' }));
        try {
            const r = await call(`/api/country?iso=${encodeURIComponent(iso)}`);
            side.items = side === ev ? r.events : r.decisions;
            drawEventList(side);
        } catch (e) { side.items = null; side.list.replaceChildren(h('div', { class: 'bw-sub', text: e.message })); }
    }
    function drawEventList(side = ev) {
        if (!side.items) return;
        const items = side.items.filter(it => !side.made?.value || madeOf('events', it.id) === side.made.value);
        side.list.replaceChildren(...(items.length ? items.map(it => h('div', { class: 'bw-item', onclick: () => side === ev ? openItem(it.id) : showItem(it.id) },
            h('span', { class: 'id', text: it.id }), h('span', { class: 'nm grow', text: it.title }),
            it.date ? h('span', { class: 'bw-badge', text: it.date }) : null, it.super ? h('span', { class: 'bw-badge', text: 'super' }) : null,
            side === ev ? madeBadge(madeOf('events', it.id)) : null))
            : [h('div', { class: 'bw-sub', style: 'padding:6px', text: side.items.length ? 'Nothing matches.' : 'None yet.' })]));
    }

    // =============================== CHARACTERS (Dec 2026) =================================
    // Leaders (Characters/Leaders/<ISO>) and other characters (Characters/Non-Leaders): name, country, ideology, texts,
    // portrait and flag. Save writes the asset itself (the previous file is kept in WriterDrafts/.history/project) and
    // asks an open Unity to import it; New character makes a new asset.
    // Real person or not (WriterDrafts/real_people.json, Dec 2026): a mark after the name of someone who never existed,
    // so they aren't looked up for photos. Shown in the Characters tab and the Images tab's portraits; set in Characters.
    const REAL_MARKS = {
        fictional: ['✦', 'Not a real person: made up for the game (or taken from other fiction), so there are no photos of them to look up'],
        unsure: ['?', 'Maybe not a real person: not sure they existed'],
    };
    const realMark = r => {
        const m = r && REAL_MARKS[r.is];
        return m ? h('span', { class: 'bw-realmark ' + r.is, title: m[1] + (r.guess ? ' (Claude’s guess; correct it in the Characters tab)' : ' (marked by you)'), text: m[0] }) : null;
    };
    // How much someone without a portrait needs one (portrait_need.py, WriterDrafts/portrait_priority.json, Dec 2026):
    // level.level 1 needed now (the game shows them), 2 next, 3 can wait, 4 not needed.
    const LEVELS = [['1', 'Needed now'], ['2', 'Next'], ['3', 'Can wait'], ['4', 'Not needed']];
    const LEVEL_FILTER = [['', 'Any'], ['1', 'Needed now'], ['12', 'Needed now and next'], ['2', 'Next'], ['3', 'Can wait'], ['4', 'Not needed']];
    const levelBadge = l => l?.level ? h('span', { class: `bw-badge lv${l.level}`, title: l.why || '', text: l.name }) : null;
    const levelWhy = l => l?.why ? l.why[0].toUpperCase() + l.why.slice(1) + (/[.!?]$/.test(l.why) ? '' : '.') : '';
    // A picker for one character's level, saved at once. done(level) redraws what shows it.
    const levelPicker = (asset, l, log, done) => {
        const s = h('select', { class: 'bw-level', onchange: async () => {
            try {
                const r = await call('/api/character/portrait-level', { asset, level: +s.value });
                logTo(log, `${asset}: portrait ${r.level.name || 'priority as suggested'} (saved).`);
                done(r.level);
            } catch (e) { logTo(log, 'Error: ' + e.message); }
        } });
        options(s, [['0', l.yours ? 'As suggested' : `As suggested: ${l.name}`], ...LEVELS], l.yours ? String(l.level) : '0');
        return s;
    };
    const chr = { list: [], ideologies: [], cur: null, saved: null, isNew: false, loaded: false, pictures: {} };
    const CHR_KEYS = ['name', 'country_name', 'map_label', 'iso', 'ideology_name', 'ideology', 'sub_ideology', 'extremity', 'description', 'icon', 'flag', 'hesitance', 'pulp', 'filler', 'not_person', 'always_in', 'always_as', 'breakaway_flag', 'gone_flags'];
    chr.country = h('select', { onchange: () => { store('chr.country', chr.country.value); drawCharList(); } });
    chr.kind = h('select', { onchange: () => { store('chr.kind', chr.kind.value); drawCharList(); } });
    options(chr.kind, [['all', 'Leaders and others'], ['leaders', 'Leaders'], ['others', 'Other characters (not leaders)'], ['filler', 'Filler leaders']], store('chr.kind') || 'all');
    chr.prio = h('select', { onchange: () => { store('chr.prio', chr.prio.value); drawCharList(); } });
    options(chr.prio, LEVEL_FILTER, store('chr.prio') || '');
    chr.prioField = field('Portrait', chr.prio);
    chr.made = madeFilter('chr.made', 'Pictures', () => drawCharList(), [['', 'AI and Human Made'], ['icon-ai', 'Portrait: AI'], ['icon-human', 'Portrait: Human Made'], ['flag-ai', 'Flag: AI'], ['flag-human', 'Flag: Human Made']]);
    const charMade = c => madeBoth(madeOf('images', c.icon), madeOf('images', c.flag));
    const charMadeWhy = c => [['Portrait', c.icon], ['Flag', c.flag]].filter(([, f]) => madeOf('images', f)).map(([l, f]) => `${l}: ${MADE_WORDS[madeOf('images', f)]}`).join('. ');
    chr.search = h('input', { type: 'search', placeholder: 'Name, asset or ideology…', oninput: () => drawCharList() });
    chr.count = h('div', { class: 'bw-sub' });
    chr.listEl = h('div', { class: 'bw-list', style: 'max-height:58vh' });
    const charsSide = h('div', { class: 'bw-col' },
        field('Country', chr.country), field('Show', chr.kind), chr.prioField, chr.made.el, field('Search', chr.search), chr.count, chr.listEl,
        h('div', { class: 'bw-row' }, h('button', { class: 'bw-btn primary', onclick: () => newCharacter() }, 'New character'),
            h('button', { class: 'bw-btn', title: 'Read the character assets again', onclick: () => loadCharacters(true) }, 'Reload')));
    chr.work = h('div', { class: 'bw-form' });
    chr.log = h('div', { class: 'bw-log' });
    const charsWork = h('div', { class: 'bw-col' }, chr.work, chr.log);

    async function loadCharacters(force) {
        if (chr.loaded && !force) return drawCharList();
        chr.listEl.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Reading the characters…' }));
        try {
            const r = await call('/api/characters');
            chr.list = r.characters;
            chr.ideologies = r.ideologies;
            chr.factions = r.factions || null;      // null: a helper started before the where-used list and these fields
            const levels = chr.list.some(c => c.level?.level);      // none on the hosted page
            chr.prioField.style.display = levels ? '' : 'none';
            if (!levels) chr.prio.value = '';
            chr.loaded = true;
            co.onPeople?.();        // an open Unified Names shows them on its lines
            options(chr.country, [['', 'All countries'], ...countryItems(true)], store('chr.country') || '');
            drawCharList();
            if (!chr.cur) chr.work.replaceChildren(h('div', { class: 'bw-sub', text: 'Pick a character on the left to edit them, or make a new one.' }));
        } catch (e) { chr.listEl.replaceChildren(h('div', { class: 'bw-sub bw-bad', style: 'padding:8px', text: e.message })); }
    }

    function drawCharList() {
        const iso = chr.country.value, kind = chr.kind.value, prio = chr.prio.value, [pic, picBy] = chr.made.value.split('-');
        const words = chr.search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        const hits = chr.list.filter(c => (!iso || c.iso === iso || c.folder === iso || c.iso.split('_')[0] === iso)
            && (kind === 'all' || (kind === 'filler' ? c.filler : (kind === 'leaders') === c.leader))
            && (!prio || (c.level?.level && prio.includes(c.level.level)))
            && (!pic || madeOf('images', c[pic]) === picBy)
            && words.every(w => `${c.name} ${c.asset} ${c.ideology_name}`.toLowerCase().includes(w)))
            .sort((a, b) => (prio ? a.level.level - b.level.level : 0) || a.name.localeCompare(b.name));
        chr.count.textContent = `${hits.length} of ${chr.list.length} characters`;
        const shown = hits.slice(0, 400);
        chr.listEl.replaceChildren(...shown.map(c => h('div', { class: 'bw-item bw-charitem' + (chr.cur?.key === c.key ? ' on' : ''), title: c.key, onclick: () => openCharacter(c.key) },
            c.icon && !c.icon.startsWith('?') ? h('img', { src: artUrl(c.icon), loading: 'lazy', alt: '' }) : h('span', { class: 'bw-noimg' }),
            h('span', { class: 'grow', style: 'min-width:0' }, h('div', { class: 'n1' }, c.name, realMark(c.real)),
                h('div', { class: 'nm', text: [c.asset, c.ideology_name].filter(Boolean).join(' · ') })),
            levelBadge(c.level), madeBadge(charMade(c), charMadeWhy(c)),
            c.pulp ? h('span', { class: 'bw-badge', title: 'Only in pulp mode', text: 'pulp' }) : null,
            c.leader ? null : h('span', { class: 'bw-badge', text: 'not a leader' }))));
        if (hits.length > shown.length) chr.listEl.append(h('div', { class: 'bw-sub', style: 'padding:8px', text: `…and ${hits.length - shown.length} more: pick a country or search.` }));
        if (!hits.length) chr.listEl.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Nobody matches.' }));
    }

    function charDirty() {
        if (!chr.cur) return false;
        if (chr.isNew) return !!(chr.cur.name || chr.cur.description);
        return CHR_KEYS.some(k => String(chr.cur[k] ?? '') !== String(chr.saved[k] ?? ''));
    }

    async function openCharacter(key) {
        if (charDirty() && !confirm(`Discard the unsaved changes to ${chr.cur.name || 'the new character'}?`)) return;
        try {
            showCharacter(await call('/api/character?key=' + encodeURIComponent(key)));
        } catch (e) { logTo(chr.log, 'Error: ' + e.message); }
    }

    function newCharacter(preset = {}) {
        if (charDirty() && !confirm(`Discard the unsaved changes to ${chr.cur.name || 'the new character'}?`)) return false;
        showCharacter({ key: '', leader: true, asset: '', iso: chr.country.value || '', name: '', country_name: '', ideology_name: '',
            ideology: '', sub_ideology: '', description: '', icon: 'Art/CountryLeaders/ZZ_Unknown.png', flag: '', hesitance: 0, pulp: false,
            ...(chr.factions ? { always_in: '', always_as: 3, breakaway_flag: '', gone_flags: [] } : {}), ...preset }, true);
        return true;
    }

    // Another one of the same country and ideology
    function newLike(c) {
        const preset = { leader: c.leader };
        for (const k of ['iso', 'country_name', 'ideology_name', 'ideology', 'sub_ideology', 'hesitance', 'extremity', 'pulp', 'filler']) if (k in c) preset[k] = c[k];
        newCharacter(preset);
    }

    // Where the Countries tab uses a leader: the countries they start in or come back to, and their lines in Unified Names
    function countryLinks(key) {
        const box = h('div', { class: 'bw-row bw-colinks' });
        readCountries().then(() => {
            const go = (text, title, open) => h('button', { class: 'bw-btn small', title, onclick: async () => { await loadCountries(); switchTab('countries'); open(); } }, text);
            const links = [
                ...co.list.filter(x => x.starting_leader === key).map(x => go(`Starts ${x.name}`, `Open ${x.name} in the Countries tab`, () => openCountry(x.iso))),
                ...co.list.filter(x => x.restored_leader === key).map(x => go(`Restored leader of ${x.name}`, `Open ${x.name} in the Countries tab`, () => openCountry(x.iso))),
                ...co.unified.flatMap(x => x.governments.filter(g => g.leader === key).map(g => go(`${x.id}: “${g.name || x.default_name || x.whole}”`, `Their line in the Unified Names ${x.id}; click to open it`, () => openUnified(x.id)))),
            ];
            if (links.length) box.replaceChildren(h('span', { class: 'bw-sub', text: 'In the Countries tab:' }), ...links);
        }).catch(() => { /* the form works without the links */ });
        return box;
    }

    // The flags that mean somebody is gone: a chip for each, and a box that suggests the game's flags
    function flagChips(c, changed) {
        const box = h('div', { class: 'bw-unichips' });
        const known = () => kit.data?.flags || [];
        const list = h('datalist', { id: 'bw-goneflags' });
        const inp = h('input', { type: 'text', class: 'bw-goneflag', list: 'bw-goneflags', placeholder: 'Add a flag…', 'aria-label': 'Add a flag' });
        const note = h('span', { class: 'bw-sub' });
        const suggest = () => {
            const q = inp.value.trim().toLowerCase(), own = (c.asset || '').toLowerCase();
            const hits = known().filter(([k]) => q ? k.toLowerCase().includes(q) : own && k.toLowerCase().startsWith(own));
            list.replaceChildren(...hits.slice(0, 60).map(([k, label]) => h('option', { value: k, text: label || '' })));
        };
        const add = () => {
            const v = inp.value.trim();
            if (!v) return;
            if (!/^[A-Za-z0-9_]+$/.test(v)) { note.textContent = 'A flag is letters, digits and _ only.'; return; }
            inp.value = '';
            note.textContent = kit.data && !known().some(([k]) => k === v) ? `Nothing in the game sets ${v} yet.` : '';
            if (!c.gone_flags.includes(v)) { c.gone_flags = [...c.gone_flags, v]; changed(); }
            draw();
            inp.focus();
        };
        inp.addEventListener('input', suggest);
        inp.addEventListener('focus', () => { loadKit().then(suggest); });
        inp.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); add(); } });
        const btn = h('button', { type: 'button', class: 'bw-btn small', onclick: add }, 'Add');
        const draw = () => box.replaceChildren(...c.gone_flags.map(v => h('span', { class: 'bw-unichip' }, h('span', { text: v }),
            h('button', { type: 'button', title: 'Remove', onclick: () => { c.gone_flags = c.gone_flags.filter(x => x !== v); changed(); draw(); } }, '×'))), inp, btn, list, note);
        draw();
        return box;
    }

    // Where they're used (char_uses.py): the scenes, events, paths, decisions and panels that name them, and what each does
    // with them. Read when it's opened; it stays open or closed from one character to the next.
    const USE_KINDS = [['scenes', 'Scenes', 'scene'], ['events', 'Events', 'event'], ['paths', 'Paths', 'path'], ['decisions', 'Decisions', 'decision'], ['other', 'Panels, goals, wars and battles', 'other']];
    function usesBox(c) {
        const say = h('summary', { text: 'Where they’re used' });
        const body = h('div', { class: 'bw-col', style: 'gap:8px;margin-top:8px' });
        const box = h('details', { class: 'bw-uses' }, say, body);
        const openUse = (kind, id) => {
            if (kind === 'decisions') return showItem(id);
            switchTab(kind);
            if (kind === 'scenes') openScene(id); else openItem(id);
        };
        const row = (kind, i) => h('div', { class: 'bw-item' + (kind === 'other' ? ' still' : ''), title: i.file, onclick: kind === 'other' ? undefined : () => openUse(kind, i.id) },
            h('span', { class: 'id', text: i.id }), i.title ? h('span', { class: 'nm', text: i.title }) : null,
            i.where || i.date ? h('span', { class: 'bw-badge', text: i.where || i.date }) : null, h('span', { class: 'why', text: i.why.join(' · ') }));
        const show = r => {
            const total = USE_KINDS.reduce((n, [k]) => n + r[k].length, 0);
            const count = USE_KINDS.filter(([k]) => r[k].length).map(([k, , one]) => `${r[k].length} ${one}${one === 'other' || r[k].length === 1 ? '' : 's'}`);
            say.textContent = `Where they’re used: ${total ? count.join(', ') : 'nowhere yet'}`;
            if (!total) return body.replaceChildren(h('div', { class: 'bw-sub', text: `No scene, event, path, decision or panel names ${c.asset}${r.tree ? `, apart from their own ${r.tree} paths` : ''}. A name in running text doesn’t count.` }));
            const groups = USE_KINDS.filter(([k]) => r[k].length).map(([k, label]) => {
                const rows = r[k].map(i => ({ el: row(k, i), text: `${i.id} ${i.title} ${i.where || ''} ${i.why.join(' ')}`.toLowerCase() }));
                const head = h('b', { text: `${label} (${rows.length})` });
                return { rows, head, label, el: h('div', {}, head, h('div', { class: 'bw-list' }, ...rows.map(x => x.el))) };
            });
            const find = h('input', { type: 'search', placeholder: 'Filter: an id, a title, or “puts them in power”…', 'aria-label': 'Filter where they’re used' });
            find.addEventListener('input', () => {
                const words = find.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
                for (const g of groups) {
                    let n = 0;
                    for (const x of g.rows) { const hit = words.every(w => x.text.includes(w)); x.el.style.display = hit ? '' : 'none'; if (hit) n++; }
                    g.el.style.display = n ? '' : 'none';
                    g.head.textContent = `${g.label} (${n === g.rows.length ? n : `${n} of ${g.rows.length}`})`;
                }
            });
            body.replaceChildren(...[total > 12 ? find : null, r.tree ? h('div', { class: 'bw-sub', text: `Their own path tree has ${r.tree} paths.` }) : null, ...groups.map(g => g.el),
                h('div', { class: 'bw-sub', text: 'Click a scene, event, path or decision to open it. A name in running text isn’t counted.' })].filter(Boolean));
        };
        let asked = false;
        const load = async () => {
            if (asked) return;
            asked = true;
            body.replaceChildren(h('div', { class: 'bw-sub', text: `Looking through the project (${hosted ? 'up to a minute' : 'a few seconds'} the first time)…` }));
            try { show(await call('/api/character/uses?key=' + encodeURIComponent(c.key))); }
            catch (e) { asked = false; body.replaceChildren(h('div', { class: 'bw-sub bw-bad', text: e.message })); }
        };
        box.addEventListener('toggle', () => { store('chr.uses', box.open ? '1' : '0'); if (box.open) load(); });
        if (store('chr.uses') === '1') box.open = true;
        return box;
    }

    function showCharacter(c, isNew = false) {
        chr.cur = { ...c };
        chr.saved = isNew ? null : { ...c };
        chr.isNew = isNew;
        for (const el of chr.listEl.querySelectorAll('.bw-item')) el.classList.toggle('on', el.title === c.key);
        renderCharForm();
    }

    function renderCharForm() {
        const c = chr.cur, isNew = chr.isNew;
        const state_ = h('span', { class: 'bw-sub bw-unsaved' });
        const saveBtn = h('button', { class: 'bw-btn primary', onclick: () => saveCharacter() }, isNew ? 'Create' : 'Save');
        const changed = () => {
            const dirty = charDirty();
            saveBtn.disabled = !isNew && !dirty;
            state_.textContent = !isNew && dirty ? '● unsaved changes' : '';
        };
        chr.changed = changed;
        const inp = (key, attrs = {}, after) => {
            const el = h('input', { type: 'text', ...attrs, value: c[key] ?? '' });
            el.addEventListener('input', () => { c[key] = el.value; after?.(); changed(); });
            return el;
        };
        const area = (key, attrs = {}) => {
            const el = h('textarea', { rows: 3, ...attrs });
            el.value = c[key] ?? '';
            el.addEventListener('input', () => { c[key] = el.value; changed(); });
            return el;
        };
        const sel = (key, items, after) => {
            const el = h('select');
            options(el, items, String(c[key] ?? ''));
            el.addEventListener('change', () => { c[key] = el.value; after?.(); changed(); });
            return el;
        };
        const tick = (key, text) => {
            const el = h('input', { type: 'checkbox' });
            el.checked = !!c[key];
            el.addEventListener('change', () => { c[key] = el.checked; changed(); });
            return h('label', { class: 'bw-check' }, el, text);
        };
        // The map label, extremity, filler and "not a person" (Dec 2026): a helper started before they were added doesn't
        // read or save them, so they aren't offered then.
        const more = isNew ? chr.list.some(x => 'filler' in x) : 'filler' in c;
        const newer = !!chr.factions && 'gone_flags' in c;
        const ranks = [['2', 'Partner'], ['3', 'Dependent'], ['4', 'Held by force']];
        if (['0', '1'].includes(String(c.always_as))) ranks.unshift([String(c.always_as), c.always_as ? 'Leader' : 'None']);
        const factionItems = [['', '(none)'], ...(chr.factions || []).map(([t, n]) => [t, `${n} (${t})`])];
        if (c.always_in && !factionItems.some(i => i[0] === c.always_in)) factionItems.push([c.always_in, `${c.always_in} (no such faction)`]);
        const rankSel = sel('always_as', ranks);
        const rankOn = () => { rankSel.disabled = !c.always_in; };
        rankOn();
        const extremes = [['0', 'As their ideology'], ['1', 'Lenient'], ['2', 'Moderate'], ['3', 'Extreme']];
        const ideoItems = [['', '(none)'], ...chr.ideologies.map(i => [i.guid, i.name])];
        const isoItems = [['', '(pick one)'], ...countryItems(true)];
        const hes = [['-3', '-3 (far less hesitant)'], ['-2', '-2'], ['-1', '-1 (less hesitant)'], ['0', '0 (as their ideology)'], ['1', '+1 (more hesitant)'], ['2', '+2'], ['3', '+3 (far more hesitant)']];

        // New: where the asset goes and its file name (events, paths and scenes refer to characters by it).
        let assetEl = null;
        const suggest = () => {
            if (!isNew || c.assetTouched) return;
            const last = (c.name || '').normalize('NFD').replace(/[̀-ͯ]/g, '').trim().split(/\s+/).pop() || '';
            c.asset = last ? `${(c.iso || 'XX').split('_')[0]}_${last.replace(/[^A-Za-z0-9]/g, '')}` : '';
            if (assetEl) assetEl.value = c.asset;
        };
        if (isNew) c.leaderSel = c.leader ? '1' : '0';
        const newBits = isNew ? [h('div', { class: 'bw-grid' },
            field('Kind', sel('leaderSel', [['1', 'Leader of a country'], ['0', 'Other character (minister, general…)']], () => { c.leader = c.leaderSel === '1'; })),
            field('Asset name', (assetEl = inp('asset', { placeholder: 'DE_Speer' }, () => { c.assetTouched = true; })),
                'The file name; events, paths and scenes refer to the character by it.'))] : [];

        const head = h('div', { class: 'bw-formhead' },
            h('div', { class: 'bw-row' },
                h('b', { class: 'grow' }, isNew ? 'New character' : c.name || c.asset, isNew ? null : realMark(c.real)), state_,
                !isNew && !hosted ? h('button', { class: 'bw-btn small', title: 'Make or change their portrait in the Images tab', onclick: () => drawPortraitFor(c) }, 'Draw a portrait…') : null,
                !isNew ? h('button', { class: 'bw-btn small', title: 'A new character with the same country, ideology and sub-ideology text; the name, description and pictures start empty', onclick: () => newLike(c) }, 'New like this') : null,
                !isNew ? h('button', { class: 'bw-btn small', title: 'Undo the unsaved changes', onclick: () => { chr.cur = { ...chr.saved }; renderCharForm(); } }, 'Revert') : null,
                saveBtn),
            h('div', { class: 'bw-sub', text: isNew ? 'Create writes a new asset in Characters/Leaders/<country> (or Characters/Non-Leaders) and its .meta.'
                : `${c.file}${c.leader ? '' : ' (not a leader)'}${c.has_paths ? ' · has a path tree' : ''}${c.breakaway ? ' · leads a breakaway state' : ''}${c.pulp ? ' · pulp mode only' : ''}` }),
            isNew || !c.leader ? null : countryLinks(c.key));

        // Real person or not: saved at once to WriterDrafts/real_people.json (not part of the asset, so not Save/Revert).
        const realSel = h('select', { onchange: async () => {
            try {
                const r = await call('/api/character/real', { asset: c.asset, is: realSel.value });
                c.real = r.real;
                if (chr.saved) chr.saved.real = r.real;
                const item = chr.list.find(x => x.asset === c.asset);
                if (item) item.real = r.real;
                drawCharList();
                renderCharForm();
                logTo(chr.log, `${c.name || c.asset}: ${realSel.selectedOptions[0].text.toLowerCase()} (saved).`);
            } catch (e) { logTo(chr.log, 'Error: ' + e.message); }
        } });
        options(realSel, [['', 'Not marked'], ['real', 'Real person'], ['fictional', 'Not a real person'], ['unsure', 'Not sure']], c.real?.is || '');
        const realField = isNew || hosted ? null : field('Real person?', h('div', { class: 'bw-row' }, realSel, realMark(c.real)),
            (c.real?.guess ? 'Claude’s guess from the name and description; change it if it’s wrong. ' : '')
            + 'Made-up people get ✦ by their name here and in the Images tab, so you know there are no photos to look up. Saved as soon as you pick.');

        const levelField = isNew || !c.level?.level ? null : field('Portrait needed?', levelPicker(c.asset, c.level, chr.log, l => {
            c.level = l;
            if (chr.saved) chr.saved.level = l;
            const item = chr.list.find(x => x.asset === c.asset);
            if (item) item.level = l;
            drawCharList();
            renderCharForm();
        }), levelWhy(c.level));

        chr.work.replaceChildren(...[head, !isNew && newer ? usesBox(c) : null, ...newBits,
            field('Name', inp('name', { class: 'bw-big', placeholder: 'Their full name' }, suggest)), realField, levelField,
            h('div', { class: 'bw-grid' },
                field('Country', sel('iso', isoItems, suggest)),
                field('Country’s name under them', inp('country_name', { placeholder: 'Only if they rename it' })),
                more ? field('Its label on the map', inp('map_label', { placeholder: 'If that’s too long' })) : null,
                field('Ideology', sel('ideology', ideoItems)),
                field('Ideology shown as', inp('ideology_name', { placeholder: 'e.g. Silent Conservatism' })),
                field('Hesitance', sel('hesitance', hes)),
                more ? field('Extremity', sel('extremity', extremes)) : null),
            more ? h('div', { class: 'bw-sub', text: 'Extremity: an extreme leader destroys the countries they beat when a war’s terms are Automatic, and fields penal legions and suicide bombers; a lenient one never does. The two don’t count as friendly governments to each other.' }) : null,
            more ? field('Role', h('div', { class: 'bw-row', style: 'flex-wrap:wrap;gap:6px 18px' }, tick('filler', 'Filler leader'), tick('not_person', 'Not a person')),
                'Filler: a war or an event puts them in power only when nobody else fits as well; untick it once they have paths of their own. Not a person: a council, a movement or an empty chair, so it’s never killed, jailed or exiled.') : null,
            newer && (isNew || c.leader) ? h('div', { class: 'bw-field' }, h('div', { class: 'bw-grid' },
                field('Always in a faction', sel('always_in', factionItems, rankOn)), field('As its', rankSel)),
                h('div', { class: 'bw-sub', text: 'The country joins that faction while they govern it, and rejoins whenever it leaves (not while it’s at war with the faction’s leader, or before the faction is founded).' })) : null,
            newer ? field('Gone when', flagChips(c, changed), 'Story flags that mean they’re tried, shot, dead or exiled: while one is set, nothing puts them in power and the Leaders panel leaves them out. New stories set their fate instead (the Set Fate effect, or <<set_fate>> in a scene).') : null,
            field('Pulp', tick('pulp', 'Only shows up in pulp mode'), 'Pulp mode only (silly, supernatural or super-science). Outside pulp mode a war’s regime change never installs them and the Leaders panel doesn’t list them; events that install them should be ticked Pulp too.'),
            field('Description', area('description', { rows: 5, class: 'bw-prose' })),
            field('Sub-ideology text', area('sub_ideology', { rows: 3 }), 'Empty: the game shows the ideology’s own description.'),
            h('div', { class: 'bw-row', style: 'align-items:flex-start;gap:24px' }, picField('icon', 'portrait'), picField('flag', 'flag'),
                newer && (isNew || c.leader) ? picField('breakaway_flag', 'flag', 'Flag of their breakaway state (empty: the same one)') : null)].filter(Boolean));
        changed();
    }

    // A portrait or flag: what it is now, Change… (the game's pictures, as rows) and None (flags). obj[key] is the
    // picture's path under Resources; compact: a small flag and Flag… (the Unified Names lines).
    function pictureField(obj, key, what, { label, onChange, allowNone, compact } = {}) {
        const box = h('div', { class: 'bw-field' + (compact ? ' bw-picsmall' : ''), style: compact ? '' : 'min-width:220px;flex:1' });
        const draw = () => {
            const rel = obj[key] || '';
            const missing = rel.startsWith('?');
            if (compact) box.style.flexBasis = '';
            const img = rel && !missing ? h('img', { class: what === 'portrait' ? 'bw-charpic' : compact ? 'bw-coflag' : 'bw-charflag', src: artUrl(rel), alt: '', title: rel })
                : h('div', { class: 'bw-sub', text: missing ? 'the file is missing' : compact ? 'no flag' : 'none' });
            const btns = h('div', { class: 'bw-row' },
                h('button', { class: 'bw-btn small', onclick: () => openPick() }, compact ? 'Flag…' : 'Change…'),
                allowNone && rel ? h('button', { class: 'bw-btn small', onclick: () => { obj[key] = ''; onChange?.(); draw(); } }, 'None') : null);
            const tick = madeTick('images', rel, { log: state.tab === 'countries' ? co.log : chr.log });
            if (compact) return box.replaceChildren(h('div', { class: 'bw-row' }, img, btns, tick));
            box.replaceChildren(h('label', { text: label }),
                h('div', { class: 'bw-row', style: 'align-items:flex-end' }, img,
                    h('div', { class: 'bw-col', style: 'gap:4px' }, rel ? h('code', { class: 'bw-sub', text: rel.split('/').pop() }) : null, tick, btns)));
        };
        const openPick = async () => {
            try {
                if (!chr.pictures[what]) chr.pictures[what] = (await call('/api/character/pictures?what=' + what)).files;
            } catch (e) { return logTo(state.tab === 'countries' ? co.log : chr.log, 'Error: ' + e.message); }
            const items = chr.pictures[what];
            const p = rowPicker({
                items, onClose: draw,
                placeholder: `Filter ${items.length} ${what === 'portrait' ? 'portraits' : 'flags'} by file name…`,
                onPick: it => { obj[key] = it.value; onChange?.(); draw(); },
            });
            if (compact) box.style.flexBasis = '100%';
            box.append(p.el);
            p.focus();
        };
        draw();
        return box;
    }
    function picField(key, what, label) {
        return pictureField(chr.cur, key, what, { label: label || (what === 'portrait' ? 'Portrait' : 'Flag (as leader; usually none)'), onChange: () => chr.changed(), allowNone: what === 'flag' });
    }

    const keptNote = hosted ? 'on your branch on GitHub' : 'the previous version is in WriterDrafts/.history';

    async function saveCharacter() {
        const c = chr.cur;
        if (!c) return;
        try {
            let r;
            if (chr.isNew) {
                const body = { leader: c.leader, asset: (c.asset || '').trim() };
                for (const k of CHR_KEYS) body[k] = c[k];
                r = await call('/api/character/new', body);
                logTo(chr.log, `Created ${r.created.join(', ')}${hosted ? ' on your branch.' : '. ' + r.unity}`);
            } else {
                const values = {};
                for (const k of CHR_KEYS) if (String(c[k] ?? '') !== String(chr.saved[k] ?? '')) values[k] = c[k];
                if (!Object.keys(values).length) return;
                r = await call('/api/character/save', { key: c.key, values });
                logTo(chr.log, r.changed ? `Saved ${r.file} (${keptNote}). ${hosted ? '' : r.unity || ''}` : 'Nothing to change.');
            }
            showCharacter(r.character);
            artPortraits = null;          // the Images tab's portrait picker reads the names again
            await loadCharacters(true);
            refreshCatalog();
        } catch (e) { logTo(chr.log, 'Error: ' + e.message); }
    }

    async function drawPortraitFor(c) {
        if (charDirty() && !confirm('Leave the unsaved changes here and go to the Images tab?')) return;
        switchTab('images');
        if (im.kind !== 'portrait') setImKind('portrait');
        await openImTarget(c.leader ? c.key.replace(/^Leaders\//, '') : c.key);
    }

    // =============================== COUNTRIES (Dec 2026) ==================================
    // A country's own asset (Resources/Countries/<ISO>.asset: its name, the leader it starts with, whether the player can
    // pick it, its Yarn tag), its leaders and other characters (opened in the Character Editor, here in this tab), and the
    // Unified Names assets (Resources/UnifiedNames): the name a whole country takes once one of its parts unifies it.
    const co = { list: [], unified: [], wars: [], ideologies: [], cur: null, saved: null, uni: null, uniSaved: null, uniNew: false, read: false, loaded: false, view: 'none', turn: 0 };
    const CO_KEYS = ['name', 'starting_leader', 'restored_leader', 'playable', 'yarn_tag'];
    const UNI_KEYS = ['whole', 'iso', 'unifiers', 'wars', 'unified_flag', 'priority', 'capital', 'default_name', 'default_flag', 'use_leader_names', 'governments', 'ideologies', 'notes'];
    co.show = h('select', { onchange: () => { store('co.show', co.show.value); drawCountryList(); } });
    options(co.show, [['all', 'All countries'], ['playable', 'Playable countries'], ['closed', 'Not playable'], ['unified', 'Unified Names']], store('co.show') || 'all');
    co.made = madeFilter('co.made', 'Flag', () => drawCountryList());
    co.search = h('input', { type: 'search', placeholder: 'Name, ISO or leader…', oninput: () => drawCountryList() });
    co.count = h('div', { class: 'bw-sub' });
    co.listEl = h('div', { class: 'bw-list', style: 'max-height:58vh' });
    const countriesSide = h('div', { class: 'bw-col' },
        field('Show', co.show), co.made.el, field('Search', co.search), co.count, co.listEl,
        h('div', { class: 'bw-row' },
            h('button', { class: 'bw-btn', title: 'A new Resources/UnifiedNames asset: the name a whole country takes once one of its parts unifies it', onclick: () => newUnified(co.cur ? { unifiers: [co.cur.iso] } : {}) }, 'New Unified Names'),
            h('button', { class: 'bw-btn', title: 'Read the country assets again', onclick: () => loadCountries(true) }, 'Reload')));
    co.work = h('div', { class: 'bw-form' });
    co.log = h('div', { class: 'bw-log' });
    const countriesWork = h('div', { class: 'bw-col' }, co.work, co.log);

    const byName = (a, b) => a.name.localeCompare(b.name);
    const charByKey = key => chr.list.find(c => c.key === key);
    // Everyone of a country: its folder under Characters/Leaders, or its ISO (a breakaway's starts with it, e.g. RA_Kamchatka)
    const charsOf = iso => chr.list.filter(c => c.folder === iso || c.iso === iso || (c.iso || '').split('_')[0] === iso);
    const countryPairs = () => [...co.list.slice().sort(byName).map(c => [c.iso, `${c.name} (${c.iso})`]),
        ...(state.catalog?.breakaways || []).map(i => [i, `${i} (breakaway)`])];
    // A country's flag: its starting leader's, else Art/CountryFlags/Flag_<ISO>.png
    function countryFlag(c) {
        const l = charByKey(c.starting_leader);
        return l && l.flag && !l.flag.startsWith('?') ? l.flag : `Art/CountryFlags/Flag_${c.iso}.png`;
    }
    const flagImg = (rel, cls = 'bw-coflag') => h('img', { class: cls, src: artUrl(rel), loading: 'lazy', alt: '', onerror: e => { e.target.style.visibility = 'hidden'; } });

    // The country and Unified Names assets, without the tab's page
    async function readCountries(force) {
        if (co.read && !force) return;
        const r = await call('/api/countries');
        for (const u of r.unified) u.priority = String(u.priority);
        Object.assign(co, { list: r.countries, unified: r.unified, wars: r.wars, ideologies: r.ideologies, read: true });
    }

    async function loadCountries(force) {
        if (co.loaded && !force) return drawCountryList();
        co.listEl.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Reading the countries…' }));
        try {
            await Promise.all([readCountries(true), loadCharacters(force)]);
            co.loaded = true;
            drawCountryList();
            const last = store('co.iso');
            if (co.view === 'none' && last && co.list.some(c => c.iso === last)) await openCountry(last);
            else if (co.view === 'none') co.work.replaceChildren(h('div', { class: 'bw-sub', text: 'Pick a country on the left: its name, its starting leader, its leaders and other characters, and the unified names it can take.' }));
            else if (co.view === 'country' && force && !coDirty()) await openCountry(co.cur.iso, { reread: true });
        } catch (e) { co.listEl.replaceChildren(h('div', { class: 'bw-sub bw-bad', style: 'padding:8px', text: e.message })); }
    }

    function drawCountryList() {
        const words = co.search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        const none = h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Nothing matches.' });
        co.made.el.style.display = made.on && co.show.value !== 'unified' ? '' : 'none';
        if (co.show.value === 'unified') {
            const hits = co.unified.filter(u => words.every(w => `${u.id} ${u.whole} ${u.iso} ${u.unifiers.join(' ')} ${u.default_name}`.toLowerCase().includes(w)));
            co.count.textContent = `${hits.length} of ${co.unified.length} Unified Names assets`;
            co.listEl.replaceChildren(...(hits.length ? hits.map(u => h('div', { class: 'bw-item' + (co.view === 'unified' && co.uni?.id === u.id ? ' on' : ''), title: u.file, onclick: () => openUnified(u.id) },
                h('span', { class: 'id', text: u.id }),
                h('span', { class: 'nm grow', text: [u.default_name || u.whole, u.unifiers.length ? `${u.unifiers.length} unifier${u.unifiers.length === 1 ? '' : 's'}` : ''].filter(Boolean).join(' · ') }),
                u.iso ? h('span', { class: 'bw-badge', title: 'Names this country whoever leads it', text: u.iso }) : null)) : [none]));
            return;
        }
        const show = co.show.value;
        const hits = co.list.filter(c => (show === 'all' || (show === 'playable') === c.playable)
            && (!co.made.value || madeOf('images', countryFlag(c)) === co.made.value)
            && words.every(w => `${c.name} ${c.iso} ${charByKey(c.starting_leader)?.name || ''} ${c.yarn_tag}`.toLowerCase().includes(w)))
            .sort(byName);
        co.count.textContent = `${hits.length} of ${co.list.length} countries`;
        co.listEl.replaceChildren(...(hits.length ? hits.map(c => h('div', { class: 'bw-item bw-charitem bw-coitem' + (co.view !== 'unified' && co.cur?.iso === c.iso ? ' on' : ''), title: c.iso, onclick: () => openCountry(c.iso) },
            flagImg(countryFlag(c)),
            h('span', { class: 'grow', style: 'min-width:0' }, h('div', { class: 'n1', text: c.name }),
                h('div', { class: 'nm', text: [c.iso, charByKey(c.starting_leader)?.name].filter(Boolean).join(' · ') })),
            madeBadge(madeOf('images', countryFlag(c)), 'Its flag'),
            c.playable ? null : h('span', { class: 'bw-badge', title: 'The player can’t pick it', text: 'not playable' }))) : [none]));
    }

    function coDirty() { return !!co.cur && CO_KEYS.some(k => String(co.cur[k] ?? '') !== String(co.saved[k] ?? '')); }
    function uniDirty() {
        if (!co.uni) return false;
        if (co.uniNew) return !!(co.uni.id || co.uni.whole || co.uni.default_name);
        return UNI_KEYS.some(k => JSON.stringify(co.uni[k] ?? '') !== JSON.stringify(co.uniSaved[k] ?? ''));
    }
    // Leaving the character or the Unified Names open here (the country's own unsaved changes stay until another country)
    function leaveSub() {
        if (co.view === 'character' && charDirty()) {
            if (!confirm(`Discard the unsaved changes to ${chr.cur.name || 'the new character'}?`)) return false;
            chr.cur = null; chr.isNew = false;
            chr.work.replaceChildren(h('div', { class: 'bw-sub', text: 'Pick a character on the left to edit them, or make a new one.' }));
        }
        if (co.view === 'unified' && uniDirty() && !confirm(`Discard the unsaved changes to ${co.uni.id || 'the new Unified Names'}?`)) return false;
        if (co.view === 'unified') co.uni = null;
        return true;
    }

    async function openCountry(iso, { reread = false } = {}) {
        if (!leaveSub()) return;
        const same = co.cur?.iso === iso;
        if (!same && coDirty() && !confirm(`Discard the unsaved changes to ${co.cur.name}?`)) return;
        const turn = ++co.turn;
        try {
            if (!same || reread) {
                const c = await call('/api/country/info?iso=' + encodeURIComponent(iso));
                if (turn !== co.turn) return;        // something else was opened while it loaded
                co.cur = { ...c };
                co.saved = { ...c };
            }
            store('co.iso', iso);
            renderCountryForm();
            drawCountryList();
        } catch (e) { logTo(co.log, 'Error: ' + e.message); }
    }

    function renderCountryForm({ keepScroll = false } = {}) {
        const c = co.cur;
        if (!c) return;
        co.view = 'country';
        const state_ = h('span', { class: 'bw-sub bw-unsaved' });
        const saveBtn = h('button', { class: 'bw-btn primary', onclick: () => saveCountry() }, 'Save');
        const flagBox = h('span');
        const flagTick = h('span');
        const drawFlag = () => { flagBox.replaceChildren(flagImg(countryFlag(c), 'bw-coflag big')); flagTick.replaceChildren(madeTick('images', countryFlag(c), { label: 'Flag Human Made', log: co.log }) || ''); };
        const changed = () => { const d = coDirty(); saveBtn.disabled = !d; state_.textContent = d ? '● unsaved changes' : ''; };
        const inp = (key, attrs = {}) => {
            const el = h('input', { type: 'text', ...attrs, value: c[key] ?? '' });
            el.addEventListener('input', () => { c[key] = el.value; changed(); });
            return el;
        };
        const people = charsOf(c.iso);
        const leaders = people.filter(p => p.leader).sort(byName);
        const others = people.filter(p => !p.leader).sort(byName);
        const startItems = leaders.map(p => [p.key, `${p.name} (${p.asset})`]);
        if (c.starting_leader && !startItems.some(i => i[0] === c.starting_leader)) startItems.unshift([c.starting_leader, c.starting_leader]);
        const startSel = h('select');
        options(startSel, [['', '(none)'], ...startItems], c.starting_leader || '');
        startSel.addEventListener('change', () => { c.starting_leader = startSel.value; changed(); drawFlag(); });
        const backSel = h('select');        // not from a helper started before it was added
        if ('restored_leader' in c) {
            const items = leaders.map(p => [p.key, `${p.name} (${p.asset})`]);
            if (c.restored_leader && !items.some(i => i[0] === c.restored_leader)) items.unshift([c.restored_leader, c.restored_leader]);
            options(backSel, [['', '(whoever led it last)'], ...items], c.restored_leader || '');
            backSel.addEventListener('change', () => { c.restored_leader = backSel.value; changed(); });
        }
        const playBox = h('input', { type: 'checkbox' });
        playBox.checked = !!c.playable;
        playBox.addEventListener('change', () => { c.playable = playBox.checked; changed(); });

        const card = p => h('div', { class: 'bw-cocard', title: `${p.key}: click to edit`, onclick: () => coOpenCharacter(p.key) },
            p.icon && !p.icon.startsWith('?') ? h('img', { src: artUrl(p.icon), loading: 'lazy', alt: '' }) : h('span', { class: 'bw-noimg' }),
            h('span', { class: 'grow', style: 'min-width:0' }, h('div', { class: 'n1', text: p.name }),
                h('div', { class: 'nm', text: p.ideology_name || p.asset }),
                p.leader && p.country_name ? h('div', { class: 'nm', title: `The country’s name under them: ${p.country_name}`, text: `→ ${p.country_name}` }) : null,
                h('div', { class: 'bw-row', style: 'gap:4px;flex-wrap:wrap' },
                    p.key === c.starting_leader ? h('span', { class: 'bw-badge', text: 'starts' }) : null,
                    p.iso && p.iso !== c.iso ? h('span', { class: 'bw-badge', title: 'Their country', text: p.iso }) : null,
                    p.key === c.restored_leader ? h('span', { class: 'bw-badge', title: 'Leads it if it’s restored after an annexation', text: 'restored' }) : null,
                    p.breakaway ? h('span', { class: 'bw-badge', title: 'Leads a state that breaks away from it', text: 'breakaway' }) : null,
                    p.filler ? h('span', { class: 'bw-badge', title: 'Put in power only when nobody else fits as well', text: 'filler' }) : null,
                    p.pulp ? h('span', { class: 'bw-badge', text: 'pulp' }) : null)));
        // A long list (the US has 41 leaders) gets a filter
        const section = (title, who, btn, empty) => {
            const grid = h('div', { class: 'bw-cogrid' }, ...who.map(card));
            const none = h('div', { class: 'bw-sub', style: 'display:none', text: 'Nobody matches.' });
            const find = who.length > 8 ? h('input', { type: 'search', class: 'bw-cofind', placeholder: 'Filter by name, ideology…', 'aria-label': `Filter ${title.toLowerCase()}` }) : null;
            find?.addEventListener('input', () => {
                const words = find.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
                let left = 0;
                who.forEach((p, n) => {
                    const hit = words.every(w => `${p.name} ${p.asset} ${p.ideology_name} ${p.country_name || ''}`.toLowerCase().includes(w));
                    grid.children[n].style.display = hit ? '' : 'none';
                    if (hit) left++;
                });
                none.style.display = left ? 'none' : '';
            });
            return h('div', { class: 'bw-cosec' },
                h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: `${title} (${who.length})` }), find, btn),
                who.length ? grid : h('div', { class: 'bw-sub', text: empty }), none);
        };
        const names = co.unified.filter(u => u.iso === c.iso || u.unifiers.includes(c.iso));
        const uniItems = names.map(u => h('div', { class: 'bw-item', title: u.file, onclick: () => openUnified(u.id) },
            h('span', { class: 'id', text: u.id }),
            h('span', { class: 'nm grow', text: u.iso === c.iso ? `names ${c.name} whoever leads it (${u.default_name || u.whole})` : `${c.name} can unify ${u.whole || u.id}: then it’s ${u.default_name || u.whole}, or its leader’s line` })));

        co.work.replaceChildren(
            h('div', { class: 'bw-formhead' },
                h('div', { class: 'bw-row' }, flagBox, h('b', { class: 'grow', text: `${co.saved.name || c.iso} (${c.iso})` }), flagTick, state_,
                    h('button', { class: 'bw-btn small', title: 'Undo the unsaved changes', onclick: () => { co.cur = { ...co.saved }; renderCountryForm(); } }, 'Revert'), saveBtn),
                h('div', { class: 'bw-sub', text: `${c.file} · its flag is the starting leader’s (Characters tab), else Art/CountryFlags/Flag_${c.iso}.png` })),
            h('div', { class: 'bw-grid top' },
                field('Name', inp('name', { class: 'bw-big' }), 'Its name at the start; a leader with a name of his own renames it.'),
                field('Starting leader', startSel),
                'restored_leader' in c ? field('Restored leader', backSel, 'Leads it if it’s annexed and later restored while its starting leader is dead, jailed or in exile.') : null,
                field('Yarn tag', inp('yarn_tag', { placeholder: 'e.g. GER' }), 'The tag of its scenes’ Yarn nodes; empty for none.'),
                field('Playable', h('label', { class: 'bw-check' }, playBox, 'The player can pick it'))),
            section('Leaders', leaders, h('button', { class: 'bw-btn small primary', onclick: () => coNewCharacter(true) }, '+ New leader'), 'No leaders yet.'),
            section('Other characters', others, h('button', { class: 'bw-btn small', onclick: () => coNewCharacter(false) }, '+ New non-leader'), 'No ministers, generals or others yet.'),
            h('div', { class: 'bw-cosec' },
                h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: `Unified Names (${names.length})` }),
                    h('button', { class: 'bw-btn small', onclick: () => newUnified({ unifiers: [c.iso] }) }, '+ New Unified Names')),
                h('div', { class: 'bw-sub', text: 'The names a whole country takes once one of its parts has unified it (an event does it with: unify country ISO NAMES).' }),
                names.length ? h('div', { class: 'bw-list' }, ...uniItems) : h('div', { class: 'bw-sub', text: 'None names this country, and it can’t unify one.' })));
        drawFlag();
        changed();
        if (!keepScroll) work.scrollTop = 0;
    }

    async function saveCountry() {
        const c = co.cur;
        if (!c) return;
        const values = {};
        for (const k of CO_KEYS) if (String(c[k] ?? '') !== String(co.saved[k] ?? '')) values[k] = c[k];
        if (!Object.keys(values).length) return;
        try {
            const r = await call('/api/country/save', { iso: c.iso, values });
            logTo(co.log, r.changed ? `Saved ${r.file} (${keptNote}). ${hosted ? '' : r.unity || ''}` : 'Nothing to change.');
            co.cur = { ...r.country };
            co.saved = { ...r.country };
            const i = co.list.findIndex(x => x.iso === c.iso);
            if (i >= 0) co.list[i] = { ...r.country };
            renderCountryForm({ keepScroll: true });
            drawCountryList();
            refreshCatalog();
        } catch (e) { logTo(co.log, 'Error: ' + e.message); }
    }

    // The Character Editor, here: its form and log move into this tab (and back when the Characters tab opens).
    function mountCharEditor() {
        co.turn++;
        co.view = 'character';
        co.work.replaceChildren(
            h('div', { class: 'bw-row' }, co.cur ? h('button', { class: 'bw-btn small', onclick: () => backToCountry() }, `← ${co.saved.name}`) : null,
                h('span', { class: 'bw-sub grow', text: 'Save writes the character’s asset, as in the Characters tab.' })),
            chr.work, chr.log);
        work.scrollTop = 0;
    }
    async function coOpenCharacter(key) {
        if (co.view === 'unified' && !leaveSub()) return;
        await openCharacter(key);
        if (chr.cur?.key === key) mountCharEditor();
    }
    function coNewCharacter(leader) {
        if (co.view === 'unified' && !leaveSub()) return;
        if (!newCharacter({ iso: co.cur.iso, leader })) return;
        mountCharEditor();
    }
    function backToCountry() {
        if (!leaveSub()) return;
        if (co.cur) renderCountryForm();
        drawCountryList();
    }

    // ---- Unified Names
    function openUnified(id) {
        if (!leaveSub()) return;
        const u = co.unified.find(x => x.id === id);
        if (!u) return;
        co.uni = structuredClone(u);
        co.uniSaved = structuredClone(u);
        co.uniNew = false;
        renderUnifiedForm();
        drawCountryList();
    }
    function newUnified(preset = {}) {
        if (!leaveSub()) return;
        co.uni = { id: '', whole: '', iso: '', unifiers: [], wars: [], unified_flag: '', priority: '0', capital: '', default_name: '', default_flag: '',
            use_leader_names: true, governments: [], ideologies: [], notes: '', ...preset };
        co.uniSaved = null;
        co.uniNew = true;
        renderUnifiedForm();
        drawCountryList();
    }

    function renderUnifiedForm({ keepScroll = false } = {}) {
        const u = co.uni, isNew = co.uniNew;
        co.turn++;
        co.view = 'unified';
        const state_ = h('span', { class: 'bw-sub bw-unsaved' });
        const saveBtn = h('button', { class: 'bw-btn primary', onclick: () => saveUnified() }, isNew ? 'Create' : 'Save');
        const changed = () => { const d = uniDirty(); saveBtn.disabled = !isNew && !d; state_.textContent = !isNew && d ? '● unsaved changes' : ''; };
        const inp = (key, attrs = {}) => {
            const el = h('input', { type: 'text', ...attrs, value: u[key] ?? '' });
            el.addEventListener('input', () => { u[key] = el.value; changed(); });
            return el;
        };
        const sel = (key, items, after) => {
            const el = h('select');
            options(el, items, String(u[key] ?? ''));
            el.addEventListener('change', () => { u[key] = el.value; after?.(); changed(); });
            return el;
        };
        const area = (key, attrs = {}) => {
            const el = h('textarea', { rows: 3, ...attrs });
            el.value = u[key] ?? '';
            el.addEventListener('input', () => { u[key] = el.value; changed(); });
            return el;
        };
        // A list of ISOs or wars: a chip for each (× removes it) and Add…
        const chips = (key, items, after) => {
            const box = h('div', { class: 'bw-unichips' });
            const draw = () => {
                const add = h('select');
                options(add, [['', 'Add…'], ...items.filter(([v]) => !u[key].includes(v))], '');
                add.addEventListener('change', () => { if (add.value) { u[key] = [...u[key], add.value]; after?.(); changed(); draw(); } });
                box.replaceChildren(...u[key].map(v => h('span', { class: 'bw-unichip', title: items.find(i => i[0] === v)?.[1] || v },
                    h('span', { text: v }),
                    h('button', { type: 'button', title: 'Remove', onclick: () => { u[key] = u[key].filter(x => x !== v); after?.(); changed(); draw(); } }, '×'))), add);
            };
            draw();
            return box;
        };
        // Names by leader / by ideology: one line each (who, the name, a flag)
        const leaderPool = () => {
            const isos = [u.iso, ...u.unifiers].filter(Boolean);
            const pool = chr.list.filter(p => p.leader && isos.some(i => p.folder === i || p.iso === i || (p.iso || '').split('_')[0] === i));
            return (pool.length ? pool : chr.list.filter(p => p.leader)).sort(byName).map(p => [p.key, `${p.name} (${p.asset})`]);
        };
        const lineRows = (key, who, pickItems, whoLabel, { once = false, onFill, onList, onMove } = {}) => {
            const box = h('div', { class: 'bw-col', style: 'gap:6px' });
            const addBtn = h('button', { class: 'bw-btn small', onclick: () => { onList?.(); u[key].push({ [who]: '', name: '', flag: '' }); changed(); draw(); } }, '+ Add a line');
            let rows = [];
            // A leader's portrait and ideology, beside and under the box that picks them. The ideology is what the game
            // shows: the leader's own name for it, else the ideology's.
            const leadBits = s => {
                const face = h('span', { class: 'bw-uniface' }), ideo = h('div', { class: 'bw-uniideo' });
                const show = p => {
                    const base = chr.ideologies.find(i => i.guid === p?.ideology)?.name || '';
                    const pic = p?.icon && !p.icon.startsWith('?') ? p.icon : '';
                    if (face.dataset.pic !== pic) {
                        face.dataset.pic = pic;
                        face.replaceChildren(...(pic ? [h('img', { src: artUrl(pic), loading: 'lazy', alt: '', onerror: e => e.target.remove() })] : []));
                    }
                    face.title = !p ? '' : pic ? p.name : `${p.name}: no portrait`;
                    ideo.textContent = p?.ideology_name || base;
                    ideo.title = p?.ideology_name && base && base !== p.ideology_name ? `${p.ideology_name} (${base})` : ideo.textContent;
                };
                return { face, box: h('div', { class: 'bw-unilead' }, s, ideo), show };
            };
            // What each line can pick. once: whoever has a line already isn't offered on the others.
            const fill = () => {
                const all = pickItems();
                const taken = new Set(once ? u[key].map(g => g[who]).filter(Boolean) : []);
                for (const { g, s, name, lead } of rows) {
                    const own = g[who] || '';
                    lead?.show(charByKey(own));
                    const its = all.filter(([v]) => v === own || !taken.has(v));
                    if (own && !its.some(i => i[0] === own)) its.unshift([own, charByKey(own)?.name || own]);
                    options(s, [['', `(pick a ${whoLabel})`], ...its], own);
                    const ownName = who === 'leader' ? charByKey(own)?.country_name : '';
                    name.placeholder = ownName ? `Empty: the default name, not their own “${ownName}”` : 'Name (empty: the default name)';
                }
                const left = all.some(([v]) => !taken.has(v));
                addBtn.disabled = once && !left;
                addBtn.title = left ? '' : `Every ${whoLabel} it can have has a line`;
                onFill?.();
            };
            // The handle that moves a line: dragged with the mouse or a finger, or the arrow keys
            const grip = (g, n) => {
                const el = h('button', { type: 'button', class: 'bw-grip', title: 'Drag to move this line (or press the up and down arrows)', 'aria-label': `Move line ${n + 1}` }, '⠿');
                el.addEventListener('keydown', e => {
                    const to = n + (e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0);
                    if (to === n || to < 0 || to >= u[key].length) return;
                    e.preventDefault();
                    const next = u[key].filter(x => x !== g);
                    next.splice(to, 0, g);
                    onMove(next);
                    box.querySelectorAll('.bw-grip')[to]?.focus();
                });
                el.addEventListener('pointerdown', e => {
                    if (e.button) return;
                    e.preventDefault();
                    const line = el.parentElement, at = e.pointerId;
                    let y = e.clientY, timer = 0;
                    line.classList.add('moving');
                    const place = () => {
                        const others = [...box.querySelectorAll(':scope > .bw-uniline')].filter(x => x !== line);
                        const before = others.find(x => { const r = x.getBoundingClientRect(); return y < r.top + r.height / 2; });
                        const spot = before || addBtn.parentElement;
                        if (line.nextElementSibling !== spot) box.insertBefore(line, spot);
                    };
                    const move = ev => { if (ev.pointerId === at) { y = ev.clientY; place(); } };
                    // Near the top or bottom of the page it scrolls, for a long list
                    timer = setInterval(() => {
                        const by = y < 90 ? -14 : y > innerHeight - 60 ? 14 : 0;
                        if (!by) return;
                        (work.scrollHeight > work.clientHeight + 1 && getComputedStyle(work).overflowY !== 'visible' ? work : document.scrollingElement).scrollBy(0, by);
                        place();
                    }, 30);
                    const end = ev => {
                        if (ev.pointerId !== at) return;
                        clearInterval(timer);
                        for (const [t, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) window.removeEventListener(t, f);
                        line.classList.remove('moving');
                        const next = [...box.querySelectorAll(':scope > .bw-uniline')].map(x => x.line_);
                        if (ev.type === 'pointercancel') draw();
                        else if (next.some((x, k) => x !== u[key][k])) onMove(next);
                    };
                    for (const [t, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) window.addEventListener(t, f);
                });
                return el;
            };
            const draw = () => {
                rows = [];
                box.replaceChildren(...u[key].map((g, n) => {
                    const s = h('select', { title: whoLabel });
                    s.addEventListener('change', () => { g[who] = s.value; changed(); fill(); });
                    const name = h('input', { type: 'text', value: g.name || '' });
                    name.addEventListener('input', () => { g.name = name.value; changed(); });
                    const lead = who === 'leader' ? leadBits(s) : null;
                    rows.push({ g, s, name, lead });
                    const line = h('div', { class: 'bw-uniline' }, onMove ? grip(g, n) : null, lead?.face, lead?.box || s, name, pictureField(g, 'flag', 'flag', { onChange: changed, allowNone: true, compact: true }),
                        h('button', { class: 'bw-btn small', title: 'Remove this line', onclick: () => { onList?.(); u[key].splice(n, 1); changed(); draw(); } }, '×'));
                    line.line_ = g;
                    return line;
                }), h('div', {}, addBtn));
                fill();
            };
            draw();
            return { box, draw, fill };
        };

        // Add all of one tag's leaders: the country's own tag (US_) or one of its unifiers' (KO_, OK_ for Russia). A
        // breakaway state's tag is its leader's asset name (RS_Roberto).
        const tagSel = h('select', { title: 'Whose leaders', onchange: () => drawTags() });
        const tagBtn = h('button', { class: 'bw-btn small', onclick: () => addTag() });
        const tagUndo = h('button', { class: 'bw-btn small', title: 'Put the lines back as they were', onclick: () => undoList() }, 'Undo');
        const sortTag = h('button', { class: 'bw-btn small', title: 'In the order of the country and its unifiers above; lines of one tag keep their order', onclick: () => sortLines('tag') }, 'Sort by tag');
        const sortName = h('button', { class: 'bw-btn small', title: 'By the leaders’ names, A to Z', onclick: () => sortLines('name') }, 'Sort by name');
        const tagNote = h('span', { class: 'bw-sub' });
        const tagRow = h('div', { class: 'bw-row bw-tagrow' }, tagSel, tagBtn, sortTag, sortName, tagUndo, tagNote);
        let before = null;       // { list, what }: the lines before the last add, sort or move, until one is added or removed by hand
        const tagText = t => t.includes('_') ? t : t + '_';
        const ofTag = (p, t) => p.folder === t || p.iso === t || p.asset === t || (p.iso || '').split('_')[0] === t;
        const tagLeft = t => {
            const have = new Set(u.governments.map(g => g.leader));
            return chr.list.filter(p => p.leader && ofTag(p, t) && !have.has(p.key)).sort(byName);
        };
        const tagsNow = () => [...new Set([u.iso, ...u.unifiers].filter(Boolean))];
        // The order makes no difference in the game: each leader has one line. It's for whoever reads the list.
        const sorted = how => {
            const tags = tagsNow(), who = new Map(u.governments.map(g => [g, charByKey(g.leader)]));
            const rank = g => { const p = who.get(g), n = p ? tags.findIndex(t => ofTag(p, t)) : -1; return !g.leader ? 1e6 : n < 0 ? 1e5 : n; };
            return u.governments.slice().sort((a, b) => how === 'tag' ? rank(a) - rank(b)
                : !a.leader - !b.leader || (who.get(a)?.name || a.leader).localeCompare(who.get(b)?.name || b.leader));
        };
        const setLines = (list, what) => { before = { list: u.governments, what }; u.governments = list; changed(); leaderLines.draw(); };
        const sortLines = how => setLines(sorted(how), 'sort');
        const undoList = () => { u.governments = before.list; before = null; changed(); leaderLines.draw(); };
        const drawTags = () => {
            const tags = tagsNow();
            const names = Object.fromEntries(co.list.map(c => [c.iso, c.name]));
            const keep = tags.includes(tagSel.value) ? tagSel.value : tags.find(t => tagLeft(t).length) || tags[0] || '';
            options(tagSel, tags.map(t => { const n = tagLeft(t).length; return [t, `${tagText(t)}${names[t] ? ` ${names[t]}` : ''} (${n ? `${n} to add` : 'all have a line'})`]; }), keep);
            tagSel.style.display = tags.length > 1 ? '' : 'none';
            // Without their own country names (a helper started before this was added) the new lines would rename them
            const known = chr.list.some(p => 'country_name' in p);
            const n = keep ? tagLeft(keep).length : 0;
            tagBtn.textContent = keep ? (n ? `+ Add all ${tagText(keep)} leaders (${n})` : `All ${tagText(keep)} leaders have a line`) : '+ Add all leaders of a tag';
            tagBtn.disabled = !n || !known;
            tagUndo.style.display = before ? '' : 'none';
            tagUndo.textContent = before ? `Undo ${before.what}` : '';
            const same = how => u.governments.length < 2 || sorted(how).every((g, k) => g === u.governments[k]);
            sortTag.style.display = tags.length > 1 ? '' : 'none';
            sortTag.disabled = same('tag');
            sortName.disabled = same('name');
            tagNote.textContent = !known ? 'Switch the helper off and on once to use this.' : keep ? '' : 'Pick the country it names, or its unifiers, above first.';
        };
        // A new line starts as what the game already shows for that leader (UnifiedNames.NameFor and FlagFor), so adding
        // them changes nothing until a line is edited. An empty one would take away the name on the leader's asset.
        const addTag = () => {
            const more = tagLeft(tagSel.value).map(p => {
                const name = u.use_leader_names ? p.country_name || '' : '';
                return { leader: p.key, name, flag: name && u.default_flag && p.flag && !p.flag.startsWith('?') ? p.flag : '' };
            });
            setLines([...u.governments.filter(g => g.leader || g.name || g.flag), ...more], 'add');
        };
        const leaderLines = lineRows('governments', 'leader', leaderPool, 'leader', { once: true, onFill: drawTags, onList: () => { before = null; }, onMove: list => setLines(list, 'move') });
        co.onPeople = () => leaderLines.fill();
        const newTags = () => leaderLines.fill();        // the country or its unifiers changed
        const useBox = h('input', { type: 'checkbox' });
        useBox.checked = !!u.use_leader_names;
        useBox.addEventListener('change', () => { u.use_leader_names = useBox.checked; changed(); });

        co.work.replaceChildren(
            h('div', { class: 'bw-formhead' },
                h('div', { class: 'bw-row' },
                    co.cur ? h('button', { class: 'bw-btn small', onclick: () => backToCountry() }, `← ${co.saved.name}`) : null,
                    h('b', { class: 'grow', text: isNew ? 'New Unified Names' : `Unified Names: ${u.id}` }), state_,
                    !isNew ? h('button', { class: 'bw-btn small', title: 'Undo the unsaved changes', onclick: () => { co.uni = structuredClone(co.uniSaved); renderUnifiedForm(); } }, 'Revert') : null,
                    saveBtn),
                h('div', { class: 'bw-sub', text: isNew ? 'Create writes Resources/UnifiedNames/<asset name>.asset and its .meta.'
                    : `${u.file} · an event’s effect names it: unify country ISO ${u.id}` })),
            ...(isNew ? [field('Asset name', inp('id', { placeholder: 'e.g. Russia' }), 'Letters, digits and _ only. Events name it: unify country ISO <asset name>.')] : []),
            h('div', { class: 'bw-grid top' },
                field('Whole country', inp('whole', { placeholder: 'e.g. Russia' }), 'What the unified country is (for the editor and the docs).'),
                field('Names this country', sel('iso', [['', '(none: made of parts)'], ...countryPairs()], () => newTags()), 'Named by these lines whoever leads it (the US: a civil war’s winner takes it over under its own ISO).'),
                field('Default name', inp('default_name', { placeholder: 'Empty: the country’s own name' }), 'Its name when no line below fits its leader.'),
                field('Priority', inp('priority', { type: 'number', step: '1' }), 'When several of these name one country, the highest wins.'),
                (isNew ? co.unified.some(x => 'capital' in x) : 'capital' in u) ? field('Capital', inp('capital', { placeholder: 'e.g. Paris' }), 'A city, as named on the map: the government moves there once it’s unified, while it holds it. Empty: the capital stays.') : null),
            field('Unifiers', chips('unifiers', countryPairs(), () => newTags()), 'The countries that can unify it. One takes these names once it has: it won one of the wars below, its flag below is set, or an event’s “unify country” effect named it.'),
            field('Unifying wars', chips('wars', co.wars.map(w => [w, w])), 'The country that takes the winning side’s spoils, if it’s one of the unifiers, has unified it.'),
            field('Unified flag', inp('unified_flag', { placeholder: '{ISO}_RussiaReborn_Reunifier' }), 'Optional: a story flag that means a unifier has unified it; {ISO} is the unifier’s ISO.'),
            h('div', { class: 'bw-row', style: 'align-items:flex-start;gap:24px;flex-wrap:wrap' },
                pictureField(u, 'default_flag', 'flag', { label: 'Default flag (empty: the leader’s own)', onChange: changed, allowNone: true }),
                field('Leaders’ own names', h('label', { class: 'bw-check' }, useBox, 'A leader with no line here keeps the country name on his asset, if he has one'))),
            field('Names by leader', h('div', { class: 'bw-col', style: 'gap:6px' }, tagRow, leaderLines.box), 'A name (and flag) for each government that can hold the whole country; it comes before the leader’s own name. No name: the default name. A leader is offered once; lines added by tag start with the name the leader already gives the country, so nothing changes in the game until you edit one.'),
            field('Names by ideology', lineRows('ideologies', 'ideology', () => co.ideologies.map(i => [i.guid, i.name]), 'ideology').box, 'For leaders with no line above and no name of their own.'),
            field('Design notes', area('notes', { rows: 4, class: 'bw-prose' }), 'For the editor only: where these names come from, and what’s still open.'));
        changed();
        if (!keepScroll) work.scrollTop = 0;
    }

    async function saveUnified() {
        const u = co.uni;
        if (!u) return;
        try {
            let r;
            if (co.uniNew) {
                const values = {};
                for (const k of UNI_KEYS) values[k] = u[k];
                r = await call('/api/unified/new', { id: (u.id || '').trim(), values });
                logTo(co.log, `Created ${r.created.join(', ')}${hosted ? ' on your branch.' : '. ' + r.unity}`);
            } else {
                const values = {};
                for (const k of UNI_KEYS) if (JSON.stringify(u[k] ?? '') !== JSON.stringify(co.uniSaved[k] ?? '')) values[k] = u[k];
                if (!Object.keys(values).length) return;
                r = await call('/api/unified/save', { id: u.id, values });
                logTo(co.log, r.changed ? `Saved ${r.file} (${keptNote}). ${hosted ? '' : r.unity || ''}` : 'Nothing to change.');
            }
            const nu = r.unified;
            nu.priority = String(nu.priority);
            const i = co.unified.findIndex(x => x.id === nu.id);
            if (i >= 0) co.unified[i] = nu; else co.unified.push(nu);
            co.uni = structuredClone(nu);
            co.uniSaved = structuredClone(nu);
            co.uniNew = false;
            renderUnifiedForm({ keepScroll: true });
            drawCountryList();
        } catch (e) { logTo(co.log, 'Error: ' + e.message); }
    }

    // =============================== EXPORT ================================================
    const ex = {};
    ex.overwrite = h('input', { type: 'checkbox' });
    ex.compile = h('input', { type: 'checkbox' });
    ex.compile.checked = store('ex.compile') !== '0';
    ex.compile.addEventListener('change', () => store('ex.compile', ex.compile.checked ? '1' : '0'));
    const publishBtn = h('button', { class: 'bw-btn primary', onclick: () => runExport(true) }, 'Publish to Unity');
    const exportBtn = h('button', { class: 'bw-btn', onclick: () => runExport(false), title: 'Writes the files but does not run the build: run BloodandSoil > Build Country Content in Unity yourself.' }, 'Export only');
    ex.unity = h('div', { class: 'bw-sub', text: 'Unity: \u2026' });
    ex.table = h('div');
    ex.log = h('div', { class: 'bw-log', style: 'max-height:40vh' });
    const exportSide = h('div', { class: 'bw-col' },
        h('div', { class: 'bw-help' },
            h('p', {}, 'Export puts every draft ticked for export into the project:'),
            h('ul', {}, h('li', {}, 'paths into ', h('code', { text: 'Assets/Editor/Story/LeaderContent.Writer.cs' })),
                h('li', {}, 'events into ', h('code', { text: 'WorldContent.Writer.cs' })),
                h('li', {}, 'each new path\u2019s scene into its leader\u2019s Yarn file')),
            h('p', {}, 'Items with errors are skipped and listed. Every file is backed up to WriterDrafts/.history first.'),
            h('p', {}, h('b', { text: 'Publish to Unity' }), ' then runs ', h('b', { text: 'BloodandSoil > Build Country Content' }), ' for you and shows its report: in the open editor if Unity is running (it imports, recompiles and builds while you wait), or in a hidden batch-mode Unity if the project is closed (about 3 minutes). ', h('b', { text: 'Export only' }), ' stops after writing the files.')),
        h('label', { class: 'bw-row bw-sub' }, ex.compile, 'Compile-check the C# first (about a minute; Unity can stay closed)'),
        h('label', { class: 'bw-row bw-sub' }, ex.overwrite, 'Overwrite path scenes that already exist in the project with the draft\u2019s'),
        ex.unity,
        h('div', { class: 'bw-row' }, publishBtn, exportBtn));
    const exportWork = h('div', { class: 'bw-col', style: 'display:flex;flex-direction:column;gap:10px' },
        h('div', { class: 'bw-label', text: 'Drafts' }), ex.table, h('div', { class: 'bw-label', text: 'Result' }), ex.log);

    async function fillUnity() {
        try {
            const u = await call('/api/unity');
            ex.unity.textContent = !u.open ? 'Unity: closed. Publish builds in a hidden batch-mode Unity (about 3 minutes).'
                : u.playing ? 'Unity: open, in Play mode. Publish waits until Play mode ends.'
                : u.bridge ? 'Unity: open and connected. Publish builds in the editor.'
                : u.installed ? 'Unity: open, not answering yet (click into Unity once so it loads the bridge).'
                : 'Unity: open. The first Publish adds a small editor script (Assets/Editor/WriterBridge.cs); click into Unity once when asked so it loads.';
        } catch (e) { ex.unity.textContent = 'Unity: ' + e.message; }
    }
    async function fillExport() {
        fillUnity();
        const rows = [];
        for (const d of state.drafts) {
            let status = '\u2026';
            try {
                const r = await call(`/api/draft?name=${encodeURIComponent(d.name)}`);
                const e = r.problems.filter(p => p.severity === 'error').length, w = r.problems.filter(p => p.severity === 'warning').length;
                status = h('span', { class: e ? 'bw-bad' : (w ? 'bw-warn' : 'bw-ok'), text: e ? `${e} error(s), ${w} warning(s)` : (w ? `${w} warning(s)` : 'ready') });
            } catch (err) { status = err.message; }
            const k = Object.entries(d.kinds).map(([kk, n]) => `${n} ${kk.toLowerCase()}${n > 1 ? 's' : ''}`).join(', ') || 'empty';
            rows.push(h('tr', {}, h('td', {}, h('a', { href: '#', onclick: e => { e.preventDefault(); const k0 = Object.keys(d.kinds)[0] || ''; switchTab(k0.includes('EVENT') ? 'events' : 'paths'); openDraft(d.name); } }, d.name)),
                h('td', { text: k }), h('td', { text: d.export ? 'yes' : 'no' }), h('td', {}, status), h('td', { class: 'bw-sub', text: d.modified })));
        }
        ex.table.replaceChildren(rows.length ? h('table', { class: 'bw-export-table' },
            h('tr', {}, h('th', { text: 'Draft' }), h('th', { text: 'Contains' }), h('th', { text: 'Export' }), h('th', { text: 'Check' }), h('th', { text: 'Changed' })), rows)
            : h('div', { class: 'bw-sub', text: 'No drafts yet. Generate some paths or events first.' }));
    }
    async function runExport(publish) {
        if (!confirm(publish ? 'Publish the drafts to Unity now? This exports them, then runs Build Country Content (in the open editor, or in batch mode if the project is closed).'
            : 'Export the drafts into the Unity project now? (Unity recompiles when you switch to it; then run Build Country Content.)')) return;
        ex.log.textContent = '';
        setRunning(true);
        try {
            await stream(publish ? '/api/publish' : '/api/export', { overwrite_scenes: ex.overwrite.checked, compile: ex.compile.checked }, e => {
                if (e.type === 'status') logTo(ex.log, e.message);
                else if (e.type === 'error') logTo(ex.log, 'Error: ' + e.message);
                else if (e.type === 'done') {
                    const r = e.export;
                    for (const l of r.log) logTo(ex.log, l);
                    for (const s of r.scenes) logTo(ex.log, `scene ${s.node}: ${s.status} (${s.file})`);
                    for (const s of r.skipped) logTo(ex.log, `skipped ${s.id || ''} in ${s.draft}: ${s.reason}`);
                    if (r.compile) logTo(ex.log, r.compile.ok ? 'Compile check: OK' : 'Compile check FAILED:\n' + r.compile.message);
                    logTo(ex.log, `\nExported ${r.paths} new path(s), ${r.events} new event(s)${r.decisions ? `, ${r.decisions} new decision(s)` : ''} and ${r.edits} edit(s).` +
                        (r.unity ? '' : `\n${r.next}` + (r.edits ? ' Edits are applied to the existing assets by the same build.' : '')));
                    if (r.unity) {
                        const u = r.unity;
                        logTo(ex.log, `\nUnity (${u.mode === 'batch' ? 'batch mode' : 'editor'}): ${u.message}`);
                        for (const l of (u.errors || []).slice(0, 40)) logTo(ex.log, l);
                        if ((u.errors || []).length > 40) logTo(ex.log, `... and ${u.errors.length - 40} more (Logs/country_content_report.txt)`);
                        const tail = (u.log || []).filter(l => !/ERROR /.test(l)).slice(-4);
                        if (tail.length) logTo(ex.log, tail.join('\n'));
                        logTo(ex.log, r.next);
                    }
                    fillUnity();
                }
            });
        } catch (e) { logTo(ex.log, 'Error: ' + e.message); }
        setRunning(false);
        refreshCatalog();
    }

    // =============================== HELP ==================================================
    // The hosted page (GitHub Pages): how saving and review work there.
    const hostedHelp = () => [h('h3', { text: 'How this works' }),
        h('ul', {},
            h('li', {}, 'This is the Blood & Soil writer on the web: everything is written by hand (no model), and it reads the game\u2019s files from GitHub, so Cole\u2019s PC doesn\u2019t need to be on.'),
            h('li', {}, h('b', { text: 'Every Save goes to GitHub' }), ', to your own branch (', h('code', { text: 'writer/<your login>' }), ', shown top right). The first Save makes the branch. Nothing reaches the game until Cole merges it.'),
            h('li', {}, h('b', { text: 'Send for review' }), ' (top right) opens a pull request: Cole reads your changes and merges them. Saves after that are added to the same pull request. Once it\u2019s merged, the next visit starts again from the game as it is.'),
            h('li', {}, h('b', { text: 'Scenes' }), ': pick a node, press ', h('b', { text: 'Start from the project\u2019s version' }), ', write, Check, then ', h('b', { text: 'Save into the game' }), ' (its .yarn file on your branch). ', h('b', { text: 'Save draft' }), ' keeps a draft without touching the .yarn file. ', h('b', { text: 'Edit' }), ' / ', h('b', { text: 'Preview' }), ' switch between the Yarn text and the scene as it plays; double-click a line in the preview to edit it.'),
            h('li', {}, h('b', { text: 'Paths, Events' }), ': New makes a draft (in WriterDrafts/Content); write items in the format below, or click an existing path or event to change it in a form. Check, then Save. Cole turns drafts into game content with Export in his writer after merging. An event\u2019s ', h('b', { text: 'World news' }), ' box shows the player a headline when another country gets it.'),
            h('li', {}, h('b', { text: 'Countries' }), ': a country\u2019s name, starting and restored leader, Yarn tag and whether it\u2019s playable; its leaders and other characters (click one, or ', h('b', { text: '+ New leader' }), ' / ', h('b', { text: '+ New non-leader' }), '); and its ', h('b', { text: 'Unified Names' }), ' (the name a whole country takes once one of its parts unifies it; an event does it with ', h('code', { text: 'unify country ISO NAMES' }), '). ', h('b', { text: 'Add all … leaders' }), ' there makes a line for every leader of one tag.'),
            h('li', {}, h('b', { text: 'Characters' }), ': every leader and other character: name, country, ideology, texts, portrait and flag, and where they\u2019re used (pictures are picked from the game\u2019s; new pictures are made on Cole\u2019s PC).'),
            h('li', {}, h('b', { text: 'AI and Human Made' }), ': every picture, scene, path and event has an AI badge until you tick Human Made on it. The mark on a picture counts wherever the picture is used. Each list has a filter for the two.'),
            h('li', {}, 'If a save fails (no connection, say), the top bar says so and offers ', h('b', { text: 'Retry saving' }), '; don\u2019t close the page until it has. ', h('b', { text: '\u22ef > Bring in main\u2019s latest changes' }), ' updates your branch with what Cole has added since.'))];
    const helpWork = h('div', { class: 'bw-help', style: 'max-width:900px' },
        ...(hosted ? hostedHelp() : [h('h3', { text: 'How it fits together' }),
        h('ul', {},
            h('li', {}, h('b', { text: 'Scenes' }), ': pick a node that is still developer notes and Generate. A node that asks several questions is written one question at a time (opening, then each transition and its options). ', h('b', { text: 'Writing style' }), ' is either ', h('b', { text: 'Narration' }), ' (plain third person, a few text boxes, at most a line of dialogue; the option texts stay as they are) or ', h('b', { text: 'Visual novel' }), ' (mostly dialogue). Every existing option keeps its flags and counters, whatever the model writes; after each option, ', h('b', { text: 'What follows each option' }), ' (Full by default) writes what comes of that choice; in the visual novel style the others react to it and push back. Short is faster. To add choices, ask in the brief ("add an extreme option", "a middle way for question 2"): the new options are planned first (text, a flag of their own, counters on the scene’s scale; listed in the result notes), then written in after the existing ones with their own aftermath. A brief that plainly asks does this by itself; tick ', h('b', { text: 'Add the new options my brief asks for' }), ' when your wording is less direct. The checker compares the draft with the project\u2019s node. Edit, Save, then Publish to Unity (the file is backed up first; an open Unity imports it at once and reports Yarn errors). ', h('b', { text: 'Edit' }), ' / ', h('b', { text: 'Preview' }), ' above the scene switch between the Yarn text and the scene as it plays: portraits, who speaks, the options and what each one does (flags and counters as chips). Double-click a line in the preview to edit it; lines the checker flagged are outlined.'),
            h('li', {}, h('b', { text: 'Paths, Events' }), ': write a brief and Generate. The result is a draft in WriterDrafts/Content in a plain format you can edit. Check it, fix what the checker reports, Save. An event\u2019s ', h('b', { text: 'World news' }), ' (Headline: yes) shows the player a one-line headline when another country gets it.'),
            EA ? h('li', {}, h('b', { text: 'Event audit' }), ': every event in the game, sorted by what it does and who ever gets the pop-up. Filter the list, mark events (Keep, Rewrite, Make it a headline, Cut, Not sure) with a note, and open one for editing. Marks change nothing in the game: they\u2019re your own list, in WriterDrafts/event_review.json.') : null,
            h('li', {}, h('b', { text: 'Countries' }), ': a country\u2019s name, starting leader, Yarn tag and whether the player can pick it, written straight into Resources/Countries/<ISO>.asset (backed up first). Its leaders and other characters are listed there: click one, or ', h('b', { text: '+ New leader' }), ' / ', h('b', { text: '+ New non-leader' }), ', to open the Character Editor in the same tab. ', h('b', { text: 'Unified Names' }), ' are the names a whole country takes once one of its parts unifies it (Russia, the US): who can unify it, the wars and flag that mean it has, and a name and flag per leader or ideology. ', h('b', { text: 'Add all … leaders' }), ' makes a line for every leader of the country’s own tag or one of its unifiers’; each starts with the name that leader already gives the country. An event unifies one with ', h('code', { text: 'unify country ISO NAMES' }), '.'),
            h('li', {}, h('b', { text: 'Export' }), ': ', h('b', { text: 'Publish to Unity' }), ' turns all ticked drafts into the project\u2019s own pipeline and runs BloodandSoil > Build Country Content (in the open editor, or in batch mode with Unity closed). ', h('b', { text: 'Export only' }), ' leaves the build to you. The build creates only assets that don\u2019t exist yet, so to rebuild one from a changed draft, delete its asset first.'),
            h('li', {}, h('b', { text: 'AI and Human Made' }), ': every picture, scene, path and event has an AI badge until you tick Human Made on it. The mark on a picture counts wherever the picture is used. Each list has a filter for the two.'),
            h('li', {}, 'New path scenes come out as developer notes; write them properly in Scenes afterwards.'),
            h('li', {}, h('b', { text: 'Images' }), ': portraits, flags and event pictures, drawn by ComfyUI (Z-Image Turbo, the Portrait - New Person workflow\u2019s model) at the game\u2019s sizes: portraits 156\u00d7210 with the background removed, flags 350 wide (3:2 = 350\u00d7233; 5:3, 19:12 and 2:1 too), events 750\u00d7240. Pick a leader or event (the list starts with the ones that need art: placeholder portraits, events without a picture, and leaders who fly the same flag as their nation), write a direction or press ', h('b', { text: 'Write prompt with AI' }), ' (the chat model describes the person, flag or moment: the image model doesn\u2019t know names), then ', h('b', { text: 'Draw' }), '. Pictures are kept in LocalAI\\ComfyUI Output\\Blood and Soil. ', h('b', { text: 'Put in the game' }), ' saves the game-size version under Assets/Resources/Art and sets the leader\u2019s portrait or flag, or the event\u2019s picture, to it (both backed up to WriterDrafts/.history first).'),
            h('li', {}, h('b', { text: 'Use a picture the game has…' }), ' (events): points the event at a picture already in the game, another event’s or super event’s, instead of drawing one. Filter by file name or by an event that uses it. Only the event changes; the other events keep the picture, and a picture drawn for this event later is saved under its own name, so it never replaces the shared one.'),
            h('li', {}, h('b', { text: 'Portraits from reference pictures' }), ': upload (or drag in) image 1, a photo or painting of the person, and optionally image 2, an outfit, costume or style to borrow. They are drawn with Qwen-Image-Edit, as in your Portrait - From Reference workflow; the prompt is then an instruction that calls the pictures image 1 and image 2 ("The same man as in image 1, wearing the uniform from image 2. Keep his exact face."). Their portrait starts from the leader\u2019s current portrait; Game portrait\u2026 picks another leader\u2019s or character\u2019s portrait as image 1 (the person) or image 2 (an outfit or uniform to borrow), with Only leaders / Only non-leaders to narrow the list; As image 1 on a gallery picture keeps an invented face the same. On the left, Only leaders / Only non-leaders narrow the Portraits list the same way.'),
            h('li', {}, h('b', { text: 'Flags from reference pictures' }), ': image 1 is a flag to start from: Game flag\u2026 (any of the game\u2019s flags), Their flag (the one the leader flies now), an upload, or As image 1 on a gallery picture. Image 2, optional, is an emblem or flag to borrow from (Game flag\u2026 or an upload). Drawn with Qwen-Image-Edit; the Direction says only what to change ("put a golden eagle in the centre", "put the emblem from image 2 in the top left corner") and everything else in image 1 is kept.'))]),
        YT ? h('h3', { text: 'Writing a scene by hand' }) : null,
        YT ? h('ul', {},
            h('li', {}, h('b', { text: 'Who is speaking' }), ': the row above the text lists everyone in the scene, marked Leader, Non-leader or not in the game, with how many lines they have. Click someone to write a line for them, put them on the stage, open their character, or use the game\u2019s own spelling of the name. The line under the text says who speaks on the cursor\u2019s line and who is on the left and on the right there.'),
            h('li', {}, h('b', { text: 'Portraits' }), ': when someone who has a portrait speaks without being on the stage, the line under the text offers to put them there (Ctrl+. does it, or goes to the next line that needs one). They go back to the side they had; a newcomer takes a free side, or the place of whoever isn\u2019t the scene\u2019s main character. So with Nixon on the left and Kennedy on the right, an aide who speaks takes the right, and so does Kennedy when he answers. \u201cN portrait changes\u201d lists the whole scene: change a side or who a short name means, add them all at once (Ctrl+Z takes them back), or choose No portrait for a voice on the phone. Check lists them too. Each option and if is followed on its own, and people who aren\u2019t in the game or have no picture yet are left alone.'),
            h('li', {}, h('b', { text: '+ Insert' }), ': pick a command (set_fate, add_counter, war_progress\u2026), a line, an option or a condition, fill in its variables, and it goes on a new line under the cursor. The commands come from the game\u2019s scripts. With the cursor on a command, Change\u2026 under the text opens it in the same form.'),
            h('li', {}, h('b', { text: 'Suggestions' }), ' come up as you type a name at the start of a line, a command after ', h('code', { text: '<<' }), ', or a flag, counter, character, war\u2026 in one. Tab or Enter takes the marked one (a name only with Tab), Esc closes the list, Ctrl+Space opens it.'),
            h('li', {}, h('b', { text: 'Keys' }), ': Tab and Shift+Tab indent the line or the selected lines (Esc, then Tab, leaves the box); Enter keeps the indentation; Ctrl+/ turns lines into comments and back; Alt+\u2191 and Alt+\u2193 move them; Ctrl+Z undoes all of it.'),
            h('li', {}, h('b', { text: 'Story' }), ': beside the scene, the paths that come before it with the flags their options set (+ if asks for one at the cursor), what this scene sets and where that matters, what comes after, and the project\u2019s developer notes. ',
                h('b', { text: 'Notes as comments' }), ' starts a draft with those notes as comments to write under.'),
            h('li', {}, 'In the Paths tab, each path\u2019s dot shows its scene (ring: developer notes, green: written, gold: a draft) and opens it. A new path\u2019s own scene box has the same aids.'),
            h('li', {}, 'Unsaved text is kept in this browser and is there again when you come back to the scene or draft.')) : null,
        ...(hosted ? [] : [h('h3', { text: 'People and world' }),
            h('ul', {},
                h('li', {}, h('b', { text: 'Voices' }), ': in the left column of Scenes, each person in the scene has a button. It opens a page of plain text about how they talk, lose their temper and think, with a few lines they might say. The model reads it before it writes them, so changing it changes how they sound. Someone marked \u201cno voice yet\u201d gets only their description; ', h('b', { text: 'Draft it with the model' }), ' writes a first version for you to fix.'),
                h('li', {}, h('b', { text: 'Set in' }), ' is the month the scene happens. The model is told what is true in the world and the country that month and nothing later, so check it when a later leader\u2019s scene says January 1961.'),
                h('li', {}, h('b', { text: 'The world' }), ', the country and ', h('b', { text: 'Not true here' }), ' are the facts it goes by. Add a word to Not true here (say, a treaty that never happened) and Check warns about it in every scene from then on, your own included.'),
                h('li', {}, h('b', { text: 'Plan first' }), ' shows who wants what and which facts the scene will use before a line is written. Change it as you like, then Generate. Leave the box empty and the model plans by itself; ', h('b', { text: 'Show the plan it used' }), ' puts that plan in the box.'))]),
        ...(hosted ? [] : [h('h3', { text: 'Event, and Build on my draft' }),
            h('ul', {},
                h('li', {}, h('b', { text: 'Event' }), ' writes a scene from your developer notes, three drafts at a time. It has more colour than Narration, and it needs notes with something in them; with thin notes it fills up with scenery, and Narration does better. The model gets real events from TNO and Red Flood to go on from, picked to fit your scene, and passages about the same person where those mods have him or her. Of the three drafts, two tell it in plain third person and one has a conversation. Drafts that read like AI are written again before you see them, and a punch line at the end is cut off. Your options and commands stay as they are.'),
                h('li', {}, h('b', { text: 'The reference folder' }), ' (reference, in the writer\u2019s own folder) holds those events as plain text files. Delete what you don\u2019t want it to learn from. Texts you put in reference/Mine come first. They are other people\u2019s work and stay on this computer.'),
                h('li', {}, h('b', { text: 'Build on my draft' }), ' is for a scene you wrote. The model tags each sentence Keep, Trim, Move or Cut, and you change what you like. It adds nothing unless you say what. What you keep comes through word for word, with every command, and your draft stays as it is until you put the result in the editor.'),
                h('li', {}, 'Event is for scenes that ask one question. Scenes that ask several, or whose text changes with a condition, need Narration or Visual novel (Build on my draft works for all of them).'))]),
        h('h3', { text: 'Old drafts' }),
        h('p', {}, 'When a scene in the project changes after its draft was made, the draft is marked ', h('span', { class: 'bw-badge draft old', text: 'old draft' }), ' in the list (with a question mark if the writer can\u2019t tell for sure), a red note above the text says so, and publishing it asks first: it would put the older text back. You can look at the project\u2019s version, start again from it, or say ', h('b', { text: 'My draft is fine' }), ', which stops the warning until the project\u2019s version changes again. The draft itself is never changed for you.'),
        h('h3', { text: 'The draft format' }),
        h('pre', { style: 'white-space:pre-wrap;background:var(--bg);padding:10px;border-radius:6px', text:
`## PATH TR_Inonu_Railways
Leader: TR/TR_Inonu
Name: Iron Roads to the East
Position: 5, 2                  column, row (rows go down)
Available: 1962-06
Deadline: 1963-12, bypass       optional (bypass or fail)
Needs: TR_Inonu_Plan            one line per prerequisite; "A or B" = either
Excludes: TR_Inonu_Other        optional
If: TR_Economy >= 1             optional conditions
Description: Shown in game.
Note: For the developer.
Scene:
<<show_portrait left TR_Inonu>>
Dev Note: ...
-> An option
\t<<add_counter TR_Army 1>>

## EVENT TR_RailStrike
Country: TR
Super: no
Fires: once                     or: repeatable, every 6 turns / when triggered
From: 1963-01
Headline: yes                   optional: world news when another country gets it
Requires: exists TR
Requires: flag TR_Inonu_RailArmy or (not playing TR and chance 30%)
Title: The Railway Strike
Text: ...
Option: Pay them.
  add TR_Economy -1
Option: Send the gendarmes.
  AI weight: 2
  60%: The line opens late. => add TR_Army 1
  40%: Sabotage. => add TR_Kurds 1; set flag TR_RailSabotage`}),
        h('h3', { text: 'Editing what already exists' }),
        h('ul', {},
            h('li', {}, 'Click an existing path in the tree or an event in its list: it opens in a form, as it is in the game. Your first change copies it into a draft called "<ISO> edits" as an ',
                h('code', { text: '## EDIT PATH id' }), ' block (or EVENT), where the form goes on writing. ',
                h('b', { text: 'Edit this tree' }), ' copies all of a leader\u2019s paths at once. ', h('b', { text: 'Form' }), ' / ', h('b', { text: 'Text' }),
                ' above the draft switch between the forms and the whole draft as text (the same draft).'),
            h('li', {}, 'Change any field: wording, position, dates, prerequisites, conditions, effects, options, approaches. ',
                h('b', { text: 'Check' }), ' lists exactly what each block will change; a block you leave as it is changes nothing.'),
            hosted ? null : h('li', {}, h('b', { text: 'Rewrite the open draft\u2019s edits' }), ' has the model rewrite the wording (names, descriptions, texts, options) using your brief. Only the wording is taken from its answer, so it can\u2019t change the mechanics.'),
            h('li', {}, h('b', { text: 'Export' }), ' turns the changes into fixes; ', h('b', { text: 'Build Country Content' }),
                ' applies them to the assets. A fix only writes what differs, so building again changes nothing.'),
            h('li', {}, 'Things the format can\u2019t write (elections, annexations, civil wars) show in brackets, like ', h('code', { text: '(election TR_Free)' }),
                '. Keep those lines as they are; to change them, use Unity. Scenes are edited in the Scenes tab; moving an item to another leader or country isn\u2019t supported.')),
        h('h3', { text: 'Conditions and effects' }),
        h('p', {}, 'Conditions: ', h('code', { text: 'flag K' }), ' ', h('code', { text: 'not flag K' }), ' ', h('code', { text: 'K >= 3' }), ' ', h('code', { text: 'fired E' }), ' ',
            h('code', { text: 'turns since E >= 6' }), ' ', h('code', { text: 'path done P' }), ' ', h('code', { text: 'leader TR TR/TR_Inonu' }), ' ', h('code', { text: 'exists TR' }), ' ',
            h('code', { text: 'war active W' }), ' ', h('code', { text: 'war won W side 0' }), ' ', h('code', { text: 'not at war TR' }), ' ', h('code', { text: 'member TR TRI' }), ' ',
            h('code', { text: 'not playing TR' }), ' ', h('code', { text: 'chance 40%' }), ' ', h('code', { text: 'from 1964-01' }), ' ', h('code', { text: 'won election ID LEADER' }), ', joined with and / or and parentheses.'),
        h('p', {}, 'Effects: ', h('code', { text: 'set flag K' }), ' ', h('code', { text: 'clear flag K' }), ' ', h('code', { text: 'add K 2' }), ' ', h('code', { text: 'trigger E' }), ' ',
            h('code', { text: 'war progress W 0 5' }), ' ', h('code', { text: 'declare war W' }), ' ', h('code', { text: 'end war W 0' }), ' ', h('code', { text: 'leader TR TR/TR_Gursel' }), ' ',
            h('code', { text: 'join faction TAG TR' }), ' ', h('code', { text: 'join faction TAG TR as partner' }), ' ', h('code', { text: 'set K 0' }), ' ', h('code', { text: 'trigger E show' }), ' ', h('code', { text: 'leave faction TR' }), ' ', h('code', { text: 'unify country RF Russia' }), ' ', h('code', { text: 'scene NODE' }), ' ', h('code', { text: 'if CONDITION => effect; effect' }), '.'),
        h('p', {}, 'Elections, annexations, civil wars and new wars are not in the format: write what should happen in the Note and wire it up in the country\u2019s data files.'),
        h('h3', { text: 'Files' }),
        h('ul', {}, h('li', {}, 'Drafts: ', h('code', { text: 'WriterDrafts/Content' }), ' and ', h('code', { text: 'WriterDrafts/Scenes' }), ' in the project (outside Assets).'),
            hosted ? h('li', {}, 'Every earlier version: your branch\u2019s history on GitHub (\u22ef > Open my branch on GitHub, then the commits).')
                : h('li', {}, 'Every earlier version, and every project file before the writer changed it: ', h('code', { text: 'WriterDrafts/.history' }), '.'),
            hosted ? null : h('li', {}, 'Tool and README: ', h('code', { text: 'LocalAI\\tools\\bns-writer' }), '.')));

    // =============================== generation, prompt preview ===============================
    // here: whether the editor still shows what is being written; started: the first text is about to replace the editor's.
    async function runGeneration(job, editor, log, onDone, { here = () => true, started = () => {} } = {}) {
        setRunning(true);
        let first = true, sceneBase = '';
        const begin = () => { if (first) { first = false; if (here()) editor.value = ''; Promise.resolve(started(sceneBase)).catch(() => {}); } };
        try {
            await stream('/api/generate', job, e => {
                if (e.type === 'token') {
                    begin();
                    if (!here()) return;
                    editor.value += e.text;
                    editor.scrollTop = editor.scrollHeight;
                } else if (e.type === 'text') {
                    // A scene written part by part: the assembled scene so far, then the next part streams after it
                    begin();
                    if (!here()) return;
                    editor.value = e.text;
                    editor.scrollTop = editor.scrollHeight;
                } else if (e.type === 'status') logTo(log, e.message);
                else if (e.type === 'prompt') {
                    sceneBase = e.scene_base || '';
                    logTo(log, `${e.model}: prompt ${e.prompt_tokens} of ${e.ctx} tokens` + (e.trimmed.length ? ` (trimmed: ${e.trimmed.join('; ')})` : '') +
                        (e.examples.length ? `\nexamples: ${e.examples.join(', ')}` : ''));
                } else if (e.type === 'error') logTo(log, 'Error: ' + e.message);
                else if (e.type === 'cancelled') logTo(log, 'Stopped.');
                else if (e.type === 'done') {
                    if (here()) editor.value = e.text;
                    // What matters most first: the options added from the brief, and anything that was left out.
                    const fx = e.fixes || [];
                    const added = fx.filter(f => f.startsWith('new option for')).map(f => (f.match(/'([^']+)'/) || [])[1]).filter(Boolean);
                    if (added.length) logTo(log, `NEW OPTIONS ADDED: ${added.join(' | ')}`);
                    for (const f of fx.filter(f => /left out|couldn't be used|no new option was added|repeating itself/.test(f))) logTo(log, 'NOTE: ' + f);
                    for (const f of fx) logTo(log, 'auto-fix: ' + f);
                    logTo(log, `Saved to ${e.saved_to}`);
                    onDone(e);
                }
            });
        } catch (e) { logTo(log, 'Error: ' + e.message); }
        setRunning(false);
    }

    async function previewPrompt(job) {
        try {
            const r = await call('/api/prompt', job);
            showModal(`Prompt (${r.chars.toLocaleString()} characters)`, r.prompt);
        } catch (e) { alert(e.message); }
    }

    // =============================== IMAGES ================================================
    // Portraits, flags and event pictures, drawn by ComfyUI (image_gen.py) at the game's sizes.
    const im = { kind: store('im.kind') || 'portrait', target: null, info: null, status: null, timer: null, seq: -1, prompts: {} };
    const imQ = (o) => Object.entries(o).map(([k, v]) => `${k}=${encodeURIComponent(v ?? '')}`).join('&');
    im.kindBtns = {};
    im.kindRow = h('div', { class: 'bw-seg' }, [['portrait', 'Portraits'], ['flag', 'Flags'], ['event', 'Events']].map(([k, l]) =>
        (im.kindBtns[k] = h('button', { onclick: () => setImKind(k) }, l))));
    im.country = h('select', { onchange: () => { store('im.country', im.country.value); loadImTargets(); } });
    im.needs = h('input', { type: 'checkbox', onchange: () => { store('im.needs', im.needs.checked ? '1' : '0'); loadImTargets(); } });
    im.needs.checked = store('im.needs') !== '0';
    im.search = h('input', { type: 'text', placeholder: 'Search by name or id' });
    let imSearchTimer = null;
    im.search.addEventListener('input', () => { clearTimeout(imSearchTimer); imSearchTimer = setTimeout(loadImTargets, 300); });
    im.count = h('div', { class: 'bw-sub', text: '' });
    im.list = h('div', { class: 'bw-list', style: 'max-height:52vh' });
	
    // Events: only super events, or none of them (ticking one unticks the other).
    const superBox = (key, other) => {
        const cb = h('input', { type: 'checkbox' });
        cb.checked = store('im.super') === key;
        cb.addEventListener('change', () => {
            if (cb.checked) im[other].checked = false;
            store('im.super', cb.checked ? key : '');
            loadImTargets();
        });
        return cb;
    };
	
    im.onlySuper = superBox('only', 'noSuper');
    im.noSuper = superBox('hide', 'onlySuper');
    im.superRow = h('div', { class: 'bw-row' },
        h('label', { class: 'bw-row bw-sub' }, im.onlySuper, 'Only super events'),
        h('label', { class: 'bw-row bw-sub' }, im.noSuper, 'No super events'));
    // Portraits: only leaders, or only the characters that aren't leaders (ticking one unticks the other).
    const whoBox = (key, other) => {
        const cb = h('input', { type: 'checkbox' });
        cb.checked = store('im.who') === key;
        cb.addEventListener('change', () => {
            if (cb.checked) im[other].checked = false;
            store('im.who', cb.checked ? key : '');
            loadImTargets();
        });
        return cb;
    };
    im.onlyLeaders = whoBox('leaders', 'onlyOthers');
    im.onlyOthers = whoBox('others', 'onlyLeaders');
    im.whoRow = h('div', { class: 'bw-row' },
        h('label', { class: 'bw-row bw-sub' }, im.onlyLeaders, 'Only leaders'),
        h('label', { class: 'bw-row bw-sub' }, im.onlyOthers, 'Only non-leaders'));
    // Portraits: how much they're needed (portrait_need.py). Most of the characters without one can wait.
    im.prio = h('select', { onchange: () => { store('im.prio', im.prio.value); loadImTargets(); } });
    options(im.prio, LEVEL_FILTER, store('im.prio') || '');
    im.prioField = field('Portrait', im.prio);
    im.made = madeFilter('im.made', 'Made by', () => loadImTargets());
    const imagesSide = h('div', { class: 'bw-col' }, im.kindRow, field('Country', im.country), im.prioField, im.made.el,
        h('label', { class: 'bw-row bw-sub' }, im.needs, 'Only ones that still need art'), im.superRow, im.whoRow, im.search, im.count, im.list);

    im.title = h('div', { style: 'font-size:16px;font-weight:600', text: 'Pick a leader or event on the left.' });
    im.sub = h('div', { class: 'bw-sub' });
    im.current = h('div', { class: 'bw-imcur' });
    im.infoBox = h('div', { class: 'bw-info', style: 'display:none' });
    // Events: Use a picture the game has... (another event's or super event's). Its own box, not in infoBox: the 15 s
    // status check rebuilds infoBox, which would close the picker while you type in it.
    im.useArt = h('div', { class: 'bw-col', style: 'display:none;gap:4px' });
    im.subject = h('textarea', { rows: 3, placeholder: 'What to draw, in your own words. For a portrait: how the person looks (age, face, hair, uniform). For a flag: colours, layout, emblem. For an event: the moment to show. Write prompt with AI fills in the rest from the game’s data.' });
    im.aiBtn = h('button', { class: 'bw-btn', onclick: () => imPrompt(true) }, 'Write prompt with AI');
    im.quickBtn = h('button', { class: 'bw-btn', onclick: () => imPrompt(false) }, 'Quick prompt');
    im.prompt = h('textarea', { rows: 6, placeholder: 'The prompt for the image model (build one above, then edit it if you like).' });
    im.prompt.addEventListener('input', () => { if (im.target) im.prompts[im.kind + '|' + im.target] = im.prompt.value; });
    im.shape = h('select', {});
    im.shapeField = field('Flag shape', im.shape);
    im.countSel = h('select', {}, ['1', '2', '3', '4'].map(n => h('option', { value: n, text: n })));
    im.countSel.value = store('im.count') || '2';
    im.countSel.addEventListener('change', () => store('im.count', im.countSel.value));
    im.seed = h('input', { type: 'text', placeholder: 'random' });
    // Full or Small drawing size, remembered per kind (Small: about half the pixels, about twice as fast; same game size)
    im.sizeSel = h('select', {});
    im.sizeSel.addEventListener('change', () => { store('im.size.' + im.kind, im.sizeSel.value); imSizeNote(); });
    // Speed for Qwen drawings (reference portraits, Qwen events): Normal = the 8-step Lightning LoRA, Fast = the 4-step one
    im.speedSel = h('select', {});
    // Speeds are remembered per model for the newer event models, else per kind (a scene apart from a new picture).
    const speedKey = () => im.kind === 'event' && evNew() ? im.eventModel.value : im.kind === 'event' && hasScene() ? 'scene' : im.kind;
    im.speedSel.addEventListener('change', () => { store('im.speed.' + speedKey(), im.speedSel.value); imSizeNote(); });
    im.speedField = h('div', { style: 'width:200px;display:none' }, field('Speed', im.speedSel));
    im.sizeNote = h('div', { class: 'bw-sub' });
    im.drawBtn = h('button', { class: 'bw-btn primary', onclick: () => imDraw() }, 'Draw');
    im.stopBtn = h('button', { class: 'bw-btn', disabled: true, onclick: () => call('/api/images/stop', {}).catch(() => {}) }, 'Stop');
    im.msg = h('span', { class: 'bw-sub' });
    im.bar = h('div', { class: 'bw-progress', style: 'display:none' }, h('div'));
    im.preview = h('img', { class: 'bw-preview', style: 'display:none', alt: 'live preview' });
    im.comfy = h('span', { class: 'bw-sub grow' });
    im.startComfy = h('button', { class: 'bw-btn small', onclick: () => imAction('/api/images/start-comfy') }, 'Start ComfyUI');
    im.freeGpu = h('button', { class: 'bw-btn small', onclick: () => imAction('/api/images/free'), title: 'Makes ComfyUI unload its models, so the chat AI has the GPU to itself' }, 'Free GPU');
    // Unload / load the chat model (KoboldCpp): unloaded, ComfyUI gets the whole GPU (Qwen no longer streams its weights)
    im.chatBtn = h('button', { class: 'bw-btn small', onclick: () => imChat() }, 'Unload chat model');
    im.openFolder = h('button', { class: 'bw-btn small', onclick: () => call('/api/images/open-folder', { kind: im.target ? im.kind : '', target: im.target || '' }).catch(e => logTo(im.log, e.message)) }, 'Open folder');
    im.transparent = h('input', { type: 'checkbox' });
    im.transparent.checked = store('im.transparent') !== '0';
    im.transparent.addEventListener('change', () => store('im.transparent', im.transparent.checked ? '1' : '0'));
    im.transparentRow = h('label', { class: 'bw-row bw-sub' }, im.transparent, 'Portraits go into the game with a transparent background (like the existing ones; untick to keep the grey studio background)');
    im.gallery = h('div', { class: 'bw-gallery' });
    im.log = h('div', { class: 'bw-log' });

    // Reference pictures. Portraits: image 1 = the person, image 2 = an outfit, costume or style to borrow (the
    // "Portrait - From Reference" ComfyUI workflow). Events drawn by Qwen-Image: image 1 is the blank canvas the picture
    // is painted on, images 2 and 3 are things to copy (a flag from the game, an emblem, a person, a place).
    // {source: 'upload' | 'gallery' | 'current' | 'art', name, url} per slot.
    im.refs = { 1: null, 2: null, 3: null };
    im.refsBy = {};
    im.refFile = h('input', { type: 'file', accept: 'image/*', style: 'display:none' });
    im.refFile.addEventListener('change', () => imUploadRef(im.refFile.files[0], im.refSlot || 1));
    im.refBoxes = h('div', { class: 'bw-refs' });
    im.refOld = h('div', { class: 'bw-refthumbs' });
    im.refNote = h('div', { class: 'bw-sub' });
    im.refsBlock = h('div', { class: 'bw-field' }, h('label', { text: 'Reference pictures (optional)' }), im.refBoxes, im.refNote, im.refOld, im.refFile);
    const refUrl = name => `${baseUrl}/api/images/ref-file?` + imQ({ kind: im.kind, target: im.target, name });
    // A project path as the hosted page shows it ("/project/WriterDrafts/..." -> "WriterDrafts/...").
    const shortPath = f => String(f || '').replace(/\\/g, '/').replace(/^\/project\//, '');
    const artUrl = hosted ? hosted.artUrl : file => `${baseUrl}/api/images/current?` + imQ({ file });
    // Events: image 1 (optional) is a picture of the scene to change instead of a blank canvas; 2 and 3 are references.
    // Flags (Dec 2026): image 1 is a flag to start from (Game flag..., the leader's own or an upload), image 2 an emblem
    // or flag to borrow from; drawn by Qwen-Image-Edit like a reference portrait.
    const twoRefs = () => im.kind === 'portrait' || im.kind === 'flag';     // image 1 is the base, image 2 needs it
    const refSlots = () => twoRefs() ? [1, 2] : [1, 2, 3];
    const refsKey = () => `${im.kind}|${im.target}`;
    // An event drawn by a model that takes reference pictures (all but Z-Image Turbo); evNew: one of the newer ones
    // (FLUX.3 klein: Dec 2026), which draw without the grey canvas and have no Best.
    const usesQwen = () => im.kind === 'event' && im.eventModel.value !== 'zimage';
    const evNew = () => usesQwen() && im.eventModel.value !== 'qwen';
    const evInfo = id => (im.status?.event_engines || []).find(e => e.id === (id || im.eventModel.value));
    const hasRefs = () => twoRefs() ? !!im.refs[1] : usesQwen() && !!(im.refs[1] || im.refs[2] || im.refs[3]);
    const hasScene = () => usesQwen() && !!im.refs[1];

    // Events: the look of the picture and the model that draws it.
    im.look = h('select', { onchange: () => store('im.look', im.look.value) });
    options(im.look, [['auto', 'Auto (from the direction)'], ['film', 'Film still'], ['photo', 'Press photo'], ['painting', 'Painting'],
        ['cartoon', 'Political cartoon'], ['poster', 'Propaganda poster']], store('im.look') || 'auto');
    // The model for events. Picking another one makes the helper unload the one in memory; the new one loads with the
    // next picture (two big models on the GPU at once slowed both to a crawl).
    im.eventModel = h('select', { onchange: () => {
        store('im.eventModel', im.eventModel.value); imKindUi(); imRenderRefs(); imSizeNote();
        call('/api/images/switch', { engine: im.eventModel.value }).then(r => logTo(im.log, r.message), e => logTo(im.log, e.message));
    } });
    const EVENT_MODELS = {
        qwen: 'Qwen-Image-Edit 2511: paints over a grey canvas; has Best',
        klein3: 'FLUX.3 klein: best in tests, keeps faces and flags (about 10 s)',
        zimage: 'Z-Image Turbo: fast drafts, no reference pictures',
    };
    function imModelOptions() {
        const list = im.status?.event_engines || Object.keys(EVENT_MODELS).map(id => ({ id, missing: [] }));
        const keep = im.eventModel.value || store('im.eventModel') || 'qwen';
        options(im.eventModel, list.map(e => [e.id, (EVENT_MODELS[e.id] || e.label) + (e.missing?.length ? ' (not installed)' : '')]),
            list.some(e => e.id === keep) ? keep : 'qwen');
    }
    imModelOptions();
    im.eventRow = h('div', { class: 'bw-row', style: 'align-items:flex-end' },
        h('div', { style: 'width:220px' }, field('Look', im.look)), h('div', { class: 'grow' }, field('Model', im.eventModel)));

    function imSetRef(slot, ref) {
        const had = hasRefs();
        const hadScene = hasScene();
        if (ref && im.kind === 'event' && slot === 1 && !ref.crop) ref = { ...ref, crop: im.refs[1]?.crop || 'middle' };
        im.refs[slot] = ref;
        if (twoRefs() && slot === 1 && !ref) im.refs[2] = null;
        if (im.target) im.refsBy[refsKey()] = { ...im.refs };
        imRenderRefs();
        imKindUi();
        imSizeNote();
        if (im.kind === 'portrait' && hasRefs() !== had && im.prompt.value.trim()) {
            logTo(im.log, hasRefs() ? 'With a reference picture the prompt is an instruction that calls the pictures image 1 and image 2: build it again (Quick prompt or Write prompt with AI).'
                : 'Without a reference picture the prompt describes the person: build it again.');
        } else if (im.kind === 'flag' && hasRefs() !== had && im.prompt.value.trim()) {
            logTo(im.log, hasRefs() ? 'With an image 1 the prompt is a change to that flag ("put a golden eagle in the centre"): build it again (Quick prompt or Write prompt with AI).'
                : 'Without an image 1 the flag is drawn from the prompt alone: build it again.');
        } else if (im.kind === 'flag' && slot === 2 && ref && !/image\s*2/i.test(im.subject.value + ' ' + im.prompt.value)) {
            logTo(im.log, 'Say in the Direction what image 2 is for, e.g. "put the eagle from image 2 in the centre", then build the prompt again.');
        } else if (im.kind === 'event' && slot === 1) {
            if (hasScene() !== hadScene) {
                logTo(im.log, hasScene()
                    ? 'Image 1 is the scene: the picture is image 1 cut to the event’s shape (see the preview; pick Top, Middle or Bottom), changed as the Direction says, e.g. "the man in the back seat of the open car has been shot, blood spraying from his head". Build the prompt again.'
                    : 'Without an image 1 the picture is painted from scratch: build the prompt again.');
            }
        } else if (im.kind === 'event' && ref && !/image\s*[23]/i.test(im.subject.value + ' ' + im.prompt.value)) {
            logTo(im.log, refWhat(ref) === 'portrait'
                ? `Say in the Direction what the person in image ${slot} does, e.g. "the man from image ${slot} giving a speech to a crowd", then build the prompt again.`
                : `Say in the Direction what image ${slot} is for, e.g. "soldiers carrying the flag from image ${slot}", then build the prompt again.`);
        }
    }

    // Events' images 2 and 3 from the game: one of its flags, or the portrait of a leader or other character (to put a
    // particular person in the picture). A filter box and a list under the box it fills, open until a pick or Close.
    // Dec 2026: this used to be a dropdown that vanished after a few seconds, because the 15 s status check rebuilt the
    // boxes; imRenderRefs now leaves them alone unless something in them changed, and the open picker is kept in im.picker.
    let artFlags = null, artPortraits = null;
    const refWhat = r => r.what || (r.source === 'art' ? (/\/CountryFlags\//.test(r.name || '') ? 'flag' : /\/Country(Leaders|Characters)\//.test(r.name || '') ? 'portrait' : 'art') : r.source);
    async function imOpenPicker(slot, what) {
        if (im.picker && im.picker.slot === slot && im.picker.what === what) return imClosePicker();
        try {
            if (what === 'flag' && !artFlags) {
                artFlags = (await call('/api/images/art-list?' + imQ({ folder: 'CountryFlags' }))).files
                    .map(f => ({ value: `Art/CountryFlags/${f}`, text: f.replace(/\.(png|jpe?g)$/i, '') }));
            }
            if (what === 'portrait' && !artPortraits) {
                // Every leader and other character with a portrait in the game (not the ZZ_Unknown placeholder).
                artPortraits = (await call('/api/images/targets?' + imQ({ kind: 'portrait', has_art: '1' }))).targets
                    .filter(t => t.current && !t.need)
                    .map(t => ({ value: t.current, label: t.name, nonLeader: !!t.non_leader, text: `${t.name} · ${t.sub.split(' · ')[1] || ''}${t.non_leader ? ' (not a leader)' : ''}` }))
                    .sort((a, b) => a.text.localeCompare(b.text));
            }
        } catch (e) { return logTo(im.log, e.message); }
        im.picker = { slot, what, el: imPickerEl(slot, what) };
        imRenderRefs();
        im.picker.el.querySelector('input').focus();
    }
    function imClosePicker() {
        im.picker = null;
        imRenderRefs();
    }
    function imPickerEl(slot, what) {
        const items = what === 'flag' ? artFlags : artPortraits;
        return rowPicker({
            items, onClose: imClosePicker,
            placeholder: what === 'flag' ? `Filter the game's ${items.length} flags by file name or country code…` : `Filter ${items.length} portraits by name or country…`,
            // Characters: only leaders, or only the ones that aren't leaders (remembered for every portrait picker).
            toggles: what === 'portrait' ? {
                value: store('im.pickWho') || '', onChange: v => store('im.pickWho', v),
                options: [{ value: 'leaders', label: 'Only leaders', test: it => !it.nonLeader },
                    { value: 'others', label: 'Only non-leaders', test: it => it.nonLeader }],
            } : null,
            onPick: it => {
                im.picker = null;
                imSetRef(slot, { source: 'art', name: it.value, url: artUrl(it.value), what, label: it.label || it.text });
            },
        }).el;
    }

    function imRenderRefs() {
        const i = im.info;
        // The leader's own portrait or flag as image 1 (not the ZZ_Unknown placeholder).
        const canCurrent = i && i.kind === im.kind && twoRefs() && i.current_exists && !/ZZ_Unknown\.png$/.test(i.current || '');
        const st = im.status;
        // Only rebuild the boxes when something in them changed: the 15 s status check calls this too, and a rebuild
        // closed the open picker.
        const sig = JSON.stringify([im.kind, im.target, usesQwen(), canCurrent, i && i.current, st && st.ref_model, st && st.ref_missing,
            [1, 2, 3].map(s => im.refs[s] && [im.refs[s].source, im.refs[s].name, im.refs[s].url, im.refs[s].crop]), im.picker && [im.picker.slot, im.picker.what],
            i && i.draw]);
        if (sig === im.refsSig) return;
        im.refsSig = sig;
        const said = { upload: 'Uploaded', gallery: 'A picture from the gallery',
            current: im.kind === 'flag' ? 'The flag this leader flies now' : 'The portrait the game uses now' };
        const pickerBtn = (slot, what, text, title, locked) => h('button', {
            class: 'bw-btn small' + (im.picker && im.picker.slot === slot && im.picker.what === what ? ' on' : ''),
            title, disabled: !im.target || locked, onclick: () => imOpenPicker(slot, what) }, text);
        // Game flag... / Game portrait... in each box: events (images 2 and 3), flags (Game flag...) and portraits
        // (Game portrait...): what each picked picture is for.
        const pickerTitles = {
            event: { flag: 'Use one of the game’s flags (the image model doesn’t know most symbols by itself)',
                portrait: 'Use the portrait of one of the game’s leaders or other characters, to put that person in the picture' },
            flag: { 1: 'Start from one of the game’s flags (the nation’s, a rival’s, an old one) and change it as the Direction says',
                2: 'Borrow from one of the game’s flags: an emblem, a symbol, its colours' },
            portrait: { 1: 'Start from the game’s portrait of another leader or character (the person to draw)',
                2: 'Borrow the outfit, uniform or style from another leader’s or character’s portrait' },
        };
        const box = (slot, title, empty) => {
            const r = im.refs[slot];
            const pick = () => { im.refSlot = slot; im.refFile.click(); };
            const locked = twoRefs() && slot === 2 && !im.refs[1];
            const fromGame = r && r.source === 'art' && `From the game: ${r.label || r.name.split('/').pop()}` + (refWhat(r) === 'portrait' ? ' (portrait)' : '');
            // An event's image 1 is the scene to change: shown as it will be cut (the event's shape), with the part to keep.
            const scene = im.kind === 'event' && slot === 1;
            const [dw, dh] = (i && i.draw) || [1600, 512];
            const crop = (r && r.crop) || 'middle';
            const cropSel = scene && r ? h('select', { style: 'width:auto', title: 'The picture is cut to the event’s shape: which part to keep', onchange: e => imSetRef(1, { ...r, crop: e.target.value }) },
                ...[['top', 'Keep the top'], ['middle', 'Keep the middle'], ['bottom', 'Keep the bottom']].map(([v, t]) => h('option', { value: v, text: t, selected: v === crop }))) : null;
            const el = h('div', { class: 'bw-ref' + (r ? ' set' : ''), style: scene ? 'grid-column:1/-1' : null },
                r && !scene ? h('img', { src: r.url, alt: `image ${slot}`, class: 'bw-checker' }) : null,
                h('div', { class: 'bw-col', style: 'gap:6px;min-width:0;flex:1' },
                    h('b', { text: title }),
                    h('div', { class: 'bw-sub', text: r ? (fromGame || said[r.source]) + (scene ? '. Below is the part that is kept (cut to the event’s shape); it is changed as the Direction says.' : '') : empty }),
                    scene && r ? h('img', { src: r.url, alt: 'image 1, as it will be cut', title: `Cut to ${dw}×${dh}`,
                        style: `width:100%;max-width:560px;height:auto;aspect-ratio:${dw}/${dh};object-fit:cover;object-position:center ${crop === 'middle' ? 'center' : crop}` }) : null,
                    h('div', { class: 'bw-row', style: 'flex-wrap:wrap' },
                        h('button', { class: 'bw-btn small', onclick: pick, disabled: !im.target || locked }, 'Upload…'),
                        twoRefs() && slot === 1 && canCurrent && !(r && r.source === 'current')
                            ? h('button', { class: 'bw-btn small', title: im.kind === 'flag' ? 'Start from the flag this leader flies now' : 'Start from the portrait the game uses now',
                                onclick: () => imSetRef(1, { source: 'current', url: artUrl(i.current) }) }, im.kind === 'flag' ? 'Their flag' : 'Their portrait') : null,
                        im.kind === 'event' && !scene ? pickerBtn(slot, 'flag', 'Game flag\u2026', pickerTitles.event.flag) : null,
                        im.kind === 'event' && !scene ? pickerBtn(slot, 'portrait', 'Game portrait\u2026', pickerTitles.event.portrait) : null,
                        im.kind === 'flag' ? pickerBtn(slot, 'flag', 'Game flag\u2026', pickerTitles.flag[slot], locked) : null,
                        im.kind === 'portrait' ? pickerBtn(slot, 'portrait', 'Game portrait\u2026', pickerTitles.portrait[slot], locked) : null,
                        cropSel,
                        r ? h('button', { class: 'bw-btn small', onclick: () => imSetRef(slot, null) }, 'Remove') : null),
                    im.picker && im.picker.slot === slot ? im.picker.el : null));
            // Drop a picture on the box
            el.addEventListener('dragover', e => { e.preventDefault(); el.classList.add('drag'); });
            el.addEventListener('dragleave', () => el.classList.remove('drag'));
            el.addEventListener('drop', e => {
                e.preventDefault(); el.classList.remove('drag');
                const f = e.dataTransfer.files && e.dataTransfer.files[0];
                if (f && !locked) imUploadRef(f, slot);
            });
            return el;
        };
        const missing = st && st.ref_missing && st.ref_missing.length ? ` ComfyUI is missing ${st.ref_missing.join(', ')}.` : '';
        if (im.kind === 'portrait') {
            im.refBoxes.replaceChildren(
                box(1, 'Image 1: the person', 'A photo, painting or drawing of them. Without one, the portrait is drawn from the prompt alone.'),
                box(2, 'Image 2: outfit, costume or style', im.refs[1] ? 'Optional: a uniform, costume, hairstyle or setting to borrow.' : 'Needs an image 1 first.'));
            im.refNote.textContent = im.refs[1]
                ? `Drawn from the pictures with ${st?.ref_model || 'Qwen-Image-Edit'} (your Portrait - From Reference workflow). In the prompt, call them image 1 and image 2.` + missing
                : '';
        } else if (im.kind === 'flag') {
            im.refBoxes.replaceChildren(
                box(1, 'Image 1: the flag to start from', 'Optional: one of the game’s flags (Game flag…), the one this leader flies now, or an upload. The new flag is this one, changed as the Direction says ("put a golden eagle in the centre"). Without one, the flag is drawn from the prompt alone.'),
                box(2, 'Image 2: an emblem or flag to borrow from', im.refs[1] ? 'Optional: say in the Direction what it is for, e.g. "put the eagle from image 2 in the centre".' : 'Needs an image 1 first.'));
            im.refNote.textContent = im.refs[1]
                ? `Drawn from the pictures with ${st?.ref_model || 'Qwen-Image-Edit'}: image 1 changed as the Direction says, everything else in it kept. In the Direction, call them image 1 and image 2.` + missing
                : '';
        } else {
            const what = n => `Optional: a flag, emblem, uniform, person or place to copy. Say in the Direction what it is for, e.g. "carrying the flag from image ${n}" or "the man from image ${n} giving a speech".`;
            im.refBoxes.replaceChildren(
                box(1, 'Image 1: a scene to change', 'Optional: a photo or picture of the scene (or As image 1 on a picture in the gallery). The event picture is then this picture, changed as the Direction says ("the man in the back seat has been shot"). Without one it is painted from scratch.'),
                box(2, 'Image 2', what(2)), box(3, 'Image 3', what(3)));
            im.refNote.textContent = (im.refs[1] ? 'Image 1 is changed as the Direction says, and everything else in it is kept. ' : 'Without an image 1 the picture is painted from scratch on a blank canvas. ')
                + 'The image model doesn\u2019t know most symbols (a swastika comes out as a cross): give it the flag as image 2 or 3. Game portrait\u2026 puts a particular person in the picture (the game\u2019s portraits are small, so an uploaded photo of them keeps the face better).' + missing;
        }
    }

    async function loadImRefs() {
        if (!['portrait', 'flag', 'event'].includes(im.kind) || !im.target) { im.refOld.replaceChildren(); return; }
        try {
            const { refs } = await call('/api/images/refs?' + imQ({ kind: im.kind, target: im.target }));
            im.refOld.replaceChildren(...(refs.length ? [h('span', { class: 'bw-sub', text: 'Uploaded before:' })] : []),
                ...refs.map(r => h('div', { class: 'bw-refthumb', title: r.name },
                    h('img', { src: refUrl(r.name), loading: 'lazy' }),
                    h('div', { class: 'bw-row', style: 'gap:2px' },
                        ...refSlots().map(s => h('button', { class: 'bw-btn small', title: im.kind === 'event' && s === 1 ? 'Use as image 1, the scene to change' : `Use as image ${s}`,
                            disabled: twoRefs() && s === 2 && !im.refs[1], onclick: () => imSetRef(s, { source: 'upload', name: r.name, url: refUrl(r.name) }) }, String(s)))))));
        } catch { im.refOld.replaceChildren(); }
    }

    async function imUploadRef(file, slot) {
        im.refFile.value = '';
        if (!file) return;
        if (!im.target) return logTo(im.log, 'Pick a leader or event first.');
        logTo(im.log, `Uploading ${file.name}…`);
        try {
            // Shrunk in the browser first (at most 1600 pixels), so it travels quickly, also from a phone.
            const bmp = await createImageBitmap(file);
            const scale = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
            const c = document.createElement('canvas');
            c.width = Math.max(1, Math.round(bmp.width * scale));
            c.height = Math.max(1, Math.round(bmp.height * scale));
            const ctx = c.getContext('2d');
            ctx.fillStyle = '#ffffff';
            ctx.fillRect(0, 0, c.width, c.height);
            ctx.drawImage(bmp, 0, 0, c.width, c.height);
            const r = await call('/api/images/ref', { kind: im.kind, target: im.target, filename: file.name, data: c.toDataURL('image/jpeg', 0.92) });
            imSetRef(slot, { source: 'upload', name: r.name, url: refUrl(r.name) });
            loadImRefs();
        } catch (e) { logTo(im.log, `Couldn't use that picture: ${e.message}`); }
    }

    function imRefsForJob() {
        if (im.kind === 'event' && !usesQwen()) return [];
        return refSlots().filter(s => im.refs[s]).map(s => ({ slot: s, source: im.refs[s].source, name: im.refs[s].name || '',
            ...(im.kind === 'event' && s === 1 ? { crop: im.refs[1].crop || 'middle' } : {}) }));
    }

    const imagesWork = h('div', { class: 'bw-col' },
        h('div', { class: 'bw-imhead' }, h('div', { class: 'grow' }, im.title, im.sub), im.current),
        im.infoBox,
        im.useArt,
        im.eventRow,
        im.refsBlock,
        field('Direction', im.subject),
        h('div', { class: 'bw-row' }, im.aiBtn, im.quickBtn),
        field('Prompt', im.prompt),
        h('div', { class: 'bw-row', style: 'align-items:flex-end' }, im.shapeField, field('How many', im.countSel),
            h('div', { style: 'width:230px' }, field('Drawing size', im.sizeSel)), im.speedField,
            h('div', { style: 'width:150px' }, field('Seed', im.seed)), h('div', { class: 'grow' }, im.sizeNote)),
        h('div', { class: 'bw-row' }, im.drawBtn, im.stopBtn, im.msg),
        im.bar, im.preview,
        h('div', { class: 'bw-row' }, im.comfy, im.startComfy, im.freeGpu, im.chatBtn, im.openFolder),
        im.log,
        h('b', { text: 'Pictures' }), im.transparentRow,
        im.gallery);

    function setImKind(k) {
        im.kind = k;
        store('im.kind', k);
        for (const [key, b] of Object.entries(im.kindBtns)) b.classList.toggle('on', key === k);
        im.target = null;
        im.info = null;
        im.refs = { 1: null, 2: null, 3: null };
        im.picker = null;
        imKindUi();
        imRenderRefs();         // each kind has its own boxes (before a pick they kept the last kind's)
        showImTarget();
        loadImTargets();
    }

    async function loadImTargets() {
        const seq = im.listSeq = (im.listSeq || 0) + 1;      // only the latest request's answer is shown
        im.list.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Reading the project’s pictures (the first time can take a few seconds)…' }));
        try {
            const by = im.made.value, needs = im.needs.checked && !by;      // one that still needs art has no picture anybody made
            im.needs.disabled = !!by;
            const supers = im.kind !== 'event' ? '' : im.onlySuper.checked ? 'only' : im.noSuper.checked ? 'hide' : '';
            const who = im.kind !== 'portrait' ? '' : im.onlyLeaders.checked ? 'leaders' : im.onlyOthers.checked ? 'others' : '';
            const r = await call('/api/images/targets?' + imQ({ kind: im.kind, iso: im.country.value, needs: needs ? '1' : '0', q: im.search.value, super: supers, who, prio: im.kind === 'portrait' && !by ? im.prio.value : '', made: by }));
            if (seq !== im.listSeq) return;
            const what = { portrait: who === 'leaders' ? 'leaders' : who === 'others' ? 'non-leader characters' : 'characters', flag: 'flags (leaders’ and unified countries’)',
                event: supers === 'only' ? 'super events' : supers === 'hide' ? 'events (no super events)' : 'events' }[im.kind];
            im.count.textContent = `${r.total} ${what}${needs ? ' that need art' : by ? `, ${MADE_WORDS[by]}` : ''}${r.total > r.targets.length ? ` (first ${r.targets.length} shown; pick a country or search)` : ''}`;
            im.list.replaceChildren(...r.targets.map(t => h('div', { class: 'bw-item' + (t.key === im.target ? ' on' : ''), title: t.sub, onclick: () => openImTarget(t.key) },
                h('span', { class: 'nm grow', style: 'color:var(--text)' }, t.name, realMark(t.real)),
                t.non_leader ? h('span', { class: 'bw-badge', text: 'not a leader' }) : null,
                t.level?.level ? levelBadge(t.level) : t.badge ? h('span', { class: 'bw-badge' + (t.need ? ' draft' : ''), text: t.badge }) : h('span', { class: 'bw-badge written', text: 'has art' }), madeBadge(madeOf('images', t.current)))));
            if (!r.targets.length) im.list.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Nothing here.' }));
        } catch (e) {
            if (seq === im.listSeq) im.list.replaceChildren(h('div', { class: 'bw-sub bw-bad', style: 'padding:8px', text: e.message }));
        }
    }

    function imFileUrl(name, extra = {}) {
        return `${baseUrl}/api/images/file?` + imQ({ kind: im.kind, target: im.target, name, ...extra });
    }

    function showImTarget() {
        const i = im.info;
        if (!i) {
            im.title.textContent = 'Pick a leader or event on the left.';
            im.sub.textContent = '';
            im.current.replaceChildren();
            im.infoBox.style.display = 'none';
            im.gallery.replaceChildren();
            im.sizeNote.textContent = '';
            im.sizeSel.replaceChildren();               // the last kind's sizes and speed don't apply here
            im.speedField.style.display = 'none';
            imRenderUseArt();
            return;
        }
        im.title.replaceChildren(i.name, i.kind === 'portrait' ? realMark(i.real) || '' : '');
        // "Silent Conservatism (Conservatism)": the shown sub-ideology, then the ideology it belongs to when that differs.
        const base = i.ideology_base && i.ideology_base !== 'None' ? i.ideology_base : '';
        const ideo = !i.ideology ? base
            : base && base.toLowerCase() !== i.ideology.toLowerCase() ? `${i.ideology} (${base})` : i.ideology;
        im.sub.textContent = i.kind === 'event'
            ? [i.key, i.super ? 'super event' : 'event', i.country || 'no one country', i.shown_to ? `shown to ${i.shown_to}` : '', i.date].filter(Boolean).join(' · ')
            : `${i.key} · ${i.country}${ideo ? ' · ' + ideo : ''}${i.role ? ' · ' + i.role : ''}`;
        const cur = i.current && i.current_exists
            ? h('img', { src: `${baseUrl}/api/images/current?` + imQ({ file: i.current }), alt: i.current, class: 'bw-checker' })
            : null;
        im.current.replaceChildren(h('div', { class: 'bw-sub', style: 'text-align:right' }, 'In the game now: ', h('code', { text: i.current ? i.current.split('/').pop() : 'none' })), cur || '',
            i.current_exists ? madeTick('images', i.current, { log: im.log }) || '' : '');
        const bits = [];
        if (i.kind === 'portrait' && REAL_MARKS[i.real?.is]) bits.push(h('div', {}, realMark(i.real), ' ', h('b', { text: i.real.is === 'fictional' ? 'Not a real person: ' : 'Maybe not a real person: ' }),
            (i.real.is === 'fictional' ? 'there are no photos of them to look up, so describe how they look in the Direction.' : 'not sure they existed.')
            + (i.real.guess ? ' (Claude’s guess; correct it in the Characters tab.)' : '')));
        if (i.level?.level) bits.push(h('div', { class: 'bw-row' }, h('b', { text: 'Portrait: ' }), levelBadge(i.level), h('span', { class: 'grow', text: levelWhy(i.level) }),
            levelPicker(i.asset, i.level, im.log, l => { i.level = l; showImTarget(); loadImTargets(); })));
        if (i.description) bits.push(h('div', {}, h('b', { text: 'Description: ' }), i.description.slice(0, 700)));
        if (i.text) bits.push(h('div', {}, h('b', { text: 'Event text: ' }), i.text.slice(0, 700)));
        if (i.suggestion) bits.push(h('div', {}, h('b', { text: 'Suggested subject (art report): ' }), i.suggestion));
        if (i.how) bits.push(h('div', {}, h('b', { text: 'Comes to power: ' }), i.how.slice(0, 400)));
        if (i.kind === 'flag' && i.flag_status) {
            const fine = async undo => {
                try {
                    await call('/api/images/flag-ok', { target: i.key, undo });
                    await openImTarget(i.key);
                    loadImTargets();
                } catch (e) { logTo(im.log, e.message); }
            };
            const u = i.unified;
            bits.push(h('div', { class: 'bw-row' }, h('span', { class: 'grow' }, h('b', { text: 'Flag: ' }), {
                same: `uses ${(i.current || '').split('/').pop()}, the nation’s own flag` + (i.flag_ok ? ': marked fine.' : ', so it may need one of its own.'),
                none: i.flag_ok ? 'has no flag: marked fine.' : 'has no flag.',
                missing: `its flag file ${(i.current || '').replace('?missing ', '')} is missing.`,
                unified: u ? `once ${u.leader_name} unifies ${u.whole} (as ${u.name}), the country flies their own flag${u.leader_flag ? `, ${u.leader_flag.split('/').pop()}` : ''}: ${u.file.split('/').pop()} gives none for them` + (i.flag_ok ? '. Marked fine.' : ', so it may need one.') : '',
            }[i.flag_status] || ''),
            i.flag_status !== 'missing' ? (i.flag_ok
                ? h('button', { class: 'bw-btn small', title: 'Mark it as needing a flag again', onclick: () => fine(true) }, 'Undo')
                : h('button', { class: 'bw-btn small', title: u ? 'Clears the mark: the unified country keeps flying their own flag' : 'Clears the mark while the leader keeps this flag; it comes back if the flag changes', onclick: () => fine(false) }, 'This flag is fine')) : null));
        }
        bits.push(h('div', { class: 'bw-sub' }, 'Put in the game as ', h('code', { text: 'Assets/Resources/' + i.target_file }),
            i.unified ? [', set as their flag in ', h('code', { text: i.unified.file.split('/').pop() }), ' (not their own flag)'] : ''));
        im.infoBox.replaceChildren(...bits);
        im.infoBox.style.display = '';
        imRenderRefs();
        imRenderUseArt();
        if (i.kind === 'flag' && im.status) {
            options(im.shape, Object.entries(im.status.flag_shapes).map(([k, v]) => [k, `${k} (${v[1][0]}×${v[1][1]})`]), i.shape || '3:2');
        }
        imSizeNote();
    }

    // Use a picture the game has... (events): points the event at another event's or super event's picture instead
    // of drawing one. Rebuilt only when the event, its picture or the open picker changes (showImTarget runs every 15 s).
    const shortArt = f => f.replace(/^Art\/(Super)?Events\//, '').replace(/\.(png|jpe?g)$/i, '');
    function imRenderUseArt() {
        const i = im.info;
        const show = !!i && i.kind === 'event' && im.kind === 'event';
        const sig = JSON.stringify([show, i && i.key, i && i.current, !!im.artPick]);
        if (sig === im.useArtSig) return;
        im.useArtSig = sig;
        if (!show) {
            im.artPick = null;
            im.useArt.style.display = 'none';
            im.useArt.replaceChildren();
            return;
        }
        im.useArt.style.display = '';
        im.useArt.replaceChildren(
            h('div', { class: 'bw-row', style: 'flex-wrap:wrap' },
                h('button', { class: 'bw-btn small' + (im.artPick ? ' on' : ''), onclick: imToggleArtPick,
                    title: 'Point this event at a picture the game already has, instead of drawing one' }, 'Use a picture the game has…'),
                h('span', { class: 'bw-sub', text: 'Another event’s or super event’s picture: both events then show it.' })),
            im.artPick ? im.artPick.el : '');
        if (im.artPick) im.artPick.focus();
    }
    async function imToggleArtPick() {
        if (im.artPick) { im.artPick = null; return imRenderUseArt(); }
        let files;
        try {
            // Read each time: drawing or sharing a picture changes the list and who uses what.
            files = (await call('/api/images/event-art')).files;
        } catch (e) { return logTo(im.log, e.message); }
        const items = files.map(f => {
            const by = f.used_by.filter(u => u.id !== im.target).map(u => u.title);
            const mine = f.file === im.info?.current;
            return { value: f.file, label: shortArt(f.file), super: f.super, usedBy: by,
                text: `${shortArt(f.file)} · ${mine ? 'this event’s picture now' + (by.length ? ', also ' : '') : ''}${by.length ? by.join(', ') : mine ? '' : 'no event uses it'}` };
        });
        im.artPick = rowPicker({
            items, onClose: () => { im.artPick = null; imRenderUseArt(); },
            placeholder: `Filter the game’s ${items.length} event pictures by file name or by an event that uses it…`,
            toggles: { value: store('im.artWhich') || '', onChange: v => store('im.artWhich', v),
                options: [{ value: 'super', label: 'Only super event pictures', test: it => it.super },
                    { value: 'events', label: 'Only event pictures', test: it => !it.super }] },
            onPick: imUseArt,
        });
        imRenderUseArt();
    }
    async function imUseArt(it) {
        const i = im.info;
        if (!i) return;
        if (it.value === i.current) return logTo(im.log, `${i.name} already uses ${it.label}.`);
        const also = it.usedBy.length ? `\n${it.usedBy.join(', ')} ${it.usedBy.length > 1 ? 'keep' : 'keeps'} it too.` : '';
        if (!confirm(`Use ${it.label} for ${i.name}?\n\nThe picture stays where it is; only ${i.key}’s asset changes (backed up to WriterDrafts/.history first).${also}`)) return;
        try {
            const r = await call('/api/images/use-art', { target: i.key, file: it.value });
            logTo(im.log, r.asset_changed ? `${r.asset} now uses ${r.file}. ${r.unity}` : `${r.asset} already used ${r.file}.`);
            im.artPick = null;
            await openImTarget(i.key);
            loadImTargets();
        } catch (e) { logTo(im.log, e.message); }
    }

    // The "Small" drawing size: image_gen.small_size() does the same sum.
    function smallOf(draw) {
        const s = im.status?.small_scale || 0.71;
        const w = Math.max(256, Math.floor(draw[0] * s / 16 + 0.5) * 16);
        return [w, Math.max(256, Math.floor(w * draw[1] / draw[0] / 16 + 0.5) * 16)];
    }

    function imSizeNote() {
        const i = im.info;
        if (!i || !im.status) return;
        let draw = i.draw, game = i.game;
        if (i.kind === 'flag' && im.status.flag_shapes[im.shape.value]) [draw, game] = im.status.flag_shapes[im.shape.value];
        const small = smallOf(draw);
        // An event changed from a scene (image 1) is worked on at about a megapixel either way, so no Small; its
        // speeds are the full model (Best) or the 8-step LoRA (Fast, rougher: blood came out as pasted-on splashes).
        const scene = i.kind === 'event' && hasScene();
        options(im.sizeSel, scene ? [['full', `Full (${draw[0]}×${draw[1]})`]] : [['full', `Full (${draw[0]}×${draw[1]})`], ['small', `Small (${small[0]}×${small[1]}), faster`]],
            scene ? 'full' : store('im.size.' + i.kind) || 'full');
        if (im.sizeSel.value === 'small') draw = small;
        if (i.kind === 'event' && evNew()) {
            // A newer model: its own steps; Fast = its turbo LoRA, if it has one.
            const e = evInfo() || { label: im.eventModel.value, steps: '', fast_steps: 0 };
            im.speedField.style.display = e.fast_steps ? '' : 'none';
            options(im.speedSel, [['normal', `Normal (${e.steps} steps)`],
                ...(e.fast_steps ? [['fast', `Fast (${e.fast_steps} steps, Turbo LoRA)` + (e.fast_missing ? ': LoRA missing' : '')]] : [])],
                store('im.speed.' + im.eventModel.value) || 'normal');
            const es = im.status.scene_size || draw;
            im.sizeNote.textContent = (scene ? `Image 1 changed by ${e.label} at ${es[0]}×${es[1]}, saved at ${draw[0]}×${draw[1]}`
                : `Drawn by ${e.label} at ${draw[0]}×${draw[1]}, saved`) + ` for the game at ${game[0]}×${game[1]}.`
                + (e.missing?.length ? ` ComfyUI doesn't have ${e.missing.join(', ')} (restart ComfyUI if you just added them).` : '');
            return;
        }
        const qwen = ((i.kind === 'portrait' || i.kind === 'flag') && !!im.refs[1]) || usesQwen();
        const fast = im.status.fast_steps;
        // An event painted from scratch by Qwen also has Best: the full model, no LoRA (a film still instead of the
        // LoRA's glossy look; Dec 2026).
        const canvas = i.kind === 'event' && !scene && usesQwen();
        im.speedField.style.display = qwen && (fast || scene || canvas) ? '' : 'none';
        if (scene) {
            options(im.speedSel, [['normal', `Best (${im.status.scene_steps || 20} steps, about 1 min each)`], ['fast', `Fast (${im.status.steps || 8} steps, rougher)`]],
                store('im.speed.scene') || 'normal');
        } else if (canvas) {
            options(im.speedSel, [['best', `Best (full model, ${im.status.best_steps || 20} steps, about 50 s each)`], ['normal', `Normal (${im.status.steps || 8} steps)`],
                ...(fast ? [['fast', `Fast (${fast} steps)` + (im.status.fast_missing ? ': LoRA missing' : '')]] : [])],
                store('im.speed.event') || 'normal');
        } else {
            options(im.speedSel, [['normal', 'Normal (8 steps)'], ['fast', `Fast (${fast} steps)` + (im.status.fast_missing ? ': LoRA missing' : '')]],
                store('im.speed.' + i.kind) || 'normal');
        }
        if (scene) {
            const es = im.status.scene_size || draw;
            im.sizeNote.textContent = `Image 1 changed by Qwen-Image-Edit at ${es[0]}×${es[1]}` + (im.speedSel.value === 'fast' ? ' with the 8-step LoRA' : ' (full model)')
                + `, saved at ${draw[0]}×${draw[1]}, for the game at ${game[0]}×${game[1]}.`;
            return;
        }
        const by = i.kind === 'event' ? (usesQwen() ? ' by Qwen-Image' + (im.speedSel.value === 'best' ? ' (full model)' : '') : ' by Z-Image Turbo') : '';
        im.sizeNote.textContent = ((i.kind === 'portrait' || i.kind === 'flag') && im.refs[1] ? 'From image 1' + (im.refs[2] ? ' and image 2' : '') + ': drawn by Qwen-Image-Edit' : 'Drawn' + by) +
            ` at ${draw[0]}×${draw[1]}, saved for the game at ${game[0]}×${game[1]}` +
            (i.kind === 'portrait' ? ' with the background removed.' : '.');
    }
    im.shape.addEventListener('change', imSizeNote);

    async function openImTarget(key) {
        if (key !== im.target) im.artPick = null;
        im.target = key;
        for (const el of im.list.querySelectorAll('.bw-item')) el.classList.toggle('on', el.title.startsWith(key + ' '));
        try {
            const { info } = await call('/api/images/target?' + imQ({ kind: im.kind, target: key }));
            im.info = info;
            im.refs = { 1: null, 2: null, 3: null, ...(im.refsBy[`${im.kind}|${key}`] || {}) };
            imKindUi();
            loadImRefs();
            im.subject.value = info.kind === 'portrait' ? '' : (info.subject || '');
            im.prompt.value = im.prompts[im.kind + '|' + key] || '';
            im.seed.value = '';
            showImTarget();
            loadImGallery();
        } catch (e) { logTo(im.log, e.message); }
    }

    async function imPrompt(ai) {
        if (!im.target) return logTo(im.log, 'Pick a leader or event first.');
        im.aiBtn.disabled = im.quickBtn.disabled = true;
        logTo(im.log, ai ? 'The chat AI is writing the prompt…' : 'Building a quick prompt…');
        try {
            // For an event, refs counts the pictures to copy from (images 2 and 3); image 1 is the scene (scene: true).
            const job = imRefsForJob();
            const refs = im.kind === 'event' ? job.filter(r => r.slot !== 1).length : job.length;
            // What the pictures are, so the chat AI can name them ("the man from image 2" for a game portrait). Events:
            // images 2 and 3; portraits and flags: images 1 and 2.
            const about = job.filter(r => im.kind !== 'event' || r.slot !== 1)
                .map(r => ({ slot: r.slot, what: refWhat(im.refs[r.slot]), label: im.refs[r.slot].label || '' }));
            const r = await call('/api/images/prompt', { kind: im.kind, target: im.target, subject: im.subject.value, ai, refs, look: im.look.value, refs_about: about,
                scene: im.kind === 'event' && hasScene() });
            im.prompt.value = r.positive;
            im.caption = r.caption;
            im.prompts[im.kind + '|' + im.target] = r.positive;
            for (const n of r.notes || []) logTo(im.log, n);
        } catch (e) { logTo(im.log, e.message); }
        im.aiBtn.disabled = im.quickBtn.disabled = false;
    }

    async function imDraw() {
        if (!im.target) return logTo(im.log, 'Pick a leader or event first.');
        if (!im.prompt.value.trim()) await imPrompt(false);
        try {
            await call('/api/images/draw', {
                kind: im.kind, target: im.target, positive: im.prompt.value, caption: im.caption || im.info?.name || '',
                count: im.countSel.value, seed: im.seed.value.trim(), shape: im.kind === 'flag' ? im.shape.value : '',
                size: im.sizeSel.value || 'full', speed: im.speedField.style.display === 'none' ? 'normal' : (im.speedSel.value || 'normal'),
                subject: im.subject.value, refs: imRefsForJob(), model: im.kind === 'event' ? im.eventModel.value : '',
            });
            imFollow();
        } catch (e) { logTo(im.log, e.message); }
    }

    function imFollow() {
        clearInterval(im.timer);
        im.drawBtn.disabled = true;
        im.stopBtn.disabled = false;
        im.bar.style.display = '';
        im.seq = -1;
        im.timer = setInterval(async () => {
            try {
                const { job } = await call('/api/images/job');
                if (!job) return;
                im.msg.textContent = job.message || '';
                const p = job.progress;
                im.bar.firstChild.style.width = p && p.max ? `${Math.round(100 * p.value / p.max)}%` : '0%';
                if (job.preview_seq && job.preview_seq !== im.seq && !job.finished) {
                    im.seq = job.preview_seq;
                    im.preview.src = `${baseUrl}/api/images/preview?t=${job.id}-${job.preview_seq}`;
                    im.preview.style.display = '';
                }
                if (job.finished) {
                    clearInterval(im.timer);
                    im.timer = null;
                    im.drawBtn.disabled = false;
                    im.stopBtn.disabled = true;
                    im.bar.style.display = 'none';
                    im.preview.style.display = 'none';
                    if (job.error) logTo(im.log, job.error);
                    else if (job.warning) logTo(im.log, job.warning);
                    if (job.kind === im.kind && job.target === im.target) loadImGallery();
                }
            } catch { /* keep polling */ }
        }, 800);
    }

    async function loadImGallery() {
        if (!im.target) return;
        try {
            const { images } = await call('/api/images/list?' + imQ({ kind: im.kind, target: im.target }));
            if (!images.length) {
                im.gallery.replaceChildren(h('div', { class: 'bw-sub', text: 'No pictures yet. Build a prompt and press Draw.' }));
                return;
            }
            im.gallery.replaceChildren(...images.map(p => {
                const m = p.meta || {};
                const game = p.variants.includes('game')
                    ? h('img', { class: 'bw-checker', src: imFileUrl(p.name, { variant: 'game' }), title: `As the game shows it: ${m.game_width}×${m.game_height}` })
                    : null;
                return h('div', { class: 'bw-card' },
                    h('a', { href: imFileUrl(p.name), target: '_blank', title: 'Open full size' }, h('img', { class: 'full', src: imFileUrl(p.name, { thumb: '1' }), loading: 'lazy' })),
                    game ? h('div', { class: 'bw-game' }, game, h('span', { class: 'bw-sub', text: `${m.game_width}×${m.game_height}` })) : null,
                    h('div', { class: 'bw-sub', title: m.count > 1 ? 'Pictures drawn together share a seed; the same seed with How many = 1 redraws the first of them' : '', text: `${m.caption || ''} · seed ${m.seed ?? '?'}${m.count > 1 ? ` (${m.index} of ${m.count})` : ''}${m.size === 'small' ? ` · small (${m.width}×${m.height})` : ''}${m.speed === 'fast' ? ` · fast (${m.steps} steps)` : ''}${m.speed === 'best' ? ` · best (${m.steps} steps)` : ''}${m.engine && m.engine !== 'qwen' && m.engine !== 'zimage' ? ` · ${evInfo(m.engine)?.label || m.engine}` : ''}` }),
                    h('div', { class: 'bw-row' },
                        h('button', { class: 'bw-btn small primary', onclick: () => imUse(p) }, 'Put in the game'),
                        h('button', { class: 'bw-btn small', title: 'Brings back its prompt, seed and reference pictures (same seed + edited prompt = same layout, changed details)', onclick: () => imReuse(m) }, 'Use its prompt'),
                        twoRefs() || (im.kind === 'event' && usesQwen()) ? h('button', { class: 'bw-btn small',
                            title: im.kind === 'portrait' ? 'Use this picture as image 1, to keep the same face in new pictures'
                                : im.kind === 'flag' ? 'Use this picture as image 1, the flag to change (e.g. to change one thing in it)'
                                : 'Use this picture as image 1, the scene to change (e.g. to change one thing in it)',
                            onclick: () => imSetRef(1, { source: 'gallery', name: p.name, url: imFileUrl(p.name, { thumb: '1' }) }) }, 'As image 1') : null,
                        h('button', { class: 'bw-btn small', onclick: () => imDelete(p) }, 'Delete')));
            }));
        } catch (e) { logTo(im.log, e.message); }
    }

    function imReuse(m) {
        im.prompt.value = m.positive || '';
        im.seed.value = m.seed ?? '';
        if (m.shape) im.shape.value = m.shape;
        store('im.size.' + im.kind, m.size || 'full');      // pictures from before the size choice are full size
        // A scene (image 1) keeps its speed apart from events painted from scratch, as the Speed box does.
        if (m.engine === 'qwen') store('im.speed.' + (im.kind === 'event' && (m.refs || []).some(r => r.slot === 1) ? 'scene' : im.kind), m.speed || 'normal');
        else if (m.engine && m.engine !== 'zimage') store('im.speed.' + m.engine, m.speed || 'normal');
        if (im.kind === 'portrait' || im.kind === 'flag' || im.kind === 'event') {
            const url = r => r.source === 'upload' ? refUrl(r.name) : r.source === 'gallery' ? imFileUrl(r.name, { thumb: '1' })
                : r.source === 'art' ? artUrl(r.name) : artUrl(im.info?.current || '');
            if (im.kind === 'event' && m.engine) { im.eventModel.value = m.engine; store('im.eventModel', m.engine); }
            im.refs = { 1: null, 2: null, 3: null };
            for (const r of m.refs || []) im.refs[r.slot] = { source: r.source, name: r.name, url: url(r), ...(r.crop ? { crop: r.crop } : {}) };
            im.refsBy[refsKey()] = { ...im.refs };
            imRenderRefs();
            imKindUi();
        }
        imSizeNote();
    }

    async function imUse(p) {
        const i = im.info;
        const where = 'Assets/Resources/' + i.target_file;
        const replacing = i.current && i.current === i.target_file ? ` It replaces the picture there now (backed up first).` : '';
        const what = { portrait: 'portrait', flag: 'flag', event: 'event picture' }[i.kind];
        if (!confirm(`Put this ${what} in the game?\n\nIt is saved as ${where} and ${i.name}’s ${what} is set to it.${replacing}\nThe asset is backed up to WriterDrafts/.history first.`)) return;
        try {
            logTo(im.log, `Putting it in the game (${where})…`);
            const r = await call('/api/images/use', { kind: im.kind, target: im.target, name: p.name, background: im.kind === 'portrait' && !im.transparent.checked });
            logTo(im.log, `Saved ${r.file} (${r.size[0]}×${r.size[1]})${r.replaced ? ', replacing the old one' : ''}; ${r.asset_changed ? `${r.asset} now uses it (${r.field})` : `${r.asset} already used that file`}. ${r.unity}`);
            await openImTarget(im.target);
            loadImTargets();
        } catch (e) { logTo(im.log, e.message); }
    }

    async function imDelete(p) {
        if (!confirm('Move this picture to the .trash folder?')) return;
        try {
            await call('/api/images/delete', { kind: im.kind, target: im.target, name: p.name });
            loadImGallery();
        } catch (e) { logTo(im.log, e.message); }
    }

    async function imChat() {
        const loading = im.chatBtn.textContent.startsWith('Load');
        if (!loading && !confirm('Unload the chat model?\n\nKoboldCpp stops, so ComfyUI gets the whole GPU. SillyTavern, the writers’ Generate and Write prompt with AI won’t work until you press Load chat model.')) return;
        im.chatBtn.disabled = true;
        im.chatWait = true;
        im.chatBtn.textContent = loading ? 'Loading…' : 'Unloading…';
        try {
            const r = await call(loading ? '/api/images/load-chat' : '/api/images/unload-chat', {});
            logTo(im.log, r.message);
            if (loading) {
                // wait for KoboldCpp to answer (about 1-2 minutes), then say so
                for (let t = 0; t < 60; t++) {
                    await new Promise(res => setTimeout(res, 3000));
                    const st = await call('/api/images/status').catch(() => null);
                    if (st?.chat?.up) { logTo(im.log, 'The chat model is loaded.'); break; }
                    if (t === 59) logTo(im.log, 'The chat model hasn’t answered after 3 minutes: look at the minimized KoboldCpp window.');
                }
            }
        } catch (e) { logTo(im.log, e.message); }
        im.chatWait = false;
        im.chatBtn.disabled = false;
        imStatus();
    }

    async function imAction(path) {
        try {
            const r = await call(path, {});
            logTo(im.log, r.message);
            setTimeout(imStatus, 2500);
        } catch (e) { logTo(im.log, e.message); }
    }

    async function imStatus() {
        try {
            const st = await call('/api/images/status');
            im.status = st;
            imModelOptions();
            const c = st.comfy;
            im.comfy.textContent = c.stuck ? 'ComfyUI is open but not answering. If it isn\'t busy drawing, find its window ("ComfyUI (close to stop)" on the taskbar), click into it and press Esc.'
                : !c.up ? `ComfyUI is not running (${c.url}).`
                : st.missing.length ? `ComfyUI is missing ${st.missing.join(', ')}.`
                : `ComfyUI ${c.version} · ${st.model}` + (c.vram_total ? ` · ${(c.vram_free / 2 ** 30).toFixed(1)} of ${(c.vram_total / 2 ** 30).toFixed(0)} GB GPU free` : '');
            im.startComfy.style.display = c.up || c.stuck ? 'none' : '';
            im.freeGpu.style.display = c.up ? '' : 'none';
            const chat = st.chat || {};
            if (!im.chatWait) {
                im.chatBtn.style.display = chat.up || chat.can_load ? '' : 'none';
                im.chatBtn.textContent = chat.up ? 'Unload chat model' : 'Load chat model';
                im.chatBtn.title = chat.up ? 'Stops KoboldCpp so ComfyUI has the whole GPU (faster Qwen pictures). SillyTavern and the writers need it loaded again.'
                    : `Starts KoboldCpp again with ${chat.model || 'the model'}, as it was (ComfyUI frees the GPU first)`;
            }
            if (st.busy && !im.timer) imFollow();
            if (im.info) showImTarget();
            else imRenderRefs();
        } catch (e) { im.comfy.textContent = e.message; }
    }

    const IM_HINTS = {
        portrait: 'Optional: how the person looks (age, face, hair, moustache, uniform or suit, expression). The image model doesn’t know who anyone is by name; Write prompt with AI describes real people from what the chat model knows.',
        flag: 'How the picture is divided and in which colours, then the emblem, e.g. "The top third is white, the middle third blue, the bottom third red; a golden eagle in the centre." Avoid the word "flag": it makes the model draw cloth on a pole (Quick prompt swaps it for "design"). Or leave it empty and press Write prompt with AI.',
        event: 'The moment to show, main action first in strong words: "civilians sprinting away in terror", "a man waving a huge red flag", "soldiers torching a farmhouse". The image model follows the first words best and drops what is vague or late. Describe people by role and uniform, not by name.',
        event_scene: 'Only what to change in image 1, as a camera would see it, pointing at people by where they are, e.g. "the man in the back seat of the open car: head knocked back, eyes shut, blood running down his face onto his collar and the seat; the woman beside him screams". Everything else in image 1 is kept. Words like gore, splatter, explosion, blurry or mist come out as comic effects or pink fog: Write prompt with AI rewrites them. Leave it empty for a sharp redraw of image 1 as it is. Names mean nothing to the image model.',
        flag_ref: 'Only what to change in image 1, with colours, size and position, e.g. "put a golden eagle in the centre", "make the middle band black" or "put the emblem from image 2 in the top left corner". Everything else in image 1 is kept. Leave it empty to redraw image 1 as it is.',
        portrait_ref: 'Only what to change, e.g. "Change only his clothes to the uniform from image 2" or "give him round glasses". Image 1 decides the face, age, hair and expression unless you ask to change them; a change is drawn on a sharp redraw of image 1 (two passes). Leave it empty for a sharp colour photograph of image 1 as it is. Write prompt with AI changes only what you ask for here (say "clothes that fit his role" to have it pick them).',
    };
    function imKindUi() {
        im.superRow.style.display = im.kind === 'event' ? '' : 'none';
        im.whoRow.style.display = im.kind === 'portrait' ? '' : 'none';
        im.prioField.style.display = im.kind === 'portrait' ? '' : 'none';
        im.shapeField.style.display = im.kind === 'flag' ? '' : 'none';
        im.transparentRow.style.display = im.kind === 'portrait' ? '' : 'none';
        im.refsBlock.style.display = twoRefs() || usesQwen() ? '' : 'none';
        im.eventRow.style.display = im.kind === 'event' ? '' : 'none';
        im.subject.placeholder = im.kind === 'portrait' && im.refs[1] ? IM_HINTS.portrait_ref
            : im.kind === 'flag' && im.refs[1] ? IM_HINTS.flag_ref
            : im.kind === 'event' && hasScene() ? IM_HINTS.event_scene : IM_HINTS[im.kind];
    }

    function initImages() {
        imRenderRefs();
        options(im.country, [h('option', { value: '', text: 'All countries' }), ...countryItems(true)], store('im.country') || '');
        for (const [key, b] of Object.entries(im.kindBtns)) b.classList.toggle('on', key === im.kind);
        imKindUi();
    }

    // =============================== EVENT AUDIT (Dec 2026) =================================
    const audit = EA && !hosted ? EA.createAudit({ h, call, store, editEvent: id => editItems([id], 'events'), madeOf: id => madeOf('events', id), madeBadge, madeTick }) : null;

    // =============================== tabs and start-up =====================================
    const sides = { scenes: sceneSide, paths: pathsSide, events: eventsSide, audit: audit?.side, countries: countriesSide, characters: charsSide, images: imagesSide, export: exportSide, help: h('div', { class: 'bw-sub', text: 'The workflow, the draft format and where files go.' }) };
    const works = { scenes: sceneWork, paths: contentWork, events: contentWork, audit: audit?.work, countries: countriesWork, characters: charsWork, images: imagesWork, export: exportWork, help: helpWork };
    function switchTab(id) {
        if (!tabBtns[id]) id = id === 'decisions' ? 'paths' : 'scenes';    // a tab that's gone (remembered from before), or not hosted
        state.tab = id;
        store('tab', id);
        for (const [k, b] of Object.entries(tabBtns)) b.classList.toggle('on', k === id);
        side.replaceChildren(sides[id]);
        work.replaceChildren(works[id]);
        work.classList.toggle('ea-on', id === 'audit');
        if (id === 'audit') audit.show();
        if (id === 'export') fillExport();
        if (id === 'paths') refreshTree();
        if (id === 'characters') { charsWork.replaceChildren(chr.work, chr.log); loadCharacters(); }   // back from the Countries tab
        if (id === 'countries') { if (co.view === 'character') mountCharEditor(); loadCountries(); }
        if (id === 'images') {
            if (!im.loaded) { im.loaded = true; loadImTargets(); }
            imStatus();
        }
    }

    async function refreshCatalog() {
        try {
            state.catalog = await call('/api/catalog');
            const keepTitle = state.scene.title;
            fillSceneFiles();
            if (keepTitle) fillSceneNodes();
        } catch { /* keep the old one */ }
    }

    async function pollStatus() {
        try {
            const st = await call('/api/status');
            state.status = st;
            const k = st.kobold;
            pillDot.className = 'bw-dot ' + (k.up ? 'up' : 'down');
            pillText.textContent = k.up ? `${k.model} \u00b7 ${k.ctx} ctx` : 'KoboldCpp not running (start "Start Writing AI (Artemis).bat")';
            pill.title = k.up ? `KoboldCpp at ${k.url}` : (k.error || '');
            sc.thinkRow.style.display = k.up && k.thinks ? '' : 'none';
            setStyles(st.scene_modes || []);
            if (state.tab === 'images') imStatus();
        } catch { pillDot.className = 'bw-dot down'; pillText.textContent = 'helper not reachable'; }
    }

    async function resumeIfBusy() {
        if (!state.status?.busy) return;
        const job = state.status.job;
        // A scene's plan and a voice sheet have no draft to stream into; new wording (rewrite) is only shown when it is done.
        const drafts = ['paths', 'events', 'decisions'].includes(job.kind);
        const target = job.kind === 'scene' ? { editor: sc.editor, log: sc.log, tab: 'scenes' } : ['plan', 'voice', 'scene_event', 'scene_build'].includes(job.kind) ? { editor: null, log: sc.log, tab: 'scenes' }
            : job.kind === 'export' ? { editor: null, log: ex.log, tab: 'export' } : { editor: drafts ? ct.editor : null, log: ct.log, tab: drafts ? job.kind : ['paths', 'events'].includes(state.tab) ? state.tab : 'paths' };
        switchTab(target.tab);
        setRunning(true);
        logTo(target.log, `A ${job.kind} job is running (started before this page was opened); following it…`);
        // A scene's text only goes into the editor while that scene is open (and was all along).
        const title = job.kind === 'scene' ? String(job.label || '').replace(/^scene\s+/, '') : '';
        let since = 0, s = null, busy = false, full = '', missed = 0;
        const c = drafts && !contentDirty() ? startWriting() : null;
        const planKept = job.kind === 'plan' ? store(`plan.scene.${String(job.label || '').replace(/^plan\s+/, '')}`) : null;
        if (c) ct.editor.value = '';
        const timer = setInterval(async () => {
            if (busy) return;
            busy = true;
            try {
                let j = await call(`/api/job?since=${since}`).then(r => { missed = 0; return r.job; }, () => ++missed < 10 ? null : false);
                if (j === null && missed) return;           // not reachable just now
                if (!j || j.id !== job.id) j = { running: false, text: '', text_len: since, result: { type: 'error', message: 'the helper was restarted' } };
                if (title && !s && state.scene.title === title) s = state.scene;
                const here = title ? s && state.scene === s : c && state.content === c;
                full = since && since <= j.text_len ? full + j.text : j.text;
                if (target.editor && j.text && here) {
                    if (s) s.streaming = true;
                    target.editor.value = full;
                }
                since = j.text_len;
                if (!j.running) {
                    clearInterval(timer);
                    setRunning(false);
                    const r = j.result || {};
                    if (s) {
                        s.streaming = false;
                        if (r.type !== 'done' && here && full && s.age) { s.base = j.prompt?.scene_base || s.base; drawAge(); }
                    }
                    if (c && r.type === 'done' && r.text) await contentWritten(c, r);
                    else if (c) stopWriting(c, !!full);
                    if (c) { markUnsaved(); if (c.back) setView('form', { remember: false }); else refreshForm(); }
                    if (job.kind === 'rewrite' && r.type === 'done' && state.content.name === r.draft && !contentDirty()) await openDraft(r.draft, { force: true });
                    if (job.kind === 'plan' && r.type === 'done' && r.plan) {
                        if (planArrived(r.title, r.plan, planKept)) logTo(sc.log, `Plan for ${r.title} written. Change what you like, then Generate.`);
                    }
                    if (r.type === 'done' && title && state.scene.title === title && (here || !sceneDirty())) await openScene(title, { force: true });
                    if (job.kind === 'scene_event' && r.saved_to && r.title && state.scene.title === r.title && !sceneDirty()) await openScene(r.title, { force: true });
                    logTo(target.log, r.type === 'done' ? (r.saved_to ? `Finished: ${r.saved_to}` : 'Finished.') : `Finished (${r.type}${r.message ? ': ' + r.message : ''})`);
                    if (!c) refreshDrafts();
                    refreshCatalog();
                }
            } catch { /* keep polling */ } finally { busy = false; }
        }, 1000);
    }

    document.addEventListener('keydown', e => {
        if (state.tab === 'audit' && audit) audit.key(e);
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
            e.preventDefault();
            if (state.tab === 'scenes') saveScene();
            else if (['paths', 'events'].includes(state.tab)) saveDraft();
            else if (state.tab === 'characters' && (chr.isNew || charDirty())) saveCharacter();
            else if (state.tab === 'countries') {
                if (co.view === 'character' && (chr.isNew || charDirty())) saveCharacter();
                else if (co.view === 'unified' && (co.uniNew || uniDirty())) saveUnified();
                else if (co.view === 'country' && coDirty()) saveCountry();
            }
        }
    });
    window.addEventListener('beforeunload', e => {
        keepNow('scene');
        keepNow('content');
        if (sceneDirty() || contentDirty() || charDirty() || coDirty() || uniDirty()) { e.preventDefault(); e.returnValue = ''; }
    });

    async function init() {
        root.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:24px', text: 'Reading the project (the first time after a restart can take a minute)…' }));
        try {
            await call('/api/status');
        } catch {
            root.replaceChildren(offline);
            return;
        }
        root.replaceChildren(shell);
        if (!hosted) await pollStatus();
        try {
            [state.catalog] = await Promise.all([call('/api/catalog'), loadMade()]);
        } catch (e) {
            root.replaceChildren(h('div', { class: 'bw-offline' }, h('strong', { text: 'Could not read the project' }), h('div', { class: 'bw-sub', text: e.message })));
            return;
        }
        fillSceneCountries();
        options(pa.country, countryItems(false), store('pa.country') || 'TR');
        options(ev.country, countryItems(true), store('ev.country') || 'TR');
        fillLeaders();
        fillCountryLists(ev);
        if (!hosted) initImages();
        await refreshDrafts(store('ct.draft') || '');
        setView(ct.view, { remember: false });
        if (store('ct.draft') && state.drafts.some(d => d.name === store('ct.draft'))) await openDraft(store('ct.draft'), { force: true });
        else keptNew();
        switchTab(state.tab);
        const t = store('sc.title');
        if (t) openScene(t, { force: true });
        if (hosted) return;
        setInterval(pollStatus, 15000);
        resumeIfBusy();
    }
    init();
}
