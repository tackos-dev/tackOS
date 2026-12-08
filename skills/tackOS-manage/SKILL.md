---
name: tackOS-manage
description: Reshape this machine's tackOS - Loadouts, layers, skills, rules and Projects - with the owner.
disable-model-invocation: true
---

**Reshape** tackOS with the owner: whatever `$ARGUMENTS` asks, such as a new Loadout on top of another, a skill moved to a different layer, a layer split in two, or a Project moved between Loadouts. Work out the change together, in tackOS's own terms. There is no fixed list of operations.

## Steps

### 1. Picture

Read `GLOSSARY.md` in the tackOS layer, and sync's [Loadout files](../tackOS-sync/SKILL.md#loadout-files). Run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --overview`, and list `~/.tackOS/loadouts/` with each Loadout's `extends` and the Active Loadout marked.

When `$ARGUMENTS` is empty, show that picture and ask what to change. Done when you and the owner agree on the outcome.

### 2. Propose

Show the exact change: each file edited, created, moved or deleted, as a diff or a move, and each layer repo that gets a commit. For each skill the change creates, ask the owner who runs it, and set its flag as the Rules say. Check it against [Rules](#rules). Done when the owner says yes to that exact change. A changed answer means a new proposal.

### 3. Apply

Make the approved change and nothing else. Commit and push each changed layer repo with a message in its own style. When the change puts in a repo that does not exist yet, walk the owner through [New repos](#new-repos) first. Done when every approved change is on disk and every changed layer repo reports up to date with its remote.

### 4. Prove

Run `…check.py --sources`. When it fails, show its report, undo your file edits, and go back to step 2. Then follow [tackOS-sync](../tackOS-sync/SKILL.md) steps 3 to 7: fetch, install, validate, plan, wait for yes, apply and verify. Done when the check prints `Check: ok`. Report what changed, the plan's changes and the check's result.

## Rules

The check enforces the shape of each Loadout chain (no cycle, no duplicate, tackOS first in the root). These rules are yours to keep:

- **History stays as it was.** `switches.log` lines and the `loadout:` stamps on Day Entries keep the names they were written with.
- **Renaming the Active Loadout** also rewrites `~/.tackOS/loadouts/active` and appends a `switches.log` line with the new name, so Harvest finds it from then on. Renaming any Loadout updates every `extends` that names it.
- **The Active Loadout and every parent stay.** To delete one, switch away first, or repoint its children.
- **Machine-wide files** (`author`, `applied/`) hold what belongs to the machine; a Loadout never names them.
- **Layer content** moves with its history: a moved skill or rule is removed from one layer and added to the other in commits that say so.
- **Who runs a skill** is its frontmatter: `disable-model-invocation: true` makes it a **Command**, which only the owner runs, by name; `user-invocable: true` lets the owner and the agent both run it; neither leaves it to the agent. Turning a skill into a Command, or back, is a change to that flag.

## New repos

The owner creates each new repo; you cannot. Ask them to:

- **Name it** by convention: `tackOS-layer-<name>` for a layer (its checkout is `~/.tackOS/layers/<name>`), or `tackOS-project-<name>` for a Project. Make it private unless the owner says otherwise.
- **Add it to the token** of the Loadout that lists it, in `~/.tackOS/loadouts/<name>/credentials`.
- **Give a layer its scope line:** the first paragraph under the title of its `AGENTS.md`, or of its `README.md` when it has no rules.
- **Give a Project its `project.md`** after sync clones it: frontmatter with `project`, and `repos` (as `host/owner/name`) or `dirs` (as `~/…`), each given to one Project only.

A folder layer or folder Project has no repo: make the folder under `~/.tackOS/` yourself.
