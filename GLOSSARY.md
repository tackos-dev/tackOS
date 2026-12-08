# tackOS

A portable, self-improving agent setup that composes layered rules, skills and a loop, and runs the same way in any coding agent (today, Claude Code, opencode, Codex and Antigravity CLI).

## Language

### Layers

**OS Layer**:
A bundle of agent instructions, skills and settings, in a git repo or a local folder, that stacks with other layers in a Loadout.
_Avoid_: config, dotfiles, harness

**tackOS**:
The machinery: the loop, skill management, Loadout composition, agent portability, and the one rule they need (verify before done). First in every Loadout, so it holds nothing private and none of any owner's choices.
_Avoid_: core

**Base Layer**:
An owner's OS Layer whose scope line says it holds ways of working for every domain (rules, External Skills, statusline). Each owner has their own, under any name; `tackOS-layer-base`, listed straight after tackOS, is the convention.
_Avoid_: core, defaults, personal layer

**Area OS Layer**:
An OS Layer for one area of life or work, stacked on tackOS, and listed only by the Loadouts that need it. For example, **tackOS-layer-work** (how software gets built: base engineering rules plus Rulesets) and **tackOS-layer-home** (life outside work: personal preferences, voice and skills; personally-owned machines only).

**Machine Layer**:
An OS Layer whose scope line says it holds what is true of one machine only, and nothing that would be right on another. Each Loadout on that machine lists it. Any name works; `tackOS-layer-<machine>`, after the name the machine reports, is the convention.
_Avoid_: host layer, local config

**Local Layer**:
An OS Layer that is a folder on one machine, never committed or pushed. Each Loadout that needs it lists it. Its scope line says so. It is the only layer that can hold a setting that names a repo, person or client.
_Avoid_: private layer, ignore list


**Scope line**:
The first paragraph under the title of a layer's `AGENTS.md`, or of its `README.md` when it has no `AGENTS.md`: what the layer is for. The Retro chooses a target layer by it, never by name or position.
_Avoid_: description, purpose

**Ruleset**:
A technology-specific set of skills, in its own folder within an OS Layer (e.g. Kotlin, http4k, TypeScript).
_Avoid_: profile, stack

### Skills

**External Skill**:
A skill authored upstream by someone else, pinned to a version and upgraded deliberately.
_Avoid_: third-party skill, vendored skill

**External Skillset**:
A group of External Skills from one upstream, installed and upgraded together as a unit.
_Avoid_: External Set, bundle, pack, vendor dir

**Personal Skill**:
A skill authored and iterated on by the owner as part of daily use.
_Avoid_: custom skill, local skill

**Command**:
A skill that only the owner runs, by name: its frontmatter sets `disable-model-invocation: true`, and sync keeps it from the model in every agent that has a switch for it. It is a skill, not a separate kind of file.
_Avoid_: slash command, custom prompt, workflow

### Projects

**Project**:
A named stream of work with its own members, definition and Activity Log; the unit the recap reports on, and the boundary nothing crosses. Uses zero or more Repositories.
_Avoid_: workspace, repo (when the stream is meant)

**Project Definition**:
A Project's statement of what it is and which Repositories and directories its work happens in; what routes a session to the Project.
_Avoid_: manifest, config

**Repository**:
A git repo of development work, used by at most one Project on a given machine, or by none. Not an OS Layer or a Project's own repo.
_Avoid_: project (when the repo is meant)

**Activity Log**:
A Project's record of what was done and where it was left, kept with its Project Definition and apart from all OS Layers.
_Avoid_: journal, history, notes

**Day Entry**:
One author's work in one Project on one machine over one day, harvested up to its `through` time; the unit an Activity Log is made of, and extended only by Harvest while it is that author and machine's newest.
_Avoid_: session note, log entry, journal entry

**Open thread**:
A question or step in a Project that the owner raised or agreed to leave for later, or a blocker the work waits on, with the date it was first raised (`(since YYYY-MM-DD)`). An agent's unanswered question or offer is not one. Harvest copies it word for word from each Day Entry to the next until work or the owner closes it, so the newest Day Entry holds the Project's whole list.
_Avoid_: todo, item, loose end

**Loop**:
The cycle tackOS runs on any machine: start with the recap, work under a claimed Project, record with Harvest and improve with the Retro. It runs whenever the owner sits down at a machine, not on a schedule.
_Avoid_: daily loop

**Claim**:
The command an agent runs, `check.py --claim <project>`, when work moves to a Project; Harvest records the message it answers and the rest of the session, up to the next claim, in that Project's Activity Log. A line in the agent's text, exactly `tackOS: working on <project>`, is also a claim.
_Avoid_: tag, switch

**Harvest**:
The step that reads the agents' own sessions, up to the time it runs, and turns each stretch of one (split at claims) into a Day Entry in the one Project it belongs to: a paraphrase, never the transcript, code or logs. The only thing that writes to an Activity Log.
_Avoid_: capture, sync, import

**Retro**:
The step that reviews past sessions for friction, and the agents' config for Drift, and proposes changes to the OS Layers, each applied only once the owner approves it. Changes layers, never Projects.
_Avoid_: review, reflection

**Drift**:
A setting, MCP server or skill that an agent holds but no OS Layer declares, found by `tackOS-check --drift` and adopted into a layer (by default the Machine Layer) only through the Retro.
_Avoid_: unmanaged config, local changes

**Loadout**:
A named set of OS Layers, Projects and agents for one kind of work, such as developing or managing people. Its file is private to the machine and holds no absolute paths, so it can be copied to another. A machine holds one or more; the first is usually named `default`. A Project exists independently of any machine or Loadout.
_Avoid_: workspace, checkout, install, environment, setup, profile

**Active Loadout**:
The one Loadout that a machine's agents are wired to now. Switching changes it, and the wiring follows.
_Avoid_: current loadout, selected loadout

**Agent**:
A coding agent that tackOS wires a Loadout into, such as Claude Code, opencode, Codex or Antigravity CLI, named in the Loadout's `agents`. Each has one file in `skills/tackOS-sync/agents/` and one `Agent` in `check.py`, and passes the agent contract.
_Avoid_: harness, client, tool

**Ref**:
The point in a layer's or Project's history that a Loadout entry asks for: a tag, a branch or a commit. Without one, the entry follows its default branch.
_Avoid_: version, revision

**Pinned**:
Said of an entry whose ref is a tag or a commit: it stays at that point until the Loadout names another, and nothing can push to it, so it is read-only.
_Avoid_: locked, frozen
