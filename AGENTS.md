# tackOS

The machinery's rules, shared by every Loadout. Ways of working belong in a Base Layer.

## Verify before done

Every skill, in any layer, ends by proving its result with an observable check: the file reads back as intended, the symlink resolves, the push reached the remote, the output parses. Report what was checked. A step's "done" is the check passing, not the action being taken. For the Loadout as a whole, the check is the `tackOS-check` skill.

Answer a factual question the same way: "are these the same?", "does it pass?" and "what changed?" get a diff, a run or a read, and the answer names what you checked.

## Claim the Project you work on

When work moves to a Project other than the one this session is recording for, claim it: run `uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --claim <project>`, with the Project's name as in `~/.tackOS/projects/`. Run the claim as a command of its own, exactly as written: a claim inside `bash -c`, a pipe or a `&&` chain does not count. Claim the name you expect; do not list the Projects first. When the owner's message moves the work, make the claim the first action of your reply. Harvest then records the message you answer and everything after it in that Project's Activity Log, whatever dir the session started in. When the command refuses the name, claim one of the Projects it names. Claim again each time the work moves. An agent with no shell tool claims with a line in its reply, exactly `tackOS: working on <project>`.
