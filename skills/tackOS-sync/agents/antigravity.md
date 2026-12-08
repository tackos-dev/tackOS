# Antigravity

One agent tackOS wires, named `antigravity` in a Loadout's `agents`: Google's Antigravity CLI, `agy`. The Antigravity desktop app shares its rules, skills, MCP servers and hooks, so it gets them too. Every agent file has these sections; [Agents](../SKILL.md#agents) says which skill reads each one.

## Prerequisites

Antigravity loads these beside tackOS's files, so each must be absent or empty: `~/.gemini/GEMINI.md`, `~/.gemini/AGENTS.md`, `~/.gemini/config/GEMINI.md`, and the folder `~/.gemini/skills/`. They are often left over from Gemini CLI. Hint: put their rules and skills in a layer, then move them aside.

## Wiring

- Rules: Antigravity reads `~/.gemini/config/AGENTS.md`, and sync writes it whole, as for [Codex](codex.md#wiring): the same first line, the same `<!-- tackOS: from … -->` line before each layer's text, the same collision and removal. The recap rewrites it after the pulls.
- Skills: `~/.gemini/config/skills/<name>` → the skill's folder, for every skill found in every layer.
- Slash: Antigravity makes each skill a `/<name>` command. It needs nothing more.
- Commands: Antigravity has no switch that keeps a skill from the model, so it can load a Command on its own. Its description is the only guard.

## Config

| Output, merged in place | Managed set, from each layer | Record | Drift reads |
|---|---|---|---|
| `~/.gemini/antigravity-cli/settings.json` | `agents/antigravity/settings.json` | `antigravity-settings.json` | the whole file, except Antigravity's own state: `trustedWorkspaces` |
| `~/.gemini/config/mcp_config.json` | `mcpServers` from `config/mcp.json`, in the form below | `antigravity-mcp.json` | the whole file |
| `~/.gemini/config/hooks.json` | `agents/antigravity/hooks.json` | `antigravity-hooks.json` | the whole file |

`hooks.json` maps a hook's name to its events. tackOS ships `tackos-recap-reminder`, a `SessionStart` hook. A hook's output must be JSON, so the reminder prints `{"injectSteps": [{"systemMessage": {"systemMessage": …}}]}`.

## MCP servers

`mcpServers` in `mcp_config.json`. A local server is `{command, args, env}`; a remote one is `{serverUrl, headers}`, from the entry's `url`.

## Skills folder

`~/.gemini/config/skills/`. Antigravity writes no folder there itself.

## Sessions

- Store: the CLI keeps each conversation in `~/.gemini/antigravity-cli/`, and the desktop app in `~/.gemini/antigravity/`. Read both. Read only.
- Index: `conversation_summaries.db` in each store, table `conversation_summaries` (`conversation_id`, `workspace_uris`, `parent_conversation_id`, `last_modified_time`). The file does not open in place, even read-only, so copy it with its `-wal` and `-shm` files to a temp folder, read the copy with plain `sqlite3` (the copy fails to open with `-readonly` too), then delete the copy. The original is never opened. Take rows whose `last_modified_time` is after the earliest window start.
- Transcript: `brain/<conversation_id>/.system_generated/logs/transcript.jsonl` in the same store, one JSON object per step, with `step_index`, `type`, `source`, `created_at` and `content`. Messages: steps of type `USER_INPUT` (the owner), whose `content` holds the request inside `<USER_REQUEST>` tags followed by Antigravity's own metadata, and `PLANNER_RESPONSE` (the agent), whose text is in `content`.
- Tool calls: a `PLANNER_RESPONSE` step's `tool_calls`, a list of `{name, args}`. Each value in `args` is itself JSON text, so decode it. Commands are `run_command`, with the command in `CommandLine`. A call that names a file in an argument such as `Path` touched that file; `read_file` only reads it. Each call's result is the next step of type `GENERIC`, whose `content` says, for a command, `Command exited with code <n>.`, then its output.
- Not read: `thinking` on a `PLANNER_RESPONSE`, and `ERROR_MESSAGE` steps, which are Antigravity's own retries.
- Not read: the `conversations/*.db` files, whose steps are protobuf.
- Skill runs: the owner's request starts with `/<name>`, then the arguments.
- Launch dir: the first entry of `workspace_uris`, a `file://` URI. A conversation with none (the desktop app opened on no folder) has no launch dir: harvest it only after a claim.
- Not top-level: a conversation with `parent_conversation_id` set, which a sub-agent runs.
- Kept: tackOS relies on no expiry.
- In a Day Entry: `antigravity:<conversation_id>`.

## Project settings

None read.
