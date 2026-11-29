import { api, hasToken } from './js/api.js';
import { $, h, reviewedOf, timeEl } from './js/dom.js';
import * as settings from './js/settings.js';
import { Tree } from './js/tree.js';
import { DiffView } from './js/diffview.js';
import { renderSubject, renderStatus, renderLastVerdict, initWhyPanel, VERDICT } from './js/subject.js';

const state = {
  meta: null,
  current: null,
  openToken: 0,
  view: 'tree',
  flow: null,
  treemap: null,
  refreshing: null,
  busy: false,
  // Moves between changed blocks run one after another, so a held key cannot overlap file loads.
  moves: Promise.resolve(),
};

const tree = new Tree($('view-tree'), { onOpen: (target) => openSubject(target) });
const diff = new DiffView({
  onDirtyChange: updateEditButtons,
  onSave: () => saveEdits(),
  onFile: () => writeHash(),
  onGutter: (pane, line) => newLineComment(pane, line),
  onEditComment: (c) => editLineComment(c),
  onDeleteComment: (c) => deleteLineComment(c),
});

function showMessage(text, kind = '') {
  const el = $('message');
  el.textContent = text;
  el.className = `message${kind ? ` ${kind}` : ''}`;
}

/** Message next to the buttons of the top bar, for actions that do not need an open subject. */
function showTop(text, kind = '') {
  const el = $('top-message');
  el.textContent = text;
  el.title = text;
  el.className = `top-message${kind ? ` ${kind}` : ''}`;
}

const NOTE = 'Verdicts and comments are only saved in the review folder. The agent reads them when you tell it "use diffdesk", or when you use Copy for agent.';
const NOTE_RUN = 'Verdicts and comments are only saved in the review folder. The agent reads them when you tell it "use diffdesk", or when you use Copy for agent or Run agent.';

/* Counts and title */

function renderMeta() {
  const m = state.meta;
  if (!m) return;
  const title = m.title || m.name || 'diffdesk';
  $('app-title').textContent = title;
  $('app-title').title = m.root ? `${title}\n${m.root}` : title;
  document.title = title;
  const total = m.counts?.total ?? 0;
  $('counter').textContent = `${reviewedOf(m.counts || {})} of ${total} reviewed`;
  const agent = m.counts?.by_agent_state || {};
  // A sent subject still waits for the agent: only an answer ends the wait.
  const waiting = (agent.waiting || 0) + (agent.sent || 0);
  $('waiting-count').textContent = `${waiting} waiting for the agent${agent.sent ? ` (${agent.sent} sent)` : ''}`;
  $('copy-waiting').disabled = !waiting;
  $('run-waiting').hidden = !m.agent_run;
  $('run-waiting').disabled = !waiting;
  $('handoff-note').textContent = m.agent_run ? NOTE_RUN : NOTE;
  if (m.agent_run && !hasToken()) {
    showTop('Saving needs the page link that diffdesk serve printed (with #token=). Open the page with that link.', 'error');
  }
  updateHandoffButtons();
}

async function refreshMeta() {
  state.meta = await api.meta();
  settings.setServerDefaults(state.meta.ui_defaults);
  renderMeta();
}

/* Opening subjects */

function sameSubject(a, b) {
  return a && b && a.id === b.id && (b.package == null || a.package === b.package);
}

/**
 * Show a modal question. Resolves to the `value` of the chosen button, or '' for Escape.
 *
 * @param {[string, string, string?][]} buttons `[value, label, class]`; the first one (the safe choice) has focus.
 */
function ask(title, text, buttons) {
  const dialog = $('ask-dialog');
  $('ask-title').textContent = title;
  $('ask-text').textContent = text;
  $('ask-buttons').replaceChildren(...buttons.map(([value, label, cls]) => h('button', { type: 'submit', value, class: cls, text: label })));
  dialog.returnValue = '';
  dialog.showModal();
  $('ask-buttons').firstElementChild?.focus();
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue), { once: true });
  });
}

