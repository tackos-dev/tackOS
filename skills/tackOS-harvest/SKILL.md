---
name: tackOS-harvest
description: Harvest past agent sessions into each Project's Activity Log as Day Entries. Use when the recap runs, or when asked to harvest.
---

**Harvest** turns the agents' own stored sessions into **Day Entries**: one per Project, author, machine and local day, up to the time it runs. It is the only writer of any Activity Log. Vocabulary: `GLOSSARY.md` in the tackOS layer.

Hard rule: a session's content reaches only the Activity Log of the one Project it routes to. Nothing crosses Projects, and nothing reaches an OS Layer.

## Steps

### 1. Plan

Run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --harvest-plan`. Days are calendar days in the machine's timezone. It prints:

- `now <time>`: Harvest reads up to this time. Every window ends there.
- `author` and `machine`: the names the Day Entries carry.
- `window <project> <start> <days>`: each Project with something to read, and its pending days. A window starts at the Project's **watermark**, where this author and machine's newest Day Entry stops: its `through` time, or the end of its day when it has none. With no entry yet, it starts at midnight 30 days ago.
- `lost <project> <days>`: days older than Claude keeps its sessions. Note them for the report.
- `stretch <agent>:<session>  <loadout>  <project>  <first>  <last>  <launch dir>`: each stretch that reaches into its Project's window. The command cuts each session into stretches at its claims and routes each stretch as [Routing](#routing) says.
- `late …`, in the same form: each stretch from before its Project's watermark that routes there only since that Project's last Harvest, because its `repos` or `dirs` changed. No Harvest has read it for that Project, so read it as a kept stretch, on its own day.
- `unmatched …` and `ignored …`: since the last Harvest on this machine, each stretch that matches no Project, and each claim that names no Project of its session's Loadout. Note both for the report.

When the owner names days to backfill (for example from a retention warning), harvest exactly those whole days for the named Projects instead: run `…check.py --stretches <the first named day's midnight>`, keep the named Projects' stretches on the named days, and skip any day that already has this author and machine's entry.

Done when you hold now, the author, the machine, each window, each kept stretch and each late stretch. With no `stretch` or `late` line, skip to step 4.

### 2. Read

For each Project with a kept or late stretch, run `…check.py --extract <project> <its window start>`, or from the midnight of its first late stretch's day when that is earlier; before the window start, read only the late stretches. For a backfill, give the first named day's midnight and read only the named days. The extract prints each local day as `## <date>`, then each of the Project's stretches that day (`<agent>:<session>  <launch dir>  <branch>`) with its owner and agent messages, edited files, and `git commit` and `git push` results. A recap or Harvest run, the text the harness sends in the owner's place, thinking, other tool results, compaction records and sub-agents' sessions are already gone from it.

Keep a stretch-day that committed or edited anything, however small, or that reached a decision. Drop the rest: empty sessions, lone questions, abandoned starts.

Done when every stretch-day in every extract is kept or dropped.

### 3. Write Day Entries

