// File tabs, the diff editor (CodeMirror or Monaco), hunk mode and edit state of one subject.
import { api } from './api.js';
import { $, h, frameOnce, timeEl } from './dom.js';
import * as settings from './settings.js';
import { hunkExcerpt } from './hunks.js';
import { lineMapper, lineTotal, splitLines } from './linemap.js';

const EDITORS = {
  codemirror: () => import('./editor-cm.js'),
  monaco: () => import('./editor-monaco.js'),
};
const LANGUAGE_BY_EXT = {
  py: 'python', pyi: 'python', rs: 'rust', md: 'markdown', toml: 'toml', yaml: 'yaml', yml: 'yaml',
};
const REBUILD_KEYS = ['editor', 'full_diff_limit'];
const EDITOR_KEYS = [
  'layout', 'word_wrap', 'ignore_whitespace', 'collapse_unchanged', 'context_lines',
  'theme', 'code_font', 'code_font_size', 'reduced_motion',
];

function languageOf(path) {
  const ext = path.split('/').pop().split('.').pop().toLowerCase();
  return LANGUAGE_BY_EXT[ext] || 'plaintext';
}

const short = (sha) => (sha ? String(sha).slice(0, 10) : 'none');
const lineCount = (f) => Math.max(Number(f.lines_base) || 0, Number(f.lines_head) || 0);
const SIDE_LABEL = { base: 'Old side', head: 'New side' };
const FULL_SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

