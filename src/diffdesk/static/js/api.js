// Client for the diffdesk HTTP API v1.

export class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.status = status;
  }
}

// When Run agent is on, every POST needs the token that `diffdesk serve` put in the fragment of
// the page link (#token=...). Keep it for this tab and remove it from the address bar.
const TOKEN_KEY = 'diffdesk.token';
let token = null;
{
  const q = new URLSearchParams(location.hash.slice(1));
  token = q.get('token');
  if (token) {
    q.delete('token');
    const rest = q.toString();
    history.replaceState(null, '', rest ? `#${rest}` : location.pathname + location.search);
  }
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else token = sessionStorage.getItem(TOKEN_KEY);
  } catch {
    // Storage blocked: the token lasts until the page closes.
  }
}

/** Whether this tab has the token of `diffdesk serve`. */
export const hasToken = () => Boolean(token);

function query(params) {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value != null && value !== '') q.set(key, String(value));
  }
  const s = q.toString();
  return s ? `?${s}` : '';
}

async function request(url, options = {}) {
  let res;
  try {
    res = await fetch(url, options);
  } catch (err) {
    if (err.name === 'AbortError') throw err;
    throw new ApiError('The server does not answer. Is diffdesk still running?');
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(data?.error || `The server answered HTTP ${res.status}.`, res.status);
  return data;
}

// Lists and counts change on disk, so the browser must ask the server each time.
const fresh = { cache: 'no-cache' };

function post(url, body) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers['X-Diffdesk-Token'] = token;
  return request(url, { method: 'POST', headers, body: JSON.stringify(body) });
}

export const api = {
  meta: () => request('/api/meta', fresh),
  tree: () => request('/api/tree', fresh),
  subjects: (params, signal) => request(`/api/subjects${query(params)}`, { ...fresh, signal }),
  // `package` tells apart subjects that share an ID in different packages.
  subject: (id, pkg) => request(`/api/subject${query({ id, package: pkg })}`, fresh),
  flow: () => request('/api/flow', fresh),
  treemap: (pkg) => request(`/api/treemap${query({ package: pkg })}`, fresh),
  /**
   * Full mode carries the saved edit, which changes, so it is revalidated.
   * Hunk mode with `base` and `head` given depends only on the commits; the server marks it immutable.
   */
  diff: ({ id, pkg, path, mode, context, ignoreWhitespace, base, head }) => request(
    `/api/diff${query(mode === 'hunks'
      ? { id, package: pkg, path, mode, context, ignore_ws: ignoreWhitespace ? 1 : null, base, head }
      : { id, package: pkg, path, mode })}`,
    mode === 'hunks' ? {} : fresh,
  ),
  /** The next subject in tree order after `id` with one of `status` (commas), or `{item: null}`. */
  next: ({ id, pkg, status, dir }) => request(`/api/next${query({ id, package: pkg, status, dir })}`, fresh),
  review: (body) => post('/api/review', body),
  edit: (body) => post('/api/edit', body),
  lineComment: (body) => post('/api/line-comment', body),
  /**
   * `{text, subjects, state, repo}` for one subject, or for every subject that waits for the agent
   * when `id` is null. `state` must go back with `sent`.
   */
  prompt: (id, pkg) => request(`/api/prompt${query({ id, package: pkg })}`, fresh),
  /** Mark `subjects` ([{id, package}]) as sent; `state` is from `prompt`. HTTP 409: the review changed. */
  sent: (subjects, state) => post('/api/sent', { subjects, state }),
  agentRuns: () => request('/api/agent-run', fresh),
  /** Start the agent command for `subjects` ([{id, package}]). */
  agentRun: (subjects) => post('/api/agent-run', { subjects }),
};
