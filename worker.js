// B&S Writer, hosted (Dec 2026): the page's helper, in a Web Worker.
//
// Reads the project's text files from GitHub (the user's own branch, writer/<login>, else main) into Pyodide's memory,
// answers the page's /api/... requests with the local helper's own Python (py/hosted_api.py runs server.py's handlers),
// and commits whatever a request changed to the user's branch. File contents are kept in IndexedDB by git blob id, so a
// later visit only downloads what changed. The token stays in this worker and is only ever sent to the GitHub API.
'use strict';

const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v0.29.5/full/';
const ROOT = '/project';
const PYDIR = '/local/tools/bns-writer';     // as deep as on Cole's PC: image_gen.py looks two folders up
const RES_FOLDERS = ['Paths', 'Events', 'Decisions', 'Wars', 'Characters', 'Factions', 'Countries', 'Story', 'Dialogue', 'UnifiedNames', 'Ideologies'];
// The other folders (panels, goals, battles...) are only read by "Where they're used": see loadRest.
const SKIP = new Set(['Assets/Resources/Story/YarnOptionIndex.asset']);     // 1.9 MB the writer never reads
// Requests that change files: after each one, what it wrote is committed.
const MUTATING = new Set(['/api/save', '/api/apply-scene', '/api/character/save', '/api/character/new', '/api/country/save',
    '/api/unified/save', '/api/unified/new', '/api/edit-draft', '/api/draft/rename', '/api/draft/export-flag', '/api/draft/delete', '/api/made']);

let cfg = null;          // { owner, repo, base, api, token, dryRun, version }
let me = null;           // { login, canPush }
let py = null;
const S = {
    branch: '', exists: false, head: '', tree: '', loadedFrom: '', mainHead: '',
    files: new Map(),        // path -> text, as committed on the branch (what a change is compared with)
    art: new Map(),          // Assets/Resources/Art/... picture -> blob id
    pending: new Set(),      // files changed here but not yet on GitHub (a commit failed)
    saves: 0,
};

const post = (msg, transfer) => self.postMessage(msg, transfer || []);
const progress = (text, done, total) => post({ type: 'progress', text, done, total });

// ---- GitHub ---------------------------------------------------------------------------------
const R = () => `/repos/${cfg.owner}/${cfg.repo}`;

async function gh(method, path, body, { accept, raw, full } = {}) {
    const headers = { Accept: accept || 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28' };
    if (cfg.token) headers.Authorization = `Bearer ${cfg.token}`;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let res;
    try {
        res = await fetch(cfg.api + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), cache: 'no-store' });
    } catch (e) {
        throw new Error(`couldn't reach GitHub (${e.message})`);
    }
    if (full) {
        const text = await res.text();
        let json = null;
        try { json = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
        return { status: res.status, json };
    }
    if (!res.ok) {
        let msg = '';
        try { msg = (await res.json()).message || ''; } catch { /* no body */ }
        const e = new Error(`GitHub said ${res.status}${msg ? ': ' + msg : ''} (${method} ${path.split('?')[0]})`);
        e.status = res.status;
        throw e;
    }
    if (raw) return new Uint8Array(await res.arrayBuffer());
    if (res.status === 204) return {};
    return res.json();
}

async function gql(query) {
    const r = await gh('POST', '/graphql', { query });
    if (r.errors && r.errors.length) throw new Error('GitHub: ' + r.errors[0].message);
    return r.data;
}

async function tree(sha, recursive) {
    const t = await gh('GET', `${R()}/git/trees/${sha}${recursive ? '?recursive=1' : ''}`);
    if (t.truncated) throw new Error(`GitHub cut a folder's file list short (${sha}); the writer can't read it whole`);
    return t.tree;
}
const child = (entries, name) => entries.find(e => e.path === name);