/** Ask what to do with unsaved edits. Returns `true` when it is safe to leave. */
async function confirmLeave() {
  const dirty = diff.dirtyFiles();
  if (!dirty.length) return true;
  const names = dirty.map((f) => f.path).join(', ');
  const choice = await ask('Unsaved edits', dirty.length === 1
    ? `This file has edits that are not saved: ${names}.`
    : `${dirty.length} files have edits that are not saved: ${names}.`, [
    ['stay', 'Stay here'],
    ['discard', 'Discard edits', 'reject'],
    ['save', 'Save edits', 'save'],
  ]);
  if (choice === 'save') return saveEdits();
  if (choice === 'discard') {
    diff.discardAll();
    updateEditButtons();
    return true;
  }
  return false;
}

/**
 * Open a subject. Every way to change the subject comes here, so unsaved edits are always checked.
 *
 * @param {{id: string, package?: string, branch?: string, path?: string}} target
 * @param {{reveal?: boolean}} options `reveal` expands the tree to the subject.
 */
async function openSubject(target, { reveal = false } = {}) {
  if (sameSubject(state.current, target)) {
    if (target.path) {
      const i = diff.files.findIndex((f) => f.path === target.path);
      if (i >= 0 && i !== diff.index) await diff.showFile(i);
    }
    return true;
  }
  const restore = () => tree.setActive(state.current?.package, state.current?.id ?? null);
  if (!(await confirmLeave())) {
    restore();
    writeHash();
    return false;
  }
  const token = ++state.openToken;
  let s;
  try {
    s = await api.subject(target.id, target.package);
  } catch (err) {
    if (token === state.openToken) restore();
    showMessage(`Cannot open ${target.id}: ${err.message}`, 'error');
    return false;
  }
  if (token !== state.openToken) return false;
  state.current = s;
  $('empty').hidden = true;
  $('subject').hidden = false;
  $('comment').value = '';
  showMessage('');
  renderSubject(s);
  const isolable = Array.isArray(s.files) && s.files.length > 0;
  $('no-diff').hidden = isolable;
  $('diff-area').hidden = !isolable;
  $('subject').classList.toggle('no-diff-mode', !isolable);
  tree.setActive(s.package, s.id);
  if (reveal) tree.reveal(s.package, s.id, s.branch, s.repo);
  await diff.open(s, target.path);
  if (token === state.openToken) writeHash();
  updateEditButtons();
  return true;
}

/* Location hash: #s=<id>&p=<package>&f=<path> */

function writeHash() {
  const s = state.current;
  if (!s) return;
  const q = new URLSearchParams({ s: s.id, p: s.package ?? '' });
  const file = sameSubject(diff.subject, s) ? diff.current()?.path : null;
  if (file) q.set('f', file);
  history.replaceState(null, '', `#${q}`);
}

function openFromHash() {
  const q = new URLSearchParams(location.hash.slice(1));
  const id = q.get('s');
  if (!id) return;
  openSubject({ id, package: q.get('p') || undefined, path: q.get('f') || undefined }, { reveal: true });
}

/* Verdicts and edits */

function setBusy(busy) {
  state.busy = busy;
  for (const id of ['btn-accept', 'btn-reject', 'btn-change']) $(id).disabled = busy;
  updateEditButtons();
}

