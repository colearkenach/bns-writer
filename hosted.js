// B&S Writer, hosted (Dec 2026): the GitHub Pages version of the writer, for writing without Cole's PC.
//
// Scenes, Paths, Events, Countries and Characters, written by hand (no model, no pictures, no Unity). The project is
// read from GitHub; every Save is a commit to your own branch (writer/<your login>), and Send for review opens a pull
// request for Cole. This file signs in, shows progress, and hands the writer's page (panel.js, the same file the local
// writer uses) a `hosted` object: call() runs a request in the worker, artUrl() shows the game's pictures.
import { mount } from './panel.js?v=54236713b3';

const CONFIG = { owner: 'colearkenach', repo: 'BloodandSoil', base: 'main', api: 'https://api.github.com', gate: 'https://writer-gatekeeper.write-game.workers.dev', version: '54236713b3' };
const TOKEN_KEY = 'bns.hosted.token';
const app = document.getElementById('app');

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
    for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return el;
}

// ---- the worker ----------------------------------------------------------------------------
let worker = null, nextId = 1;
const waiting = new Map();
let onProgress = () => {};
function startWorker() {
    worker = new Worker(`./worker.js?v=${CONFIG.version}`);
    worker.onmessage = e => {
        const m = e.data;
        if (m.type === 'progress') return onProgress(m);
        const w = waiting.get(m.id);
        if (!w) return;
        waiting.delete(m.id);
        if (m.ok) w.resolve(m.r); else w.reject(new Error(m.error));
    };
    worker.onerror = e => { for (const w of waiting.values()) w.reject(new Error(e.message || 'the worker stopped')); waiting.clear(); };
}
function ask(op, ...args) {
    return new Promise((resolve, reject) => {
        const id = nextId++;
        waiting.set(id, { resolve, reject });
        worker.postMessage({ id, op, args });
    });
}

// ---- token --------------------------------------------------------------------------------
const getToken = () => localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY) || '';
const GUEST = 'guest:';            // before a gatekeeper session, where a GitHub token would be
function forgetToken() { localStorage.removeItem(TOKEN_KEY); sessionStorage.removeItem(TOKEN_KEY); }