// ---- IndexedDB: file texts by blob id --------------------------------------------------------
let dbp = null;
function db() {
    if (!dbp) dbp = new Promise((resolve, reject) => {
        const rq = indexedDB.open('bns-writer-hosted', 1);
        rq.onupgradeneeded = () => rq.result.createObjectStore('blobs');
        rq.onsuccess = () => resolve(rq.result);
        rq.onerror = () => reject(rq.error);
    });
    return dbp;
}
async function dbGetMany(keys) {
    const d = await db();
    return new Promise((resolve, reject) => {
        const out = new Map();
        const st = d.transaction('blobs', 'readonly').objectStore('blobs');
        let left = keys.length;
        if (!left) return resolve(out);
        for (const k of keys) {
            const rq = st.get(k);
            rq.onsuccess = () => { if (rq.result !== undefined) out.set(k, rq.result); if (--left === 0) resolve(out); };
            rq.onerror = () => reject(rq.error);
        }
    });
}
async function dbPutMany(entries) {
    if (!entries.length) return;
    const d = await db();
    await new Promise((resolve, reject) => {
        const tx = d.transaction('blobs', 'readwrite');
        const st = tx.objectStore('blobs');
        for (const [k, v] of entries) st.put(v, k);
        tx.oncomplete = resolve;
        tx.onerror = () => reject(tx.error);
    });
}

// ---- reading the project ----------------------------------------------------------------------
async function refInfo() {
    S.branch = `writer/${me.login}`;
    const main = (await gh('GET', `${R()}/git/ref/heads/${cfg.base}`)).object.sha;
    let head = null;
    try { head = (await gh('GET', `${R()}/git/ref/heads/${S.branch}`)).object.sha; } catch (e) { if (e.status !== 404) throw e; }
    if (head && !cfg.dryRun) {
        // A branch whose pull request was merged, with nothing saved since: start again from main.
        const prs = await gh('GET', `${R()}/pulls?state=all&head=${cfg.owner}:${S.branch}&per_page=5`);
        const pr = prs[0];
        if (pr && pr.merged_at && pr.head.sha === head) {
            await gh('DELETE', `${R()}/git/refs/heads/${S.branch}`);
            head = null;
        }
    }
    S.exists = !!head;
    S.mainHead = main;
    S.head = head || main;
    S.loadedFrom = head ? S.branch : cfg.base;
}

async function listFiles(commitSha) {
    const commit = await gh('GET', `${R()}/git/commits/${commitSha}`);
    const root = await tree(commit.tree.sha);
    const out = [];
    const add = (path, x) => { if (!SKIP.has(path)) out.push({ path, oid: x.sha }); };
    const assets = child(root, 'Assets');
    if (!assets) throw new Error(`no Assets folder on ${S.loadedFrom}`);
    const aT = await tree(assets.sha);
    const resE = child(aT, 'Resources');
    if (!resE) throw new Error(`no Assets/Resources on ${S.loadedFrom}`);
    const res = await tree(resE.sha);
    const jobs = [];
    for (const name of RES_FOLDERS) {
        const e = child(res, name);
        if (!e || e.type !== 'tree') continue;
        jobs.push(tree(e.sha, true).then(es => {
            for (const x of es) if (x.type === 'blob' && /\.(asset|meta|yarn)$/i.test(x.path)) add(`Assets/Resources/${name}/${x.path}`, x);
        }));
    }
    S.art = new Map();
    const art = child(res, 'Art');
    if (art) jobs.push(tree(art.sha, true).then(es => {
        for (const x of es) {
            if (x.type !== 'blob') continue;
            const p = `Assets/Resources/Art/${x.path}`;
            if (/\.(png|jpe?g)\.meta$/i.test(x.path)) add(p, x);
            else if (/\.(png|jpe?g)$/i.test(x.path)) S.art.set(p, x.sha);
        }
    }));
    const editor = child(aT, 'Editor');
    if (editor) jobs.push(tree(editor.sha).then(async es => {
        const story = child(es, 'Story');
        if (!story) return;
        const lc = child(await tree(story.sha), 'LeaderContent.cs');
        if (lc) add('Assets/Editor/Story/LeaderContent.cs', lc);
    }));
    const wd = child(root, 'WriterDrafts');
    if (wd) jobs.push(tree(wd.sha, true).then(es => {
        for (const x of es) {
            if (x.type === 'blob' && (x.path === 'human_made.json' || /^Content\/[^/]+\.txt$/i.test(x.path) || /^Scenes\/.+\.yarn$/i.test(x.path))) add(`WriterDrafts/${x.path}`, x);
        }
    }));
    await Promise.all(jobs);
    return { files: out, tree: commit.tree.sha };
}

