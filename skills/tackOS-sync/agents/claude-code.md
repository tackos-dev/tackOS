# Claude Code

One agent tackOS wires, named `claude` in a Loadout's `agents`. Every agent file has these sections; [Agents](../SKILL.md#agents) says which skill reads each one.

## Prerequisites

None.

## Wiring

- Rules: `~/.claude/rules/<layer>.md` → `~/.tackOS/layers/<layer>/AGENTS.md`, one per layer that has one.
- Skills: `~/.claude/skills/<name>` → the skill's folder, for every skill found in every layer.
- Slash: Claude Code offers every skill after `/`, except one that sets `user-invocable: false`. It needs nothing more.
- Commands: Claude Code reads `disable-model-invocation` and keeps a Command from the model. It needs nothing more.

## Config

| Output, merged in place | Managed set, from each layer | Record | Drift reads |
|---|---|---|---|
| `~/.claude/settings.json` | `agents/claude/settings.json` | `claude-settings.json` | the whole file |
| `~/.claude.json` | `mcpServers`: `config/mcp.json`, in the form below | `claude-mcp.json` | only `mcpServers`, since Claude keeps its own state in the rest |

## MCP servers

The `mcpServers` key of `~/.claude.json`. A local server is `{"type": "stdio", "command", "args", "env"}`; a remote one is `{"type": "http", "url", "headers"}`.

## Skills folder

`~/.claude/skills/`. Claude writes `synced` itself, for its claude.ai sync, so that folder is never drift.

## Sessions

- Store: `~/.claude/projects/*/*.jsonl`, depth 2 only, files modified since the earliest window start. The file's folder name is unreliable; use records.
- Records with `type` `user` or `assistant` carry `timestamp` (UTC), `cwd`, `gitBranch`, `sessionId` and `message`.
- Skill runs: the owner's message holds `<command-name>/<name></command-name>`, then the arguments in `<command-args>`. The skill's text follows in a record that starts with `Base directory for this skill: <path>`. That record is the harness's, not the owner's. The same record shows a skill that the agent loads.
- Launch dir: the first record's `cwd`.
- Not top-level: sidechains (`isSidechain: true`) and the transcripts in `subagents/` folders. Compaction records (`isCompactSummary: true`) are not read.
- Kept for 30 days: Claude deletes older transcripts.
- In a Day Entry: `claude:<sessionId>`.

## Project settings

`.claude/settings.local.json` in the launch dir: its `permissions` entries.
