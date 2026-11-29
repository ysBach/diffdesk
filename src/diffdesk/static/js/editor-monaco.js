// Monaco diff editor, loaded from the CDN only when the user chooses it.
const MONACO_BASE = 'https://cdn.jsdelivr.net/npm/monaco-editor@0.52.2/min';
// The server's language names are used as Monaco language IDs. Monaco has no TOML mode, and it
// shows an unknown ID as plain text.
const LANGUAGE = { toml: 'ini' };
const THEME = { light: 'vs', dark: 'vs-dark', contrast: 'hc-black' };

let loading = null;

/** Load Monaco from the CDN (first call only). `Editor` needs it. */
export function ready() {
  if (window.monaco?.editor) return Promise.resolve(window.monaco);
  loading ||= new Promise((resolve, reject) => {
    const fail = () => {
      loading = null;
      reject(new Error('Monaco did not load from cdn.jsdelivr.net. Check the network connection, or use CodeMirror.'));
    };
    const script = document.createElement('script');
    script.src = `${MONACO_BASE}/vs/loader.js`;
    script.onerror = () => {
      script.remove();
      fail();
    };
    script.onload = () => {
      const worker = `self.MonacoEnvironment = { baseUrl: '${MONACO_BASE}/' };`
        + `importScripts('${MONACO_BASE}/vs/base/worker/workerMain.js');`;
      window.MonacoEnvironment = {
        getWorkerUrl: () => `data:text/javascript;charset=utf-8,${encodeURIComponent(worker)}`,
      };
      window.require.config({ paths: { vs: `${MONACO_BASE}/vs` } });
      window.require(['vs/editor/editor.main'], () => resolve(window.monaco), fail);
    };
    document.head.append(script);
  });
  return loading;
}


/** First and last line of each changed block on one side; a block with no lines there sits at the line before it. */
function blocks(changes, pane) {
  return (changes || []).map((c) => {
    const [start, end] = pane === 'a'
      ? [c.originalStartLineNumber, c.originalEndLineNumber]
      : [c.modifiedStartLineNumber, c.modifiedEndLineNumber];
    const first = end === 0 ? Math.max(start, 1) : start;
    return { first, last: end === 0 ? first : end };
  });
}

export class Editor {
  constructor(host, hooks) {
    this.monaco = window.monaco;
    this.host = host;
    this.hooks = hooks;
    this.editor = null;
    this.models = null;
    this.listener = null;
    this.doc = null;
    this.options = null;
    // The side ('a' old, 'b' new) that had the focus last; keys act on it.
    this.pane = 'b';
    this.comments = [];
    this.zones = { a: [], b: [] };
    this.diffReady = false;
    this.waiters = [];
  }

  editorOptions(o) {
    return {
      renderSideBySide: o.layout !== 'inline',
      useInlineViewWhenSpaceIsLimited: false,
      ignoreTrimWhitespace: o.ignoreWhitespace,
      wordWrap: o.wrap ? 'on' : 'off',
      diffWordWrap: o.wrap ? 'on' : 'off',
      fontFamily: o.fontFamily,
      fontSize: o.fontSize,
      hideUnchangedRegions: { enabled: o.collapse, contextLineCount: o.context },
      smoothScrolling: !o.reducedMotion,
      originalEditable: false,
    };
  }

  panes() {
    return [['a', this.editor.getOriginalEditor()], ['b', this.editor.getModifiedEditor()]];
  }

  /** `false` for hunk header lines, which have no line number. */
  canComment(pane, line) {
    const numbers = pane === 'a' ? this.doc?.numbersA : this.doc?.numbersB;
    return Boolean(line) && (!numbers || Boolean(numbers[line - 1]));
  }

  create(options) {
    const m = this.monaco;
    this.editor = m.editor.createDiffEditor(this.host, {
      automaticLayout: true,
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      glyphMargin: true,
      theme: THEME[options.theme] || 'vs',
      ...this.editorOptions(options),
    });
    this.editor.getModifiedEditor().addCommand(m.KeyMod.CtrlCmd | m.KeyCode.KeyS, () => this.hooks.onSave());
    this.editor.onDidUpdateDiff(() => {
      const changes = this.editor.getLineChanges();
      // setModel fires this event once before the new diff is computed; that call has no result.
      if (!changes) return;
      this.diffReady = true;
      for (const resolve of this.waiters.splice(0)) resolve(changes);
    });
    const T = m.editor.MouseTargetType;
    const gutter = new Set([T.GUTTER_GLYPH_MARGIN, T.GUTTER_LINE_NUMBERS, T.GUTTER_LINE_DECORATIONS]);
    for (const [pane, ed] of this.panes()) {
      const hover = ed.createDecorationsCollection();
      let hovered = 0;
      ed.onMouseMove((e) => {
        const line = gutter.has(e.target.type) ? e.target.position?.lineNumber : 0;
        const shown = this.canComment(pane, line) ? line : 0;
        if (shown === hovered) return;
        hovered = shown;
        hover.set(shown ? [{
          range: new m.Range(shown, 1, shown, 1),
          options: { glyphMarginClassName: 'lc-add-glyph', glyphMarginHoverMessage: { value: 'Add a line comment' } },
        }] : []);
      });
      ed.onMouseLeave(() => {
        hovered = 0;
        hover.clear();
      });
      ed.onMouseDown((e) => {
        const line = e.target.position?.lineNumber;
        if (e.target.type === T.GUTTER_GLYPH_MARGIN && this.canComment(pane, line)) this.hooks.onGutter(pane, line);
      });
      ed.onDidFocusEditorText(() => { this.pane = pane; });
    }
  }

