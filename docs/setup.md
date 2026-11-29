# Set up diffdesk with an AI tool

This page shows how a coding agent uses diffdesk, and how to connect diffdesk to
each AI tool.

- [How agents use it](#how-agents-use-it)
- [Two ways to connect](#two-ways-to-connect)
- [diffdesk setup](#diffdesk-setup)
- Tools: [Claude Code](#claude-code), [Codex CLI](#codex-cli),
  [Gemini CLI](#gemini-cli), [Cursor](#cursor), [opencode](#opencode),
  [VS Code with GitHub Copilot](#vs-code-with-github-copilot),
  [Devin Desktop](#devin-desktop-formerly-windsurf), [Grok Build](#grok-build)
- [Agents without MCP](#agents-without-mcp)

## How agents use it

Any agent that can run shell commands can use diffdesk. `diffdesk guide` prints
a short guide for agents. Tell the agent to run it, or paste its output into the
agent's instructions. Agents that support MCP can use the MCP server instead
(see [Two ways to connect](#two-ways-to-connect)).

1. The agent commits one change and runs `diffdesk add` to write a subject for it.
2. You review the subjects in the browser (`diffdesk serve`).
3. The agent runs `diffdesk reviews --waiting` to read your verdicts,
   comments, line comments and edits of the subjects that wait for it.
4. An edit file holds the full new content of a file, as you changed it. The
   agent compares it with the file at the subject's `head`.
5. The agent commits its answer and runs `diffdesk add --answers PACKAGE/ID`,
   so that the old subject no longer waits.

If the agent rewrites a commit (rebase or amend), it runs `diffdesk add` again
with the same `--id` and `--force`, so that the subject points at the new commit.

All options of `diffdesk add`, `diffdesk reviews` and `diffdesk guide` are in
[settings.md](settings.md#commands).

## Two ways to connect

diffdesk works with a coding agent in one of two ways:

1. **Commands.** An agent that can run shell commands uses `diffdesk add`,
   `diffdesk reviews` and `diffdesk guide` (see
   [How agents use it](#how-agents-use-it)).
2. **MCP server.** `diffdesk mcp [--root PATH]` runs an MCP server on standard
   input and output (stdio). Its tools do the work of the commands:

   | Tool | Same as |
   | --- | --- |
   | `init_review` | `diffdesk init` |
   | `add_subject` | `diffdesk add` |
   | `list_reviews` | `diffdesk reviews` |
   | `get_agent_guide` | `diffdesk guide` |
   | `validate_subjects` | `diffdesk validate` |

   It also has two MCP prompts. `add-subjects` asks the agent to write subjects
   for recent commits (argument `count` or `revisions`). `apply-reviews` asks
   it to read the verdicts and do what they ask.

Every MCP tool takes the optional argument `project_dir`, the absolute path of
the project folder. The server finds the review root from there, with the
[review root rule](settings.md#review-root). The server speaks MCP revisions
2026-07-28, 2025-11-25 and 2025-06-18.

If diffdesk is not installed, use `uvx` as the command and `diffdesk mcp` as its
arguments: `"command": "uvx", "args": ["diffdesk", "mcp"]`.

## diffdesk setup

`diffdesk setup TOOL [TOOL ...]` connects AI tools in the project folder. For
each tool, it adds a `diffdesk` entry to the project MCP config file of the tool
and copies the diffdesk skill file to `<skills folder>/diffdesk/SKILL.md`. If the
[review root rule](settings.md#review-root) finds no root, setup creates
`review/` in the project folder. `--dry-run` prints the changes and writes
nothing.

| Tool | Name for setup | MCP config file | Skills folder |
| --- | --- | --- | --- |
| Claude Code | `claude-code` | `.mcp.json` | `.claude/skills` |
| Codex CLI | `codex` | `.codex/config.toml` | `.agents/skills` |
| Gemini CLI | `gemini` | `.gemini/settings.json` | `.agents/skills` |
| Cursor | `cursor` | `.cursor/mcp.json` | `.agents/skills` |
| opencode | `opencode` | `opencode.json` | `.agents/skills` |
| VS Code with GitHub Copilot | `vscode` | `.mcp.json` | `.github/skills` |
| Devin Desktop | `devin` | `.devin/mcp_config.json` | `.agents/skills` |
| Grok Build | `grok` | `.grok/config.toml` | `.agents/skills` |

At the end, setup prints the step that you still must do in each tool. Then
tell your agent: "use diffdesk". The project folder, the server command, how
setup changes existing files and the entry for each tool are in
[settings.md](settings.md#diffdesk-setup-tool-tool-).

The sections below also show how to connect each tool by hand. They follow the
documentation of each tool (read in November 2026). The label under each tool
name says whether the setup was run with diffdesk. The tests of 2026-11-29 used
`diffdesk setup` and diffdesk 0.2.0. The tests of 2026-11-25 used diffdesk 0.1.0
and an MCP entry written by hand. The test method and results are in the
README, under [Tested with](../README.md#tested-with).

## Claude Code

Label: tested 2026-11-29 with `diffdesk setup`, Claude Code 2.1.308,
claude-opus-5-5.

```bash
diffdesk setup claude-code
```

This writes `.mcp.json` and `.claude/skills/diffdesk/SKILL.md`. Claude Code
shows the project server `diffdesk` as "Pending approval": start `claude` in
the project and approve it.

By hand:

```bash
claude mcp add --transport stdio --scope project diffdesk -- diffdesk mcp
```

`--scope project` stores the server in `.mcp.json` in the project. You can also
write that file yourself:

```json
{
  "mcpServers": {
    "diffdesk": { "command": "diffdesk", "args": ["mcp"] }
  }
}
```

## Codex CLI

Label: tested 2026-11-29 with `diffdesk setup`, Codex CLI 0.162.1, gpt-6-luna.

```bash
diffdesk setup codex
```

This writes `.codex/config.toml` and `.agents/skills/diffdesk/SKILL.md`. Codex
loads `.codex/config.toml` only in a trusted project: mark the project as
trusted in Codex.

By hand:

```bash
codex mcp add diffdesk -- diffdesk mcp
```

Or add this to `~/.codex/config.toml` (or `.codex/config.toml` in a trusted
project):

```toml
[mcp_servers.diffdesk]
command = "diffdesk"
args = ["mcp"]
```

## Gemini CLI

Label: set up per docs, not run.

```bash
diffdesk setup gemini
```

This writes `.gemini/settings.json` and `.agents/skills/diffdesk/SKILL.md`.
Gemini CLI loads `.gemini/settings.json` only in a trusted folder: trust the
project folder in Gemini CLI.

By hand:

```bash
gemini mcp add -s project diffdesk diffdesk mcp
```

Or add this to `.gemini/settings.json` in the project (or
`~/.gemini/settings.json`):

```json
{
  "mcpServers": {
    "diffdesk": { "command": "diffdesk", "args": ["mcp"] }
  }
}
```

## Cursor

Label: set up per docs, not run.

```bash
diffdesk setup cursor
```

This writes `.cursor/mcp.json` and `.agents/skills/diffdesk/SKILL.md`. If you
use the Cursor CLI (`agent`), also run `agent mcp enable diffdesk`.

By hand, add this to `.cursor/mcp.json` in the project (or `~/.cursor/mcp.json`
for every project). The Cursor CLI reads the same file.

```json
{
  "mcpServers": {
    "diffdesk": { "type": "stdio", "command": "diffdesk", "args": ["mcp"] }
  }
}
```

## opencode

Label: MCP connection tested 2026-11-25 with diffdesk 0.1.0, opencode 1.19.4,
model runs not completed. `diffdesk setup` not run.

```bash
diffdesk setup opencode
```

This writes `opencode.json` and `.agents/skills/diffdesk/SKILL.md`. setup knows
no other step for opencode.

By hand:

```bash
opencode mcp add diffdesk -- diffdesk mcp
```

Or add this to `opencode.json` in the project (or
`~/.config/opencode/opencode.json`):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "diffdesk": { "type": "local", "command": ["diffdesk", "mcp"] }
    }
  }
}
```

This is the opencode V2 format. In V1, the server goes directly under `"mcp"`,
without `"servers"`. setup writes the V2 format, and leaves an existing V1
`diffdesk` entry alone.

## VS Code with GitHub Copilot

Label: set up per docs, not run.

```bash
diffdesk setup vscode
```

This writes `.mcp.json` at the root of the workspace and
`.github/skills/diffdesk/SKILL.md`. setup knows no other step for VS Code.
Claude Code reads the same `.mcp.json`. If you set up both tools in one run, the
first tool on the command line writes the entry, and the second leaves it alone.
In the test of 2026-11-29, Claude Code connected with the entry that
`diffdesk setup vscode` writes.

By hand, add this to `.mcp.json` at the root of the workspace (or
`~/.copilot/mcp-config.json` for every workspace):

```json
{
  "mcpServers": {
    "diffdesk": { "type": "stdio", "command": "diffdesk", "args": ["mcp"], "tools": ["*"] }
  }
}
```

The [VS Code documentation](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration)
says not to use the older `.vscode/mcp.json` file (with `"servers"` in place of
`"mcpServers"`) for new Copilot setups.

## Devin Desktop, formerly Windsurf

Label: set up per docs, not run.

```bash
diffdesk setup devin
```

This writes `.devin/mcp_config.json` and `.agents/skills/diffdesk/SKILL.md`.
setup knows no other step for Devin.

By hand, with the Devin CLI:

```bash
devin mcp add -s project diffdesk -- diffdesk mcp
```

Or add this to `.devin/mcp_config.json` in the project (or
`~/.config/devin/mcp_config.json`):

```json
{
  "mcpServers": {
    "diffdesk": { "command": "diffdesk", "args": ["mcp"] }
  }
}
```

## Grok Build

Label: set up per docs, not run.

```bash
diffdesk setup grok
```

This writes `.grok/config.toml` and `.agents/skills/diffdesk/SKILL.md`. setup
knows no other step for Grok Build.

By hand:

```bash
grok mcp add --scope project diffdesk -- diffdesk mcp
```

Or add this to `.grok/config.toml` in the project (or `~/.grok/config.toml`):

```toml
[mcp_servers.diffdesk]
command = "diffdesk"
args = ["mcp"]
```

Grok Build also reads a project `.mcp.json` in the
[Claude Code](#claude-code) format.

## Agents without MCP

Add this line to the instruction file of the agent (`AGENTS.md`, `CLAUDE.md` or
`GEMINI.md`):

```text
For every change you commit, follow the steps that `diffdesk guide` prints.
```

Codex, Cursor, opencode, VS Code with Copilot, Devin and Grok Build read
`AGENTS.md`. Claude Code reads `CLAUDE.md`. Gemini CLI reads `GEMINI.md`.
