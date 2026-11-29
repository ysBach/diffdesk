# Changelog

## 0.3.0 (2026-11-30)

### Added

- Agent state of each subject: `waiting`, `sent` or `answered`. The page shows
  it in the tree and next to the status, and the number of waiting subjects at
  the top. `diffdesk reviews` and the MCP tool `list_reviews` return
  `agent_state`, `sent_at`, `answered_by` and `base`.
- `diffdesk reviews --waiting` and the `list_reviews` argument `waiting`: only
  the subjects that wait for the agent.
- Subject fields `answers` and `answered_at`, `diffdesk add --answers
  PACKAGE/ID` (repeatable; a bare ID names the same package) and the
  `add_subject` argument `answers`. A subject that answers an older one ends
  its wait.
- "Copy for agent" (key `y`) and "Copy all waiting" copy the review as text for
  an agent and mark the subjects sent. If the browser does not allow the copy,
  the page shows the text in a box.
- Opt-in "Run agent": `diffdesk serve --agent-command COMMAND` or
  `DIFFDESK_AGENT_COMMAND` starts that command, after you confirm, in the git
  work tree of the subjects, with the text on standard input and a log in the
  cache folder. It needs a loopback `--host`, and then every POST request
  needs the token in the page link that `diffdesk serve` prints.
- The page says next to the verdict buttons that comments are only saved, and
  how the agent reads them.
- HTTP API: `GET /api/prompt`, `POST /api/sent`, `GET /api/agent-run` and
  `POST /api/agent-run`. `GET /api/meta` also returns `agent_run` and
  `counts.by_agent_state`, and subjects carry `agent_state`.
- Setting `[paths] sent` (default `sent.json`). `diffdesk.toml` is refused
  if two `[paths]` keys name the same path or one is inside the folder of
  another.

### Changed

- The skill file, the agent guide, the MCP instructions and the MCP prompt
  `apply-reviews` use the waiting filter and tell the agent to pass
  `--answers PACKAGE/ID`. `diffdesk setup` does not replace a skill file that
  exists. To get the new steps in a project set up with 0.2.0, delete
  `<skills folder>/diffdesk/SKILL.md` and run `diffdesk setup TOOL` again.

## 0.2.0 (2026-11-29)

### Added

- `diffdesk setup TOOL [TOOL ...]` connects AI tools in the project folder. For
  each tool, it adds diffdesk to the project MCP config file of the tool and
  copies the diffdesk skill file to the skills folder of the tool. It creates
  the review root if none is found. Tools: `claude-code`, `codex`, `gemini`,
  `cursor`, `opencode`, `vscode`, `devin` and `grok`.
- The package holds an Agent Skills file, `diffdesk/skill/SKILL.md`:
  instructions that tell an agent how to send commits for review and how to act
  on the results.
- MCP tool `init_review`: creates the review root, as `diffdesk init` does.
- `diffdesk init` writes `.gitignore` in a new review root, so git ignores only
  the cache folder. An existing `.gitignore` is not changed.
- MCP prompts `add-subjects` (argument `count` or `revisions`) and
  `apply-reviews`.
- Optional argument `project_dir` on every MCP tool: the project folder from
  which the server finds the review root.
- Line comments in the browser, on single lines of the old or the new side of
  the diff. They are stored in `line-comments.json`. `diffdesk reviews` and the
  MCP tool `list_reviews` return them as `line_comments`.
- Keys in the browser: `]` / `[` for the next / previous changed block, `a`
  accept, `r` reject, `c` comment box, `m` line comment, `n` / `p` next /
  previous subject, `?` key list. In the editor, press Alt with the same key.
- Settings `date_format` and `next_after_verdict`. After a verdict, the browser
  opens the next pending subject (on by default).
- HTTP API: `GET /api/next` and `POST /api/line-comment`. `GET /api/subject`
  also returns `line_comments`.

### Changed

- One rule finds the review root for every command and MCP tool: the folder
  argument (`--root` for `diffdesk mcp`), else `DIFFDESK_ROOT`, else the nearest
  folder with `diffdesk.toml` or `review/diffdesk.toml`, from the start folder
  up to the top folder of the git work tree. The full rule is in
  `docs/settings.md`.
- If no review root is found, `diffdesk init`, `init_review` and `diffdesk setup`
  create one. Every other command and MCP tool that needs a review root stops
  with an error. diffdesk 0.1.1 used the current folder.
- A review root that diffdesk 0.1.1 used without `diffdesk.toml` (a folder with
  `reviews.json` or subject files) still works, with a warning that suggests
  `diffdesk init`.
- The browser shows times as `YYYY-MM-DD HH:MM` (ISO 8601) by default.
  The setting `date_format` with the value `locale` uses the format of the
  browser locale.
- The README section "Connect an AI tool" and each tool section of
  `docs/setup.md` start with `diffdesk setup`.

### Fixed

- `diffdesk init` wrote a folder name with characters outside the Basic
  Multilingual Plane (for example emoji) into the `diffdesk.toml` title in a
  form that TOML cannot read.
- A local build of the sdist took in files from nested folders, for example git
  worktree folders in the source tree. The include patterns now match only at
  the top of the source tree.

## 0.1.1 (2026-11-26)

Shorter README. Setup for each AI tool moved to `docs/setup.md`, and settings,
commands and the HTTP API moved to `docs/settings.md`.

## 0.1.0 (2026-11-26)

First release.

### Added

- `diffdesk serve`, `diffdesk init` and `diffdesk validate` commands.
- `diffdesk add`, `diffdesk reviews` and `diffdesk guide` commands for coding agents.
- `diffdesk mcp`: MCP server on standard input and output with the tools
  `add_subject`, `list_reviews`, `get_agent_guide` and `validate_subjects`.
  It supports MCP revisions 2026-07-28, 2025-11-25 and 2025-06-18.
- Commands that take a review root find it in this order: the folder argument
  (`--root` for `diffdesk mcp`), the environment variable `DIFFDESK_ROOT`, the
  current folder.
- HTTP API version 1: `/api/meta`, `/api/tree`, `/api/subjects`, `/api/subject`,
  `/api/flow`, `/api/treemap`, `/api/diff`, `POST /api/review`, `POST /api/edit`.
- Subject index cached by file modification time, line counts cached in
  `<cache>/numstat.json`.
- `subject.schema.json` (JSON Schema draft 2020-12) for subject files.
- Browser app: tree, flow and treemap views, CodeMirror 6 (bundled) and Monaco
  diff editors, hunk mode for large files, and a settings panel with themes.
- Setup steps for AI coding tools in the README.
- Release to PyPI and to the MCP Registry (`server.json`) from GitHub Actions.
