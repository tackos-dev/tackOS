from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from test_check import LOADOUT, SETTINGS_FRAGMENT, Machine, skill

ITERM = {"hooks": [{"type": "command", "command": "~/.config/iterm2/cc-status"}]}
NUDGE = {"hooks": [{"type": "command", "command": "bash nudge.sh"}]}


def target(link: Path) -> str:
    return os.readlink(link)


def read(machine: Machine, relative: str) -> Any:
    return json.loads((machine.home / relative).read_text())


def settings_fragment(machine: Machine, fragment: dict[str, Any]) -> None:
    machine.write_json(".tackOS/layers/tackOS/agents/claude/settings.json", fragment)


def test_the_plan_lists_links_to_add_repoint_and_remove_and_apply_makes_them(machine: Machine) -> None:
    tackos = machine.life / "layers" / "tackOS"
    machine.write(".tackOS/layers/tackOS/skills/beta/SKILL.md", skill("beta"))
    (machine.home / ".claude" / "rules" / "work.md").unlink()
    machine.link(".claude/rules/work.md", machine.life / "os" / "work" / "AGENTS.md")
    machine.link(".claude/skills/gone", tackos / "skills" / "gone")

    plan = [
        "link  add ~/.claude/skills/beta -> ~/.tackOS/layers/tackOS/skills/beta",
        "link  add ~/.config/opencode/skills/beta -> ~/.tackOS/layers/tackOS/skills/beta",
        "link  repoint ~/.claude/rules/work.md -> ~/.tackOS/layers/work/AGENTS.md",
        "link  remove ~/.claude/skills/gone",
        'config  ~/.config/opencode/opencode.json: add commands.beta.description "The beta skill."',
        'config  ~/.config/opencode/opencode.json: add commands.beta.template "Load the beta skill with your skill tool and follow it. $ARGUMENTS"',
    ]
    assert machine.run("--plan") == (0, [*plan, "Plan: 6 changes"])
    assert machine.run("--apply") == (0, [*plan, "Applied: 6 changes"])

    assert target(machine.home / ".claude" / "skills" / "beta") == str(tackos / "skills" / "beta")
    assert target(machine.home / ".config" / "opencode" / "skills" / "beta") == str(tackos / "skills" / "beta")
    assert target(machine.home / ".claude" / "rules" / "work.md") == str(machine.life / "layers" / "work" / "AGENTS.md")
    assert not (machine.home / ".claude" / "skills" / "gone").is_symlink()
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])


def test_an_unmanaged_entry_at_a_loadout_name_stops_the_apply(machine: Machine) -> None:
    machine.write(".tackOS/layers/tackOS/skills/beta/SKILL.md", skill("beta"))
    (machine.home / ".claude" / "skills" / "beta").mkdir()
    collision = "collision  ~/.claude/skills/beta is not a managed link · fix: move it aside, then plan again"
    add = [
        "link  add ~/.config/opencode/skills/beta -> ~/.tackOS/layers/tackOS/skills/beta",
        'config  ~/.config/opencode/opencode.json: add commands.beta.description "The beta skill."',
        'config  ~/.config/opencode/opencode.json: add commands.beta.template "Load the beta skill with your skill tool and follow it. $ARGUMENTS"',
    ]

    assert machine.run("--plan") == (1, [*add, collision, "Plan: 3 changes, 1 collision"])
    assert machine.run("--apply") == (1, [*add, collision, "Applied: nothing, 1 collision"])
    assert not (machine.home / ".config" / "opencode" / "skills" / "beta").exists()