// The texts of these blobs: from IndexedDB, else GitHub (GraphQL, 250 a query, 4 queries at a time; a file GraphQL
// cuts short, about 500 KB or more, comes whole from the REST API).
async function fetchTexts(oids) {
    const have = await dbGetMany(oids);
    const need = oids.filter(o => !have.has(o));
    let done = oids.length - need.length;
    const total = oids.length;
    progress(`Reading the project: ${done.toLocaleString()} of ${total.toLocaleString()} files (the first visit downloads them all; later ones only what changed)`, done, total);
    const batches = [];
    for (let i = 0; i < need.length; i += 250) batches.push(need.slice(i, i + 250));
    const whole = [];
    const run = async batch => {
        const q = `query { repository(owner: ${JSON.stringify(cfg.owner)}, name: ${JSON.stringify(cfg.repo)}) { `
            + batch.map((o, i) => `b${i}: object(oid: "${o}") { ... on Blob { isTruncated isBinary text } }`).join(' ') + ' } }';
        let data;
        for (let attempt = 0; ; attempt++) {
            try { data = await gql(q); break; } catch (e) {
                if (attempt >= 2) throw e;
                await new Promise(r => setTimeout(r, 1500 * (attempt + 1)));
            }
        }
        const rep = data.repository;
        const got = [];
        batch.forEach((o, i) => {
            const b = rep[`b${i}`];
            if (b && !b.isTruncated && !b.isBinary && typeof b.text === 'string') { have.set(o, b.text); got.push([o, b.text]); }
            else whole.push(o);
        });
        await dbPutMany(got);
        done += batch.length;
        progress(`Reading the project: ${done.toLocaleString()} of ${total.toLocaleString()} files`, done, total);
    };
    let next = 0;
    await Promise.all(Array.from({ length: Math.min(4, batches.length) }, async () => {
        while (next < batches.length) await run(batches[next++]);
    }));
    for (const o of whole) {
        const bytes = await gh('GET', `${R()}/git/blobs/${o}`, undefined, { accept: 'application/vnd.github.raw+json', raw: true });
        const text = new TextDecoder('utf-8').decode(bytes);
        have.set(o, text);
        await dbPutMany([[o, text]]);
    }
    return have;
}

// "Where they're used" (char_uses.py) also looks in the folders the writer doesn't edit, about 3,500 files: they're read
// the first time somebody opens it, not on every visit. Which folders it never looks in is up to char_uses.SKIP.
let rest = null;
function loadRest() {
    rest ||= (async () => {
        const never = new Set([...RES_FOLDERS, ...pyJson('import json, char_uses\njson.dumps(sorted(char_uses.SKIP))')]);
        const res = await tree(child(await tree(child(await tree(S.tree), 'Assets').sha), 'Resources').sha);
        const files = [];
        await Promise.all(res.filter(e => e.type === 'tree' && !never.has(e.path)).map(async e => {
            for (const x of await tree(e.sha, true)) {
                if (x.type === 'blob' && /\.asset$/i.test(x.path)) files.push({ path: `Assets/Resources/${e.path}/${x.path}`, oid: x.sha });
            }
        }));
        putFiles(files, await fetchTexts([...new Set(files.map(f => f.oid))]));
    })().catch(e => { rest = null; throw e; });
    return rest;
}

function putFiles(files, texts) {
    const FS = py.FS;
    const dirs = new Set();
    const mkdir = p => {
        const d = p.slice(0, p.lastIndexOf('/'));
        if (!dirs.has(d)) { FS.mkdirTree(d); dirs.add(d); }
    };
    for (const f of files) {
        const text = texts.get(f.oid);
        if (text === undefined) continue;
        const p = `${ROOT}/${f.path}`;
        mkdir(p);
        FS.writeFile(p, text);
        // A stable time per content: the index's cache sees the same file as unchanged on the next visit.
        const t = parseInt(f.oid.slice(0, 7), 16) * 1000;
        FS.utime(p, t, t);
        S.files.set(f.path, text);
    }
    return mkdir;
}

