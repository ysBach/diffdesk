# diffdesk

<!-- mcp-name: io.github.ysBach/diffdesk -->

diffdesk is a local, file-based review desk for commits made by coding agents or by people.
You read the reasons for each commit next to its diff in your browser, then
accept, reject or ask for a change.

AI coding agents wrote the code and the docs. A person set the goals and made the design decisions.

## Install

```bash
uv tool install diffdesk     # install the command with uv
pipx install diffdesk        # or with pipx
uvx diffdesk serve review    # or run it without installing
```

To install the newest code from GitHub instead:

```bash
uv tool install git+https://github.com/ysBach/diffdesk
```

diffdesk needs Python 3.11 or newer. It has no runtime dependencies.

## Quick start

1. You create a review folder. The agent commits a change and writes a *subject*:
   one JSON file with the commit (or commit range) and the reasons for it.

   ```bash
   cd my-project
   diffdesk init review          # creates review/ with diffdesk.toml, subjects/, edits/, .gitignore
   diffdesk add review --id FIX-1 --title "Fix the pager"   # subject for the last commit
   diffdesk validate review      # checks every subject file
   ```

2. You review the subjects in the browser. Accept, reject or ask for a change.
   You can also write a comment, comment on single lines, or edit the new version
   of a file.

   ```bash
   diffdesk serve review --open  # opens http://127.0.0.1:8765/
   ```

3. The agent reads your verdicts, comments, line comments and edits back.

   ```bash
   diffdesk reviews review       # verdicts, comments, line comments and edits as JSON
   diffdesk reviews review --waiting   # only the subjects that wait for the agent
   ```

Verdicts and edits are plain files in the review folder. For subject fields,
settings, commands and the HTTP API, read
[docs/settings.md](https://github.com/ysBach/diffdesk/blob/main/docs/settings.md).

## Hand the review to an agent

diffdesk only saves your verdicts and comments. The agent reads them in one of
3 ways:

1. Tell the agent "use diffdesk". It reads the subjects that wait for it with
   `diffdesk reviews --waiting` (MCP tool: `list_reviews`).
2. Click "Copy for agent" on a subject (key `y`), or "Copy all waiting" at the
   top of the page, and paste the text into the agent chat.
3. Click "Run agent". After you confirm the folder and the command, this starts
   a new agent run with the same text. It is off until you start diffdesk with
   an agent command, for example (then open the link that diffdesk prints):

   ```bash
   diffdesk serve review --agent-command "claude -p --model sonnet --effort low --no-session-persistence"
   ```

Each subject shows whether it waits for the agent, was sent to it, or was
answered. The agent answers a subject with `diffdesk add --answers PACKAGE/ID`. For
the rules and the tested agent commands, read
[docs/settings.md](https://github.com/ysBach/diffdesk/blob/main/docs/settings.md#hand-the-review-to-an-agent).

## Connect an AI tool

In your project, run `diffdesk setup` with the names of your AI tools:

```bash
diffdesk setup claude-code codex   # tools: claude-code, codex, gemini, cursor, opencode, vscode, devin, grok
diffdesk setup vscode --dry-run    # print the changes, write nothing
```

For each tool, setup adds diffdesk to the project MCP config file of the tool
and copies the diffdesk skill file (`SKILL.md`) to the skills folder of the
tool. The skill file tells the agent what to do when you say "use diffdesk".
If the project has no review folder yet, setup also creates `review/`.

Some tools need one more step from you. setup prints it at the end:

- Claude Code: start `claude` in the project and approve the project server `diffdesk`.
- Codex CLI: mark the project as trusted in Codex.
- Gemini CLI: trust the project folder in Gemini CLI.
- Cursor CLI: run `agent mcp enable diffdesk`.

Then tell your agent: "use diffdesk".

For a tool that setup does not know, add the MCP server by hand. The file name
and format differ per tool. If diffdesk is not installed, use `"command": "uvx",
"args": ["diffdesk", "mcp"]`.

```json
{ "mcpServers": { "diffdesk": { "command": "diffdesk", "args": ["mcp"] } } }
```

For an agent without MCP, add this line to its instruction file (`AGENTS.md`,
`CLAUDE.md` or `GEMINI.md`):

```text
For every change you commit, follow the steps that `diffdesk guide` prints.
```

Setup for each tool. "Tested" means a test run, described in
[Tested with](#tested-with):

- [Claude Code](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#claude-code): tested 2026-11-29 with `diffdesk setup`
- [Codex CLI](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#codex-cli): tested 2026-11-29 with `diffdesk setup`
- [Gemini CLI](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#gemini-cli): set up per docs, not run
- [Cursor](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#cursor): set up per docs, not run
- [opencode](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#opencode): MCP connection tested 2026-11-25, model runs not completed
- [VS Code with GitHub Copilot](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#vs-code-with-github-copilot): set up per docs, not run
- [Devin Desktop, formerly Windsurf](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#devin-desktop-formerly-windsurf): set up per docs, not run
- [Grok Build](https://github.com/ysBach/diffdesk/blob/main/docs/setup.md#grok-build): set up per docs, not run

## Tested with

On 2026-11-29, each tool worked in a small git repository with one bug and one
failing test. The code was diffdesk 0.2.0 at commit c307a37, before the version
number change. Only `diffdesk setup <tool>` wrote the tool config. The one-time
step of the person (approve the server in Claude Code, trust the project in
Codex) was simulated.

1. Round 1 prompt: "Fix the failing test. use diffdesk."
2. A person gave the verdict "change", with a comment and one line comment.
3. Round 2 prompt: "use diffdesk".

| Tool | Version | Model | Setup | Result |
| --- | --- | --- | --- | --- |
| Claude Code | 2.1.308 | claude-opus-5-5 | `diffdesk setup claude-code` | Both rounds passed. The agent read the skill, then used the MCP tools (MCP revision 2026-07-28). |
| Codex CLI | 0.162.1 | gpt-6-luna | `diffdesk setup codex` | Both rounds passed with the MCP tools (MCP revision 2025-06-18). |
| Claude Code, MCP only | 2.1.308 | claude-opus-5-5 | `diffdesk setup vscode`, then the skill file and the review folder removed | Both rounds passed. Claude Code connected with the VS Code entry in `.mcp.json`, and the agent called `init_review`. |

Older tests with diffdesk 0.1.0 on 2026-11-25, in the same kind of repository.
Between the rounds, a person wrote a comment and an edit of the fixed file.

| Tool | Version | Model | Result |
| --- | --- | --- | --- |
| A Gemini model through shell commands (not Gemini CLI) | - | not recorded | Both rounds passed with `diffdesk` commands, without MCP. |
| opencode | 1.19.4 | none | The MCP server connected (MCP revision 2025-11-25). Model runs did not finish because of model service errors. |

## License

MIT AND OFL-1.1: diffdesk is MIT (`LICENSE`), and the bundled KaTeX fonts are SIL Open Font License 1.1 (`src/diffdesk/static/vendor/fonts/OFL.txt`).
The bundled CodeMirror, marked and KaTeX code keep their own license texts in `src/diffdesk/static/vendor/LICENSES.txt`.