def test_hooks_another_tool_added_stay_when_a_layer_adds_its_own(machine: Machine) -> None:
    settings_fragment(machine, {**SETTINGS_FRAGMENT, "hooks": {"Stop": [NUDGE]}})
    machine.write_json(".claude/settings.json", {"theme": "dark", **SETTINGS_FRAGMENT, "hooks": {"Stop": [ITERM], "Notification": [ITERM]}})
    add = f"config  ~/.claude/settings.json: add hooks.Stop[] {json.dumps(NUDGE)}"

    assert machine.run("--plan") == (0, [add, "Plan: 1 change"])
    assert machine.run("--apply") == (0, [add, "Applied: 1 change"])

    assert read(machine, ".claude/settings.json")["hooks"] == {"Stop": [ITERM, NUDGE], "Notification": [ITERM]}
    assert {"path": ["hooks", "Stop", "[]"], "value": NUDGE, "prior": {"absent": True}} in read(machine, ".tackOS/applied/claude-settings.json")["leaves"]
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])


def test_a_value_already_there_is_found_and_a_different_one_is_replaced(machine: Machine) -> None:
    machine.write_json(".claude/settings.json", {"theme": "dark", **SETTINGS_FRAGMENT, "statusLine": {"type": "command", "command": "bash mine.sh"}})
    machine.write_json(".tackOS/applied/claude-settings.json", {"leaves": [
        {"path": ["permissions", "allow", "[]"], "value": "Bash(ls:*)", "prior": {"absent": True}},
    ], "created": []})
    plan = [
        'config  ~/.claude/settings.json: own statusLine.type "command", already there',
        'config  ~/.claude/settings.json: replace statusLine.command "bash mine.sh" with "bash status.sh"',
    ]

    assert machine.run("--plan") == (0, [*plan, "Plan: 2 changes"])
    assert machine.run("--apply") == (0, [*plan, "Applied: 2 changes"])

    assert read(machine, ".claude/settings.json")["statusLine"] == {"type": "command", "command": "bash status.sh"}
    leaves = read(machine, ".tackOS/applied/claude-settings.json")["leaves"]
    assert {"path": ["statusLine", "type"], "value": "command", "prior": {"found": True}} in leaves
    assert {"path": ["statusLine", "command"], "value": "bash status.sh", "prior": {"replaced": "bash mine.sh"}} in leaves
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])


def test_emptying_a_fragment_puts_back_what_the_owner_had(machine: Machine) -> None:
    settings_fragment(machine, {})
    machine.write_json(".tackOS/applied/claude-settings.json", {"leaves": [
        {"path": ["statusLine", "type"], "value": "command", "prior": {"found": True}},
        {"path": ["statusLine", "command"], "value": "bash status.sh", "prior": {"replaced": "bash mine.sh"}},
        {"path": ["permissions", "allow", "[]"], "value": "Bash(ls:*)", "prior": {"absent": True}},
    ], "created": []})
    plan = [
        'config  ~/.claude/settings.json: release statusLine.type "command", the owner had it',
        'config  ~/.claude/settings.json: restore statusLine.command "bash mine.sh"',
        'config  ~/.claude/settings.json: remove permissions.allow[] "Bash(ls:*)"',
    ]

    assert machine.run("--plan") == (0, [*plan, "Plan: 3 changes"])
    assert machine.run("--apply") == (0, [*plan, "Applied: 3 changes"])

    assert read(machine, ".claude/settings.json") == {
        "theme": "dark", "statusLine": {"type": "command", "command": "bash mine.sh"}, "permissions": {"allow": []},
    }
    assert read(machine, ".tackOS/applied/claude-settings.json")["leaves"] == []
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])


def test_a_hook_the_owner_edited_is_a_conflict_and_is_not_added_again(machine: Machine) -> None:
    edited = {"hooks": [{"type": "command", "command": "bash nudge.sh --quiet"}]}
    settings_fragment(machine, {**SETTINGS_FRAGMENT, "hooks": {"Stop": [NUDGE]}})
    machine.write_json(".claude/settings.json", {"theme": "dark", **SETTINGS_FRAGMENT, "hooks": {"Stop": [edited]}})
    record = read(machine, ".tackOS/applied/claude-settings.json")
    machine.write_json(".tackOS/applied/claude-settings.json", {**record, "leaves": [
        *record["leaves"], {"path": ["hooks", "Stop", "[]"], "value": NUDGE, "prior": {"absent": True}},
    ]})
    conflict = (f"conflict  ~/.claude/settings.json: hooks.Stop[] no longer holds {json.dumps(NUDGE)}"
                " · fix: edit the fragment or the output")

    assert machine.run("--plan") == (0, [conflict, "Plan: nothing to do, 1 conflict"])
    assert machine.run("--apply") == (0, [conflict, "Applied: nothing, 1 conflict"])
    assert read(machine, ".claude/settings.json")["hooks"] == {"Stop": [edited]}