function writeProject(files, texts) {
    const FS = py.FS;
    S.files = new Map();
    const mkdir = putFiles(files, texts);
    // Pictures as empty files: the pickers list them; the page fetches a picture itself when it shows one.
    const empty = new Uint8Array(0);
    for (const p of S.art.keys()) {
        mkdir(`${ROOT}/${p}`);
        FS.writeFile(`${ROOT}/${p}`, empty);
    }
}

// Flags and Human Made ticks that the game's repository doesn't have yet (made by pages/make_extra.py; may be missing).
let extra = { marks: null, pictures: {} };
async function loadExtra() {
    try {
        const r = await fetch(`extra/extra.json?v=${encodeURIComponent(cfg.version || '')}`);
        if (r.ok) extra = await r.json();
    } catch { /* the page works without it */ }
}
const MARKS = 'WriterDrafts/human_made.json';
function putExtraMarks() {
    if (!extra.marks || S.files.has(MARKS)) return;            // GitHub's own list wins as soon as there is one
    py.FS.mkdirTree(`${ROOT}/WriterDrafts`);
    py.FS.writeFile(`${ROOT}/${MARKS}`, JSON.stringify(extra.marks, null, 1));
}

async function startPython() {
    progress('Starting Python in the browser…', 0, 0);
    importScripts(PYODIDE + 'pyodide.js');
    py = await loadPyodide({ indexURL: PYODIDE });
    const v = encodeURIComponent(cfg.version || '');
    const names = await (await fetch(`py/manifest.json?v=${v}`, { cache: 'no-store' })).json();
    py.FS.mkdirTree(PYDIR);
    await Promise.all(names.map(async n => {
        const r = await fetch(`py/${n}?v=${v}`);
        if (!r.ok) throw new Error(`couldn't load py/${n} (${r.status})`);
        py.FS.writeFile(`${PYDIR}/${n}`, await r.text());
    }));
    py.runPython(`import sys\nsys.path.insert(0, '${PYDIR}')`);
}

function pyJson(code) { return JSON.parse(py.runPython(code)); }

