# diffdesk settings and reference

This page holds the settings and the full reference. For a short start, read the
[README](../README.md). To connect an AI tool, read [setup.md](setup.md).

- [Design](#design)
- [Review root](#review-root)
- [Subject JSON fields](#subject-json-fields)
- [Configuration](#configuration)
- [Settings](#settings)
- [Keyboard keys](#keyboard-keys)
- [Hand the review to an agent](#hand-the-review-to-an-agent)
- [Commands](#commands)
- [HTTP API (version 1)](#http-api-version-1)

## Design

A *subject* is one JSON file that an agent writes per change: a commit range
plus the reasons for the change. You can accept, reject or ask for a change, and
you can also write a comment, write line comments on single lines of the diff,
or edit the new side of a file (the `head` side of the diff). Verdicts, line
comments and edits are plain files in the review folder, so agents can read
them back.

- Server: Python standard library only (Python 3.11 or newer), no runtime dependencies.
- Data: plain JSON files and git. No database, no background threads, no polling.
- Network: binds 127.0.0.1 by default and accepts only requests addressed to it.

## Review root

The review root is the folder that holds the review files (`review/` in the
examples).

```
review/
  diffdesk.toml          settings; marks the folder as the review root
  subjects/<package>/<ID>.json   written by agents (diffdesk add)
  reviews.json           written by diffdesk: every verdict, oldest first
  line-comments.json     written by diffdesk: every line comment, oldest first
  sent.json              written by diffdesk: when you last copied or ran each subject for an agent
  edits/<package>/<ID>/<path>    written by diffdesk: your edited new side of a file
  .diffdesk-cache/       written by diffdesk: line counts and Run agent logs (safe to delete)
```

Every command and every MCP tool finds the review root with the same rule:

1. The folder on the command line (`--root PATH` for `mcp`).
2. Else the environment variable `DIFFDESK_ROOT`, if it is set and not empty.
3. Else a search from the start folder upward to the project folder, both
   included. A folder with `diffdesk.toml` is the root. Else its subfolder
   `review` is the root, if `review/diffdesk.toml` exists. The nearest match
   wins. diffdesk never searches above the project folder.
4. Else the start folder, then the project folder, if it is a review root made
   by diffdesk 0.1.1 without `diffdesk.toml`: a folder with `reviews.json`, or
   with a file `subjects/<package>/<ID>.json` that is a JSON object with `id`
   and `title`. diffdesk then logs a warning that suggests
   `diffdesk init <folder>`, which adds `diffdesk.toml` and keeps every file.
5. Else `diffdesk init`, the MCP tool `init_review` and `diffdesk setup` create
   `<project folder>/review`. Every other command and tool stops with an error
   that says to run `diffdesk init` (or to call `init_review`).

The start folder is the current folder for a command. For an MCP tool, it is
the `project_dir` argument of the call, else the folder in which the server
started. The project folder is the top folder of the git work tree that holds
the start folder. Outside a git work tree, it is the start folder itself, so
only that folder is checked. The folder name `review` is an arbitrary choice.

diffdesk does not create a review root in your home folder or in a filesystem
root, and `diffdesk setup` does not run there.

If the root has no `.gitignore`, `init` writes one with the single line
`/.diffdesk-cache/`, so git ignores only the cache folder. An existing
`.gitignore` is not changed.

If `review/` is inside a git repository that has at least one commit, and the
root has no subject yet, `init` also writes
`review/subjects/example/EXAMPLE-1.json`, which shows the first commit of that
repository. Delete it when you add real subjects.

## Subject JSON fields

Only `id` and `title` are required. `subject.schema.json` (JSON Schema draft
2020-12, inside the package) describes every field. Unknown fields are kept and
shown in the "More" table.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | string | Letters, digits, `.`, `_`, `-`; starts with a letter or digit; no `..`. Unique inside its package. |
| `title` | string | One-line title. |
| `package` | string | Same rules as `id`. Default: the first folder below `subjects/` (`default` for a file directly in it). |
| `priority`, `origin`, `recommended` | string | For example `P1`; `new`; `accept`, `reject` or `user-decision`. |
| `decisions`, `refs`, `tags` | list of strings | Decision IDs, supporting documents, free labels. |
| `summary` | string | One sentence: what is wrong and what the change does. |
| `why` | string | Markdown. LaTeX in `$...$` is allowed. |
| `repo` | string or null | Absolute path of the git work tree. |
| `base`, `head` | string or null | Old and new side of the diff (commit IDs, or any revision without `:`, `..` or white space). Both null: the subject has no diff. |
| `files` | list of strings | Paths relative to `repo` to review. Empty: every file changed between `base` and `head`. |
| `tests` | string | Test command and result. |
| `senior_verdict` | string | Verdict of a second reviewer. |
| `branch` | string | Branch name for the tree view. Default: the branch checked out in `repo` (`HEAD` if detached, `(no repo)` without a repo). |
| `order` | number | Position in the branch when commit order cannot decide. |
| `depends_on` | list of strings | IDs of subjects (or package names) this subject depends on. |
| `answers` | list of strings | Older subjects whose review this subject answers: `PACKAGE/ID`, or `ID` for a subject in the same package. See [Agent state](#agent-state). |
| `answered_at` | string | Time of the answer (ISO 8601). `diffdesk add --answers` writes it. |

Order inside a branch: subjects whose `head` is a commit come first, in
`git rev-list --reverse --topo-order` order (parents before children). Then
subjects with `order`, by `order`. Then the rest. Ties use the same rule, and at
the end the ID in natural order (`SB-2` before `SB-12`).

## Configuration

`diffdesk.toml` in the review root. Every value is optional. Paths are relative
to the root and must not contain `..`. diffdesk reads the file at start; restart
after you change it.

```toml
title = "Package review"   # default: the name of the root folder
[paths]
subjects = "subjects"
reviews = "reviews.json"
line_comments = "line-comments.json"
sent = "sent.json"
edits = "edits"
cache = ".diffdesk-cache"
[packages.webapp]          # used by the flow view
depends_on = ["core", "utils"]
[ui]                       # defaults for the settings panel
theme = "system"
editor = "codemirror"
```

## Settings

Server values (fixed in the code):

| Setting | Default | Note |
| --- | --- | --- |
| Port | 8765 | arbitrary; `--port 0` picks a free port |
| Git timeout | 60 s | arbitrary |
| Gzip threshold | 1 KB | arbitrary |
| Gzip level | 6 | zlib's own default |
| Page size (`limit`) | 200 | arbitrary |
| Diff context | 3 lines | git's own default |

Settings panel (stored in the browser; defaults from `[ui]`). A value chosen in
the browser wins over `[ui]`, and `[ui]` wins over the built-in default. A `[ui]`
value of the wrong type, or not in the list of values, is ignored. "Reset to
defaults" removes the values chosen in the browser.

| `[ui]` key | Values | Default | Note |
| --- | --- | --- | --- |
| `theme` | `system`, `light`, `dark`, `contrast` | `system` | `system` follows the light or dark mode of the operating system. `contrast` is high contrast. |
| `accent` | `""` or a CSS colour, for example `"#0a66c2"` | `""` | `""` uses the accent colour of the theme. |
| `ui_font_size` | integer, 1 or more (px) | `13` | |
| `code_font` | CSS `font-family` list | `ui-monospace, SFMono-Regular, Menlo, Consolas, monospace` | |
| `code_font_size` | integer, 1 or more (px) | `12` | |
| `editor` | `codemirror`, `monaco` | `codemirror` | CodeMirror is bundled and works offline. Monaco loads from `cdn.jsdelivr.net` when you choose it. |
| `layout` | `side-by-side`, `inline` | `side-by-side` | |
| `word_wrap` | `true`, `false` | `false` | |
| `ignore_whitespace` | `true`, `false` | `false` | Full diffs ignore spaces and tabs at the start and end of lines. Hunk mode uses `git diff -w`. |
| `collapse_unchanged` | `true`, `false` | `false` | Full diffs only. Folds unchanged lines and keeps `context_lines` lines around each change. |
| `context_lines` | integer, 0 or more | `3` | git's own default. Used in hunk mode and when unchanged lines are folded. |
| `full_diff_limit` | integer, 1 or more (lines) | `20000` | arbitrary. A file with more lines than this (base or head, whichever is longer) opens in hunk mode. "Load full file" shows the full file. |
| `reduced_motion` | `system`, `reduce`, `allow` | `system` | `system` follows the reduced-motion setting of the operating system. |
| `date_format` | `iso`, `locale` | `iso` | `iso` shows `YYYY-MM-DD HH:MM` (ISO 8601 date, 24-hour time). `locale` uses the format of the browser locale. Both show the time in the time zone of the browser. The tooltip of a time shows it in full, with the UTC offset. |
| `next_after_verdict` | `true`, `false` | `true` | arbitrary. After a verdict, open the next pending subject in tree order. After the last subject, the search goes on from the first subject. |

## Keyboard keys

Single-letter keys act when the focus is not in a text field or an editor. In
the editor, press Alt (Option on macOS) with the same key. diffdesk matches
Alt keys by the physical key (`KeyboardEvent.code`), because Option and a
letter types a character on macOS. `?` shows the list in the browser.

| Key | Where | Action |
| --- | --- | --- |
| `j` or `n` / `k` or `p` | Outside text fields and editors | Open the next / previous subject in the tree |
| `]` / `[` | Outside text fields and editors | Move to the next / previous changed block. After the last block of a file, `]` goes to the first block of the next file. Before the first block, `[` goes to the last block of the previous file. A binary file counts as one stop. |
| `a` | Outside text fields and editors | Accept diff |
| `r` | Outside text fields and editors | Reject diff |
| `c` | Outside text fields and editors | Request change: put the focus in the comment box |
| Cmd+Enter or Ctrl+Enter | Comment box | Send the comment as a change request |
| Escape | Comment box | Move the focus out of the comment box |
| `m` | Outside text fields and editors | Add a line comment on the cursor line of the side that had the focus last |
| `y` | Outside text fields and editors | Copy for agent: copy the review of the subject as text for an agent, and mark the subject sent |
| `?` | Outside text fields and editors | Show the keyboard shortcuts |
| Alt+`j`, Alt+`n`, Alt+`k`, Alt+`p`, Alt+`]`, Alt+`[`, Alt+`a`, Alt+`r`, Alt+`c`, Alt+`m`, Alt+`y`, Alt+`?` | Editor | The same action as the key without Alt |
| Cmd+Enter or Ctrl+Enter | Line comment dialog | Save the line comment |
| Up / Down | Tree | Move one row |
| Page Up / Page Down | Tree | Move one page |
| Home / End | Tree | Move to the first / last row |
| Right / Left | Tree | Expand / collapse a row. Left on a collapsed row moves to its parent. |
| Enter or Space | Tree | Open the subject or file, or expand / collapse the row |
| Cmd+S or Ctrl+S | Editor | Save the edit |
| Cmd+F or Ctrl+F | Editor | Search in the editor |
| Escape, then Tab | CodeMirror editor | Move the focus out of the editor |

## Hand the review to an agent

diffdesk only saves verdicts, comments and line comments in the review root. An
agent reads them when you tell it "use diffdesk", when you paste the text of
"Copy for agent" (key `y`) or "Copy all waiting", or when you click "Run agent"
(see [Run agent](#run-agent)). The copy buttons and Run agent use the same text
from [`GET /api/prompt`](#http-api-version-1): the review root, the project
folder, each subject with its commits, verdict, comment, line comments and edit
paths, and the steps, which end with `diffdesk add --answers PACKAGE/ID` and
`diffdesk validate`. If the browser does not allow the copy, the page shows the
text in a box, and "Mark as sent" marks the subjects sent.

- Copy for agent, Run agent and their endpoints take only subjects in state
  `waiting` or `sent`. The page hides both buttons on other subjects.
- In the text, every one-line field (title, paths, IDs, line text, commits)
  has its line breaks and other control characters replaced with spaces. The
  comment and the text of each line comment keep their lines, inside a fenced
  block with more backticks than any run of backticks in the text, so the text
  cannot end the block early.
- The project folder in the text is the folder that
  `git rev-parse --show-toplevel` prints for the subject's `repo`, if `repo` is
  an absolute path to that top folder.
- The page marks the subjects sent only after the copy, with
  `POST /api/sent` and the `state` hash that `GET /api/prompt` gave. If the
  verdict or the line comments changed in between, the server answers 409 and
  the page makes the text again.

### Agent state

The *agent state* of a subject tells whether the agent still has to act on its
review. The page shows it in the tree and next to the status, with the number
of waiting subjects at the top. `diffdesk reviews` and `list_reviews` give it as
`agent_state`.

| State | Rule |
| --- | --- |
| `waiting` | The last verdict is `change` or `reject`, or the subject has line comments and no verdict, and no answer is newer than the last verdict and the last line comment. |
| `sent` | Waiting, and you copied the text for an agent or ran an agent for it, and the verdict and the line comments have not changed since then. |
| `answered` | A subject lists it in `answers`, and that answer is newer than the last verdict and the last line comment. |
| `null` | None of the above, for example after the verdict `accept`. |

- `diffdesk reviews --waiting`, `list_reviews` with `waiting: true` and "Copy
  all waiting" take the subjects in state `waiting` or `sent`. Only an answer
  ends the wait.
- An accepted subject with line comments does not wait. This default is
  arbitrary.
- A new verdict, or a new or changed line comment, after the answer makes the
  subject wait again. Any change of the verdict or the line comments after a
  copy or a run turns `sent` back into `waiting`. A saved edit does not change
  the state.
- The time of a verdict or a line comment is its `at`. The time of an answer is
  the `answered_at` field of the answering subject, else the time the subject
  file was last changed. All times count in whole seconds, so an answer in the
  same second as the last comment does not count.
- An entry `ID` in `answers` names the subject with that ID in the package of
  the answering subject. An entry `PACKAGE/ID` names the subject in that
  package. `diffdesk add --answers` refuses an entry that names no subject of
  the review root, or the new subject itself.
- `sent.json` holds one record per subject: `{id, package, at, basis}`. `basis`
  is a hash of the verdict and the line comments at the time of the copy or run.

### Run agent

"Run agent" starts a new agent run, for example with a cheaper model at a low
effort level. It is off by default. Turn it on for one `diffdesk serve` with
`--agent-command COMMAND`, or with the environment variable
`DIFFDESK_AGENT_COMMAND` (the option wins). diffdesk never reads the command
from `diffdesk.toml`, because a cloned repository can carry that file, and never
from a request: the page sends subject IDs only.

- Run agent works only if `--host` is a loopback address (`127.0.0.1` or
  another `127.x.x.x`, `::1`, or `localhost`). Else `diffdesk serve` stops
  with exit code 2.
- While Run agent is on, every POST request needs the header
  `X-Diffdesk-Token` with a random token that `diffdesk serve` makes at start.
  `diffdesk serve` prints the page link with the token in the fragment
  (`#token=...`). The page keeps the token for the browser tab
  (`sessionStorage`), removes it from the address bar, and sends it with each
  POST. A tab opened without that link cannot save; open the printed link
  again. Without an agent command, POST requests need no token.
- diffdesk splits the command with the rules of a POSIX shell (Python `shlex`).
  Put a path with spaces or backslashes in single quotes. The program must be
  a name or an absolute path. diffdesk looks up a name only in the absolute
  folders of `PATH`, never in the current folder; on Windows it also tries the
  extensions in `PATHEXT`. diffdesk does not use `shutil.which` for this,
  because on Windows it looks in the current folder first (always in Python
  3.11, and in Python 3.12 to 3.15 unless `NoDefaultCurrentDirectoryInExePath`
  is set). A relative path such as `./agent` is refused.
- "Run agent" on a subject, or "Run agent for all waiting" at the top, first
  shows the folder, the command and the subjects, and starts the command once
  after you confirm. All the subjects must be in one work tree.
- The `repo` of each subject must be an absolute path to the top folder of a
  git work tree (the folder that `git rev-parse --show-toplevel` prints). Else
  the server answers 400. The command runs in that folder, with the text of
  "Copy for agent" on standard input. The environment variable `DIFFDESK_ROOT`
  names the review root.
- Standard output and standard error go to
  `<cache>/agent-runs/<time>-<package>-<ID>.log`. The text that the agent read
  is next to it, in `<time>-<package>-<ID>.prompt.txt`.
- One run per work tree at a time. diffdesk tells work trees apart by the
  device and inode numbers of the top folder, so two paths to one folder (for
  example a symbolic link) count as one. A second request gets HTTP 409 until
  the first run ends. Each request about runs also collects the exit code of a
  run that has ended.
- The page shows each run as running, or ended with its exit code, and the log
  path. diffdesk reads the state of the process when the page asks for it
  (Refresh, a verdict, or a return to the tab). It does not poll.
- A run marks its subjects sent.

A headless agent cannot ask you anything. It may stop, or skip a step, at its
own permission prompts, for example before it edits a file, makes a commit or
runs `diffdesk`. Allow those actions in the settings of the agent first.
diffdesk adds no flag that skips the permission or sandbox checks of the agent.

These commands worked on 2026-11-29. Each one ran once in a scratch git
repository, as `diffdesk serve` starts it, with a short prompt on standard
input:

| Tool | Version | Command | Model used |
| --- | --- | --- | --- |
| Claude Code | 2.1.308 | `claude -p --model sonnet --effort low --no-session-persistence` | claude-sonnet-5-5 |
| Codex CLI | 0.162.1 | `codex exec -m gpt-6-luna -c model_reasoning_effort=low` | gpt-6-luna |

- `claude --effort` takes `low`, `medium`, `high`, `xhigh` or `max`. Codex
  takes the effort as the setting `model_reasoning_effort`. Only `low` was
  tested.
- Use a model that your account can use. `gpt-6-luna` was the model of the
  test machine.
- In the tests, Claude Code also got `--setting-sources project,local`, and
  Codex used a separate `CODEX_HOME` folder, so that the settings of the test
  machine did not change the run.

## Commands

The commands are `serve`, `init`, `validate`, `add`, `reviews`, `guide`, `mcp`
and `setup`. `diffdesk <command> --help` lists the options of each one. This
section describes the commands that agents use, the MCP argument `project_dir`
and `setup`. For more about `mcp`, read [setup.md](setup.md#two-ways-to-connect).

### `diffdesk add [ROOT]`

Writes `<subjects>/<package>/<ID>.json` for one commit or a commit range. The
command gets these fields from git: `repo` (absolute path of the top folder of
the work tree), `base` and `head` (full commit IDs), and `files` (every path
changed between `base` and `head`). The diff has no rename detection, so a
renamed file is listed with its old and new path, and a deleted file with its
old path. The command checks the subject against `subject.schema.json` and
writes the file atomically.

| Option | Meaning |
| --- | --- |
| `--id ID` | Required. Subject ID (same rules as the `id` field). |
| `--title TEXT` | Required. One-line title. |
| `--repo PATH` | A folder inside the git work tree. Default: the current folder. |
| `--commit REV` | Commit to review against its first parent. Default: `HEAD`. A commit without a parent is compared with the empty tree. |
| `--base REV --head REV` | A commit range, instead of `--commit`. |
| `--package NAME` | Default: the name of the work tree folder. |
| `--summary`, `--priority`, `--recommended`, `--branch` | Subject fields of the same name. |
| `--why TEXT` or `--why-file PATH` | Reasons in Markdown. `--why-file -` reads standard input (UTF-8). |
| `--tag TEXT` | Free label. Repeatable. |
| `--answers PACKAGE/ID` | Older subject whose review this commit answers: `PACKAGE/ID`, or `ID` for a subject in the same package. Repeatable. Also writes `answered_at`. See [Agent state](#agent-state). |
| `--force` | Replace an existing subject file. |
| `--json` | Print the written subject as JSON. |

The command refuses to write if the subject file exists (without `--force`), if
another file holds a subject with the same package and ID, if the file would be
outside the review root, if the review root does not exist, or if an ID of
`--answers` names no subject of the review root or names the new subject itself.

### `diffdesk reviews [ROOT]`

Prints a JSON list with one object for each subject, in the order of the tree:

| Field | Meaning |
| --- | --- |
| `id`, `package`, `title` | The subject. |
| `status` | `pending`, `accepted`, `rejected` or `change`. |
| `agent_state` | `waiting`, `sent`, `answered` or null. See [Agent state](#agent-state). |
| `verdict`, `comment`, `at` | The last review record (`at` is read from `time` in old records). Null if there is no record. |
| `history_count` | Number of review records for the subject. |
| `sent_at` | Time of the last copy or run for an agent, or null. |
| `answered_by` | IDs of the subjects that list this subject in `answers`, oldest answer first. |
| `repo`, `base`, `head` | Work tree, old-side and new-side commit of the subject. |
| `edits` | `[{path, edit_file}]`: the file path in the repository and the absolute path of the saved edit. |
| `line_comments` | `[{path, side, line, line_text, commit, text, at}]`: the line comments of the subject, sorted by path, side and line. See "Line comments" below. |

Filters: `--waiting` (agent state `waiting` or `sent`), `--status STATUS`
(repeatable), `--package NAME`, `--id ID`. `--format text` prints a short table
instead of JSON, with the agent state in the column `AGENT`.

### `diffdesk guide`

Prints the guide for agents. The text is `agent_guide.md` inside the package.

### MCP argument `project_dir`

Every tool of `diffdesk mcp` takes the optional argument `project_dir`: the
absolute path of the agent's project folder. It is the start folder of the
[review root rule](#review-root). Default: the folder in which the server
started. The server instructions tell agents to give it in every call, because
the folder in which a tool starts the server can differ from the project folder.
A value that is not the absolute path of a folder makes the call fail.
`get_agent_guide` ignores it.

### `diffdesk setup TOOL [TOOL ...]`

Connects AI tools to diffdesk in the project folder: the folder given with
`--project DIR`, else the top folder of the git work tree that holds the current
folder, else the current folder. setup prints this folder first. For each tool,
it adds a `diffdesk` MCP server to the project configuration file of
the tool and copies the diffdesk skill file to `<skills folder>/diffdesk/SKILL.md`.
If the review root that the [rule](#review-root) selects has no `diffdesk.toml`,
it creates the root as `diffdesk init` does. Every file that setup writes, and
the review root that it creates, is below the project folder. setup does not
create a root outside it, for example one that `DIFFDESK_ROOT` names.

| Tool | MCP file | Entry | Skills folder |
| --- | --- | --- | --- |
| `claude-code` | `.mcp.json` | `mcpServers.diffdesk` | `.claude/skills` |
| `codex` | `.codex/config.toml` | `[mcp_servers.diffdesk]` | `.agents/skills` |
| `gemini` | `.gemini/settings.json` | `mcpServers.diffdesk` | `.agents/skills` |
| `cursor` | `.cursor/mcp.json` | `mcpServers.diffdesk`, with `"type": "stdio"` | `.agents/skills` |
| `opencode` | `opencode.json` | `mcp.servers.diffdesk`, with `"type": "local"` and the command as a list | `.agents/skills` |
| `vscode` | `.mcp.json` | `mcpServers.diffdesk`, with `"type": "stdio"` and `"tools": ["*"]` | `.github/skills` |
| `devin` | `.devin/mcp_config.json` | `mcpServers.diffdesk` | `.agents/skills` |
| `grok` | `.grok/config.toml` | `[mcp_servers.diffdesk]` | `.agents/skills` |

VS Code and Claude Code share `.mcp.json`. If you set up both in one run, the
first tool on the command line writes the entry, and the second leaves it alone.
Several tools that share a skills folder get one copy.

The server command is `diffdesk mcp` if a `diffdesk` command is on `PATH` in a
folder other than the scripts folder of the Python environment that runs setup,
else `uvx diffdesk mcp`. The folders are compared without following symbolic
links, so a link that `uv tool` or `pipx` puts in a folder such as
`~/.local/bin` counts. This rule skips the temporary copy that `uvx` and
`uv run` put on `PATH`. `--command diffdesk`, `--command uvx` or
`--command /absolute/path/to/diffdesk` chooses the command.

- setup works in two steps. First it computes and checks every change for all
  tools. Then it writes the files, only if every change is valid.
- A file that exists keeps all its other content, its key order, its line
  endings and its UTF-8 byte order mark. setup writes a JSON file again with an
  indent of 2 spaces, and adds a TOML table at the end of the file.
- An existing `diffdesk` entry and an existing skill file are left alone. In
  `opencode.json`, an entry in the older shape `mcp.diffdesk` also counts. A
  second run changes nothing.
- If a file cannot be changed safely, setup writes nothing at all. It prints the
  text to add by hand and exits with 1. This happens if a file does not parse
  (for example JSON with comments), if it holds text that is not valid Unicode,
  or if a symbolic link is on the path from the project folder to the file.
- `--dry-run` prints what would change and writes nothing.

At the end, setup prints one line per tool with the step that you still must do
in that tool, for example approve the server in Claude Code or trust the
project in Codex, and then "Then tell your agent: use diffdesk".

### Exit codes

Exit codes of all commands: 0 on success, 1 if the command fails (the message
goes to standard error), 2 if `diffdesk.toml` or the command line is not valid.
`diffdesk validate` also gives 1 if a subject file has a problem.

## HTTP API (version 1)

All responses are JSON. A body larger than 1 KB is gzip-compressed when the
client sends `Accept-Encoding: gzip`. GET responses carry an `ETag` and
`Cache-Control: no-cache`, and a matching `If-None-Match` gives 304. Errors are
`{"error": "..."}` with status 400 (bad input), 403 (host or origin), 404, 409,
415 or 500.

A subject is named by `id`. If two packages use the same ID, add `package`
(query parameter or body field); without it the server answers 400.
`diffdesk validate` warns about such IDs.

| Request | Response |
| --- | --- |
| `GET /api/meta` | `{name, version, title, root, packages: {name: {depends_on}}, ui_defaults, agent_run, counts: {total, by_status, by_agent_state}}` |
| `GET /api/tree` | `[{package, total, reviewed, by_status, branches: [{name, repo, total, reviewed, by_status}]}]` |
| `GET /api/subjects?package=&branch=&repo=&q=&status=&offset=0&limit=200` | `{total, items: [light subject]}` |
| `GET /api/subject?id=&package=` | the subject file, plus `package`, `branch`, `status`, `agent_state`, `sent_at`, `answered_by`, `edited`, `review: {verdict, comment, at, history_count}`, `files: [{path, lines_added, lines_deleted, size_base, size_head, lines_base, lines_head, edited}]`, and `line_comments: [{comment_id, path, side, line, line_text, commit, text, at}]` |
| `GET /api/next?id=&package=&status=&dir=next` | `{item: light subject or null}`: the next subject in tree order with one of the statuses |
| `GET /api/flow` | `{nodes: [{package, total, reviewed, by_status}], edges: [[package, dependency], ...]}` |
| `GET /api/treemap?package=` | `[{id, package, branch, title, status, lines_added, lines_deleted}]` |
| `GET /api/diff?id=&package=&path=&mode=full` | `{base, head, edit, language, binary}` |
| `GET /api/diff?id=&package=&path=&mode=hunks&context=3&ignore_ws=0` | `{hunks: [{old_start, old_lines, new_start, new_lines, lines}], binary}` |
| `POST /api/review` `{id, package?, verdict, comment?}` | the stored record plus `status` |
| `POST /api/edit` `{id, package?, path, content}` | `{id, package, path, saved}`; `content: null` removes the edit and `saved` is null |
| `POST /api/line-comment` `{id, package?, path, side, line, text}` | `{id, package, line_comments}`: adds a line comment and returns every line comment of the subject |
| `POST /api/line-comment` `{id, package?, comment_id, text}` | the same; replaces the text of the comment, or removes the comment if `text` is null |
| `GET /api/prompt?id=&package=` | `{text, subjects: [{id, package}], state, repo}`: the text for an agent, the subjects it covers, a hash of their reviews, and the work tree that Run agent would use (null if there is not exactly one). `id` can repeat. Without `id`: every subject in state `waiting` or `sent`, and an empty `text` if there is none. 409 for a subject in another state |
| `POST /api/sent` `{subjects: [{id, package?}], state}` | `{sent: [{id, package, at}]}`: marks the subjects sent. 409 if a subject does not wait, or if `state` is not the hash of the reviews now |
| `GET /api/agent-run` | `{enabled, command, runs: [{repo, subjects, running, exit_code, log, prompt, started_at}]}` |
| `POST /api/agent-run` `{subjects?: [{id, package?}]}` | one run, as in `GET /api/agent-run`. Without `subjects`: every subject in state `waiting` or `sent`. 400 for an empty `subjects` list or a `repo` that is not a work tree top folder, 404 if Run agent is off, 409 for a subject that does not wait or a run in the same work tree that has not ended |

Details:

- **Status** of a subject: the last verdict, as `accepted`, `rejected` or
  `change`, else `pending`. `by_status` always has these 4 keys. `reviewed` =
  `total` minus `pending`. `edited` is a separate flag: at least one saved edit.
- **Agent state**: see [Agent state](#agent-state). `by_agent_state` always has
  the keys `waiting`, `sent` and `answered`. `agent_run` is true if Run agent is
  on.
- **Prompt**: a GET never marks a subject sent; the page sends
  `POST /api/sent` after the copy. `subjects` in a POST body must not be an
  empty list: leave it out to mean every waiting subject.
- **Token**: while Run agent is on, every POST needs the header
  `X-Diffdesk-Token`; without the right token the server answers 403.
- **Light subject**: `{id, package, branch, title, priority, origin, recommended,
  senior_verdict, status, agent_state, edited, order, files_count, lines_added,
  lines_deleted}`.
  `order` is the subject's own `order` field. Line counts cover only the listed
  `files`, if the subject lists any. A subject without a diff has 0 lines. Counts
  are null if git cannot compute them.
- **Filters**: `package`, `branch` and `repo` match exactly. `status` takes one
  or more statuses separated by commas. `q` matches subjects whose ID, title,
  summary and tags contain every word of `q` (case is ignored).
- **Sizes**: `size_base` and `size_head` are bytes. `lines_base` and
  `lines_head` are line counts. All four are null where the file is absent.
- **Diff, full mode**: `base` or `head` is null where the file is absent. For a
  binary file (a NUL byte in either side) both are null and `binary` is true.
  `edit` is the saved edit or null. `language` is an editor language name from
  the file extension, or null.
- **Diff, hunks mode**: from `git diff -U<context>`. Each line starts with `+`,
  `-`, a space, or `\` (git's "No newline at end of file" note). `ignore_ws=1`
  passes `-w`.
- **Diff caching**: add `base` and `head` (the commit IDs from `/api/subject`)
  to the query to pin the request. A pinned hunks response for full commit IDs
  is sent with `Cache-Control: max-age=31536000, immutable`. Full mode is never
  immutable, because it holds the saved edit; it is revalidated with its ETag.
  If the subject now points at other commits, a pinned request gets 409.
- A subject with no diff gives 404 on `/api/diff` and 400 on `/api/edit`.
- **Review records** in `reviews.json`: `{id, package, verdict, comment, at}`,
  with `verdict` one of `accept`, `reject`, `change` and `at` an ISO 8601 time. A
  record without `package` applies to every subject with that ID.
- **Edits** are stored at `edits/<package>/<id>/<path>`. Only files of the
  subject can be edited.
- **Next subject**: `dir` is `next` (default) or `previous`. The search starts
  after (or before) the subject named by `id` and `package`, goes on from the
  other end of the tree, and never returns that subject. Without `id` it starts
  at the first (or last) subject. `status` takes statuses separated by commas;
  empty means every status.
- **Line comments** are stored in `line-comments.json`, a JSON list, oldest
  first: `{comment_id, id, package, path, side, line, line_text, commit, text,
  at}`. `side` is `base` or `head`. `line` is the line number in the file at
  that side (1 or more). `path` must be a file of the subject that exists and
  is not binary on that side. The server reads `line_text` (without the line
  break) and `commit` (the full commit ID of the side) from git, so the browser
  sends only `path`, `side`, `line` and `text`. `comment_id` is 16 hexadecimal
  digits, made by the server. `at` is the time the comment was written or last
  changed. A subject without a diff gives 400.
- **Line comments in the browser**: the gutter button (`+`) or `m` adds a
  comment on a line. The right side can show your edit instead of the head
  text. Then a line of the right side gets the matching line number of the head
  commit, and a line that your edit changed takes no line comment. In hunk mode,
  hunk header lines take no comment. A list above the editor shows the comments
  that have no shown line: outside the shown hunks, more than "Context lines"
  from a change while unchanged lines are folded, or made on other commits
  (after the subject was pointed at new commits). In the inline layout, new
  comments go on the new side, and comments on old lines show at the matching
  new line.

### Security

The `Host` header must be `127.0.0.1:<port>`, `localhost:<port>`,
`[::1]:<port>`, or the `--host` value with the port (except `0.0.0.0` and `::`). POST requests need
`Content-Type: application/json`, an `Origin` (if sent) of the same host, and no
cross-site `Sec-Fetch-Site`. IDs, packages, revisions and paths are validated
(no `..`, no absolute paths, only listed files), git runs with a list of
arguments and no shell, and writes go only to `reviews.json`,
`line-comments.json`, `sent.json` and `edits/` (and the cache folder). The
server starts a program only for `POST /api/agent-run`, only if
`--agent-command` or `DIFFDESK_AGENT_COMMAND` set it, with a list of arguments
and no shell. Then it listens only on a loopback address, and every POST needs
the token (see [Run agent](#run-agent)). `diffdesk.toml` is refused if two
`[paths]` keys name the same path, or if a path is inside the folder of another
key (names compared without case).