def test_a_changed_fragment_value_is_set_in_place(machine: Machine) -> None:
    settings_fragment(machine, {**SETTINGS_FRAGMENT, "statusLine": {"type": "static", "command": "bash status2.sh"}})
    machine.write_json(".tackOS/applied/claude-settings.json", {"leaves": [
        {"path": ["statusLine", "type"], "value": "command", "prior": {"found": True}},
        {"path": ["statusLine", "command"], "value": "bash status.sh", "prior": {"absent": True}},
        {"path": ["permissions", "allow", "[]"], "value": "Bash(ls:*)", "prior": {"absent": True}},
    ], "created": []})
    plan = [
        'config  ~/.claude/settings.json: change statusLine.type "command" to "static"',
        'config  ~/.claude/settings.json: change statusLine.command "bash status.sh" to "bash status2.sh"',
    ]

    assert machine.run("--plan") == (0, [*plan, "Plan: 2 changes"])
    assert machine.run("--apply") == (0, [*plan, "Applied: 2 changes"])

    assert read(machine, ".claude/settings.json")["statusLine"] == {"type": "static", "command": "bash status2.sh"}
    assert read(machine, ".tackOS/applied/claude-settings.json")["leaves"] == [
        {"path": ["statusLine", "type"], "value": "static", "prior": {"replaced": "command"}},
        {"path": ["statusLine", "command"], "value": "bash status2.sh", "prior": {"absent": True}},
        {"path": ["permissions", "allow", "[]"], "value": "Bash(ls:*)", "prior": {"absent": True}},
    ]
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])


def test_an_owner_value_the_fragment_now_holds_is_owned_again(machine: Machine) -> None:
    settings_fragment(machine, {**SETTINGS_FRAGMENT, "statusLine": {"type": "command", "command": "bash mine.sh"}})
    machine.write_json(".claude/settings.json", {"theme": "dark", **SETTINGS_FRAGMENT, "statusLine": {"type": "command", "command": "bash mine.sh"}})
    machine.write_json(".tackOS/applied/claude-settings.json", {"leaves": [
        {"path": ["statusLine", "type"], "value": "command", "prior": {"found": True}},
        {"path": ["statusLine", "command"], "value": "bash status.sh", "prior": {"found": True}},
        {"path": ["permissions", "allow", "[]"], "value": "Bash(ls:*)", "prior": {"absent": True}},
    ], "created": []})
    own = 'config  ~/.claude/settings.json: own statusLine.command "bash mine.sh", the owner set it'

    assert machine.run("--plan") == (0, [own, "Plan: 1 change"])
    assert machine.run("--apply") == (0, [own, "Applied: 1 change"])

    assert read(machine, ".claude/settings.json")["statusLine"] == {"type": "command", "command": "bash mine.sh"}
    assert {"path": ["statusLine", "command"], "value": "bash mine.sh", "prior": {"found": True}} in read(machine, ".tackOS/applied/claude-settings.json")["leaves"]
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])


def test_containers_sync_made_go_when_their_last_leaf_goes(machine: Machine) -> None:
    before = read(machine, ".claude/settings.json")
    settings_fragment(machine, {**SETTINGS_FRAGMENT, "hooks": {"Stop": [NUDGE]}})
    assert machine.run("--apply")[0] == 0
    assert read(machine, ".tackOS/applied/claude-settings.json")["created"] == [["hooks"], ["hooks", "Stop"]]

    settings_fragment(machine, SETTINGS_FRAGMENT)
    remove = f"config  ~/.claude/settings.json: remove hooks.Stop[] {json.dumps(NUDGE)}"
    assert machine.run("--apply") == (0, [remove, "Applied: 1 change"])
    assert read(machine, ".claude/settings.json") == before
    assert read(machine, ".tackOS/applied/claude-settings.json")["created"] == []