// ---- operations the page asks for ---------------------------------------------------------------
const OPS = {
    async init(c) {
        cfg = c;
        const user = await gh('GET', '/user');
        let repo;
        try { repo = await gh('GET', R()); } catch (e) {
            if (e.status === 404) throw new Error(`Signed in as ${user.login}, but this token can't see ${cfg.owner}/${cfg.repo}. Ask for access, and give the token access to that repository.`);
            throw e;
        }
        me = { login: user.login, canPush: !!(repo.permissions && repo.permissions.push) };
        cfg.base = cfg.base || repo.default_branch;
        return { login: me.login, canPush: me.canPush, base: cfg.base, session: user.session };
    },

    async load() {
        const pyReady = startPython();
        const extraReady = loadExtra();
        progress('Asking GitHub for the project…', 0, 0);
        await refInfo();
        const { files, tree: treeSha } = await listFiles(S.head);
        S.tree = treeSha;
        const texts = await fetchTexts([...new Set(files.map(f => f.oid))]);
        await pyReady;
        await extraReady;
        progress('Putting the files in place…', 0, 0);
        writeProject(files, texts);
        putExtraMarks();
        progress('Reading the paths, events and scenes (about half a minute)…', 0, 0);
        const counts = pyJson("import json, hosted_api\njson.dumps(hosted_api.setup('/project'))");
        return { counts, branch: S.branch, exists: S.exists, loadedFrom: S.loadedFrom, files: files.length };
    },

    async call(path, body) {
        if (path.startsWith('/api/character/uses')) await loadRest();
        const out = JSON.parse(py.globals.get('hosted_api_handle')(body === undefined ? 'GET' : 'POST', path,
            body === undefined ? null : JSON.stringify(body)));
        let data;
        try { data = JSON.parse(out.body); } catch { data = { error: out.body }; }
        const result = { status: out.status, data };
        const route = path.split('?')[0];
        for (const p of pyJson('import json, hosted_api\njson.dumps(hosted_api.touched())')) S.pending.add(p);
        if (MUTATING.has(route) && S.pending.size) {
            try { result.commit = await commitPending(commitMessage(route, body, data)); }
            catch (e) { result.commitError = e.message; }
        }
        result.pending = S.pending.size;
        return result;
    },

    async retry() { return commitPending('Writer: save changes'); },

    async status() {
        const out = { branch: S.branch, exists: S.exists, loadedFrom: S.loadedFrom, saves: S.saves, login: me.login,
            pending: S.pending.size, base: cfg.base, dryRun: !!cfg.dryRun, guest: !!cfg.guest, owner: cfg.owner, repo: cfg.repo };
        if (S.exists && !cfg.dryRun) {
            try {
                const cmp = await gh('GET', `${R()}/compare/${cfg.base}...${S.branch}`);
                out.ahead = cmp.ahead_by;
                out.behind = cmp.behind_by;
            } catch { /* leave it out */ }
            try {
                const prs = await gh('GET', `${R()}/pulls?state=open&head=${cfg.owner}:${S.branch}`);
                if (prs[0]) out.pr = { url: prs[0].html_url, number: prs[0].number };
            } catch { /* leave it out */ }
        }
        return out;
    },

    async review(title, body) {
        if (!S.exists) throw new Error('Nothing has been saved yet: there is nothing to send.');
        if (cfg.dryRun) return { url: '', number: 0, dry: true };
        const open = await gh('GET', `${R()}/pulls?state=open&head=${cfg.owner}:${S.branch}`);
        if (open[0]) return { url: open[0].html_url, number: open[0].number, existed: true };
        const pr = await gh('POST', `${R()}/pulls`, { title, body, head: S.branch, base: cfg.base });
        return { url: pr.html_url, number: pr.number };
    },

    async updateFromMain() {
        if (!S.exists) return { nothing: true, note: `You are reading ${cfg.base} itself: reload the page to see its latest version.` };
        if (S.pending.size) throw new Error('Some changes are not on GitHub yet: retry saving them first.');
        if (cfg.dryRun) return { nothing: true, note: 'dry run' };
        const r = await gh('POST', `${R()}/merges`, { base: S.branch, head: cfg.base, commit_message: `Merge ${cfg.base} into ${S.branch}` }, { full: true });
        if (r.status === 204) return { nothing: true, note: `Your branch already has everything in ${cfg.base}.` };
        if (r.status === 409) throw new Error(`${cfg.base} changed some of the same lines as your branch, so GitHub can't combine them by itself. Send your work for review as it is, and ask Cole to merge it.`);
        if (r.status >= 400) throw new Error(`GitHub said ${r.status}${r.json && r.json.message ? ': ' + r.json.message : ''}`);
        return { merged: true };
    },

    async image(path) {
        const oid = S.art.get(path);
        if (!oid) return null;
        const x = extra.pictures[path];
        if (x && x.was === oid) {
            const r = await fetch(`extra/${x.file}`);
            if (r.ok) return await r.arrayBuffer();
        }
        const key = `https://bns-art.invalid/${oid}`;
        let cache = null;
        try { cache = await caches.open('bns-writer-art'); } catch { /* no Cache API */ }
        const hit = cache && await cache.match(key);
        if (hit) return await hit.arrayBuffer();
        const bytes = await gh('GET', `${R()}/git/blobs/${oid}`, undefined, { accept: 'application/vnd.github.raw+json', raw: true });
        if (cache) await cache.put(key, new Response(bytes, { headers: { 'Content-Type': /\.png$/i.test(path) ? 'image/png' : 'image/jpeg' } }));
        return bytes.buffer;
    },
};

