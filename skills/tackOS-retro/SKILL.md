---
name: tackOS-retro
description: Review recent sessions for friction and the agents' config for drift, and propose approved changes to the OS Layers.
disable-model-invocation: true
---

The **Retro** reads recent sessions for **friction**, and the agents' config for **Drift** (what an agent holds that no layer declares), and turns both into proposed changes to the OS Layers. Each change lands only when the owner approves it. It changes layers, never Projects or development Repositories; the only change it makes to an agent is removing a skill folder it adopted into a layer. Vocabulary: `GLOSSARY.md` in the tackOS layer.

Layers hold nothing private. Every proposal, diff and commit message is written so that no Project, client, person or repo could be identified from it. The one exception is a **Local Layer**, which is never committed or pushed: it can hold a value that names a repo, person or client. Transcripts are read locally and stay there.

## Steps

### 1. Window

The window runs from the time in `~/.tackOS/retro-since` (an ISO 8601 local time, such as `2026-11-28T22:45`; a bare date means its midnight) to now. If the file is absent, start 7 days ago. An agent that deletes its sessions (its Sessions section in [Agents](../tackOS-sync/SKILL.md#agents)) leaves nothing older than it keeps them.

Done when you hold the window's start and end.

### 2. Collect

Run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --stretches <the window's start>`. Each line is one stretch of a top-level session from any agent: `<agent>:<session>  <loadout>  <project>  <first>  <last>  <launch dir>`, with `unmatched` for a stretch that routes to no Project. Keep the unmatched ones too. Exclude this session.

Done when you hold every session's id, agent, launch dir and Loadout.

### 3. Read for friction

Read user messages, assistant text, tool calls (each call's tool name and input) and tool errors. Skip thinking and tool results. Look for these signals:

- **Correction:** the owner says "no", "don't", "I said", undoes something, or redirects.
- **Repetition:** the owner gives the same instruction in more than one session.
- **Misfire:** a skill that should have triggered and didn't, or one that triggered and shouldn't have.
- **Bad rule:** a layer rule that the agent ignored, or that steered it wrong. Also read each layer's `AGENTS.md`, since every session loads it: a rule that changes nothing the agent does is a Bad rule, and so is guidance that only some tasks need, which belongs in a skill.
- **Detour:** a long search for something a context pointer would have found at once.
- **Context switching:** run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --report --days <the window's days>`. A Loadout with more than 2 switches per active hour is a signal: give its switches, hours and Projects. It goes on the For you list, because no layer change fixes it.

Note each signal with its sessions and a one-line paraphrase.

Done when every collected session and every layer's `AGENTS.md` has been read, and every signal seen in two or more sessions, or once with clear cost, is on the list.

### 4. Read the agents for drift

Run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --drift`. Each `drift` line is one entry a wired agent holds that no layer declares: a config value with its path and its value as JSON (a changed managed value shows its current value), or a skill folder that is not a managed link.

Then read, read-only, what each collected session's agent keeps in its launch dir (its Project settings section in [Agents](../tackOS-sync/SKILL.md#agents)). Note each permission entry that names no path, host or client: `Bash(./gradlew test:*)` qualifies, `Read(~/dev/acme/**)` does not. The rest stays in its repo.

Done when you hold every drift line and every generic local permission.

### 5. Draft proposals

Load `writing-for-agents` for how to write any rule. Prefer the strongest fix: a mechanical check (a script, a lint, a test) beats a skill step, and a skill step beats a written rule.

Turn signals and drift into **proposals**. Each proposal has:

- **Loadout:** the Loadout of the session the friction came from, or of the sessions, when it recurs under several.
- **Target layer:** a layer (or one of its Rulesets) of that Loadout's chain, whose **scope line** covers the friction. When the friction recurs under several Loadouts, prefer a layer they share. The scope line is the first paragraph under the title of its `AGENTS.md`, or of its `README.md` when it has no `AGENTS.md`. Scopes run from every domain, through one domain (such as building software or personal life), to this machine only. For friction, choose the narrowest scope it belongs to, but put something in a this-machine-only layer only when it would be wrong on any other machine. For drift, a value that names a repo, person or client goes only to a layer whose scope line says it is never pushed (a Local Layer), copied exactly; with no such layer in the Loadout, put it on the For you list with the hint to add one. For other drift, propose the pushed layer whose scope line says this machine only, since the change was made on this machine; propose a wider layer instead only when the item is plainly right for every machine (or for one domain on every machine), and say so in the reason. With no this-machine-only layer in the Loadout, propose the narrowest layer that fits and say that a Machine Layer would hold it. Target tackOS only for a fault in the machinery itself. Never choose by a layer's name or position. A read-only layer (its entry has `read-only: true`, or a ref that pins it to a tag or SHA) takes no proposal: give it to the next writable layer after it in Loadout order, and say in the reason that the scope's own layer is read-only. With no writable layer after it, or for a machinery fault when tackOS is read-only, put the item on the For you list as a note for that layer's owner.
- **Kind**, exactly one of:
  - **Rule:** an edit to the layer's `AGENTS.md`.
  - **Skill edit:** a change to a Personal Skill in the layer.
  - **New skill:** a new Personal Skill in the layer.
  - **Config:** drift adopted into one of the layer's config fragments. A server from an agent's MCP servers key (its MCP servers section in [Agents](../tackOS-sync/SKILL.md#agents)) goes in `config/mcp.json` in its agent-neutral form ([MCP servers](../tackOS-sync/SKILL.md#mcp-servers)), so every agent gets it; any other value goes in that agent's fragment (`agents/<agent>/`, as its Config section names it) at the same path. Group the drift lines of one change (such as one tool's hooks) into one proposal. Copy each value exactly as the agent holds it, so that sync records it as found and adds no second copy. When the item goes to a layer wider than this machine and its value holds an absolute home path, write the path as `~/…` instead, and put the agent's copy on the For you list: the owner removes it before the next sync.
  - **Adopt skill:** an unmanaged skill folder moved into the layer. A skill installed from an upstream joins an External Skillset by "Adding a skillset" in `../tackOS-upgrade/SKILL.md`; ask the owner when the folder does not show its upstream. Any other becomes a Personal Skill at `skills/<name>/`. The diff also removes the unmanaged folder, since sync's Collisions check fails while it is there.
- **Diff**, against `~/.tackOS/layers/<layer>`. Draft every Skill edit and New skill with `skill-creator`, including its evals and description tuning. For each New skill and Adopt skill, ask the owner who runs it: only the owner, by name (a **Command**: set `disable-model-invocation: true`), or the agent as well (with a slash for the owner too: set `user-invocable: true`; agent only: set neither).
- **Reason:** one line naming the friction in generic terms.
- **Severity:** how often it recurred and what it cost.

When friction comes from an External Skill, never edit its files. Propose instead a wrapper Personal Skill under a different name, or an upstream note the owner can send. A friction whose fix belongs in a development Repository (a lint rule, a CI job, a repo doc) goes on a separate **For you** list with no diff.

Then write every proposal for a layer other than a Local Layer (its layer, reason, severity and diff, not the For you list) to a file in a temporary folder, and run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --private <file>`. Reword each line it lists, and run it again.

Done when every signal from step 3 and every drift item from step 4 has become a proposal, gone on the For you list, or been set aside with a one-line reason, and `--private` prints `Private: none`.

### 6. Approve

Show proposals ranked by severity, one at a time: layer with its **account**, kind, reason, diff. A repo's account is the `<account>` in `https://<host>/<account>/<repo>`; a folder has none. A proposal **crosses accounts** when its layer's account differs from the account of a repo its friction was learned in: the `origin` of the git clone holding the launch dir of a session behind it. Show such a proposal with a first line naming both, such as `Crosses accounts: learned in acme (kettle), lands in you (base)`, so the owner approves knowing where the change goes. Ask about each one with your multiple-choice question tool (`AskUserQuestion` in Claude Code, `question` in opencode), with the crosses-accounts line, when there is one, in the question. The options: the proposed layer, marked recommended, labelled with its name and account and described by its scope line; up to two other writable layers of that Loadout's chain whose scope lines could also hold it; and **No**. Never offer a read-only layer. A free-text answer is an **edit**: revise and ask again. Choosing another layer is a yes to that layer: retarget the diff to it, and run step 5's privacy check on it again before you count it as approved. Then show the For you list.

Done when every proposal has a yes (to a layer) or a no, and each one that crosses accounts was shown with its line.

### 7. Apply

For each yes, in its layer's folder `~/.tackOS/layers/<layer>`: apply the diff. A Local Layer stops there, since it has no repo. In any other layer, commit it alone with the reason as the message, run the `tackOS-check` skill (Sources only, since a New skill is wired only by the next sync), and push only if it reports `Check: ok`. A failed check leaves the commit local and goes in the report with its fixes. Declined proposals are not recorded anywhere; if the friction recurs, the next Retro proposes it again. A declined drift item stays drift: it comes back at every Retro until it is adopted into a layer or the owner removes it from the agent's config.

Write the window's end, the time the Retro started reading, to `~/.tackOS/retro-since` as an ISO 8601 local time.

Done when each touched Local Layer reads back with its diff applied, `git status` in each other touched layer shows it level with its remote (or the blocked push is recorded), and `retro-since` holds the window's end time. If any New skill, Adopt skill or Config landed, tell the owner to run `/tackOS-sync` so that every wired agent can see it.