  show(doc, options) {
    const m = this.monaco;
    this.doc = doc;
    if (!this.editor) this.create(options);
    else this.update(options);
    this.options = options;
    this.clearZones();
    this.comments = [];
    this.diffReady = false;
    for (const resolve of this.waiters.splice(0)) resolve(null);
    const language = LANGUAGE[doc.language] ?? doc.language ?? 'plaintext';
    const old = this.models;
    this.models = {
      original: m.editor.createModel(doc.original, language),
      modified: m.editor.createModel(doc.modified, language),
    };
    this.editor.setModel(this.models);
    this.listener?.dispose();
    this.listener = this.models.modified.onDidChangeContent(() => this.hooks.onChange());
    const numbers = (list) => ({ lineNumbers: list ? (n) => list[n - 1] ?? '' : 'on' });
    this.editor.getOriginalEditor().updateOptions(numbers(doc.numbersA));
    this.editor.getModifiedEditor().updateOptions({ ...numbers(doc.numbersB), readOnly: Boolean(doc.readOnly) });
    if (old) {
      old.original.dispose();
      old.modified.dispose();
    }
  }

  value() {
    return this.models ? this.models.modified.getValue() : (this.doc?.modified ?? '');
  }

  /** Show line comments: `[{key, pane, line, node}]`, `node()` builds the element. */
  setComments(items) {
    this.comments = items;
    this.applyComments();
  }

  clearZones() {
    if (!this.editor) return;
    for (const [pane, ed] of this.panes()) {
      const ids = this.zones[pane];
      this.zones[pane] = [];
      if (ids.length) ed.changeViewZones((acc) => ids.forEach((id) => acc.removeZone(id)));
    }
  }

  /** Height in px of a comment element at the width of `ed`. */
  measure(node, ed) {
    const box = document.createElement('div');
    box.className = 'lc-measure';
    box.style.width = `${ed.getLayoutInfo().contentWidth}px`;
    box.append(node);
    this.host.append(box);
    const height = Math.ceil(node.getBoundingClientRect().height);
    box.remove();
    return height;
  }

  applyComments() {
    if (!this.editor) return;
    this.clearZones();
    for (const [pane, ed] of this.panes()) {
      const items = this.comments.filter((item) => item.pane === pane);
      if (!items.length) continue;
      const count = ed.getModel()?.getLineCount() ?? 0;
      ed.changeViewZones((acc) => {
        for (const item of items) {
          if (item.line < 1 || item.line > count) continue;
          const domNode = item.node();
          const heightInPx = this.measure(domNode, ed);
          this.zones[pane].push(acc.addZone({ afterLineNumber: item.line, domNode, heightInPx }));
        }
      });
    }
  }

  activePane() {
    return this.options?.layout === 'inline' ? 'b' : this.pane;
  }

  /** `{pane, line}` of the cursor in the active side. */
  cursor() {
    if (!this.editor) return null;
    const pane = this.activePane();
    const ed = pane === 'a' ? this.editor.getOriginalEditor() : this.editor.getModifiedEditor();
    return { pane, line: ed.getPosition()?.lineNumber ?? 1 };
  }

  /** Changed lines from Monaco's diff, after the diff of the shown models is ready. */
  lineChanges() {
    if (!this.editor) return Promise.resolve(null);
    if (this.diffReady) return Promise.resolve(this.editor.getLineChanges());
    return new Promise((resolve) => this.waiters.push(resolve));
  }

  jump(pane, line) {
    const ed = pane === 'a' ? this.editor.getOriginalEditor() : this.editor.getModifiedEditor();
    ed.setPosition({ lineNumber: line, column: 1 });
    ed.revealLineInCenterIfOutsideViewport(line);
  }

  /** Move to the next (`dir` 1) or previous (`dir` -1) changed block. Resolves `false` at the last (or first). */
  async goToChange(dir) {
    const pane = this.activePane();
    const list = blocks(await this.lineChanges(), pane);
    if (!this.editor) return false;
    const line = this.cursor().line;
    const target = dir > 0 ? list.find((b) => b.first > line) : list.reverse().find((b) => b.last < line);
    if (!target) return false;
    this.jump(pane, target.first);
    return true;
  }

  /** Move to the first (`dir` 1) or last (`dir` -1) changed block. Resolves `false` if there is none. */
  async goToEdge(dir) {
    const pane = this.activePane();
    const list = blocks(await this.lineChanges(), pane);
    if (!this.editor || !list.length) return false;
    this.jump(pane, list[dir > 0 ? 0 : list.length - 1].first);
    return true;
  }

  update(options) {
    if (!this.editor) return;
    this.options = options;
    this.editor.updateOptions(this.editorOptions(options));
    this.monaco.editor.setTheme(THEME[options.theme] || 'vs');
  }

  destroy() {
    for (const resolve of this.waiters.splice(0)) resolve(null);
    this.listener?.dispose();
    this.editor?.dispose();
    this.models?.original.dispose();
    this.models?.modified.dispose();
    this.editor = null;
    this.models = null;
    this.listener = null;
  }
}
