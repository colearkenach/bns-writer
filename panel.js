// B&S Writer page (http://127.0.0.1:5057/, or through SillyTavern at /api/plugins/bns-writer/).
// All the work happens in the local helper (server.py); this file is only the interface.

export const VERSION = '1.0.0';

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
    const TABS = [['scenes', 'Scenes'], ['paths', 'Paths'], ['events', 'Events'], ['countries', 'Countries'], ['characters', 'Characters'], ['images', 'Images'], ['export', 'Export'], ['help', 'Help']].filter(([id]) => !hosted || !['images', 'export'].includes(id));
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

    // ---- shared widgets ---------------------------------------------------------------------
    function problemList(box, problems, editor) {
        box.replaceChildren();
        if (box === sc.problems) { sc.lastProblems = problems || []; renderScenePreview(); }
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
                h('span', {}, p.block ? h('b', { text: p.block + ': ' }) : null, p.message)));
        }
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
        const pool = () => { const on = boxes.find(b => b.cb.checked); return on ? items.filter(on.o.test) : items; };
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
                h('img', { src: artUrl(it.value), loading: 'lazy', alt: '' }), h('span', { text: it.text })))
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
            filter, list,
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

    // =============================== SCENES ================================================
    const sc = {};
    sc.country = h('select', { onchange: () => { store('sc.country', sc.country.value); fillSceneFiles(); } });
    sc.file = h('select', { onchange: () => { store('sc.file', sc.file.value); fillSceneNodes(); } });
    sc.onlyNotes = h('input', { type: 'checkbox', onchange: () => fillSceneNodes() });
    sc.onlyNotes.checked = store('sc.onlyNotes') === '1';
    sc.onlyNotes.addEventListener('change', () => store('sc.onlyNotes', sc.onlyNotes.checked ? '1' : '0'));
    sc.list = h('div', { class: 'bw-list' });
    sc.info = h('div', { class: 'bw-info', text: 'Pick a scene.' });
    sc.brief = h('textarea', { rows: 5, placeholder: 'Optional: what to emphasise, the mood, who else is in the room, how it should land. Ask for new options here too ("add an extreme option", "add a middle way to question 2"). The node, the path, the country\u2019s design note and its stats are sent automatically.' });
    sc.lines = h('select', {}, [['20-35', 'Short (20-35 lines)'], ['30-50', 'Medium (30-50 lines)'], ['50-80', 'Long (50-80 lines)']].map(([v, t]) => h('option', { value: v, text: t })));
    sc.lines.value = store('sc.lines') || '30-50';
    sc.lines.addEventListener('change', () => store('sc.lines', sc.lines.value));
    sc.temp = tempInput('sc.temp');
    sc.allowNew = h('input', { type: 'checkbox', onchange: () => store('sc.allowNew', sc.allowNew.checked ? '1' : '0') });
    sc.allowNew.checked = store('sc.allowNew') === '1';
    sc.branches = h('select', { title: 'After each option, the others react to that choice: push back, argue, approve, press for more' },
        [['full', 'Full (6-12 lines, with push-back)'], ['long', 'Long (10-18 lines)'], ['short', 'Short (1-3 lines, faster)']].map(([v, t]) => h('option', { value: v, text: t })));
    sc.branches.value = store('sc.branches') || 'full';
    sc.branches.addEventListener('change', () => store('sc.branches', sc.branches.value));
    sc.g = genControls(() => generateScene(), () => previewPrompt({ kind: 'scene', title: state.scene.title, brief: sc.brief.value, lines: sc.lines.value, allow_new: sc.allowNew.checked, branches: sc.branches.value }));
    allGen.push(sc.g);
    const sceneSide = hosted ? h('div', { class: 'bw-col' },
        field('Country', sc.country), field('File', sc.file),
        h('label', { class: 'bw-row bw-sub' }, sc.onlyNotes, 'Only scenes that are still developer notes'),
        sc.list, sc.info) : h('div', { class: 'bw-col' },
        field('Country', sc.country), field('File', sc.file),
        h('label', { class: 'bw-row bw-sub' }, sc.onlyNotes, 'Only scenes that are still developer notes'),
        sc.list, sc.info, field('Brief', sc.brief),
        h('div', { class: 'bw-row' }, h('div', { class: 'grow' }, field('Length', sc.lines)), h('div', { style: 'width:90px' }, field('Temp.', sc.temp))),
        field('What follows each option', sc.branches),
        h('label', { class: 'bw-row bw-sub', title: 'Existing options always keep their flags and counters. New options are planned from your brief first (text, a flag of their own, counters on the scene’s scale), then written into the scene after the existing ones, with their own aftermath. A brief that plainly asks for an option ("add an extreme option") does this even when unticked; tick it when your wording is less direct.' },
            sc.allowNew, 'Add the new options my brief asks for (each with its own flag and counters)'),
        sc.g.row);

    sc.title = h('div', { class: 'bw-sub', text: '' });
    sc.viewDraft = h('button', { class: 'on', onclick: () => setSceneView('draft') }, 'Draft');
    sc.viewOrig = h('button', { onclick: () => setSceneView('original') }, 'Project');
    sc.editor = h('textarea', { class: 'bw-editor wrap', spellcheck: 'false', placeholder: hosted ? 'Press "Start from the project\u2019s version" to write this scene.' : 'Generate a draft, or press "Start from the project\u2019s version" to edit by hand.' });
    sc.problems = h('div', { class: 'bw-problems' });
    sc.log = h('div', { class: 'bw-log' });
    sc.save = h('button', { class: 'bw-btn', onclick: () => saveScene() }, 'Save draft');
    sc.check = h('button', { class: 'bw-btn', onclick: () => checkScene() }, 'Check');
    sc.apply = hosted
        ? h('button', { class: 'bw-btn primary', onclick: () => applyScene(), title: 'Writes this node into its .yarn file on your branch on GitHub (Cole takes it into the game when he merges your work).' }, 'Save into the game')
        : h('button', { class: 'bw-btn primary', onclick: () => applyScene(), title: 'Writes this node into its .yarn file in the project (backed up first). If Unity is open, it imports it straight away and reports Yarn errors.' }, 'Publish to Unity');
    sc.copy = h('button', { class: 'bw-btn', onclick: () => { setSceneView('draft'); sc.editor.value = state.scene.original; checkScene(); } }, 'Start from the project\u2019s version');
    // Preview (Dec 2026): the scene as it plays (portraits, who speaks, options, what each option does) instead of the
    // Yarn text, like the Divinity Syndrome Yarn Writer's. It shows whichever text Draft / Project shows.
    sc.mode = store('sc.mode') === 'preview' ? 'preview' : 'edit';
    sc.modeEdit = h('button', { class: sc.mode === 'edit' ? 'on' : '', onclick: () => setSceneMode('edit'), title: 'The scene as Yarn text' }, 'Edit');
    sc.modePreview = h('button', { class: sc.mode === 'preview' ? 'on' : '', onclick: () => setSceneMode('preview'), title: 'The scene as it plays: double-click a line to edit it' }, 'Preview');
    sc.preview = h('div', { class: 'bw-scpv', style: sc.mode === 'preview' ? '' : 'display:none' });
    if (sc.mode === 'preview') sc.editor.style.display = 'none';
    sc.lastProblems = [];
    const sceneWork = h('div', { class: 'bw-col', style: 'display:flex;flex-direction:column;gap:10px;flex:1;min-height:0' },
        h('div', { class: 'bw-toolbar' }, h('div', { class: 'bw-seg' }, sc.viewDraft, sc.viewOrig), h('div', { class: 'bw-seg' }, sc.modeEdit, sc.modePreview), sc.copy, h('span', { class: 'sep' }),
            sc.check, sc.save, sc.apply, hosted ? null : h('button', { class: 'bw-btn', onclick: () => call('/api/open-folder', { which: 'scenes' }) }, 'Open folder')),
        sc.title, sc.editor, sc.preview, sc.problems, sc.log);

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
            const item = h('div', { class: 'bw-item' + (n.title === state.scene.title ? ' on' : ''), onclick: () => openScene(n.title) },
                h('span', { class: 'id', text: n.title }), h('span', { class: 'nm grow', text: n.name }),
                n.draft ? h('span', { class: 'bw-badge draft', text: 'draft' }) : null,
                h('span', { class: `bw-badge ${n.state}`, text: n.state === 'notes' ? 'dev notes' : n.state }));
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
        renderScenePreview();
    }

    function setSceneMode(m, { remember = true } = {}) {
        sc.mode = m;
        if (remember) store('sc.mode', m);
        sc.modeEdit.classList.toggle('on', m === 'edit');
        sc.modePreview.classList.toggle('on', m === 'preview');
        sc.editor.style.display = m === 'edit' ? '' : 'none';
        sc.preview.style.display = m === 'preview' ? '' : 'none';
        renderScenePreview();
    }

    // Asset name (lower case) -> {name, icon}: who a <<show_portrait left AF_Shah>> puts on the stage. From the
    // Character Editor's list, read once (the first preview starts it and draws again when it arrives).
    function scenePeople() {
        if (!chr.loaded) {
            if (!sc.peopleAsked) {
                sc.peopleAsked = true;
                loadCharacters().then(() => { if (chr.loaded) renderScenePreview(); });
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
        const who = asset => people.get(String(asset).toLowerCase()) || { name: asset, asset, icon: '' };
        const face = (p, cls) => p.icon ? h('img', { class: 'bw-pv-face ' + (cls || ''), src: artUrl(p.icon), loading: 'lazy', alt: '', onerror: e => { e.target.style.display = 'none'; } }) : null;
        // A speaker on the stage: "Richard Nixon:", "Nixon:" or "Richard:" for US_Nixon (Richard Nixon).
        const onStage = speaker => {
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
                    const p = onStage(m[1]);
                    el = h('div', { class: 'bw-pv-say' }, p ? face(p, 'tiny') : null,
                        h('div', {}, h('div', { class: 'bw-pv-name', text: m[1].trim() }), h('div', { text: m[2] })));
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
    function sceneDirty() { return state.scene.title && sceneText() !== state.scene.saved; }

    async function openScene(title, { force = false } = {}) {
        if (!force && title !== state.scene.title && sceneDirty() && !confirm('The open scene draft has unsaved changes. Discard them?')) return;
        try {
            const d = await call(`/api/node?title=${encodeURIComponent(title)}`);
            state.scene = { title, original: d.original, saved: d.draft || '', view: 'draft', draftBuffer: undefined, file: d.file };
            sc.viewDraft.classList.add('on'); sc.viewOrig.classList.remove('on');
            sc.editor.readOnly = false;
            sc.editor.value = d.draft || '';
            sc.title.textContent = `${title} \u2014 Dialogue/${d.file}` + (d.draft ? ' (draft saved)' : ' (no draft yet: Generate, or start from the project\u2019s version)');
            const p = d.path;
            sc.info.replaceChildren(p ? h('div', {}, h('b', { text: p.name }), ` \u00b7 ${p.date}`, h('div', { class: 'bw-sub', text: p.description }),
                p.notes ? h('div', { class: 'bw-sub', style: 'margin-top:4px', text: 'Design note: ' + p.notes }) : null)
                : h('div', { class: 'bw-sub', text: 'Not a path scene (an intro or event scene).' }));
            problemList(sc.problems, d.problems, sc.editor);
            if (!d.draft) setSceneView('original'), setSceneView('draft');
            store('sc.title', title);
            fillSceneNodes();
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
    }

    async function saveScene() {
        if (!state.scene.title) return;
        const text = sceneText();
        try {
            const r = await call('/api/save', { kind: 'scene', title: state.scene.title, text });
            state.scene.saved = text;
            problemList(sc.problems, r.problems, sc.editor);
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
    async function applyScene(force = false) {
        if (!state.scene.title) return;
        const text = sceneText();
        if (!text.trim()) return logTo(sc.log, 'Nothing to publish: the draft is empty.');
        if (!force && !confirm(hosted ? `Save ${state.scene.title} into Dialogue/${state.scene.file} on your branch?`
            : `Publish: replace ${state.scene.title} in Dialogue/${state.scene.file} with this draft? The current file is backed up to WriterDrafts/.history first.`)) return;
        try {
            const r = await call('/api/apply-scene', { title: state.scene.title, text, force });
            problemList(sc.problems, r.problems, sc.editor);
            if (!r.applied) {
                logTo(sc.log, r.message);
                if (confirm(r.message + '\n\nPublish anyway?')) return applyScene(true);
                return;
            }
            state.scene.saved = text;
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
            const d = await call(`/api/node?title=${encodeURIComponent(state.scene.title)}`);
            state.scene.original = d.original;
            refreshCatalog();
        } catch (e) { logTo(sc.log, 'Error: ' + e.message); }
    }

    async function generateScene() {
        if (!state.scene.title) return logTo(sc.log, 'Pick a scene first.');
        if (sceneDirty() && !confirm('Generating replaces the unsaved draft in the editor. Continue?')) return;
        setSceneView('draft');
        sc.editor.value = '';
        sc.log.textContent = '';
        const back = sc.mode === 'preview';
        if (back) setSceneMode('edit', { remember: false });       // the text as it streams in
        await runGeneration({ kind: 'scene', title: state.scene.title, brief: sc.brief.value, lines: sc.lines.value, temperature: parseFloat(sc.temp.value), allow_new: sc.allowNew.checked, branches: sc.branches.value },
            sc.editor, sc.log, async res => {
                state.scene.saved = res.text;
                problemList(sc.problems, res.problems, sc.editor);
                refreshCatalog();
            });
        if (back) setSceneMode('preview', { remember: false });
    }

    // =============================== CONTENT (paths / events / decisions) ====================
    const ct = {};
    ct.draftSel = h('select', { onchange: () => openDraft(ct.draftSel.value) });
    ct.editor = h('textarea', { class: 'bw-editor wrap', spellcheck: 'false', placeholder: hosted ? 'Write paths and events here (press New for a fresh draft). Each item starts with ## PATH id or ## EVENT id (see Help).' : 'Generated paths and events appear here as a draft you can edit. Each item starts with ## PATH id or ## EVENT id (see Help).' });
    ct.problems = h('div', { class: 'bw-problems' });
    ct.log = h('div', { class: 'bw-log' });
    ct.include = h('input', { type: 'checkbox', onchange: () => setExportFlag() });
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
        ct.editor, ct.formBox, ct.problems, ct.log);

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
    function contentDirty() { return ct.editor.value !== state.content.saved; }
    async function openDraft(name, { force = false, keepForm = false, select = null } = {}) {
        if (!force && contentDirty() && !confirm('The open draft has unsaved changes. Discard them?')) {
            ct.draftSel.value = state.content.name || '';
            return;
        }
        if (!name) {
            state.content = { name: null, saved: '' }; ct.editor.value = ''; ct.problems.replaceChildren(); ct.include.checked = true;
            ct.cur = null; ct.lastProblems = []; markUnsaved(); await refreshForm();
            return;
        }
        try {
            const d = await call(`/api/draft?name=${encodeURIComponent(name)}`);
            state.content = { name: d.name, saved: d.text };
            ct.editor.value = d.text;
            ct.draftSel.value = d.name;
            ct.include.checked = !d.text.includes('// export: no');
            ct.lastProblems = d.problems || [];
            problemList(ct.problems, d.problems, ct.editor);
            store('ct.draft', d.name);
            markUnsaved();
            if (!keepForm) { ct.cur = null; await refreshForm(select); }
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    function newDraft() {
        if (contentDirty() && !confirm('The open draft has unsaved changes. Discard them?')) return;
        state.content = { name: null, saved: '' };
        ct.editor.value = '';
        ct.draftSel.value = '';
        ct.problems.replaceChildren();
        ct.cur = null; ct.lastProblems = [];
        markUnsaved();
        refreshForm();
    }
    async function saveDraft() {
        let name = state.content.name;
        if (!name) {
            name = prompt('Name for the new draft (saved in WriterDrafts/Content):', 'My draft');
            if (!name) return;
        }
        try {
            const text = ct.editor.value;
            const r = await call('/api/save', { kind: 'content', name, text });
            state.content = { name: r.name, saved: text };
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
        if (!state.content.name) return;
        const nn = prompt('New name:', state.content.name.replace(/\.txt$/, ''));
        if (!nn) return;
        try {
            const r = await call('/api/draft/rename', { old: state.content.name, new: nn });
            state.content.name = r.name;
            await refreshDrafts(r.name);
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }
    async function removeDraft() {
        if (!state.content.name) return;
        if (!confirm(hosted ? `Remove ${state.content.name} from the drafts on your branch? (GitHub keeps every earlier version in the branch\u2019s history.)`
            : `Move ${state.content.name} out of the drafts (into WriterDrafts/.history)? It won't be exported any more.`)) return;
        try {
            const r = await call('/api/draft/delete', { name: state.content.name });
            logTo(ct.log, hosted ? `Removed ${state.content.name || 'the draft'} from your branch.` : `Moved to ${r.moved_to}`);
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
        if (contentDirty()) await saveDraft();
        try {
            await call('/api/draft/export-flag', { name: state.content.name, export: ct.include.checked });
            await openDraft(state.content.name, { force: true });
            await refreshDrafts();
        } catch (e) { logTo(ct.log, 'Error: ' + e.message); }
    }

    async function generateContent(job) {
        if (contentDirty() && !confirm('The open draft has unsaved changes. Generating opens a new draft. Discard the changes?')) return;
        ct.editor.value = '';
        ct.log.textContent = '';
        ct.problems.replaceChildren();
        const back = ct.view === 'form';
        if (back) setView('text', { remember: false });       // the text as it streams in
        ct.cur = null;
        await runGeneration(job, ct.editor, ct.log, async res => {
            state.content = { name: res.draft, saved: res.text };
            ct.lastProblems = res.problems || [];
            problemList(ct.problems, res.problems, ct.editor);
            await refreshDrafts(res.draft);
            refreshTree();
        });
        markUnsaved();
        if (back) setView('form', { remember: false });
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
        field('Country', pa.country), field('Leader', pa.leader),
        h('div', { class: 'bw-field' }, h('div', { class: 'bw-row' }, h('div', { class: 'bw-label grow', text: 'Tree (drafts in gold; click a path to edit it)' }), pa.editTree), pa.tree),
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
            grid.append(h('div', { class: 'bw-node' + (p.draft ? ' draft' : ''), style: `left:${x}px;top:${y}px`, title: `${p.id} (${p.x}, ${p.y}) ${p.date}${p.draft ? '\nin draft ' + p.draft : ''}`,
                onclick: () => p.draft ? openDraftAt(p.draft, p.id) : openItem(p.id) },
                h('div', { text: p.name || p.id }), h('div', { class: 'd', text: `${p.x},${p.y} \u00b7 ${p.date}` })));
        }
        pa.tree.append(grid);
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
        const back = ct.view === 'form';
        if (back) setView('text', { remember: false });
        const keep = ct.cur && !ct.cur.virtual ? ct.cur.id : null;
        ct.cur = null;
        await runGeneration({ kind: 'rewrite', draft: state.content.name, brief: side.brief.value, temperature: parseFloat(side.temp.value) },
            ct.editor, ct.log, async res => {
                state.content = { name: res.draft, saved: res.text };
                ct.lastProblems = res.problems || [];
                problemList(ct.problems, res.problems, ct.editor);
                await refreshDrafts(res.draft);
            });
        markUnsaved();
        if (back) { setView('form', { remember: false }); if (keep) refreshForm(keep); }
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

    function markUnsaved() { ct.unsaved.textContent = contentDirty() ? '● unsaved changes' : ''; }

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
        if (!b) return;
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
        if (!b || !confirm(`Take ${b.id} out of ${state.content.name || 'this draft'}? (Save to keep that; ${b.edit ? 'the game’s own item stays as it is' : 'nothing is exported for it'}.)`)) return;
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
            ct.where, ct.headNote);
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
            m.edit ? h('div', { class: 'bw-sub', text: 'Its scene is edited in the Scenes tab.' })
                : details('Scene (Yarn)', !!(m.scene && m.scene.trim()), bindArea(m, 'scene', { rows: 12, class: 'mono', spellcheck: 'false', placeholder: 'The scene that opens when the path is done. Empty: the export writes a developer-note scene.' })),
        ];
    }

    // ---- Events side
    const ev = {};
    ev.country = h('select', { onchange: () => { store('ev.country', ev.country.value); fillCountryLists(ev); } });
    ev.list = h('div', { class: 'bw-list', style: 'max-height:26vh' });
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
        field('Country', ev.country),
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
            const items = side === ev ? r.events : r.decisions;
            side.list.replaceChildren(...(items.length ? items.map(it => h('div', { class: 'bw-item', onclick: () => side === ev ? openItem(it.id) : showItem(it.id) },
                h('span', { class: 'id', text: it.id }), h('span', { class: 'nm grow', text: it.title }),
                it.date ? h('span', { class: 'bw-badge', text: it.date }) : null, it.super ? h('span', { class: 'bw-badge', text: 'super' }) : null))
                : [h('div', { class: 'bw-sub', style: 'padding:6px', text: 'None yet.' })]));
        } catch (e) { side.list.replaceChildren(h('div', { class: 'bw-sub', text: e.message })); }
    }

    // =============================== CHARACTERS (Dec 2026) =================================
    // Leaders (Characters/Leaders/<ISO>) and other characters (Characters/Non-Leaders): name, country, ideology, texts,
    // portrait and flag. Save writes the asset itself (the previous file is kept in WriterDrafts/.history/project) and
    // asks an open Unity to import it; New character makes a new asset.
    const chr = { list: [], ideologies: [], cur: null, saved: null, isNew: false, loaded: false, pictures: {} };
    const CHR_KEYS = ['name', 'country_name', 'iso', 'ideology_name', 'ideology', 'sub_ideology', 'description', 'icon', 'flag', 'hesitance', 'pulp'];
    chr.country = h('select', { onchange: () => { store('chr.country', chr.country.value); drawCharList(); } });
    chr.kind = h('select', { onchange: () => { store('chr.kind', chr.kind.value); drawCharList(); } });
    options(chr.kind, [['all', 'Leaders and others'], ['leaders', 'Leaders'], ['others', 'Other characters (not leaders)']], store('chr.kind') || 'all');
    chr.search = h('input', { type: 'search', placeholder: 'Name, asset or ideology…', oninput: () => drawCharList() });
    chr.count = h('div', { class: 'bw-sub' });
    chr.listEl = h('div', { class: 'bw-list', style: 'max-height:58vh' });
    const charsSide = h('div', { class: 'bw-col' },
        field('Country', chr.country), field('Show', chr.kind), field('Search', chr.search), chr.count, chr.listEl,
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
            chr.loaded = true;
            options(chr.country, [['', 'All countries'], ...countryItems(true)], store('chr.country') || '');
            drawCharList();
            if (!chr.cur) chr.work.replaceChildren(h('div', { class: 'bw-sub', text: 'Pick a character on the left to edit them, or make a new one.' }));
        } catch (e) { chr.listEl.replaceChildren(h('div', { class: 'bw-sub bw-bad', style: 'padding:8px', text: e.message })); }
    }

    function drawCharList() {
        const iso = chr.country.value, kind = chr.kind.value;
        const words = chr.search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        const hits = chr.list.filter(c => (!iso || c.iso === iso || c.folder === iso || c.iso.split('_')[0] === iso)
            && (kind === 'all' || (kind === 'leaders') === c.leader)
            && words.every(w => `${c.name} ${c.asset} ${c.ideology_name}`.toLowerCase().includes(w)))
            .sort((a, b) => a.name.localeCompare(b.name));
        chr.count.textContent = `${hits.length} of ${chr.list.length} characters`;
        const shown = hits.slice(0, 400);
        chr.listEl.replaceChildren(...shown.map(c => h('div', { class: 'bw-item bw-charitem' + (chr.cur?.key === c.key ? ' on' : ''), title: c.key, onclick: () => openCharacter(c.key) },
            c.icon && !c.icon.startsWith('?') ? h('img', { src: artUrl(c.icon), loading: 'lazy', alt: '' }) : h('span', { class: 'bw-noimg' }),
            h('span', { class: 'grow', style: 'min-width:0' }, h('div', { class: 'n1', text: c.name }),
                h('div', { class: 'nm', text: [c.asset, c.ideology_name].filter(Boolean).join(' · ') })),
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
            ideology: '', sub_ideology: '', description: '', icon: 'Art/CountryLeaders/ZZ_Unknown.png', flag: '', hesitance: 0, pulp: false, ...preset }, true);
        return true;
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
        const pulpBox = () => {
            const el = h('input', { type: 'checkbox' });
            el.checked = !!c.pulp;
            el.addEventListener('change', () => { c.pulp = el.checked; changed(); });
            return h('label', { class: 'bw-check' }, el, 'Only shows up in pulp mode');
        };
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
                h('b', { class: 'grow', text: isNew ? 'New character' : c.name || c.asset }), state_,
                !isNew && !hosted ? h('button', { class: 'bw-btn small', title: 'Make or change their portrait in the Images tab', onclick: () => drawPortraitFor(c) }, 'Draw a portrait…') : null,
                !isNew ? h('button', { class: 'bw-btn small', title: 'Undo the unsaved changes', onclick: () => { chr.cur = { ...chr.saved }; renderCharForm(); } }, 'Revert') : null,
                saveBtn),
            h('div', { class: 'bw-sub', text: isNew ? 'Create writes a new asset in Characters/Leaders/<country> (or Characters/Non-Leaders) and its .meta.'
                : `${c.file}${c.leader ? '' : ' (not a leader)'}${c.has_paths ? ' · has a path tree' : ''}${c.breakaway ? ' · leads a breakaway state' : ''}${c.pulp ? ' · pulp mode only' : ''}` }));

        chr.work.replaceChildren(head, ...newBits,
            field('Name', inp('name', { class: 'bw-big', placeholder: 'Their full name' }, suggest)),
            h('div', { class: 'bw-grid' },
                field('Country', sel('iso', isoItems, suggest)),
                field('Country’s name under them', inp('country_name', { placeholder: 'Only if they rename it' })),
                field('Ideology', sel('ideology', ideoItems)),
                field('Ideology shown as', inp('ideology_name', { placeholder: 'e.g. Silent Conservatism' })),
                field('Hesitance', sel('hesitance', hes))),
            field('Pulp', pulpBox(), 'Pulp mode only (silly, supernatural or super-science). Outside pulp mode a war’s regime change never installs them and the Leaders panel doesn’t list them; events that install them should be ticked Pulp too.'),
            field('Description', area('description', { rows: 5, class: 'bw-prose' })),
            field('Sub-ideology text', area('sub_ideology', { rows: 3 }), 'Empty: the game shows the ideology’s own description.'),
            h('div', { class: 'bw-row', style: 'align-items:flex-start;gap:24px' }, picField('icon', 'portrait'), picField('flag', 'flag')));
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
            if (compact) return box.replaceChildren(h('div', { class: 'bw-row' }, img, btns));
            box.replaceChildren(h('label', { text: label }),
                h('div', { class: 'bw-row', style: 'align-items:flex-end' }, img,
                    h('div', { class: 'bw-col', style: 'gap:4px' }, rel ? h('code', { class: 'bw-sub', text: rel.split('/').pop() }) : null, btns)));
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
    function picField(key, what) {
        return pictureField(chr.cur, key, what, { label: what === 'portrait' ? 'Portrait' : 'Flag (as leader; usually none)', onChange: () => chr.changed(), allowNone: what === 'flag' });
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
    const co = { list: [], unified: [], wars: [], ideologies: [], cur: null, saved: null, uni: null, uniSaved: null, uniNew: false, loaded: false, view: 'none' };
    const CO_KEYS = ['name', 'starting_leader', 'playable', 'yarn_tag'];
    const UNI_KEYS = ['whole', 'iso', 'unifiers', 'wars', 'unified_flag', 'priority', 'default_name', 'default_flag', 'use_leader_names', 'governments', 'ideologies', 'notes'];
    co.show = h('select', { onchange: () => { store('co.show', co.show.value); drawCountryList(); } });
    options(co.show, [['all', 'All countries'], ['playable', 'Playable countries'], ['closed', 'Not playable'], ['unified', 'Unified Names']], store('co.show') || 'all');
    co.search = h('input', { type: 'search', placeholder: 'Name, ISO or leader…', oninput: () => drawCountryList() });
    co.count = h('div', { class: 'bw-sub' });
    co.listEl = h('div', { class: 'bw-list', style: 'max-height:58vh' });
    const countriesSide = h('div', { class: 'bw-col' },
        field('Show', co.show), field('Search', co.search), co.count, co.listEl,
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

    async function loadCountries(force) {
        if (co.loaded && !force) return drawCountryList();
        co.listEl.replaceChildren(h('div', { class: 'bw-sub', style: 'padding:8px', text: 'Reading the countries…' }));
        try {
            const [r] = await Promise.all([call('/api/countries'), loadCharacters(force)]);
            for (const u of r.unified) u.priority = String(u.priority);
            Object.assign(co, { list: r.countries, unified: r.unified, wars: r.wars, ideologies: r.ideologies, loaded: true });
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
            && words.every(w => `${c.name} ${c.iso} ${charByKey(c.starting_leader)?.name || ''} ${c.yarn_tag}`.toLowerCase().includes(w)))
            .sort(byName);
        co.count.textContent = `${hits.length} of ${co.list.length} countries`;
        co.listEl.replaceChildren(...(hits.length ? hits.map(c => h('div', { class: 'bw-item bw-charitem bw-coitem' + (co.view !== 'unified' && co.cur?.iso === c.iso ? ' on' : ''), title: c.iso, onclick: () => openCountry(c.iso) },
            flagImg(countryFlag(c)),
            h('span', { class: 'grow', style: 'min-width:0' }, h('div', { class: 'n1', text: c.name }),
                h('div', { class: 'nm', text: [c.iso, charByKey(c.starting_leader)?.name].filter(Boolean).join(' · ') })),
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
        try {
            if (!same || reread) {
                const c = await call('/api/country/info?iso=' + encodeURIComponent(iso));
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
        const drawFlag = () => flagBox.replaceChildren(flagImg(countryFlag(c), 'bw-coflag big'));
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
        const playBox = h('input', { type: 'checkbox' });
        playBox.checked = !!c.playable;
        playBox.addEventListener('change', () => { c.playable = playBox.checked; changed(); });

        const card = p => h('div', { class: 'bw-cocard', title: `${p.key}: click to edit`, onclick: () => coOpenCharacter(p.key) },
            p.icon && !p.icon.startsWith('?') ? h('img', { src: artUrl(p.icon), loading: 'lazy', alt: '' }) : h('span', { class: 'bw-noimg' }),
            h('span', { class: 'grow', style: 'min-width:0' }, h('div', { class: 'n1', text: p.name }),
                h('div', { class: 'nm', text: p.ideology_name || p.asset }),
                h('div', { class: 'bw-row', style: 'gap:4px;flex-wrap:wrap' },
                    p.key === c.starting_leader ? h('span', { class: 'bw-badge', text: 'starts' }) : null,
                    p.iso && p.iso !== c.iso ? h('span', { class: 'bw-badge', title: 'Their country', text: p.iso }) : null,
                    p.pulp ? h('span', { class: 'bw-badge', text: 'pulp' }) : null)));
        const section = (title, items, btn, empty) => h('div', { class: 'bw-cosec' },
            h('div', { class: 'bw-row' }, h('b', { class: 'grow', text: `${title} (${items.length})` }), btn),
            items.length ? h('div', { class: 'bw-cogrid' }, ...items) : h('div', { class: 'bw-sub', text: empty }));
        const names = co.unified.filter(u => u.iso === c.iso || u.unifiers.includes(c.iso));
        const uniItems = names.map(u => h('div', { class: 'bw-item', title: u.file, onclick: () => openUnified(u.id) },
            h('span', { class: 'id', text: u.id }),
            h('span', { class: 'nm grow', text: u.iso === c.iso ? `names ${c.name} whoever leads it (${u.default_name || u.whole})` : `${c.name} can unify ${u.whole || u.id}: then it’s ${u.default_name || u.whole}, or its leader’s line` })));

        co.work.replaceChildren(
            h('div', { class: 'bw-formhead' },
                h('div', { class: 'bw-row' }, flagBox, h('b', { class: 'grow', text: `${co.saved.name || c.iso} (${c.iso})` }), state_,
                    h('button', { class: 'bw-btn small', title: 'Undo the unsaved changes', onclick: () => { co.cur = { ...co.saved }; renderCountryForm(); } }, 'Revert'), saveBtn),
                h('div', { class: 'bw-sub', text: `${c.file} · its flag is the starting leader’s (Characters tab), else Art/CountryFlags/Flag_${c.iso}.png` })),
            h('div', { class: 'bw-grid' },
                field('Name', inp('name', { class: 'bw-big' }), 'Its name at the start; a leader with a name of his own renames it.'),
                field('Starting leader', startSel),
                field('Yarn tag', inp('yarn_tag', { placeholder: 'e.g. GER' }), 'The tag of its scenes’ Yarn nodes; empty for none.'),
                field('Playable', h('label', { class: 'bw-check' }, playBox, 'The player can pick it'))),
            section('Leaders', leaders.map(card), h('button', { class: 'bw-btn small primary', onclick: () => coNewCharacter(true) }, '+ New leader'), 'No leaders yet.'),
            section('Other characters', others.map(card), h('button', { class: 'bw-btn small', onclick: () => coNewCharacter(false) }, '+ New non-leader'), 'No ministers, generals or others yet.'),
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
        co.uni = { id: '', whole: '', iso: '', unifiers: [], wars: [], unified_flag: '', priority: '0', default_name: '', default_flag: '',
            use_leader_names: true, governments: [], ideologies: [], notes: '', ...preset };
        co.uniSaved = null;
        co.uniNew = true;
        renderUnifiedForm();
        drawCountryList();
    }

    function renderUnifiedForm({ keepScroll = false } = {}) {
        const u = co.uni, isNew = co.uniNew;
        co.view = 'unified';
        const state_ = h('span', { class: 'bw-sub bw-unsaved' });
        const saveBtn = h('button', { class: 'bw-btn primary', onclick: () => saveUnified() }, isNew ? 'Create' : 'Save');
        const changed = () => { const d = uniDirty(); saveBtn.disabled = !isNew && !d; state_.textContent = !isNew && d ? '● unsaved changes' : ''; };
        const inp = (key, attrs = {}) => {
            const el = h('input', { type: 'text', ...attrs, value: u[key] ?? '' });
            el.addEventListener('input', () => { u[key] = el.value; changed(); });
            return el;
        };
        const sel = (key, items) => {
            const el = h('select');
            options(el, items, String(u[key] ?? ''));
            el.addEventListener('change', () => { u[key] = el.value; changed(); });
            return el;
        };
        const area = (key, attrs = {}) => {
            const el = h('textarea', { rows: 3, ...attrs });
            el.value = u[key] ?? '';
            el.addEventListener('input', () => { u[key] = el.value; changed(); });
            return el;
        };
        // A list of ISOs or wars: a chip for each (× removes it) and Add…
        const chips = (key, items) => {
            const box = h('div', { class: 'bw-unichips' });
            const draw = () => {
                const add = h('select');
                options(add, [['', 'Add…'], ...items.filter(([v]) => !u[key].includes(v))], '');
                add.addEventListener('change', () => { if (add.value) { u[key] = [...u[key], add.value]; changed(); draw(); } });
                box.replaceChildren(...u[key].map(v => h('span', { class: 'bw-unichip', title: items.find(i => i[0] === v)?.[1] || v },
                    h('span', { text: v }),
                    h('button', { type: 'button', title: 'Remove', onclick: () => { u[key] = u[key].filter(x => x !== v); changed(); draw(); } }, '×'))), add);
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
        const lineRows = (key, who, pickItems, whoLabel) => {
            const box = h('div', { class: 'bw-col', style: 'gap:6px' });
            const draw = () => {
                box.replaceChildren(...u[key].map((g, n) => {
                    let its = pickItems();
                    if (g[who] && !its.some(i => i[0] === g[who])) its = [[g[who], g[who]], ...its];
                    const s = h('select', { title: whoLabel });
                    options(s, [['', `(pick a ${whoLabel})`], ...its], g[who] || '');
                    s.addEventListener('change', () => { g[who] = s.value; changed(); });
                    const name = h('input', { type: 'text', value: g.name || '', placeholder: 'Name (empty: the default name)' });
                    name.addEventListener('input', () => { g.name = name.value; changed(); });
                    return h('div', { class: 'bw-uniline' }, s, name, pictureField(g, 'flag', 'flag', { onChange: changed, allowNone: true, compact: true }),
                        h('button', { class: 'bw-btn small', title: 'Remove this line', onclick: () => { u[key].splice(n, 1); changed(); draw(); } }, '×'));
                }), h('div', {}, h('button', { class: 'bw-btn small', onclick: () => { u[key].push({ [who]: '', name: '', flag: '' }); changed(); draw(); } }, '+ Add a line')));
            };
            draw();
            return box;
        };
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
            h('div', { class: 'bw-grid' },
                field('Whole country', inp('whole', { placeholder: 'e.g. Russia' }), 'What the unified country is (for the editor and the docs).'),
                field('Names this country', sel('iso', [['', '(none: made of parts)'], ...countryPairs()]), 'Named by these lines whoever leads it (the US: a civil war’s winner takes it over under its own ISO).'),
                field('Default name', inp('default_name', { placeholder: 'Empty: the country’s own name' }), 'Its name when no line below fits its leader.'),
                field('Priority', inp('priority', { type: 'number', step: '1' }), 'When several of these name one country, the highest wins.')),
            field('Unifiers', chips('unifiers', countryPairs()), 'The countries that can unify it. One takes these names once it has: it won one of the wars below, its flag below is set, or an event’s “unify country” effect named it.'),
            field('Unifying wars', chips('wars', co.wars.map(w => [w, w])), 'The country that takes the winning side’s spoils, if it’s one of the unifiers, has unified it.'),
            field('Unified flag', inp('unified_flag', { placeholder: '{ISO}_RussiaReborn_Reunifier' }), 'Optional: a story flag that means a unifier has unified it; {ISO} is the unifier’s ISO.'),
            h('div', { class: 'bw-row', style: 'align-items:flex-start;gap:24px;flex-wrap:wrap' },
                pictureField(u, 'default_flag', 'flag', { label: 'Default flag (empty: the leader’s own)', onChange: changed, allowNone: true }),
                field('Leaders’ own names', h('label', { class: 'bw-check' }, useBox, 'A leader with no line here keeps the country name on his asset, if he has one'))),
            field('Names by leader', lineRows('governments', 'leader', leaderPool, 'leader'), 'A name (and flag) for each government that can hold the whole country; it comes before the leader’s own name. No name: the default name.'),
            field('Names by ideology', lineRows('ideologies', 'ideology', () => co.ideologies.map(i => [i.guid, i.name]), 'ideology'), 'For leaders with no line above and no name of their own.'),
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
            h('li', {}, h('b', { text: 'Countries' }), ': a country\u2019s name, starting leader, Yarn tag and whether it\u2019s playable; its leaders and other characters (click one, or ', h('b', { text: '+ New leader' }), ' / ', h('b', { text: '+ New non-leader' }), '); and its ', h('b', { text: 'Unified Names' }), ' (the name a whole country takes once one of its parts unifies it; an event does it with ', h('code', { text: 'unify country ISO NAMES' }), ').'),
            h('li', {}, h('b', { text: 'Characters' }), ': every leader and other character: name, country, ideology, texts, portrait and flag (picked from the game\u2019s pictures; new pictures are made on Cole\u2019s PC).'),
            h('li', {}, 'If a save fails (no connection, say), the top bar says so and offers ', h('b', { text: 'Retry saving' }), '; don\u2019t close the page until it has. ', h('b', { text: '\u22ef > Bring in main\u2019s latest changes' }), ' updates your branch with what Cole has added since.'))];
    const helpWork = h('div', { class: 'bw-help', style: 'max-width:900px' },
        ...(hosted ? hostedHelp() : [h('h3', { text: 'How it fits together' }),
        h('ul', {},
            h('li', {}, h('b', { text: 'Scenes' }), ': pick a node that is still developer notes and Generate. A node that asks several questions is written one question at a time (opening, then each transition and its options). Every existing option keeps its flags and counters, whatever the model writes; after each option, ', h('b', { text: 'What follows each option' }), ' (Full by default) writes a short scene of its own in which the others react to that choice and push back; Short is faster. To add choices, ask in the brief ("add an extreme option", "a middle way for question 2"): the new options are planned first (text, a flag of their own, counters on the scene’s scale; listed in the result notes), then written in after the existing ones with their own aftermath. A brief that plainly asks does this by itself; tick ', h('b', { text: 'Add the new options my brief asks for' }), ' when your wording is less direct. The checker compares the draft with the project\u2019s node. Edit, Save, then Publish to Unity (the file is backed up first; an open Unity imports it at once and reports Yarn errors). ', h('b', { text: 'Edit' }), ' / ', h('b', { text: 'Preview' }), ' above the scene switch between the Yarn text and the scene as it plays: portraits, who speaks, the options and what each one does (flags and counters as chips). Double-click a line in the preview to edit it; lines the checker flagged are outlined.'),
            h('li', {}, h('b', { text: 'Paths, Events' }), ': write a brief and Generate. The result is a draft in WriterDrafts/Content in a plain format you can edit. Check it, fix what the checker reports, Save. An event\u2019s ', h('b', { text: 'World news' }), ' (Headline: yes) shows the player a one-line headline when another country gets it.'),
            h('li', {}, h('b', { text: 'Countries' }), ': a country\u2019s name, starting leader, Yarn tag and whether the player can pick it, written straight into Resources/Countries/<ISO>.asset (backed up first). Its leaders and other characters are listed there: click one, or ', h('b', { text: '+ New leader' }), ' / ', h('b', { text: '+ New non-leader' }), ', to open the Character Editor in the same tab. ', h('b', { text: 'Unified Names' }), ' are the names a whole country takes once one of its parts unifies it (Russia, the US): who can unify it, the wars and flag that mean it has, and a name and flag per leader or ideology. An event unifies one with ', h('code', { text: 'unify country ISO NAMES' }), '.'),
            h('li', {}, h('b', { text: 'Export' }), ': ', h('b', { text: 'Publish to Unity' }), ' turns all ticked drafts into the project\u2019s own pipeline and runs BloodandSoil > Build Country Content (in the open editor, or in batch mode with Unity closed). ', h('b', { text: 'Export only' }), ' leaves the build to you. The build creates only assets that don\u2019t exist yet, so to rebuild one from a changed draft, delete its asset first.'),
            h('li', {}, 'New path scenes come out as developer notes; write them properly in Scenes afterwards.'),
            h('li', {}, h('b', { text: 'Images' }), ': portraits, flags and event pictures, drawn by ComfyUI (Z-Image Turbo, the Portrait - New Person workflow\u2019s model) at the game\u2019s sizes: portraits 156\u00d7210 with the background removed, flags 350 wide (3:2 = 350\u00d7233; 5:3, 19:12 and 2:1 too), events 750\u00d7240. Pick a leader or event (the list starts with the ones that need art: placeholder portraits, events without a picture, and leaders who fly the same flag as their nation), write a direction or press ', h('b', { text: 'Write prompt with AI' }), ' (the chat model describes the person, flag or moment: the image model doesn\u2019t know names), then ', h('b', { text: 'Draw' }), '. Pictures are kept in LocalAI\\ComfyUI Output\\Blood and Soil. ', h('b', { text: 'Put in the game' }), ' saves the game-size version under Assets/Resources/Art and sets the leader\u2019s portrait or flag, or the event\u2019s picture, to it (both backed up to WriterDrafts/.history first).'),
            h('li', {}, h('b', { text: 'Portraits from reference pictures' }), ': upload (or drag in) image 1, a photo or painting of the person, and optionally image 2, an outfit, costume or style to borrow. They are drawn with Qwen-Image-Edit, as in your Portrait - From Reference workflow; the prompt is then an instruction that calls the pictures image 1 and image 2 ("The same man as in image 1, wearing the uniform from image 2. Keep his exact face."). Their portrait starts from the leader\u2019s current portrait; Game portrait\u2026 picks another leader\u2019s or character\u2019s portrait as image 1 (the person) or image 2 (an outfit or uniform to borrow), with Only leaders / Only non-leaders to narrow the list; As image 1 on a gallery picture keeps an invented face the same. On the left, Only leaders / Only non-leaders narrow the Portraits list the same way.'),
            h('li', {}, h('b', { text: 'Flags from reference pictures' }), ': image 1 is a flag to start from: Game flag\u2026 (any of the game\u2019s flags), Their flag (the one the leader flies now), an upload, or As image 1 on a gallery picture. Image 2, optional, is an emblem or flag to borrow from (Game flag\u2026 or an upload). Drawn with Qwen-Image-Edit; the Direction says only what to change ("put a golden eagle in the centre", "put the emblem from image 2 in the top left corner") and everything else in image 1 is kept.'))]),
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
    async function runGeneration(job, editor, log, onDone) {
        setRunning(true);
        let first = true;
        try {
            await stream('/api/generate', job, e => {
                if (e.type === 'token') {
                    if (first) { editor.value = ''; first = false; }
                    editor.value += e.text;
                    editor.scrollTop = editor.scrollHeight;
                } else if (e.type === 'text') {
                    // A scene written part by part: the assembled scene so far, then the next part streams after it
                    editor.value = e.text;
                    first = false;
                    editor.scrollTop = editor.scrollHeight;
                } else if (e.type === 'status') logTo(log, e.message);
                else if (e.type === 'prompt') {
                    logTo(log, `${e.model}: prompt ${e.prompt_tokens} of ${e.ctx} tokens` + (e.trimmed.length ? ` (trimmed: ${e.trimmed.join('; ')})` : '') +
                        (e.examples.length ? `\nexamples: ${e.examples.join(', ')}` : ''));
                } else if (e.type === 'error') logTo(log, 'Error: ' + e.message);
                else if (e.type === 'cancelled') logTo(log, 'Stopped.');
                else if (e.type === 'done') {
                    editor.value = e.text;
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
    const imagesSide = h('div', { class: 'bw-col' }, im.kindRow, field('Country', im.country),
        h('label', { class: 'bw-row bw-sub' }, im.needs, 'Only ones that still need art'), im.superRow, im.whoRow, im.search, im.count, im.list);

    im.title = h('div', { style: 'font-size:16px;font-weight:600', text: 'Pick a leader or event on the left.' });
    im.sub = h('div', { class: 'bw-sub' });
    im.current = h('div', { class: 'bw-imcur' });
    im.infoBox = h('div', { class: 'bw-info', style: 'display:none' });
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
    im.speedSel.addEventListener('change', () => { store('im.speed.' + (im.kind === 'event' && hasScene() ? 'scene' : im.kind), im.speedSel.value); imSizeNote(); });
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
    const usesQwen = () => im.kind === 'event' && im.eventModel.value === 'qwen';
    const hasRefs = () => twoRefs() ? !!im.refs[1] : usesQwen() && !!(im.refs[1] || im.refs[2] || im.refs[3]);
    const hasScene = () => usesQwen() && !!im.refs[1];

    // Events: the look of the picture and the model that draws it.
    im.look = h('select', { onchange: () => store('im.look', im.look.value) });
    options(im.look, [['auto', 'Auto (from the direction)'], ['film', 'Film still'], ['photo', 'Press photo'], ['painting', 'Painting'],
        ['cartoon', 'Political cartoon'], ['poster', 'Propaganda poster']], store('im.look') || 'auto');
    im.eventModel = h('select', { onchange: () => { store('im.eventModel', im.eventModel.value); imKindUi(); imRenderRefs(); imSizeNote(); } });
    options(im.eventModel, [['qwen', 'Qwen-Image: follows the prompt, can copy reference pictures (slower)'],
        ['zimage', 'Z-Image Turbo: fast drafts']], store('im.eventModel') || 'qwen');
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
            const supers = im.kind !== 'event' ? '' : im.onlySuper.checked ? 'only' : im.noSuper.checked ? 'hide' : '';
            const who = im.kind !== 'portrait' ? '' : im.onlyLeaders.checked ? 'leaders' : im.onlyOthers.checked ? 'others' : '';
            const r = await call('/api/images/targets?' + imQ({ kind: im.kind, iso: im.country.value, needs: im.needs.checked ? '1' : '0', q: im.search.value, super: supers, who }));
            if (seq !== im.listSeq) return;
            const what = { portrait: who === 'leaders' ? 'leaders' : who === 'others' ? 'non-leader characters' : 'characters', flag: 'leaders',
                event: supers === 'only' ? 'super events' : supers === 'hide' ? 'events (no super events)' : 'events' }[im.kind];
            im.count.textContent = `${r.total} ${what}${im.needs.checked ? ' that need art' : ''}${r.total > r.targets.length ? ` (first ${r.targets.length} shown; pick a country or search)` : ''}`;
            im.list.replaceChildren(...r.targets.map(t => h('div', { class: 'bw-item' + (t.key === im.target ? ' on' : ''), title: t.sub, onclick: () => openImTarget(t.key) },
                h('span', { class: 'nm grow', style: 'color:var(--text)', text: t.name }),
                t.non_leader ? h('span', { class: 'bw-badge', text: 'not a leader' }) : null,
                t.badge ? h('span', { class: 'bw-badge' + (t.need ? ' draft' : ''), text: t.badge }) : h('span', { class: 'bw-badge written', text: 'has art' }))));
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
            return;
        }
        im.title.textContent = i.name;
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
        im.current.replaceChildren(h('div', { class: 'bw-sub', style: 'text-align:right' }, 'In the game now: ', h('code', { text: i.current ? i.current.split('/').pop() : 'none' })), cur || '');
        const bits = [];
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
            bits.push(h('div', { class: 'bw-row' }, h('span', { class: 'grow' }, h('b', { text: 'Flag: ' }), {
                same: `uses ${(i.current || '').split('/').pop()}, the nation’s own flag` + (i.flag_ok ? ': marked fine.' : ', so it may need one of its own.'),
                none: i.flag_ok ? 'has no flag: marked fine.' : 'has no flag.',
                missing: `its flag file ${(i.current || '').replace('?missing ', '')} is missing.`,
            }[i.flag_status] || ''),
            i.flag_status !== 'missing' ? (i.flag_ok
                ? h('button', { class: 'bw-btn small', title: 'Mark it as needing a flag again', onclick: () => fine(true) }, 'Undo')
                : h('button', { class: 'bw-btn small', title: 'Clears the mark while the leader keeps this flag; it comes back if the flag changes', onclick: () => fine(false) }, 'This flag is fine')) : null));
        }
        bits.push(h('div', { class: 'bw-sub' }, 'Put in the game as ', h('code', { text: 'Assets/Resources/' + i.target_file })));
        im.infoBox.replaceChildren(...bits);
        im.infoBox.style.display = '';
        imRenderRefs();
        if (i.kind === 'flag' && im.status) {
            options(im.shape, Object.entries(im.status.flag_shapes).map(([k, v]) => [k, `${k} (${v[1][0]}×${v[1][1]})`]), i.shape || '3:2');
        }
        imSizeNote();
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
        const qwen = ((i.kind === 'portrait' || i.kind === 'flag') && !!im.refs[1]) || usesQwen();
        const fast = im.status.fast_steps;
        im.speedField.style.display = qwen && (fast || scene) ? '' : 'none';
        if (scene) {
            options(im.speedSel, [['normal', `Best (${im.status.scene_steps || 20} steps, about 1 min each)`], ['fast', `Fast (${im.status.steps || 8} steps, rougher)`]],
                store('im.speed.scene') || 'normal');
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
        const by = i.kind === 'event' ? (usesQwen() ? ' by Qwen-Image' : ' by Z-Image Turbo') : '';
        im.sizeNote.textContent = ((i.kind === 'portrait' || i.kind === 'flag') && im.refs[1] ? 'From image 1' + (im.refs[2] ? ' and image 2' : '') + ': drawn by Qwen-Image-Edit' : 'Drawn' + by) +
            ` at ${draw[0]}×${draw[1]}, saved for the game at ${game[0]}×${game[1]}` +
            (i.kind === 'portrait' ? ' with the background removed.' : '.');
    }
    im.shape.addEventListener('change', imSizeNote);

    async function openImTarget(key) {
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
                    h('div', { class: 'bw-sub', title: m.count > 1 ? 'Pictures drawn together share a seed; the same seed with How many = 1 redraws the first of them' : '', text: `${m.caption || ''} · seed ${m.seed ?? '?'}${m.count > 1 ? ` (${m.index} of ${m.count})` : ''}${m.size === 'small' ? ` · small (${m.width}×${m.height})` : ''}${m.speed === 'fast' ? ` · fast (${m.steps} steps)` : ''}` }),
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
        if (m.engine === 'qwen') store('im.speed.' + im.kind, m.speed || 'normal');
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

    // =============================== tabs and start-up =====================================
    const sides = { scenes: sceneSide, paths: pathsSide, events: eventsSide, countries: countriesSide, characters: charsSide, images: imagesSide, export: exportSide, help: h('div', { class: 'bw-sub', text: 'The workflow, the draft format and where files go.' }) };
    const works = { scenes: sceneWork, paths: contentWork, events: contentWork, countries: countriesWork, characters: charsWork, images: imagesWork, export: exportWork, help: helpWork };
    function switchTab(id) {
        if (!tabBtns[id]) id = id === 'decisions' ? 'paths' : 'scenes';    // a tab that's gone (remembered from before), or not hosted
        state.tab = id;
        store('tab', id);
        for (const [k, b] of Object.entries(tabBtns)) b.classList.toggle('on', k === id);
        side.replaceChildren(sides[id]);
        work.replaceChildren(works[id]);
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
            if (state.tab === 'images') imStatus();
        } catch { pillDot.className = 'bw-dot down'; pillText.textContent = 'helper not reachable'; }
    }

    async function resumeIfBusy() {
        if (!state.status?.busy) return;
        const job = state.status.job;
        const target = job.kind === 'scene' ? { editor: sc.editor, log: sc.log, tab: 'scenes' } : job.kind === 'export' ? { editor: null, log: ex.log, tab: 'export' } : { editor: ct.editor, log: ct.log, tab: job.kind };
        switchTab(target.tab);
        setRunning(true);
        logTo(target.log, `A ${job.kind} job is running (started before this page was opened); following it…`);
        let since = 0;
        const timer = setInterval(async () => {
            try {
                const { job: j } = await call(`/api/job?since=${since}`);
                if (!j) return;
                if (target.editor && j.text) { target.editor.value = since ? target.editor.value + j.text : j.text; }
                since = j.text_len;
                if (!j.running) {
                    clearInterval(timer);
                    setRunning(false);
                    const r = j.result || {};
                    if (r.type === 'done' && target.editor && r.text) target.editor.value = r.text;
                    logTo(target.log, r.type === 'done' ? `Finished: ${r.saved_to || ''}` : `Finished (${r.type}${r.message ? ': ' + r.message : ''})`);
                    refreshDrafts(r.draft);
                    refreshCatalog();
                }
            } catch { /* keep polling */ }
        }, 1000);
    }

    document.addEventListener('keydown', e => {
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
            state.catalog = await call('/api/catalog');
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
        if (store('ct.draft') && state.drafts.some(d => d.name === store('ct.draft'))) openDraft(store('ct.draft'), { force: true });
        switchTab(state.tab);
        const t = store('sc.title');
        if (t) openScene(t, { force: true });
        if (hosted) return;
        setInterval(pollStatus, 15000);
        resumeIfBusy();
    }
    init();
}