Write one Day Entry per Project for each pending day, and each day of a late stretch, that has any kept stretch-day, folding all of them together, with `through` set to the window's end, and `loadouts` listing each stretch's Loadout in order of first use (kept from the entry being rewritten, with new ones added). When the day already has this author and machine's entry (the watermark's day, or a late stretch's day), rewrite that entry: fold the new stretch-days into what it already says, so that it reads as one day. A late stretch-day on an earlier day than the newest entry also adds its new threads, and its closings, to the newest entry's Open threads. Skip days with none: no empty entries. Use the [Day Entry](#day-entry) shape exactly.

Write as a **paraphrase**. Code, logs, stack traces and credentials stay out entirely; short identifiers (ticket names, commit subjects, file paths, version numbers) may appear as is. Co-maintainers read the Project's log, so write for them too.

Record what happened to tickets that day: closed, claimed, decided or built. Do not list what a map or ticket list still holds: the map is the record of work to do.

**Where we left it** carries the weight: the recap is built from it. State the end state as of the day's last record, after every commit and push that day, and name one concrete next step that is still undone at that point. A session running past midnight continues in the next day's entry.

**Open threads** is the Project's whole list of [open threads](../../GLOSSARY.md), not only the day's, so the newest entry is the one place to find them. When you rewrite an entry, start from its own Open threads. For a new entry, start from the Project's newest Day Entry, from any author or machine (fold together the entries that share that day):

- Copy each thread forward word for word, with its `(since YYYY-MM-DD)` date. A thread without a date takes the date of the entry it is in.
- Take a thread off the list only when the day's work settled it, or the owner closed or dropped it. Then add `Closed: <its words> (since <its date>)` to Decisions, followed by how it ended.
- Add a thread, with the day's date, only when it is one of these:
  - a question or step the owner raised, or agreed to leave for later ("later", "park it", "ticket it");
  - a blocker: the work stopped, and it waits for an answer, a person or an outside event;
  - an earlier next step that the owner agreed to, when the day's next step replaces it and it was neither done nor dropped. Give it that entry's date.
- Do not add a question, offer or remark from an agent that the owner did not answer or act on: silence means no. Do not add work that a ticket or map already tracks.
- Put one thread in each bullet. Split a bullet that holds two threads, and give both parts its date.

Done when every pending day with work has its file, each with the window's end as `through`, and no other file changed.

### 4. Commit, push, report

For each Project with new entries that is a git repo: commit only the files it wrote, with message `harvest: <first-day>..<last-day> <author>@<machine>` (a single day needs no range), then `git pull --rebase`, then `git push`. Entries are one file per writer, so a rebase never conflicts. On push failure, leave the commit local, record the failure, and carry on; the next Harvest pushes it. A folder-backed Project just keeps its files.

Report, in this order, for the recap to use:

1. Entries written, per Project.
2. Unmatched launch dirs, with their days. Suggest adding each to a Project's `repos` or `dirs`.
3. Push failures, per Project.
4. Lost days (older than their agent keeps sessions).
5. Ignored claims, with their sessions and days, the Project each one named, and why, as its `ignored` line says: no such Project, or a Project outside the session's Loadout.

Before reporting, verify: every Day Entry written exists at its path, `…check.py` reports no `Projects` failure for it, and each pushed Project is level with its remote in `git status`. Done when that holds (push failures recorded) and the report is shown.

## Day Entry

Path: `~/.tackOS/projects/<project>/activity/YYYY/YYYY-MM-DD--<author>--<machine>.md`. Only Harvest rewrites an entry, and only this author and machine's: the newest one when a window starts inside its day, or one whose day has a late stretch.

```markdown
---
title: 2026-11-26 david@dirtyM2
type: activity
project: http4k
date: 2026-11-26
through: 2026-11-26T18:40
author: david
machine: dirtyM2
loadouts: [default]
agents: [claude, opencode]
repos: [github.com/http4k/http4k@main]
sessions: [claude:<sessionId>, opencode:<id>]  # as each agent's Sessions section names one
---

## Summary
Two to four lines: what the day was for.

## Decisions
- One line each.
- Closed: Should the release script fail on a Slack error? (since 2026-11-24): yes, it now does.

## Where we left it
The end state, then the concrete next step.

## Open threads
- Every thread still open in the Project, one per bullet: Is ticket 9 still needed? (since 2026-11-20)
```

Omit an empty section. `through` is the time Harvest read up to when it wrote the entry, as an ISO 8601 local time; an entry without one covers its whole day. `repos` lists `host/owner/name@branch` for each repo worked in, including repos outside the Project's definition that a routed session edited (the stretch decides the Project, not the repo it touched). A repo worked in is the git clone holding the launch dir or an edited path (`git -C <dir> rev-parse --show-toplevel`), named by its `origin` remote. Take its branch from the first that applies:

1. The launch dir's clone: the branch on the stretch's line in the extract.
2. Any other clone: the branch of that stretch's `git commit` (`commit ok on <branch>`).
3. Otherwise: the clone's current branch (`git -C <clone> branch --show-current`).
4. A clone that no longer exists: `host/owner/name` with no `@branch`.

`sessions` lists every session folded into the entry.

## Routing

`check.py --stretches` applies these rules. Read them to explain a result.

A **claim** names a Project in `~/.tackOS/projects/`: a `check.py --claim <project>` command the agent runs, or a line in agent text that reads exactly `tackOS: working on <project>`. Each claim starts a stretch, except a claim of the Project the stretch already belongs to. A claim made before any text of a reply starts its stretch at the owner message that reply answers, because that message asks for the move. A later claim starts its stretch at the claim. A claim naming a Project outside the session's Loadout (that Loadout's and its parents' Projects, from `check.py --loadout-at` at the session's first message) is ignored: it cuts nothing.

A stretch that starts at a claim belongs to the claimed Project. The stretch before the first claim belongs to the Project, among the Loadout's, that its launch dir (through `realpath`) matches:

- **Repo match:** the launch dir is inside a git clone with any remote whose `host/owner/name` equals an entry in the Project's `repos`. Ssh and https are equal, `.git` is dropped, and case is ignored.
- **Dir match:** the launch dir equals, or sits under, an entry in the Project's `dirs`.

A stretch that matches nothing is `unmatched`.