def test_deleting_the_last_fragment_still_releases_what_sync_applied(machine: Machine) -> None:
    (machine.life / "layers" / "tackOS" / "agents" / "claude" / "settings.json").unlink()
    plan = [
        'config  ~/.claude/settings.json: remove statusLine.type "command"',
        'config  ~/.claude/settings.json: remove statusLine.command "bash status.sh"',
        'config  ~/.claude/settings.json: remove permissions.allow[] "Bash(ls:*)"',
    ]

    assert machine.run("--apply") == (0, [*plan, "Applied: 3 changes"])
    assert read(machine, ".claude/settings.json") == {"theme": "dark", "statusLine": {}, "permissions": {"allow": []}}


def test_after_an_apply_the_check_finds_the_wiring_sound(machine: Machine) -> None:
    machine.write(".tackOS/layers/tackOS/skills/beta/SKILL.md", skill("beta", "disable-model-invocation: true\n"))
    machine.write(".tackOS/layers/work/AGENTS.md", "# work\n")
    settings_fragment(machine, {"statusLine": {"type": "command", "command": "bash status2.sh"}, "hooks": {"Stop": [NUDGE]}})
    machine.write_json(".tackOS/layers/work/config/mcp.json", {"docs": {"url": "https://example.com/mcp"}})
    machine.link(".claude/skills/gone", machine.life / "layers" / "tackOS" / "skills" / "gone")
    assert "ok    Wiring" not in machine.run()[1]

    assert machine.run("--apply")[0] == 0
    code, lines = machine.run()
    assert (code, [line for line in lines if "Wiring" in line]) == (0, ["ok    Wiring"])


def test_an_output_that_does_not_parse_stops_the_apply_and_is_left_alone(machine: Machine) -> None:
    broken = machine.write(".claude/settings.json", '{"theme": "dark",')
    settings_fragment(machine, {**SETTINGS_FRAGMENT, "hooks": {"Stop": [NUDGE]}})

    for option, summary in (("--plan", "Plan: nothing to do, 1 collision"), ("--apply", "Applied: nothing, 1 collision")):
        code, lines = machine.run(option)
        assert (code, lines[-1]) == (1, summary)
        assert lines[0].startswith("collision  ~/.claude/settings.json does not parse (")
        assert lines[0].endswith(") · fix: fix the file, then plan again")
    assert broken.read_text() == '{"theme": "dark",'


def test_an_agent_dropped_from_the_loadout_loses_its_managed_config(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("agents: [claude, opencode]", "agents: [claude]"))
    record = read(machine, ".tackOS/applied/opencode.json")
    machine.write_json(".tackOS/applied/opencode.json", {**record, "created": [
        ["instructions"], ["commands"], ["commands", "alpha"], ["commands", "recap"], ["commands", "ext"], ["mcp"], ["mcp", "servers"],
        ["mcp", "servers", "playwright"], ["mcp", "servers", "playwright", "command"],
    ]})

    code, lines = machine.run("--apply")
    assert (code, lines[-1]) == (0, "Applied: 14 changes")
    assert 'config  ~/.config/opencode/opencode.json: remove instructions[] "~/.tackOS/layers/tackOS/AGENTS.md"' in lines
    assert read(machine, ".config/opencode/opencode.json") == {"$schema": "https://opencode.ai/config.json"}
    assert not any((machine.home / ".config" / "opencode" / "skills").iterdir())
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])