function signInScreen(error) {
    const tok = h('input', { type: 'password', autocomplete: 'off', spellcheck: 'false', placeholder: 'ghp_… or github_pat_…' });
    const remember = h('input', { type: 'checkbox' });
    remember.checked = true;
    const go = () => {
        const t = tok.value.trim();
        if (!t) return tok.focus();
        forgetToken();
        (remember.checked ? localStorage : sessionStorage).setItem(TOKEN_KEY, t);
        start();
    };
    tok.addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
    // Someone without a GitHub account: a username and password for the gatekeeper (tools/writer-gatekeeper).
    const guest = !!CONFIG.gate;
    const user = h('input', { type: 'text', name: 'username', autocomplete: 'username', spellcheck: 'false', autocapitalize: 'none' });
    const pass = h('input', { type: 'password', name: 'password', autocomplete: 'current-password' });
    const keep = h('input', { type: 'checkbox' });
    keep.checked = true;
    const enter = h('button', { class: 'bw-btn primary', type: 'submit' }, 'Sign in');
    const wrong = h('div', { class: 'bw-bad', role: 'alert' });
    async function guestIn() {
        if (!user.value.trim()) return user.focus();
        if (!pass.value) return pass.focus();
        enter.disabled = true;
        wrong.textContent = '';
        try {
            const r = await fetch(`${CONFIG.gate}/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: user.value, password: pass.value }) });
            const a = await r.json();
            if (!r.ok) throw new Error(a.message);
            forgetToken();
            (keep.checked ? localStorage : sessionStorage).setItem(TOKEN_KEY, GUEST + a.session);
            start();
        } catch (e) { wrong.textContent = e instanceof TypeError ? 'Couldn’t reach the sign-in. Check the connection and try again.' : e.message; enter.disabled = false; }
    }
    const tokenForm = [
        h('div', { class: 'bw-field' }, h('label', { text: 'GitHub token' }), tok),
        h('label', { class: 'bw-check' }, remember, 'Remember it on this computer'),
        h('div', {}, h('button', { class: 'bw-btn primary', onclick: go }, 'Sign in')),
        h('details', {}, h('summary', { text: 'How to get a token' }),
            h('ol', { class: 'bw-sub' },
                h('li', {}, 'Cole adds your GitHub account to the repository (Settings > Collaborators); accept the invitation in your email.'),
                h('li', {}, 'On GitHub: your picture > Settings > Developer settings > Personal access tokens > Tokens (classic) > Generate new token (classic).'),
                h('li', {}, 'Name it "B&S Writer", pick an expiry, tick the repo box, and Generate. Copy the token and paste it above.')),
            h('div', { class: 'bw-sub', text: 'A fine-grained token works too if GitHub lets you choose this repository when you make it (Contents and Pull requests: Read and write); for a repository you were invited to, it usually doesn’t, so use a classic one. The token stays in this browser and is only sent to GitHub. Sign out (top right) forgets it.' }))];
    app.replaceChildren(h('div', { class: 'bw-offline', style: 'max-width:640px;text-align:left' },
        h('strong', { text: 'Blood & Soil Writer' }),
        h('div', { class: 'bw-sub' }, `Write scenes, paths, events, countries and characters for ${CONFIG.owner}/${CONFIG.repo}. Every Save goes to your own branch on GitHub; Send for review asks Cole to take it into the game.`),
        error ? h('div', { class: 'bw-bad', text: error }) : null,
        ...(guest ? [
            h('form', { style: 'display:contents', onsubmit: e => { e.preventDefault(); guestIn(); } },
                h('div', { class: 'bw-field' }, h('label', { text: 'Username' }), user),
                h('div', { class: 'bw-field' }, h('label', { text: 'Password' }), pass),
                h('label', { class: 'bw-check' }, keep, 'Stay signed in on this computer'),
                h('div', {}, enter), wrong),
            h('details', {}, h('summary', { text: 'Sign in with a GitHub token instead' }), ...tokenForm)] : tokenForm)));
    (guest ? user : tok).focus();
}

// ---- pictures -----------------------------------------------------------------------------
// panel.js asks for a picture's URL synchronously; it gets a blank one marked with the file, and the real picture is
// fetched (through the worker, which has the token) when the image scrolls into view.
const BLANK = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
const MARK = BLANK + '#art=';
const artUrl = file => MARK + encodeURIComponent(file || '');
const pictures = new Map();          // file -> Promise<object URL | null>
function picture(file) {
    if (!pictures.has(file)) {
        pictures.set(file, ask('image', `Assets/Resources/${file}`).then(buf => buf
            ? URL.createObjectURL(new Blob([buf], { type: /\.png$/i.test(file) ? 'image/png' : 'image/jpeg' })) : null)
            .catch(() => null));
    }
    return pictures.get(file);
}
const seen = new IntersectionObserver(entries => {
    for (const en of entries) {
        if (!en.isIntersecting) continue;
        const img = en.target;
        seen.unobserve(img);
        const src = img.getAttribute('src') || '';
        if (!src.startsWith(MARK)) continue;
        picture(decodeURIComponent(src.slice(MARK.length))).then(url => {
            if (img.getAttribute('src') !== src) return;           // changed meanwhile
            img.src = url || 'data:image/png;base64,';                // a broken picture fires the page's onerror
        });
    }
}, { rootMargin: '200px' });
function watchImages(node) {
    if (node.nodeType !== 1) return;
    const imgs = node.tagName === 'IMG' ? [node] : node.querySelectorAll('img');
    for (const img of imgs) if ((img.getAttribute('src') || '').startsWith(MARK)) seen.observe(img);
}
new MutationObserver(muts => {
    for (const m of muts) {
        if (m.type === 'attributes') watchImages(m.target);
        else for (const n of m.addedNodes) watchImages(n);
    }
}).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['src'] });

// ---- the bar in the page's header -----------------------------------------------------------
const bar = {};
bar.branch = h('span', { class: 'bw-gh-branch' });
bar.msg = h('span', { class: 'bw-gh-msg' });
bar.retry = h('button', { class: 'bw-btn small', style: 'display:none', onclick: () => retry() }, 'Retry saving');
bar.review = h('button', { class: 'bw-btn small primary', onclick: () => review() }, 'Send for review');
bar.more = h('select', { class: 'bw-gh-more', title: 'More', onchange: () => { const v = bar.more.value; bar.more.value = ''; moreAction(v); } },
    h('option', { value: '', text: '⋯' }),
    h('option', { value: 'update', text: 'Bring in main’s latest changes' }),
    h('option', { value: 'github', text: 'Open my branch on GitHub' }),
    h('option', { value: 'reload', text: 'Reload the project' }),
    h('option', { value: 'signout', text: 'Sign out' }));
bar.el = h('div', { class: 'bw-gh' }, bar.msg, bar.retry, bar.branch, bar.review, bar.more);
let info = null;          // the worker's status()

function say(text, kind = '') {
    bar.msg.textContent = text;
    bar.msg.className = 'bw-gh-msg ' + kind;
    bar.msg.title = text;
}
async function refreshBar() {
    try { info = await ask('status'); } catch (e) { return say(e.message, 'bad'); }
    const repoUrl = `https://github.com/${info.owner}/${info.repo}`;
    const saves = info.exists ? [info.branch, info.ahead ? ` · ${info.ahead} save${info.ahead === 1 ? '' : 's'}` : '', info.behind ? ` · ${info.behind} behind ${info.base}` : ''] : [];
    if (info.guest) bar.more.querySelector('option[value=github]')?.remove();      // the repository is private: the link wouldn't open
    bar.branch.replaceChildren(info.exists
        ? info.guest ? h('span', { title: `Your saves go to ${info.branch}` }, ...saves) : h('a', { href: `${repoUrl}/tree/${info.branch}`, target: '_blank', rel: 'noopener', title: `Your saves go to ${info.branch}` },
            ...saves)
        : h('span', { title: `Your first Save makes the branch ${info.branch} from ${info.base}` }, `${info.base} (your first save makes ${info.branch})`));
    if (info.dryRun) bar.branch.append(h('span', { class: 'bw-badge', title: 'Local test: nothing is sent to GitHub', text: 'dry run' }));
    bar.review.textContent = info.pr ? `Review #${info.pr.number}` : 'Send for review';
    bar.review.title = info.pr ? 'Your pull request is open: Cole reviews it and merges it into the game. New saves are added to it.' : 'Open a pull request: Cole reviews your saves and merges them into the game';
    bar.retry.style.display = info.pending ? '' : 'none';
    if (info.pending) say(`${info.pending} change${info.pending === 1 ? ' is' : 's are'} not on GitHub yet`, 'bad');
}

async function retry() {
    try {
        const c = await ask('retry');
        say(c.files.length ? `Saved to GitHub (${c.files.length} file${c.files.length === 1 ? '' : 's'})` : 'Nothing left to save', 'ok');
    } catch (e) { say('Not saved on GitHub: ' + e.message, 'bad'); }
    refreshBar();
}

async function review() {
    if (info && info.pr) return info.guest ? say(`Cole already has this for review (#${info.pr.number}). New saves are added to it.`, 'ok') : window.open(info.pr.url, '_blank', 'noopener');
    if (!info || !info.exists) return say('Save something first: there is nothing to send yet.', 'bad');
    const title = prompt('A title for Cole (what this batch is):', `Writing from ${info.login}`);
    if (title === null) return;
    const body = prompt('Anything Cole should know? (optional)', '') ?? '';
    try {
        const pr = await ask('review', title.trim() || `Writing from ${info.login}`,
            `${body}\n\nSaved with the hosted B&S Writer. Drafts in WriterDrafts/Content still need Export / Publish in the local writer after merging; scenes, characters and countries are already in place.`.trim());
        if (pr.dry) say('Dry run: a pull request would be opened now.', 'ok');
        else if (info.guest) say(`Sent to Cole for review (#${pr.number}).`, 'ok');
        else { say(`Pull request #${pr.number} ${pr.existed ? 'was already open' : 'opened'}`, 'ok'); window.open(pr.url, '_blank', 'noopener'); }
    } catch (e) { say(e.message, 'bad'); }
    refreshBar();
}

async function moreAction(v) {
    if (v === 'signout') {
        if (info && info.pending && !confirm('Some changes are not on GitHub yet. Sign out anyway?')) return;
        forgetToken();
        location.reload();
    } else if (v === 'reload') {
        if (info && info.pending && !confirm('Some changes are not on GitHub yet and would be lost. Reload anyway?')) return;
        location.reload();
    } else if (v === 'github') {
        if (info) window.open(`https://github.com/${info.owner}/${info.repo}/tree/${info.exists ? info.branch : info.base}`, '_blank', 'noopener');
    } else if (v === 'update') {
        try {
            const r = await ask('updateFromMain');
            if (r.merged) { say(`Brought in ${info.base}’s changes: reloading…`, 'ok'); setTimeout(() => location.reload(), 800); }
            else say(r.note || 'Nothing to bring in.', 'ok');
        } catch (e) { say(e.message, 'bad'); }
    }
}

// ---- requests from panel.js ------------------------------------------------------------------
async function call(path, body) {
    const r = await ask('call', path, body);
    if (r.commit && r.commit.files && r.commit.files.length) {
        const n = r.commit.files.length;
        say(`Saved to GitHub: ${n} file${n === 1 ? '' : 's'} (${r.commit.files.map(f => f.path.split('/').pop()).slice(0, 3).join(', ')}${n > 3 ? '…' : ''})`, 'ok');
        refreshBar();
    }
    if (r.commitError) {
        say('Saved here, but not on GitHub: ' + r.commitError, 'bad');
        bar.retry.style.display = '';
    }
    if (r.status >= 400 || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || `HTTP ${r.status}`);
    return r.data;
}

window.addEventListener('beforeunload', e => { if (info && info.pending) { e.preventDefault(); e.returnValue = ''; } });

// ---- start ---------------------------------------------------------------------------------
async function devConfig() {
    if (!['localhost', '127.0.0.1'].includes(location.hostname)) return null;
    if (new URLSearchParams(location.search).has('nodev')) return null;     // the local test server, used like the website
    try {
        const r = await fetch('dev/config', { cache: 'no-store' });
        return r.ok ? await r.json() : null;
    } catch { return null; }
}

async function start() {
    const dev = await devConfig();
    const cfg = { ...CONFIG, ...(dev || {}) };
    if (!dev) cfg.token = getToken();
    if (!dev && !cfg.token) return signInScreen();
    if (!dev && cfg.token.startsWith(GUEST)) {
        if (!CONFIG.gate) { forgetToken(); return signInScreen(); }
        cfg.api = CONFIG.gate + '/gh';
        cfg.token = cfg.token.slice(GUEST.length);
        cfg.guest = true;
    }
    const line = h('div', { class: 'bw-sub', text: cfg.guest ? 'Signing in…' : 'Signing in to GitHub…' });
    const meter = h('progress', { style: 'width:100%' });
    app.replaceChildren(h('div', { class: 'bw-offline', style: 'max-width:640px' }, h('strong', { text: 'Blood & Soil Writer' }), line, meter));
    onProgress = m => {
        line.textContent = m.text;
        if (m.total) { meter.max = m.total; meter.value = m.done; } else meter.removeAttribute('value');
    };
    if (worker) worker.terminate();
    startWorker();
    let who;
    try {
        who = await ask('init', cfg);
        if (who.session) for (const st of [localStorage, sessionStorage]) if (st.getItem(TOKEN_KEY)) st.setItem(TOKEN_KEY, GUEST + who.session);     // renewed
    } catch (e) {
        if (/\b401\b/.test(e.message)) { forgetToken(); return signInScreen(cfg.guest ? 'You’ve been signed out. Sign in again; if the password doesn’t work, ask Cole for the new one.' : 'GitHub didn’t accept that token (it may have expired). Make a new one and sign in again.'); }
        if (!dev && /can't see/.test(e.message)) { forgetToken(); return signInScreen(e.message); }
        return app.replaceChildren(h('div', { class: 'bw-offline' }, h('strong', { text: 'Couldn’t sign in' }), h('div', { class: 'bw-sub', text: e.message }),
            h('div', {}, h('button', { class: 'bw-btn', onclick: () => start() }, 'Try again'), ' ',
                h('button', { class: 'bw-btn', onclick: () => { forgetToken(); signInScreen(); } }, 'Use another token'))));
    }
    if (!who.canPush) {
        return app.replaceChildren(h('div', { class: 'bw-offline' }, h('strong', { text: `Signed in as ${who.login}, read-only` }),
            h('div', { class: 'bw-sub', text: `You can read ${cfg.owner}/${cfg.repo} but not save to it. Ask Cole to add you as a collaborator (with write access), accept the invitation, then reload this page.` }),
            h('div', {}, h('button', { class: 'bw-btn', onclick: () => { forgetToken(); signInScreen(); } }, 'Use another token'))));
    }
    try {
        const r = await ask('load');
        console.info('B&S Writer: project read', r);
    } catch (e) {
        return app.replaceChildren(h('div', { class: 'bw-offline' }, h('strong', { text: 'Couldn’t read the project' }), h('div', { class: 'bw-sub', text: e.message }),
            h('div', {}, h('button', { class: 'bw-btn', onclick: () => location.reload() }, 'Try again'))));
    }
    say(`Signed in as ${who.login}`);
    mount(app, { hosted: { call, artUrl, bar: bar.el } });
    refreshBar();
}

start();
