---
name: tackOS-sync
description: Build or refresh this machine's Active Loadout from ~/.tackOS/loadouts/.
disable-model-invocation: true
---

Build this machine's **Active Loadout**: fetch the OS Layers and Projects of every Loadout into `~/.tackOS/`, install their External Skillsets, and wire each agent the Active Loadout names ([Agents](#agents)) to the Active Loadout's layers. Safe to re-run: every run converges on the same result. Vocabulary: `GLOSSARY.md` in the tackOS layer.

You own exactly three things: the symlinks that point into `~/.tackOS/` from the folders each agent's Wiring section names, the files that a Wiring section says sync writes whole, and the **managed entries** it writes into the config files each agent's Config section lists. Everything else on the machine is read-only to you. Development repos are never cloned, moved or edited.

## Steps

### 1. Check prerequisites

Check, never install:

- Node at least 22.20 (`node --version`). Hint: `nvm install --lts && nvm alias default 'lts/*'`.
- `git`, and a token in each root Loadout's `credentials` that reaches its chain's repos: `git -c credential.helper= -c credential.helper='<helper>' ls-remote <url> HEAD` per repo, with the helper that `check.py --helpers` prints for it. Hint: [Credentials](#credentials).
- `uv`, which runs the `tackOS-check` script (and any `uvx` server in `config/mcp.json`). Hint: `brew install uv`.
- Each agent the Loadout names (Claude Code and opencode, when a root names none): the checks in its file's Prerequisites section ([Agents](#agents)).

Done when every check passes, or you have stopped and listed each failure with its hint.

### 2. Read the Loadout

Read the Active Loadout: the name in `~/.tackOS/loadouts/active` (when it is absent, the only Loadout), its `loadout.md`, and each Loadout it `extends`, up to the root. Read `~/.tackOS/author`. When `~/.tackOS/loadouts/` holds no Loadout, this is a fresh machine: ask the owner for the author, layer repos, Project repos and the agents to wire, ask the first Loadout's name (`default` unless the owner picks another), write that Loadout, `active`, the first `switches.log` line and the machine-wide files, and show them. When there are several Loadouts and no `active`, ask the owner which one to make active and run `check.py --switch <name>`.

Done when `author` is set, the root of the chain lists tackOS first, and the machine has a name ([Machine name](#machine-name)).

### 3. Fetch

First, on every repo already under `~/.tackOS/` (tackOS itself included, since its first clone used one-off flags), set `origin` to its Loadout https URL (`git remote set-url origin <url>`) and set the helper, so that every fetch and push uses its Loadout's token and nothing else. `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --helpers` prints each repo with its helper ([Credentials](#credentials)); for each line:

```
git config --replace-all credential.helper ''
git config --add credential.helper '<helper>'
```

Then fetch the entries of **every** Loadout in `~/.tackOS/loadouts/`, not only the Active Loadout's. Each repo has one clone, shared by every Loadout that lists it:

- Each git layer: `~/.tackOS/layers/<layer>`, where `<layer>` is the repo name without the `tackOS-layer-` prefix (`tackOS` stays `tackOS`). Clone if absent; otherwise `git fetch`, [Audit](#audit) the incoming change, then `git merge --ff-only` (skip the merge for a repo pinned to a tag or SHA, which has no branch).
- Each folder layer (a Local Layer): `~/.tackOS/layers/<name>` must already exist.
- Each git Project: `~/.tackOS/projects/<name>`, where `<name>` is the repo name without the `tackOS-project-` prefix. Clone if absent; otherwise `git fetch`, [Audit](#audit) the incoming change, then `git rebase`.
- Each folder Project: `~/.tackOS/projects/<name>` must already exist.

Clone with the two `-c credential.helper` flags of step 1, naming the credentials file of the Loadout that lists the repo. Then run `--helpers` again and set the helper on the new clone the same way, and [Audit](#audit) its whole tree.

Then put each of the Active Loadout's repos at its ref. `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --refs` prints each one as `<repo> <ref>`. In each repo, run `git fetch --tags origin`, then [Audit](#audit) what the checkout brings in, then:

- `default`: check out the default branch (`git checkout <branch of origin/HEAD>`), then pull as above.
- `refs/heads/<branch>`: `git checkout <branch>` (git creates it from `origin/<branch>` when absent), then pull as above.
- `refs/tags/<tag>` or a SHA: `git checkout --detach <ref>`; no pull, since it is pinned.

A repo only another Loadout lists keeps its checkout until a switch makes that Loadout active. A repo with uncommitted changes, unpushed commits, a failed pull or checkout, or an audit finding the owner has not approved is left as it is and named in the report; carry on with the rest. Done when every Loadout entry exists on disk with the helper set and its incoming changes audited, and every repo `--refs` lists is at its ref or named in the report.

### 4. Install External Skillsets

For every `external/<skillset>/skills-lock.json` in every layer, run inside `external/<skillset>/`:

```
npx skills experimental_install -a opencode
```

`-a opencode` writes only the skillset's `.agents/skills/`; step 6 wires that into every agent. Before each install, copy the skillset's `.agents/` aside; after it, [Audit](#audit) the difference. On a finding the owner does not approve, put the copy back. A skill whose lock entry has a `ref` installs at that tag; one without follows its upstream's default branch.

Done when every skillset has `.agents/skills/` populated and audited, or its failure or finding is recorded for the report.

### 5. Validate

Run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --sources` (its checks: `../tackOS-check/SKILL.md`). Its `Collisions` line fails when an unmanaged entry in a wired agent's skills folder shares a name with a Loadout skill, since applying would overwrite it.

Done when it prints `Check: ok`. On any failure, stop the run and show its report.

### 6. Plan

Run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --plan`. It computes the target state ([Wiring](#wiring), [Config](#config)) with the record algorithm and prints one plan: links to add, repoint and remove, and per config file the managed entries to add, own, replace, change, restore, release and remove, plus every conflict and collision. Show the plan to the owner as it prints it. Wait for yes. A collision stops the run: the owner moves the entry aside, then the plan runs again.

Done when the owner has answered. Anything other than yes ends the run with nothing changed.

### 7. Apply and verify

Run `…check.py --apply`. It computes the plan again and writes exactly that: the links, each config file and its ownership record. When its lines differ from the plan the owner approved, show the difference and ask again. Then run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py`.

Done when it prints `Check: ok`. Report: what changed, repos left untouched in step 3, skillset install failures, and the check's result.

## Reference

### Loadout files

Everything here is machine-private and never committed. A machine holds one or more **Loadouts**, each a folder in `~/.tackOS/loadouts/` with a `loadout.md`: YAML frontmatter, with free notes in the body.

```yaml
# ~/.tackOS/loadouts/default/loadout.md: a root Loadout, with no extends
---
layers:                  # order matters: later layers win config scalars
  - url: https://github.com/tackOS-dev/tackOS    # a root lists tackOS first
  - url: https://github.com/someone/tackOS-layer-shared
    read-only: true      # pulled and wired, but the Retro never changes it
  - url: https://github.com/someone/tackOS-layer-pinned
    ref: refs/tags/v1.2.0  # pinned: read-only, so no read-only line
  - url: https://github.com/daviddenton/tackOS-layer-work
projects:
  - url: https://github.com/daviddenton/tackOS-project-http4k
  - folder: garden       # folder-backed: ~/.tackOS/projects/garden
agents: [claude, opencode]  # the agents sync wires; claude and opencode when a root names none
recap-days: 7            # optional: the days of Day Entries the recap reads; 7 when no Loadout in the chain sets it
---
```

```yaml
# ~/.tackOS/loadouts/manager/loadout.md: a child Loadout
---
extends: default         # one parent; chains are allowed
layers:                  # added after the parent's layers; never tackOS
  - url: https://github.com/daviddenton/tackOS-layer-manager
projects:
  - url: https://github.com/daviddenton/tackOS-project-team
---
```

A child only adds: its `layers` come after its parent's, its `projects` join its parent's, and its `agents` join its parent's. Its `recap-days`, when it sets one, replaces its parent's. A layer or Project listed twice in one chain is an error, so `read-only` stays where a layer is first listed. Harvest reads every agent's sessions regardless of `agents`.

Machine-wide files, which no Loadout names:

- `~/.tackOS/author`: one line, the name stamped on every Day Entry, with the machine name.
- `~/.tackOS/loadouts/active`: the Active Loadout's name. When it is absent, the only Loadout is active; with several, none is, and the check asks for a switch.
- `~/.tackOS/loadouts/switches.log`: one line per switch, `<ISO time with offset> <name>`. Harvest finds a session's Loadout from the last line before the session started; a session before the first line belongs to the Loadout on that line.

The wired layer order is: the root's layers, then each child's down the chain. A Loadout lists its own Machine Layer and Local Layer (`folder: local`, never committed or pushed), usually last in the root, so a child's layers come after them. Each entry is a `url:` (a git repo) or a `folder:` (no repo). `read-only: true` marks a layer that this machine uses but does not change: the Retro never proposes to it ([Draft proposals](../tackOS-retro/SKILL.md#5-draft-proposals)). A `url:` layer or Project may carry `ref:`, written in full: `refs/tags/<name>`, `refs/heads/<name>` or a commit SHA. Its clone is checked out there; without one it follows its default branch. A tag or SHA **pins** the entry, which makes it read-only (nothing can push to it), so it takes no `read-only` line. A branch ref stays writable unless `read-only: true` says otherwise. A Project takes only a branch ref, since Harvest pushes to it.

`~/.tackOS/` stores no absolute paths.

### Machine name

The machine's name is the output of `scutil --get LocalHostName 2>/dev/null || hostname -s`. On macOS, set it in System Settings › General › Sharing › Local hostname. It is never written in the Loadout, so a Loadout moved to another machine takes that machine's name. Every Day Entry carries it, and the Machine Layer is named after it (`tackOS-layer-<machine>`). Keep it unique across the machines that share a Project.

### Credentials

tackOS repos are reached over https with one GitHub fine-grained token per root Loadout: owner is the account that holds them, access to the tackOS repos only (`tackOS`, the other layers, `tackOS-project-*`), permission Contents read and write. Each new tackOS repo must be added to the token. A fine-grained token has one owner, so it cannot reach a Loadout with repos under more than one owner (a user and an organisation, for example). For that Loadout, use a classic token with the `repo` scope. It reaches every repo that the account can reach. It lives in the Loadout's `~/.tackOS/loadouts/<name>/credentials`, mode 600, read by git's built-in `store` helper and configured per repo, so global git config and development repos are untouched. The empty `credential.helper` entry clears any system helper (such as `osxkeychain`) so the token is stored nowhere else.

The owner's first clone stores it (git asks for a username, which can be anything, and a password, which is the token):

```
git -c credential.helper= -c credential.helper='store --file ~/.tackOS/loadouts/default/credentials' \
  clone https://github.com/<owner>/tackOS ~/.tackOS/layers/tackOS
```

Every root Loadout has its own `credentials`. A child may have its own too (for repos under another account or organisation); without one it uses its parent's. Each repo uses the file of the Loadout that lists it. A repo several Loadouts list (tackOS, at least, when there are two root Loadouts) uses the file of the Active Loadout's chain, else of the first listing Loadout by name; a switch re-runs this step, so each Loadout's token is used and proved while it is active. Renaming a Loadout moves its file, so run step 3 again to reset the helpers. A repo has one helper file, because git stores a token that works into every helper it lists. Store a new Loadout's token with a first clone or `ls-remote` that names its file.

When a token expires, fetches and pushes fail: replace the token in its one line in its credentials file.

### Audit

A fetched change is live as soon as it lands, because every link points into the checkouts. So read every change before it lands: before a merge or rebase, before a checkout of another ref, before a new clone is wired, and before a reinstalled External Skillset is kept. Sync steps 3 and 4 and `/tackOS-recap` step 1 use this audit.

- **What to read:** `git diff HEAD...@{upstream}` before a merge or rebase; `git diff HEAD <ref>` before a checkout of another ref; the whole tree of a new clone; for an External Skillset, the difference between its `.agents/skills/` before and after the install. Read skills, rules and docs as well as code: a skill can tell the agent to run a command.
- **A finding** is a change that makes an agent or a script do one of these:
  - download and run code (`curl … | sh`, or `npx` or `uvx` of a package the layer did not use before);
  - send data off the machine, or read credentials, tokens or keys (`~/.tackOS/loadouts/*/credentials`, `~/.ssh`, environment variables);
  - delete or overwrite files outside its own layer, or change git, shell or agent config;
  - hide what it does: encoded text, `eval` of fetched text, or an instruction to keep something from the owner.
- **Always show the owner** a new or changed command that runs without being asked, even when it looks safe: a hook, a `statusLine`, an MCP server's `command`, an opencode plugin, or a script that bootstrap or a skill runs.
- **Clean:** land the change. **A finding:** leave the repo or the skillset as it was, show the owner each file and line with the reason, and land the change only when the owner says so. Name every finding in the report.

### Layer anatomy

Everything is optional except that a layer is a git repo, or a folder for a Local Layer:

- `AGENTS.md`: the layer's rules.
- `skills/<name>/SKILL.md`: Personal Skills. A Ruleset is a folder in its layer with its own `skills/` and `external/`.
- `external/<skillset>/skills-lock.json`: one External Skillset, written by `tackOS-upgrade`. Its `.agents/` dir is gitignored and restored by step 4.
- `config/mcp.json`: the agent-neutral MCP fragment ([MCP servers](#mcp-servers)).
- `agents/<agent>/`: each agent's own config fragment, which its file's Config section names, and anything else its Wiring section links, such as opencode's `plugins/`. Sync still reads a fragment in its old place, `config/claude-settings.json` or `config/opencode.json`, and the check warns until it moves.

Find skills with `**/skills/*/SKILL.md` and `**/external/*/.agents/skills/*/SKILL.md`; ignore anything else under `.agents/`.

### Wiring

Wire only the agents in the Loadout's `agents` (`claude` and `opencode` when a root names none, so that a newly supported agent is opt-in). An agent dropped from the list loses its managed symlinks and managed config entries on the next run.

- Each wired agent gets every layer's rules, every skill found in every layer, and a way to run each skill by name, as its file's Wiring section says. A skill whose frontmatter sets `user-invocable: false` is the agent's alone: Claude Code leaves it off its `/` menu, and sync gives it no opencode command.
- A **Command** is a skill whose frontmatter sets `disable-model-invocation: true`: only the owner runs it, by name. Each agent keeps a Command from the model, as its file's Commands line says.
- Remove managed symlinks that are no longer in the target; leave every other entry alone.

### Config

Merge each fragment kind across layers in Loadout order: objects merge deeply, arrays concatenate and dedupe, later scalars win. Each output's **managed set** is built from the sources its agent's Config section gives it.

Each output file is shared with other writers: iTerm and other tools add hooks, and the agents write their own settings. So sync changes only what it owns, and keeps an **ownership record** per output in `~/.tackOS/applied/<record>`, named in that section.

Work in **leaves**: a scalar at an object path, or one element of an array (an object element is compared whole). Values are equal when they are equal as JSON: types must match, and key order inside objects is ignored. The record is JSON: a list of leaves, each with its `path` (a list of object keys, ending in `"[]"` for an array element, such as `["instructions", "[]"]`; never an index), the `value` applied, and its **prior**: `{"absent": true}` (sync added it), `{"replaced": <old value>}`, or `{"found": true}` (the output already held the same value, so the owner keeps it). It also lists the containers sync `created`.

Compute every change in memory, then write the output and its record once:

1. **Dropped:** for each recorded leaf no longer in the managed set: if the output still holds the applied value, restore the prior (delete if `absent`, put back the replaced value, leave it if `found`). Otherwise it is a conflict.
2. **Kept:** for each recorded leaf still in the managed set: if the output still holds the applied value, set the new value in place (a `found` leaf whose value changes becomes `replaced`, with the old value as prior). If it holds the new value instead, record that value and change nothing. Otherwise it is a conflict: the owner's value stays, and the leaf stays in the record.
3. **New:** for each managed leaf not yet recorded: if the output already holds the same value, record it as `found` and change nothing. If the path holds a different value, replace it and record that value as the prior. If absent, add it (append, for an array) and record `absent`.
4. **Tidy:** remove an object or array that step 1 emptied, if the record lists it as `created`. Dropped leaves, including dropped conflicts, leave the record.

A **conflict** (the owner changed or removed a leaf sync applied, or a path's shape does not fit, such as a scalar where the fragment needs an object) is never overwritten or re-added. The plan lists each one on every run until the owner settles it by editing the fragment or the output. Leaves sync does not own are never touched. Keys keep their order; an edited array element moves to the end, since it is dropped and added. Between layers, a later layer's value replaces an earlier one of a different shape. An empty `{}` or `[]` in a fragment has no effect. Write JSON with two-space indentation, in the file's existing key order. A `.toml` output or fragment is TOML, merged as the same data. Write every path sync puts into a config or record under the home folder as `~/…`, so that `~/.tackOS/` stays free of absolute paths. Lasting tweaks belong in a fragment.

Each output belongs to its agent, so it is applied only when that agent is wired. Each agent's file lists its outputs, their managed sets and their records in its Config section.

### MCP servers

`config/mcp.json` maps each server name to one agent-neutral entry, in the shape most MCP servers document: a local server has `command`, optional `args` and optional `env`; a remote server has `url` and optional `headers`. Secrets stay out of it, since layers are committed. Sync writes each entry in every wired agent's form, which its file's MCP servers section gives. Omit a key whose source is absent.

### Agents

Each agent tackOS can wire has one file in `agents/`, named in a Loadout's `agents` as below:

| Name | File |
|---|---|
| `claude` | [Claude Code](agents/claude-code.md) |
| `opencode` | [opencode](agents/opencode.md) |
| `codex` | [Codex](agents/codex.md) |
| `antigravity` | [Antigravity](agents/antigravity.md) |

Every file has the same sections. Read each one when its branch comes up, for every agent it concerns:

- **Prerequisites:** what sync step 1 and the check prove before wiring the agent.
- **Wiring:** where its rules and skills go, any file sync writes whole for it, and how the owner runs a skill by name.
- **Config:** its outputs, managed sets, records, and the part of each output that Drift reads.
- **MCP servers:** the key that holds its servers, and its form of a local and a remote entry.
- **Skills folder:** the folder Drift reads, and any entry the agent writes there itself.
- **Sessions:** where Harvest and the Retro find its sessions, which are top-level, its launch dir, how long it keeps them, and how a Day Entry names one.
- **Project settings:** what the Retro reads in a session's launch dir.

`check.py` holds the same knowledge as one `Agent` per agent, and `tests/test_agents.py` holds the contract each one passes. Adding an agent adds a file here, a row above, an `Agent` and a test driver.

### Projects

A Project is `~/.tackOS/projects/<name>/`: `project.md` (its Project Definition) and `activity/` (its Activity Log). Sync fetches and validates Projects only. It never writes to them; only Harvest writes to an Activity Log.