def test_every_skill_gets_an_opencode_command_except_one_kept_off_the_slash_menu(machine: Machine) -> None:
    machine.write(".tackOS/layers/tackOS/skills/check/SKILL.md", skill("check"))
    machine.write(".tackOS/layers/tackOS/skills/quiet/SKILL.md", skill("quiet", "user-invocable: false\n"))

    assert machine.run("--apply")[0] == 0

    commands = read(machine, ".config/opencode/opencode.json")["commands"]
    assert set(commands) == {"alpha", "check", "ext", "recap"}
    assert commands["check"] == {"description": "The check skill.", "template": "Load the check skill with your skill tool and follow it. $ARGUMENTS"}


def test_each_layers_opencode_plugins_are_linked_and_leave_with_the_layer(machine: Machine) -> None:
    plugin = machine.life / "layers" / "work" / "agents" / "opencode" / "plugins" / "status"
    machine.write(".tackOS/layers/work/agents/opencode/plugins/status/tui.tsx", "export default {}\n")
    link = machine.home / ".config" / "opencode" / "plugins" / "status"

    assert "link  add ~/.config/opencode/plugins/status -> ~/.tackOS/layers/work/agents/opencode/plugins/status" in machine.run("--plan")[1]
    assert machine.run("--apply")[0] == 0
    assert target(link) == str(plugin)

    (plugin / "tui.tsx").unlink()
    plugin.rmdir()
    assert machine.run("--apply") == (0, ["link  remove ~/.config/opencode/plugins/status", "Applied: 1 change"])
    assert not link.is_symlink()


MANAGER = "---\nextends: default\nlayers:\n  - folder: manager\n---\n"


def test_switching_to_a_child_loadout_wires_its_layers_on_top_of_its_parents(machine: Machine) -> None:
    manager = machine.life / "layers" / "manager"
    machine.write(".tackOS/layers/manager/AGENTS.md", "# managerOS\n")
    machine.write(".tackOS/layers/manager/skills/lead/SKILL.md", skill("lead"))
    machine.write(".tackOS/loadouts/manager/loadout.md", MANAGER)
    machine.write(".tackOS/loadouts/active", "manager\n")

    code, lines = machine.run("--apply")
    assert code == 0
    assert {
        "link  add ~/.claude/rules/manager.md -> ~/.tackOS/layers/manager/AGENTS.md",
        "link  add ~/.claude/skills/lead -> ~/.tackOS/layers/manager/skills/lead",
        "config  ~/.config/opencode/opencode.json: add instructions[] \"~/.tackOS/layers/manager/AGENTS.md\"",
    } <= set(lines)
    assert target(machine.home / ".claude" / "skills" / "alpha") == str(machine.life / "layers" / "tackOS" / "skills" / "alpha")
    assert machine.run()[1][-1] == "Check: ok"

    machine.write(".tackOS/loadouts/active", "default\n")
    code, lines = machine.run("--apply")
    assert "link  remove ~/.claude/skills/lead" in lines
    assert not (machine.home / ".claude" / "skills" / "lead").exists()
    assert machine.run("--plan") == (0, ["Plan: nothing to do"])
    assert manager.is_dir()


def test_a_childs_layers_come_after_its_parents_local_layer(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md",
                  (machine.home / ".tackOS/loadouts/default/loadout.md").read_text().replace("projects:", "  - folder: local\nprojects:", 1))
    machine.write(".tackOS/layers/local/AGENTS.md", "# local\n")
    machine.write_json(".tackOS/layers/local/agents/claude/settings.json", {"theme": "light"})
    machine.write(".tackOS/layers/manager/AGENTS.md", "# managerOS\n")
    machine.write_json(".tackOS/layers/manager/agents/claude/settings.json", {"theme": "dark-daltonized"})
    machine.write(".tackOS/loadouts/manager/loadout.md", MANAGER)
    machine.write(".tackOS/loadouts/active", "manager\n")

    code, _ = machine.run("--apply")
    assert code == 0
    assert read(machine, ".claude/settings.json")["theme"] == "dark-daltonized"
    assert read(machine, ".config/opencode/opencode.json")["instructions"][-2:] == [
        "~/.tackOS/layers/local/AGENTS.md", "~/.tackOS/layers/manager/AGENTS.md",
    ]
