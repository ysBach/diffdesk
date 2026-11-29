// Line numbers between two versions of a text, for example the new side at the head commit
// and the same side with the person's edit.

// The merge package's own default `scanLimit` (its `defaultDiffConfig`), as in editor-cm.js.
const MERGE_DEFAULT_SCAN_LIMIT = 500;
// One UTF-16 code unit per distinct line, without the surrogate range D800-DFFF.
const MAX_DISTINCT_LINES = 0x10000 - 0x800;

const IDENTITY = { aToB: (n) => ({ line: n, exact: true }), bToA: (n) => ({ line: n, exact: true }), near: () => false };

/** Split `text` into lines as the editors do: at CRLF, CR or LF. */
export function splitLines(text) {
  return String(text ?? '').split(/\r\n|\r|\n/);
}

/** Number of lines as git counts them: a line break after the last line adds no line. */
export function lineTotal(text) {
  if (!text) return 0;
  const lines = splitLines(text);
  return lines[lines.length - 1] === '' ? lines.length - 1 : lines.length;
}

/** One change that covers everything between the common first and last lines. */
function prefixSuffixChange(la, lb) {
  let start = 0;
  while (start < la.length && start < lb.length && la[start] === lb[start]) start++;
  let endA = la.length;
  let endB = lb.length;
  while (endA > start && endB > start && la[endA - 1] === lb[endB - 1]) {
    endA--;
    endB--;
  }
  return [{ fromA: start, toA: endA, fromB: start, toB: endB }];
}

async function lineChanges(la, lb) {
  const codes = new Map();
  const encode = (lines) => {
    const units = new Array(lines.length);
    for (let i = 0; i < lines.length; i++) {
      let k = codes.get(lines[i]);
      if (k === undefined) {
        k = codes.size;
        codes.set(lines[i], k);
      }
      units[i] = String.fromCharCode(k < 0xd800 ? k : k + 0x800);
    }
    return units.join('');
  };
  const a = encode(la);
  const b = encode(lb);
  if (codes.size > MAX_DISTINCT_LINES) return prefixSuffixChange(la, lb);
  const { diff } = await import('../vendor/codemirror.js');
  return diff(a, b, { scanLimit: MERGE_DEFAULT_SCAN_LIMIT });
}

function through(changes, n, from, to, size) {
  let shift = 0;
  for (const c of changes) {
    const start = c[`from${from}`];
    const end = c[`to${from}`];
    if (n - 1 < start) break;
    if (n - 1 < end) return { line: Math.max(1, Math.min(c[`from${to}`] + 1, size)), exact: false };
    shift += (c[`to${to}`] - c[`from${to}`]) - (end - start);
  }
  return { line: n + shift, exact: true };
}

/**
 * Map 1-based line numbers between texts `a` and `b`.
 *
 * Returns `{aToB, bToA, near}`. `aToB` and `bToA` return `{line, exact}`. `exact` is false when the
 * line is inside a changed block; `line` is then the first line of that block on the other side.
 * `near(side, n, context)` is true when line `n` of side 'A' or 'B' is at most `context` lines
 * from a changed block.
 */
export async function lineMapper(a, b) {
  if (a === b) return IDENTITY;
  const la = splitLines(a);
  const lb = splitLines(b);
  const changes = await lineChanges(la, lb);
  return {
    aToB: (n) => through(changes, n, 'A', 'B', lb.length),
    bToA: (n) => through(changes, n, 'B', 'A', la.length),
    near: (side, n, context) => changes.some((c) => n - 1 >= c[`from${side}`] - context && n - 1 < c[`to${side}`] + context),
  };
}
