# opencode

One agent tackOS wires, named `opencode` in a Loadout's `agents`. Every agent file has these sections; [Agents](../SKILL.md#agents) says which skill reads each one.

## Prerequisites

The shell profile (`~/.zshrc`, `~/.bashrc` or `~/.profile`) exports `OPENCODE_DISABLE_CLAUDE_CODE=1`, so that opencode reads only what tackOS wires and ignores `~/.claude`. Check the profile, not this shell: opencode reads the variable when it starts, and the shell running sync may predate it. Hint: add `export OPENCODE_DISABLE_CLAUDE_CODE=1` to the profile and open a new terminal before starting opencode.

## Wiring

- Rules: `instructions` in `~/.config/opencode/opencode.json` lists each layer's `AGENTS.md` in layer order, written as `~/.tackOS/layers/<layer>/AGENTS.md`.
- Skills: `~/.config/opencode/skills/<name>` → the skill's folder, for every skill found in every layer.
- Plugins: `~/.config/opencode/plugins/<name>` → each folder in a layer's `agents/opencode/plugins/`. opencode loads every folder there; a TUI plugin is a `tui.tsx` at the folder's root, built on `@opencode/plugin/tui`, which opencode supplies at runtime. tackOS ships `tackos-status`, which shows the Active Loadout and when the recap and the Retro last ran in the sidebar footer.
- Commands: opencode reads `disable-model-invocation` and keeps a Command from the model, while its skill tool still loads it for the command below.
- Slash: opencode's TUI offers commands, not skills, after `/`. So for every skill, except one whose frontmatter sets `user-invocable: false`, `commands.<name>` in `opencode.json` has `description`, the skill's description, and `template`: `Load the <name> skill with your skill tool and follow it.`, then a space and opencode's arguments placeholder, which is a dollar sign followed by `ARGUMENTS`. (This text spells the placeholder out because Claude Code replaces that token in any skill it runs.)

## Config

| Output, merged in place | Managed set, from each layer | Record | Drift reads |
|---|---|---|---|
| `~/.config/opencode/opencode.json` | `agents/opencode/opencode.json`, plus `instructions` and `commands` from [Wiring](#wiring), plus `mcp.servers` from `config/mcp.json` in the form below | `opencode.json` | the whole file |

## MCP servers

`mcp.servers` in `opencode.json` (opencode 2.x nests servers there; `opencode debug config` shows the resolved list). A local server is `{"type": "local", "command": [command, ...args], "environment": env}`; a remote one is `{"type": "remote", "url", "headers"}`.

## Skills folder

`~/.config/opencode/skills/`. opencode writes no folder there itself.

## Sessions

- Store: `sqlite3 -readonly ~/.local/share/opencode/opencode.db`. Read with `-readonly` only; never copy the db.
- Table `session_v2` (`id`, `directory`, `parent_id`, `time_created`, `time_updated` in epoch ms): rows with `time_updated` after the earliest window start. Messages are in `session_message` (`id`, `session_id`, `type`, `seq`, JSON `data`), ordered by `seq`. An agent message's text and tool calls are in `session_part` (`message_id`, `ordinal`, JSON `data`), ordered by `ordinal`; older opencode keeps them in the message's `data.content` instead, so read both. Take each message's time from its `data` (its created time); if a message has none, the session counts for every day between `time_created` and `time_updated`.
- Skill runs: the owner's message holds the command's template, `Load the <name> skill with your skill tool and follow it.`, then the arguments.
- Launch dir: the session's `directory`.
- Not top-level: child sessions (`parent_id` set).
- Kept: tackOS relies on no expiry.
- In a Day Entry: `opencode:<id>`.

## Project settings

None read.