async function sendVerdict(verdict) {
  const s = state.current;
  if (!s || state.busy) return;
  setBusy(true);
  try {
    await api.review({ id: s.id, package: s.package, verdict, comment: $('comment').value });
    $('comment').value = '';
  } catch (err) {
    showMessage(`Cannot save the verdict: ${err.message}`, 'error');
    return;
  } finally {
    setBusy(false);
  }
  const saved = `Saved: ${VERDICT[verdict]} for ${s.id}.`;
  showMessage(saved, 'ok');
  if (settings.get('next_after_verdict') && sameSubject(state.current, s)) {
    try {
      const { item } = await api.next({ id: s.id, pkg: s.package, status: 'pending' });
      // Revealing a subject of another package clears the package filter, so clear its label too.
      if (item && tree.filter.pkg && item.package !== tree.filter.pkg) await filterPackage(null);
      if (!item) showMessage(`${saved} No pending subject is left.`, 'ok');
      else if (sameSubject(state.current, s) && await openSubject({ id: item.id, package: item.package, branch: item.branch }, { reveal: true })) {
        showMessage(`${saved} Opened the next pending subject, ${item.id}.`, 'ok');
      }
    } catch (err) {
      showMessage(`${saved} Cannot find the next pending subject: ${err.message}`, 'error');
    }
  }
  await refreshAll();
}

/** Put the focus in the comment box, where Cmd+Enter or Ctrl+Enter sends a change request. */
function focusComment() {
  if (!state.current) return;
  $('comment').focus();
  showMessage('Write what to change. Cmd+Enter or Ctrl+Enter sends the change request.');
}

/* Hand the review to an agent */

/** Show the prompt in a box to select and copy. Resolves to 'sent' when the person marks it sent. */
function showCopyBox(text) {
  const dialog = $('copy-dialog');
  $('copy-text').value = text;
  dialog.returnValue = '';
  dialog.showModal();
  $('copy-text').focus();
  $('copy-text').select();
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue), { once: true });
  });
}

/**
 * Copy the prompt of one subject, or of every waiting subject for `target` null, and mark it sent.
 *
 * @param {{id: string, package: string} | null} target
 * @param {(text: string, kind?: string) => void} report Where to show the result.
 */
async function copyForAgent(target, report, retried = false) {
  let res;
  try {
    res = await api.prompt(target?.id, target?.package);
  } catch (err) {
    report(`Cannot make the prompt: ${err.message}`, 'error');
    return;
  }
  if (!res.subjects.length) {
    report('No subject waits for the agent.');
    return;
  }
  const names = res.subjects.map((s) => s.id).join(', ');
  let copied = false;
  try {
    await navigator.clipboard.writeText(res.text);
    copied = true;
  } catch {
    // No clipboard access (for example no focus or no permission): show the text instead.
  }
  if (!copied && (await showCopyBox(res.text)) !== 'sent') {
    report(`Not marked as sent: ${names}.`);
    return;
  }
  try {
    await api.sent(res.subjects, res.state);
  } catch (err) {
    if (err.status === 409 && !retried) {
      // The review changed after the prompt was made: make it again from the new review.
      report('The review changed after the copy. Making the prompt again.');
      await copyForAgent(target, report, true);
      return;
    }
    report(`Cannot mark ${names} as sent: ${err.message}`, 'error');
    return;
  }
  report(copied ? `Copied the prompt for ${names}. Paste it into your agent.` : `Marked as sent: ${names}.`, 'ok');
  await refreshAll();
}

const waitsForAgent = (s) => s?.agent_state === 'waiting' || s?.agent_state === 'sent';

function copyCurrent() {
  const s = state.current;
  if (!s) return;
  if (!waitsForAgent(s)) showMessage(`${s.id} does not wait for the agent, so there is nothing to copy.`);
  else copyForAgent({ id: s.id, package: s.package }, showMessage);
}

/** Show Copy for agent and Run agent only for a subject that waits for the agent. */
function updateHandoffButtons() {
  const waits = waitsForAgent(state.current);
  $('btn-copy').hidden = !waits;
  $('btn-run').hidden = !waits || !state.meta?.agent_run;
}

/**
 * Start the agent command for one subject, or for every waiting subject for `target` null,
 * after the person confirms the folder and the command.
 */