export class DiffView {
  /**
   * @param {{onDirtyChange: () => void, onSave: () => void, onFile: () => void,
   *   onGutter: (pane: string, line: number) => void, onEditComment: (c: object) => void,
   *   onDeleteComment: (c: object) => void}} hooks
   */
  constructor(hooks) {
    this.hooks = hooks;
    this.tabs = $('file-tabs');
    this.info = $('file-info');
    this.host = $('editor');
    this.outside = $('lc-outside');
    this.subject = null;
    this.comments = [];
    this.files = [];
    this.index = -1;
    this.editor = null;
    this.editorKind = null;
    this.token = 0;
    this.changed = frameOnce(() => {
      this.renderTabs();
      this.hooks.onDirtyChange();
    });
    this.tabs.addEventListener('click', (e) => {
      const tab = e.target.closest('[data-i]');
      if (tab) this.showFile(Number(tab.dataset.i));
    });
    this.info.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-action]');
      if (!btn) return;
      if (btn.dataset.action === 'full') this.loadFullFile();
      else if (btn.dataset.action === 'codemirror') settings.set('editor', 'codemirror');
    });
  }

  editorOptions() {
    return {
      layout: settings.get('layout'),
      wrap: settings.get('word_wrap'),
      ignoreWhitespace: settings.get('ignore_whitespace'),
      collapse: settings.get('collapse_unchanged'),
      context: settings.get('context_lines'),
      theme: settings.resolvedTheme(),
      fontFamily: settings.get('code_font'),
      fontSize: settings.get('code_font_size'),
      reducedMotion: settings.reducedMotion(),
    };
  }

  /** Show `subject`; the caller has already dealt with unsaved edits of the previous one. */
  async open(subject, path) {
    this.token++;
    this.subject = subject;
    this.comments = subject.line_comments || [];
    this.files = (subject.files || []).map((f) => ({
      ...(typeof f === 'string' ? { path: f } : f),
      mode: null, data: null, excerpt: null, context: null, saved: null, clean: null, current: null, forceFull: false,
    }));
    this.index = -1;
    if (!this.files.length) {
      this.clear();
      return;
    }
    const i = path ? this.files.findIndex((f) => f.path === path) : 0;
    await this.showFile(Math.max(i, 0));
  }

  /** Update per-file flags after a refresh, keeping loaded text and unsaved edits. */
  updateFiles(files) {
    for (const fresh of files || []) {
      if (typeof fresh !== 'object') continue;
      const f = this.files.find((x) => x.path === fresh.path);
      if (f) Object.assign(f, { lines_added: fresh.lines_added, lines_deleted: fresh.lines_deleted, edited: fresh.edited });
    }
    this.renderTabs();
  }

  current() {
    return this.files[this.index] || null;
  }

  /** Copy the editor text into the shown file. */
  capture() {
    const f = this.current();
    if (f && f.mode === 'full' && f.data && this.editor) f.current = this.editor.value();
  }

  // `clean` is the saved text as the editor returns it. Editors may normalise line endings,
  // so comparing with the raw server text would mark untouched files as changed.
  isDirty(f) {
    return f.mode === 'full' && f.current != null && f.current !== f.clean;
  }

  dirtyFiles() {
    this.capture();
    return this.files.filter((f) => this.isDirty(f));
  }

  wantsHunks(f) {
    if (f.forceFull || this.isDirty(f)) return false;
    return lineCount(f) > settings.get('full_diff_limit');
  }

  async showFile(i) {
    const f = this.files[i];
    if (!f) return;
    this.capture();
    this.index = i;
    const token = ++this.token;
    const mode = this.wantsHunks(f) ? 'hunks' : 'full';
    const context = settings.get('context_lines');
    const ignoreWhitespace = settings.get('ignore_whitespace');
    this.renderTabs();
    this.info.textContent = 'Loading the diff...';
    try {
      if (f.mode !== mode || !f.data
        || (mode === 'hunks' && (f.context !== context || f.ignoreWhitespace !== ignoreWhitespace))) {
        const s = this.subject;
        const data = await api.diff({
          id: s.id, pkg: s.package, path: f.path, mode, context, ignoreWhitespace, base: s.base, head: s.head,
        });
        if (token !== this.token) return;
        f.mode = mode;
        f.data = data;
        if (mode === 'full') {
          f.saved = data.edit ?? data.head ?? '';
          if (f.current == null) {
            f.current = f.saved;
            f.clean = f.saved;
          }
          f.edited = data.edit != null;
        } else {
          f.excerpt = hunkExcerpt(data.hunks || []);
          f.context = context;
          f.ignoreWhitespace = ignoreWhitespace;
        }
      }
      if (f.data.binary) {
        this.editor?.destroy();
        this.editor = null;
        this.editorKind = null;
        this.host.replaceChildren(h('div', { class: 'editor-note', text: 'This is a binary file. There is no text diff.' }));
        this.info.replaceChildren();
        this.outside.replaceChildren();
      } else {
        await this.ensureEditor();
        if (token !== this.token) return;
        this.showInEditor(f);
        this.renderInfo();
        await this.renderComments();
      }
    } catch (err) {
      if (token !== this.token) return;
      this.showError(err);
    }
    this.renderTabs();
    this.hooks.onDirtyChange();
    this.hooks.onFile();
  }

  /** Show `f` in the editor; for an unchanged file, take the editor's text as the clean text. */
  showInEditor(f) {
    const clean = f.mode === 'full' && !this.isDirty(f);
    this.editor.show(this.docFor(f), this.editorOptions());
    if (clean) {
      f.current = this.editor.value();
      f.clean = f.current;
    }
  }

  docFor(f) {
    if (f.mode === 'hunks') {
      const x = f.excerpt;
      return {
        original: x.original, modified: x.modified, language: languageOf(f.path),
        readOnly: true, numbersA: x.numbersA, numbersB: x.numbersB,
      };
    }
    const language = f.data.language && f.data.language !== 'plaintext' ? f.data.language : languageOf(f.path);
    return { original: f.data.base ?? '', modified: f.current, language, readOnly: f.data.head == null };
  }

  async ensureEditor() {
    const kind = settings.get('editor');
    if (this.editor && this.editorKind === kind) return this.editor;
    this.editor?.destroy();
    this.editor = null;
    this.editorKind = null;
    this.host.replaceChildren(h('div', { class: 'editor-note', text: kind === 'monaco' ? 'Loading Monaco from cdn.jsdelivr.net...' : 'Loading the editor...' }));
    const mod = await EDITORS[kind]();
    await mod.ready?.();
    const editor = new mod.Editor(this.host, {
      onChange: () => this.changed(),
      onSave: () => this.hooks.onSave(),
      onGutter: (pane, line) => this.hooks.onGutter(pane, line),
    });
    if (settings.get('editor') !== kind) {
      editor.destroy();
      return this.ensureEditor();
    }
    this.host.replaceChildren();
    this.editor = editor;
    this.editorKind = kind;
    return editor;
  }

  showError(err) {
    this.editor?.destroy();
    this.editor = null;
    this.editorKind = null;
    const monaco = settings.get('editor') === 'monaco';
    this.host.replaceChildren(h('div', { class: 'editor-note error', text: `Cannot show the diff: ${err.message}` }));
    this.info.replaceChildren(monaco ? h('button', { type: 'button', 'data-action': 'codemirror', text: 'Use CodeMirror' }) : '');
  }

  clear() {
    this.token++;
    this.editor?.destroy();
    this.editor = null;
    this.editorKind = null;
    this.host.replaceChildren();
    this.tabs.replaceChildren();
    this.info.replaceChildren();
    this.outside.replaceChildren();
  }

  /** React to changed settings without losing unsaved text. */
  applySettings(keys) {
    const f = this.current();
    if (!f) return;
    if (keys.some((k) => REBUILD_KEYS.includes(k))
      || (f.mode === 'hunks' && (keys.includes('context_lines') || keys.includes('ignore_whitespace')))) {
      this.showFile(this.index);
    } else if (keys.some((k) => EDITOR_KEYS.includes(k))) {
      this.editor?.update(this.editorOptions());
      this.renderComments();
    } else if (keys.includes('date_format')) {
      this.renderComments();
    }
  }

  /* Line comments */

  /** Replace the line comments of the subject (after a write or a refresh). */
  setLineComments(list) {
    const next = list || [];
    if (JSON.stringify(next) === JSON.stringify(this.comments)) return;
    this.comments = next;
    this.renderTabs();
    this.renderComments();
  }

  commentNode(c, moved) {
    return h('div', { class: 'lc', dataset: { cid: c.comment_id } },
      h('div', { class: 'lc-head' },
        h('b', { text: `${SIDE_LABEL[c.side] || c.side}, line ${c.line}` }),
        timeEl(c.at, settings.get('date_format')),
        moved ? h('span', { class: 'lc-note', text: 'Your edit changed this line.' }) : null,
        h('span', { class: 'grow' }),
        h('button', { type: 'button', class: 'link', text: 'Edit', onclick: () => this.hooks.onEditComment(c) }),
        h('button', { type: 'button', class: 'link', text: 'Delete', onclick: () => this.hooks.onDeleteComment(c) })),
      h('div', { class: 'lc-text', text: c.text }));
  }

  /**
   * Place the line comments of the shown file in the editor panes.
   *
   * The left pane shows the base text and the right pane the head text, or the person's edit of it.
   * Head lines are mapped through a line diff to the shown text. In hunk mode the excerpt line
   * numbers give the place. In the inline layout, base comments go to the matching new line.
   * Comments with no place in the shown text are listed below the file information.
   */
  async renderComments() {
    const f = this.current();
    const editor = this.editor;
    if (!f || !f.data || f.data.binary || !editor) return;
    const token = this.token;
    const list = this.comments.filter((c) => c.path === f.path);
    const doc = this.docFor(f);
    const modified = f.mode === 'full' ? editor.value() : doc.modified;
    const inline = settings.get('layout') === 'inline';
    const folded = f.mode === 'full' && settings.get('collapse_unchanged');
    const context = settings.get('context_lines');
    const s = this.subject;
    const items = [];
    const outside = [];
    let headMap = null;
    let baseMap = null;
    for (const c of list) {
      let pane = c.side === 'base' ? 'a' : 'b';
      let line = c.line;
      let moved = false;
      // A comment made before the subject was pointed at other commits has no place in this diff.
      const sha = pane === 'a' ? s.base : s.head;
      if (FULL_SHA.test(sha ?? '') && c.commit && c.commit !== sha) {
        outside.push(c);
        continue;
      }
      if (f.mode === 'hunks') {
        const numbers = pane === 'a' ? f.excerpt.numbersA : f.excerpt.numbersB;
        line = numbers.indexOf(String(c.line)) + 1;
      } else if (pane === 'b') {
        headMap ||= await lineMapper(f.data.head ?? '', modified);
        const m = headMap.aToB(c.line);
        line = m.line;
        moved = !m.exact;
      }
      const total = splitLines(pane === 'a' ? doc.original : modified).length;
      if (line < 1 || line > total) {
        outside.push(c);
        continue;
      }
      if (folded || (pane === 'a' && inline)) baseMap ||= await lineMapper(doc.original, modified);
      // Folding keeps `context` lines around each change. A line farther away can be folded,
      // and then its comment would not show, so the list above the editor takes it.
      if (folded && !baseMap.near(pane === 'a' ? 'A' : 'B', line, context)) {
        outside.push(c);
        continue;
      }
      if (pane === 'a' && inline) {
        line = baseMap.aToB(line).line;
        pane = 'b';
      }
      items.push({ key: `${c.comment_id}\n${c.at}\n${c.text}\n${moved}\n${settings.get('date_format')}`, pane, line, node: () => this.commentNode(c, moved) });
    }
    if (token !== this.token || editor !== this.editor) return;
    editor.setComments(items);
    this.outside.replaceChildren(...(outside.length
      ? [h('div', {
        class: 'lc-outside-head',
        text: f.mode === 'hunks'
          ? 'Line comments outside the shown hunks, or on other commits:'
          : 'Line comments on other commits, on folded lines, or on lines that this file does not have now:',
      }),
        ...outside.map((c) => this.commentNode(c, false))]
      : []));
  }

  /**
   * The place of a new line comment at `line` of `pane` ('a' old, 'b' new), or at the cursor.
   *
   * @returns {Promise<{path: string, side: string, line: number, text: string}>}
   * @throws {Error} with a message for the person when the line cannot take a comment.
   */
  async commentTarget(pane, line) {
    const f = this.current();
    if (!f || !f.data) throw new Error('Open a file of the subject first.');
    if (f.data.binary || !this.editor) throw new Error('This is a binary file. It has no lines to comment on.');
    if (pane == null) {
      const cursor = this.editor.cursor();
      if (!cursor) throw new Error('Open a file of the subject first.');
      ({ pane, line } = cursor);
    }
    const side = pane === 'a' ? 'base' : 'head';
    if (f.mode === 'hunks') {
      const x = f.excerpt;
      const real = Number((pane === 'a' ? x.numbersA : x.numbersB)[line - 1]);
      if (!real) throw new Error('This is a hunk header. Choose a line of code.');
      return { path: f.path, side, line: real, text: splitLines(pane === 'a' ? x.original : x.modified)[line - 1] };
    }
    const text = pane === 'a' ? f.data.base : f.data.head;
    if (text == null) throw new Error(`${f.path} does not exist on the ${pane === 'a' ? 'old' : 'new'} side.`);
    let real = line;
    if (pane === 'b') {
      const m = (await lineMapper(text, this.editor.value())).bToA(line);
      if (!m.exact) {
        throw new Error(`Your edit changed line ${line}, so commit ${short(this.subject.head)} has no such line. Write about it in the comment box.`);
      }
      real = m.line;
    }
    if (real > lineTotal(text)) throw new Error(`Line ${real} is after the last line of ${f.path}.`);
    return { path: f.path, side, line: real, text: splitLines(text)[real - 1] };
  }

  /* Changed blocks */

  /**
   * Move to the next (`dir` 1) or previous (`dir` -1) changed block. After the last block of a
   * file, go to the first block of the next file (the last block of the previous file for -1).
   * Returns `false` if there is no block in that direction.
   */
  async goToChange(dir) {
    const f = this.current();
    if (!f) return false;
    if (this.editor && f.data && !f.data.binary && await this.editor.goToChange(dir)) return true;
    const i = this.index + dir;
    if (i < 0 || i >= this.files.length) return false;
    await this.showFile(i);
    if (this.index !== i) return false;
    if (this.editor && this.current().data && !this.current().data.binary) await this.editor.goToEdge(dir);
    return true;
  }

  loadFullFile() {
    const f = this.current();
    if (!f) return;
    f.forceFull = true;
    this.showFile(this.index);
  }

  /** Save every changed file. Returns the saved paths. */
  async save() {
    const dirty = this.dirtyFiles();
    const saved = [];
    try {
      for (const f of dirty) {
        const content = f.current;
        await api.edit({ id: this.subject.id, package: this.subject.package, path: f.path, content });
        f.saved = content;
        f.clean = content;
        f.edited = true;
        f.data.edit = content;
        saved.push(f.path);
      }
    } finally {
      this.renderTabs();
      this.renderInfo();
    }
    return saved;
  }

  /** What Discard edit does for the shown file: 'revert', 'remove' or `null` (nothing). */
  discardAction() {
    const f = this.current();
    if (!f || f.mode !== 'full') return null;
    if (this.isDirty(f)) return 'revert';
    return f.edited ? 'remove' : null;
  }

  /** Revert unsaved changes of the shown file, or remove its saved edit. */
  async discard() {
    this.capture();
    const f = this.current();
    const action = this.discardAction();
    if (action === 'remove') {
      await api.edit({ id: this.subject.id, package: this.subject.package, path: f.path, content: null });
      f.edited = false;
      f.data.edit = null;
      f.saved = f.data.head ?? '';
    }
    if (action) {
      f.current = f.saved;
      f.clean = f.saved;
      if (this.editor) this.showInEditor(f);
      this.renderTabs();
      this.renderInfo();
      this.renderComments();
    }
    return action;
  }

  /** Forget unsaved changes in every file (used when leaving the subject). */
  discardAll() {
    for (const f of this.files) {
      if (f.mode === 'full') f.current = f.clean;
    }
  }

  renderTabs() {
    this.tabs.replaceChildren(...this.files.map((f, i) => {
      const active = i === this.index;
      const comments = this.comments.filter((c) => c.path === f.path).length;
      return h('button', {
        type: 'button', role: 'tab', class: `tab${active ? ' active' : ''}`,
        'aria-selected': String(active), title: f.path, dataset: { i: String(i) },
      },
      f.path,
      f.lines_added != null ? h('span', { class: 'add', text: ` +${f.lines_added}` }) : null,
      f.lines_deleted != null ? h('span', { class: 'del', text: ` −${f.lines_deleted}` }) : null,
      f.edited ? h('span', { class: 'mark', text: 'edited' }) : null,
      comments ? h('span', { class: 'mark', text: `${comments} line comment${comments === 1 ? '' : 's'}` }) : null,
      this.isDirty(f) || (active && f.mode === 'full' && this.editor && f.data && this.editor.value() !== f.clean)
        ? h('span', { class: 'mark dirty', text: 'unsaved' }) : null);
    }));
  }

  renderInfo() {
    const f = this.current();
    const s = this.subject;
    if (!f || !s || !f.data) return;
    if (f.mode === 'hunks') {
      const lines = lineCount(f);
      const n = f.data.hunks?.length ?? 0;
      this.info.replaceChildren(
        h('span', { class: 'mode', text: 'Hunk mode' }),
        ` ${n} changed region${n === 1 ? '' : 's'}, ${f.context} context line${f.context === 1 ? '' : 's'}. `
        + `The file has ${lines.toLocaleString()} lines, more than the Full diff limit (${settings.get('full_diff_limit').toLocaleString()}). Read-only. `
        + (f.edited ? 'Your saved edit is not shown in hunk mode. ' : ''),
        h('button', { type: 'button', 'data-action': 'full', text: 'Load full file' }),
      );
      return;
    }
    const right = f.data.head == null
      ? 'The file is deleted at '
      : f.edited ? 'Right: your saved edit of ' : 'Right: ';
    this.info.replaceChildren(
      'Left: ', h('code', { text: short(s.base) }), ' (read-only). ', right, h('code', { text: short(s.head) }),
      f.data.head == null ? ' (read-only).' : ' (editable).',
    );
  }
}
