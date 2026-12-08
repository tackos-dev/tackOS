# Codex

One agent tackOS wires, named `codex` in a Loadout's `agents`. Every agent file has these sections; [Agents](../SKILL.md#agents) says which skill reads each one.

## Prerequisites

`~/.codex/AGENTS.override.md` is absent or empty. Codex reads it in place of `~/.codex/AGENTS.md`, so it would hide every layer's rules. Hint: move it aside, and put its rules in a layer.

## Wiring

- Rules: Codex reads one global rules file, so sync writes `~/.codex/AGENTS.md` whole. Its first line is `<!-- Written by tackOS sync from your layers' AGENTS.md files. Edit the layers, not this file. -->`. Then, for each layer with an `AGENTS.md`, in layer order: `<!-- tackOS: from ~/.tackOS/layers/<layer>/AGENTS.md -->` on its own line, then that file's text. A file without that first line is the owner's: it is a collision, and sync changes nothing until the owner moves it aside. The file is a copy, so a layer edit reaches Codex only when sync, the switch or the recap rewrites it; until then the check reports it as stale. With no rules, or with Codex dropped from the Loadout, sync removes the file.
- Skills: `~/.codex/skills/<name>` → the skill's folder, for every skill found in every layer. Codex also reads `~/.agents/skills`, but opencode reads that folder too, so a machine with both agents would list every skill twice.
- Commands: Codex ignores `disable-model-invocation`, and keeps a skill from the model only when `agents/openai.yaml` in its folder sets `policy.allow_implicit_invocation: false`. It reads no `SKILL.md` that is a symlink. So for each Command, sync writes a copy of the skill's files, except hidden ones, with that `agents/openai.yaml`, to `~/.tackOS/applied/codex-skills/<name>/`, and `~/.codex/skills/<name>` → that copy. Sync owns that folder: it removes a copy when its skill stops being a Command or Codex leaves the Loadout. The copy goes stale on a layer edit, and is rewritten as the rules file is.
- Slash: Codex runs a skill when the owner types `$<name>`, and lists them under `/skills`. It needs nothing more.

## Config

| Output, merged in place | Managed set, from each layer | Record | Drift reads |
|---|---|---|---|
| `~/.codex/config.toml` | `agents/codex/config.toml`, plus `mcp_servers` from `config/mcp.json` in the form below | `codex-config.json` | the whole file, except Codex's own state: `projects` (each folder's trust), `hooks.state` (each hook's trust) and `tui.screen_reader_detection_done` |

The output and the fragment are TOML. Sync reads and writes them as data, so a comment the owner typed into `config.toml` is lost when sync next changes it. Say so when a plan changes that file.

## MCP servers

`mcp_servers` in `config.toml`, one table per server. A local server is `{command, args, env}`; a remote one is `{url, http_headers}`, from the entry's `headers`.

## Skills folder

`~/.codex/skills/`. Codex writes `.system/` there itself; it is hidden, so Drift skips it.

## Sessions

- Store: `~/.codex/sessions/<yyyy>/<mm>/<dd>/rollout-<time>-<id>.jsonl`, one file per session, in the folder of the day it started. Read only.
- Each line is a JSON object with a `timestamp`, a `type` and a `payload`. The first is `session_meta`: its `payload` has the session's `id` and its `cwd`.
- Messages: `response_item` lines whose `payload.type` is `message`, with `role` `user` or `assistant`, and their text in the `text` of each item in `payload.content`. Codex adds its own context too, so skip `developer` messages and a user message whose text starts with `<environment_context>` or `# AGENTS.md instructions`. Read messages only from `response_item` lines: `event_msg` lines repeat them.
- Edits: a `response_item` whose `payload.type` is `custom_tool_call` and whose `name` is `apply_patch`. Its `input` names each file on an `*** Add File:`, `*** Update File:` or `*** Delete File:` line.
- Commands: a `response_item` whose `payload.type` is `function_call` (its `arguments` hold the command) or `local_shell_call`. Its result is the `function_call_output` with the same `call_id`, whose `output` shows the exit code.
- Not read: `reasoning` items, and `compacted` lines, which are compaction records.
- Skill runs: the owner's message starts with `$<name>`, then the arguments.
- Launch dir: the `cwd` in `session_meta`.
- Not top-level: a session whose `session_meta` has `parent_thread_id`, which a sub-agent runs.
- Kept: tackOS relies on no expiry. A `rollout-*.jsonl.zst` file is one that Codex compressed: skip it, and say so in the report.
- In a Day Entry: `codex:<id>`.

## Project settings

None read.