async function runAgent(target, report) {
  let res;
  let command;
  try {
    [res, { command }] = await Promise.all([api.prompt(target?.id, target?.package), api.agentRuns()]);
  } catch (err) {
    report(`Cannot start the agent: ${err.message}`, 'error');
    return;
  }
  if (!res.subjects.length) {
    report('No subject waits for the agent.');
    return;
  }
  const names = res.subjects.map((s) => `${s.package}/${s.id}`).join(', ');
  const choice = await ask('Run the agent?', [
    `Folder: ${res.repo ?? 'none (the subjects are not in the top folder of one git work tree)'}`,
    `Command: ${command}`,
    `Subjects: ${names}`,
    'The agent gets the same text as Copy for agent on its standard input.',
  ].join('\n'), [
    ['cancel', 'Cancel'],
    ['run', 'Run agent', 'save'],
  ]);
  if (choice !== 'run') return;
  let run;
  try {
    run = await api.agentRun(res.subjects);
  } catch (err) {
    report(`Cannot start the agent: ${err.message}`, 'error');
    return;
  }
  report(`Started the agent in ${run.repo}. Click Refresh to see when it ends.`, 'ok');
  await refreshAll();
}

async function refreshRuns() {
  const box = $('runs');
  if (!state.meta?.agent_run) {
    box.hidden = true;
    return;
  }
  const { runs } = await api.agentRuns();
  box.hidden = !runs.length;
  box.replaceChildren(...runs.map((r) => h('div', {},
    `Agent in ${r.repo} for ${r.subjects.map((s) => s.id).join(', ')}: `,
    h('b', { text: r.running ? 'running' : `ended with exit code ${r.exit_code}` }),
    ', started ', timeEl(r.started_at, settings.get('date_format')),
    '. Log: ', h('code', { text: r.log }),
  )));
}

/* Line comments */

/**
 * Ask for the text of a line comment. Resolves to the text, or `null` for Cancel.
 *
 * @param {{title: string, place: string, line: string, text: string}} what
 */
function askLineComment({ title, place, line, text }) {
  const dialog = $('lc-dialog');
  $('lc-title').textContent = title;
  $('lc-place').textContent = place;
  $('lc-line').textContent = line;
  $('lc-text').value = text;
  dialog.returnValue = '';
  dialog.showModal();
  $('lc-text').focus();
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'save' ? $('lc-text').value : null), { once: true });
  });
}

const placeOf = (path, side, line) => `${path}, ${side === 'base' ? 'old' : 'new'} side, line ${line}`;

async function writeLineComment(s, body, done) {
  if (state.busy) return;
  setBusy(true);
  try {
    const res = await api.lineComment({ id: s.id, package: s.package, ...body });
    if (sameSubject(state.current, s)) {
      state.current.line_comments = res.line_comments;
      diff.setLineComments(res.line_comments);
    }
    showMessage(done, 'ok');
  } catch (err) {
    showMessage(`Cannot save the line comment: ${err.message}`, 'error');
  } finally {
    setBusy(false);
  }
}

/** Add a line comment at `line` of `pane` ('a' old, 'b' new), or at the cursor line. */
async function newLineComment(pane, line) {
  const s = state.current;
  if (!s || state.busy || $('diff-area').hidden) return;
  let target;
  try {
    target = await diff.commentTarget(pane, line);
  } catch (err) {
    showMessage(err.message, 'error');
    return;
  }
  const text = await askLineComment({
    title: 'New line comment', place: placeOf(target.path, target.side, target.line), line: target.text, text: '',
  });
  if (text == null || !sameSubject(state.current, s)) return;
  await writeLineComment(s, { path: target.path, side: target.side, line: target.line, text }, `Saved the line comment on line ${target.line}.`);
}

async function editLineComment(c) {
  const s = state.current;
  if (!s || state.busy) return;
  const text = await askLineComment({ title: 'Edit line comment', place: placeOf(c.path, c.side, c.line), line: c.line_text ?? '', text: c.text });
  if (text == null || !sameSubject(state.current, s)) return;
  await writeLineComment(s, { comment_id: c.comment_id, text }, `Saved the line comment on line ${c.line}.`);
}