function commitMessage(route, body, data) {
    const b = body || {};
    switch (route) {
        case '/api/save': return b.kind === 'scene' ? `Writer: scene draft ${b.title}` : `Writer: draft ${data.name || b.name}`;
        case '/api/apply-scene': return `Writer: scene ${b.title}`;
        case '/api/character/save': return `Writer: character ${b.key}`;
        case '/api/character/new': return `Writer: new character ${b.asset || b.name}`;
        case '/api/country/save': return `Writer: country ${b.iso}`;
        case '/api/unified/save': return `Writer: Unified Names ${b.id}`;
        case '/api/unified/new': return `Writer: new Unified Names ${b.id}`;
        case '/api/edit-draft': return `Writer: edit ${(b.ids || []).slice(0, 3).join(', ')}${(b.ids || []).length > 3 ? '…' : ''}`;
        case '/api/draft/rename': return `Writer: rename draft ${b.old} to ${b.new}`;
        case '/api/draft/export-flag': return `Writer: ${b.export ? 'export' : "don't export"} ${b.name}`;
        case '/api/made': return `Writer: ${b.key} is ${b.human ? 'human made' : 'AI'}`;
        case '/api/draft/delete': return `Writer: remove draft ${b.name}`;
        default: return 'Writer: save changes';
    }
}

function readProjectFile(rel) {
    const p = `${ROOT}/${rel}`;
    return py.FS.analyzePath(p).exists ? py.FS.readFile(p, { encoding: 'utf8' }) : null;
}

// Commits every pending file that differs from the branch (backups under WriterDrafts/.history stay here).
async function commitPending(message) {
    const entries = [], changed = [];
    for (const rel of [...S.pending].sort()) {
        if (rel.startsWith('WriterDrafts/.history/')) { S.pending.delete(rel); continue; }
        const now = readProjectFile(rel);
        const was = S.files.has(rel) ? S.files.get(rel) : null;
        if (now === was) { S.pending.delete(rel); continue; }
        entries.push(now === null ? { path: rel, mode: '100644', type: 'blob', sha: null } : { path: rel, mode: '100644', type: 'blob', content: now });
        changed.push({ path: rel, change: now === null ? 'removed' : was === null ? 'added' : 'changed', text: now });
    }
    if (!entries.length) return { files: [] };
    let sha;
    if (cfg.dryRun) {
        const r = await fetch('dev/record', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ branch: S.branch, parent: S.head, exists: S.exists, message, entries }) });
        if (!r.ok) throw new Error(`dev server: ${r.status}`);
        sha = (await r.json()).sha;
    } else {
        const t = await gh('POST', `${R()}/git/trees`, { base_tree: S.tree, tree: entries });
        const c = await gh('POST', `${R()}/git/commits`, { message, tree: t.sha, parents: [S.head] });
        try {
            if (S.exists) await gh('PATCH', `${R()}/git/refs/heads/${S.branch}`, { sha: c.sha, force: false });
            else await gh('POST', `${R()}/git/refs`, { ref: `refs/heads/${S.branch}`, sha: c.sha });
        } catch (e) {
            if (e.status === 422) throw new Error(`your branch ${S.branch} changed on GitHub after this page read it (another tab or computer?). Reload the page; this change is not saved on GitHub.`);
            throw e;
        }
        sha = c.sha;
        S.tree = t.sha;
    }
    S.exists = true;
    S.head = sha;
    S.saves++;
    for (const ch of changed) {
        if (ch.text === null) S.files.delete(ch.path); else S.files.set(ch.path, ch.text);
        S.pending.delete(ch.path);
    }
    return { sha, branch: S.branch, files: changed.map(({ path, change }) => ({ path, change })) };
}

// One operation at a time (Python is single-threaded, and commits must follow one another); pictures don't wait.
let chain = Promise.resolve();
self.onmessage = e => {
    const { id, op, args } = e.data;
    const run = async () => {
        try {
            if (op === 'call' && !py.globals.get('hosted_api_handle')) {
                py.runPython('import hosted_api\nhosted_api_handle = hosted_api.handle');
            }
            const r = await OPS[op](...(args || []));
            post({ id, ok: true, r }, r instanceof ArrayBuffer ? [r] : []);
        } catch (err) {
            post({ id, ok: false, error: err && err.message ? err.message : String(err) });
        }
    };
    if (op === 'image') run();
    else chain = chain.then(run);
};