async function deleteLineComment(c) {
  const s = state.current;
  if (!s || state.busy) return;
  const choice = await ask('Delete the line comment?', `${placeOf(c.path, c.side, c.line)}: ${c.text}`, [
    ['keep', 'Keep it'],
    ['delete', 'Delete', 'reject'],
  ]);
  if (choice !== 'delete' || !sameSubject(state.current, s)) return;
  await writeLineComment(s, { comment_id: c.comment_id, text: null }, `Deleted the line comment on line ${c.line}.`);
}

/* Changed blocks */

const EDGE_MESSAGES = ['This is the first change of the first file.', 'This is the last change of the last file.'];

function goToChange(dir) {
  state.moves = state.moves.then(async () => {
    if (!state.current || $('diff-area').hidden) return;
    if (!(await diff.goToChange(dir))) showMessage(EDGE_MESSAGES[dir > 0 ? 1 : 0]);
    else if (EDGE_MESSAGES.includes($('message').textContent)) showMessage('');
  }).catch((err) => showMessage(`Cannot move to the change: ${err.message}`, 'error'));
  return state.moves;
}

function showKeys() {
  settings.fillShortcuts($('keys-list'));
  $('keys-dialog').showModal();
}

/** Save every changed file of the subject. Returns `true` on success. */
async function saveEdits() {
  if (!state.current || state.busy) return false;
  setBusy(true);
  let saved;
  try {
    saved = await diff.save();
  } catch (err) {
    showMessage(`Cannot save the edit: ${err.message}`, 'error');
    return false;
  } finally {
    setBusy(false);
  }
  showMessage(saved.length ? `Saved edit: ${saved.join(', ')}.` : 'No unsaved edits.', saved.length ? 'ok' : '');
  if (saved.length) refreshAll();
  return true;
}

async function discardEdit() {
  const action = diff.discardAction();
  const f = diff.current();
  if (!action || !f || state.busy) return;
  if (action === 'remove') {
    const choice = await ask('Remove the saved edit?', `The right side of ${f.path} shows the original new code again. Your saved edit file is deleted.`, [
      ['keep', 'Keep the edit'],
      ['remove', 'Remove the edit', 'reject'],
    ]);
    if (choice !== 'remove') return;
  }
  setBusy(true);
  try {
    await diff.discard();
    showMessage(action === 'remove' ? `Removed the saved edit of ${f.path}.` : `Discarded the unsaved changes in ${f.path}.`, 'ok');
  } catch (err) {
    showMessage(`Cannot remove the edit: ${err.message}`, 'error');
    return;
  } finally {
    setBusy(false);
  }
  if (action === 'remove') refreshAll();
}

function updateEditButtons() {
  updateHandoffButtons();
  const save = $('btn-save');
  const discard = $('btn-discard');
  if (!state.current) return;
  save.disabled = state.busy || !diff.dirtyFiles().length;
  const action = diff.discardAction();
  discard.disabled = state.busy || !action;
  discard.title = action === 'remove'
    ? 'Remove the saved edit of this file and show the original new code'
    : 'Undo the unsaved changes in this file';
}

/* Refresh: on Refresh, on tab focus and after every write. No timers. */

async function refreshCurrent() {
  const old = state.current;
  if (!old) return;
  let s;
  try {
    s = await api.subject(old.id, old.package);
  } catch (err) {
    showMessage(`The subject ${old.id} cannot be read now: ${err.message}`, 'error');
    return;
  }
  if (state.current !== old) return;
  state.current = s;
  const key = (x) => JSON.stringify([x.repo, x.base, x.head, (x.files || []).map((f) => (typeof f === 'string' ? f : f.path))]);
  const strip = ({ review, files, status, edited, line_comments, agent_state, sent_at, answered_by, ...rest }) => JSON.stringify(rest);
  if (strip(s) !== strip(old)) {
    renderSubject(s);
  } else {
    renderStatus(s);
    renderLastVerdict(s);
  }
  if (key(s) !== key(old)) {
    if (diff.dirtyFiles().length) {
      showMessage('The commits or files of this subject changed on disk. Save or discard your edits, then open it again.', 'error');
    } else {
      await diff.open(s, diff.current()?.path);
    }
  } else {
    diff.updateFiles(s.files);
    diff.setLineComments(s.line_comments);
  }
  updateEditButtons();
}

async function refreshOverview() {
  if (state.view === 'flow' && state.flow) await state.flow.refresh();
  if (state.view === 'treemap' && state.treemap) await state.treemap.refresh(tree.filter.pkg);
}

function refreshAll() {
  state.refreshing ||= (async () => {
    try {
      await Promise.all([refreshMeta().then(refreshRuns), tree.refresh(), refreshCurrent(), refreshOverview()]);
    } catch (err) {
      showMessage(`Refresh failed: ${err.message}`, 'error');
    } finally {
      state.refreshing = null;
    }
  })();
  return state.refreshing;
}

/* Overview views */

async function showView(view) {
  state.view = view;
  for (const btn of document.querySelectorAll('[data-view]')) btn.setAttribute('aria-selected', String(btn.dataset.view === view));
  for (const name of ['tree', 'flow', 'treemap']) $(`view-${name}`).hidden = name !== view;
  try {
    if (view === 'flow') {
      if (!state.flow) {
        const { FlowView } = await import('./js/flow.js');
        state.flow = new FlowView($('view-flow'), { onSelect: (pkg) => filterPackage(pkg) });
      }
      await state.flow.refresh(tree.filter.pkg);
    } else if (view === 'treemap') {
      if (!state.treemap) {
        const { TreemapView } = await import('./js/treemap.js');
        state.treemap = new TreemapView($('view-treemap'), {
          onOpen: (item) => openSubject({ id: item.id, package: item.package, branch: item.branch }, { reveal: true }),
        });
      }
      await state.treemap.refresh(tree.filter.pkg);
    }
  } catch (err) {
    showMessage(`Cannot show the ${view} view: ${err.message}`, 'error');
  }
}

async function filterPackage(pkg) {
  $('pkg-filter').hidden = !pkg;
  $('pkg-filter-name').textContent = pkg || '';
  await tree.setPackage(pkg);
  state.flow?.setSelected(pkg);
  if (pkg) await showView('tree');
  else if (state.view !== 'tree') await refreshOverview();
}

/* Settings */

function syncEditorToggle() {
  const kind = settings.get('editor');
  for (const btn of document.querySelectorAll('[data-editor]')) btn.setAttribute('aria-pressed', String(btn.dataset.editor === kind));
}

settings.onChange((keys) => {
  if (keys.includes('editor')) syncEditorToggle();
  if (keys.includes('ui_font_size')) {
    tree.remeasure();
    if (state.view === 'flow' && state.flow?.data) state.flow.render();
  }
  if (keys.some((k) => k === 'theme' || k === 'accent' || k === 'ui_font_size')) state.treemap?.redraw();
  if (keys.includes('date_format') && state.current) renderLastVerdict(state.current);
  diff.applySettings(keys);
});

/* Events */

$('btn-accept').addEventListener('click', () => sendVerdict('accept'));
$('btn-reject').addEventListener('click', () => sendVerdict('reject'));
$('btn-change').addEventListener('click', () => sendVerdict('change'));
$('btn-save').addEventListener('click', () => saveEdits());
$('btn-discard').addEventListener('click', () => discardEdit());
$('btn-copy').addEventListener('click', () => copyCurrent());
$('btn-run').addEventListener('click', () => state.current && runAgent(state.current, showMessage));
$('copy-waiting').addEventListener('click', () => copyForAgent(null, showTop));
$('run-waiting').addEventListener('click', () => runAgent(null, showTop));
$('refresh').addEventListener('click', () => refreshAll());
$('pkg-filter-clear').addEventListener('click', () => filterPackage(null));
for (const btn of document.querySelectorAll('[data-view]')) btn.addEventListener('click', () => showView(btn.dataset.view));
for (const btn of document.querySelectorAll('[data-editor]')) btn.addEventListener('click', () => settings.set('editor', btn.dataset.editor));

const runFilter = () => tree.setFilter({ q: $('q').value.trim(), status: $('status-filter').value });
$('q').addEventListener('input', runFilter);
$('status-filter').addEventListener('change', runFilter);

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && state.meta) refreshAll();
});

window.addEventListener('beforeunload', (e) => {
  if (diff.dirtyFiles().length) {
    e.preventDefault();
    e.returnValue = '';
  }
});

window.addEventListener('hashchange', () => {
  const q = new URLSearchParams(location.hash.slice(1));
  if (q.get('s') && !sameSubject(state.current, { id: q.get('s'), package: q.get('p') || undefined })) openFromHash();
});

$('prev-change').addEventListener('click', () => goToChange(-1));
$('next-change').addEventListener('click', () => goToChange(1));
$('comment').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey) {
    e.preventDefault();
    sendVerdict('change');
  } else if (e.key === 'Escape') {
    e.preventDefault();
    $('comment').blur();
  }
});
$('lc-text').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey) {
    e.preventDefault();
    $('lc-dialog').querySelector('button[value="save"]').click();
  }
});

// `key` is matched without Alt; `code` (the physical key) with Alt, because Option+letter types
// a character on macOS. `once` keys ignore auto-repeat, so a held key acts on one subject once.
const KEYS = [
  { key: 'j', code: 'KeyJ', run: () => tree.step(1) },
  { key: 'n', code: 'KeyN', run: () => tree.step(1) },
  { key: 'k', code: 'KeyK', run: () => tree.step(-1) },
  { key: 'p', code: 'KeyP', run: () => tree.step(-1) },
  { key: ']', code: 'BracketRight', run: () => goToChange(1) },
  { key: '[', code: 'BracketLeft', run: () => goToChange(-1) },
  { key: 'a', code: 'KeyA', once: true, run: () => sendVerdict('accept') },
  { key: 'r', code: 'KeyR', once: true, run: () => sendVerdict('reject') },
  { key: 'c', code: 'KeyC', once: true, run: () => focusComment() },
  { key: 'm', code: 'KeyM', run: () => newLineComment() },
  { key: 'y', code: 'KeyY', once: true, run: () => copyCurrent() },
  { key: '?', code: 'Slash', shift: true, run: () => showKeys() },
];

// Capture phase, so the editors do not act on these keys first. Windows AltGr is Ctrl+Alt.
document.addEventListener('keydown', (e) => {
  if (e.metaKey || e.ctrlKey || e.defaultPrevented || e.isComposing) return;
  const t = e.target instanceof Element ? e.target : null;
  if (t?.closest('dialog, .cm-panels, .find-widget')) return;
  const inEditor = Boolean(t?.closest('.cm-editor, .monaco-editor'));
  if (!inEditor && t?.closest('input, textarea, select, [contenteditable]')) return;
  const action = e.altKey
    ? KEYS.find((k) => k.code === e.code && Boolean(k.shift) === e.shiftKey)
    : !inEditor && KEYS.find((k) => k.key === e.key);
  if (!action) return;
  e.preventDefault();
  e.stopPropagation();
  if (!(e.repeat && action.once)) action.run();
}, true);

/* Start */

async function start() {
  settings.init();
  syncEditorToggle();
  initWhyPanel();
  try {
    await refreshMeta();
    await Promise.all([tree.load(), refreshRuns()]);
  } catch (err) {
    $('counter').textContent = 'Cannot load subjects';
    showMessage(err.message, 'error');
    $('empty').textContent = `Cannot load subjects: ${err.message}`;
    return;
  }
  openFromHash();
}

start();
