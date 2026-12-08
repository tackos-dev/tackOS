from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "check.py"
GITHUB = "https://github.com/daviddenton/"

LOADOUT = f"""---
layers:
  - url: {GITHUB}tackOS
  - url: {GITHUB}tackOS-layer-work
projects:
  - url: {GITHUB}tackOS-project-demo
agents: [claude, opencode]
---
"""

SETTINGS_FRAGMENT = {"statusLine": {"type": "command", "command": "bash status.sh"}, "permissions": {"allow": ["Bash(ls:*)"]}}
MCP_FRAGMENT = {"playwright": {"command": "npx", "args": ["@playwright/mcp@latest"]}}
def command_template(name: str) -> str:
    return f"Load the {name} skill with your skill tool and follow it. $ARGUMENTS"


COMMANDS = {name: {"description": f"The {name} skill.", "template": command_template(name)} for name in ("alpha", "recap", "ext")}


@dataclass(frozen=True)
class Machine:
    root: Path

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def life(self) -> Path:
        return self.home / ".tackOS"

    @property
    def bin(self) -> Path:
        return self.root / "bin"

    def env(self) -> dict[str, str]:
        return {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
        }

    def git(self, repo: Path, *args: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *args], env=self.env(), check=True, capture_output=True, text=True).stdout

    def write(self, relative: str, text: str) -> Path:
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def write_json(self, relative: str, value: object) -> Path:
        return self.write(relative, json.dumps(value, indent=2))

    def link(self, relative: str, target: Path) -> None:
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)

    def publish(self, repo: Path, name: str) -> None:
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.root / "remotes" / f"{name}.git")], check=True)
        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "start")
        self.git(repo, "remote", "add", "origin", f"{GITHUB}{name}")
        self.git(repo, "push", "-q", "-u", "origin", "main")
        self.git(repo, "config", "--replace-all", "credential.helper", "")
        self.git(repo, "config", "--add", "credential.helper", "store --file ~/.tackOS/loadouts/default/credentials")

    def command(self, name: str, script: str) -> None:
        path = self.bin / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def run(self, *args: str, env: dict[str, str] | None = None) -> tuple[int, list[str]]:
        result = subprocess.run(["uv", "run", "-q", "--script", str(SCRIPT), *args], env={**self.env(), **(env or {})}, check=False, capture_output=True, text=True, timeout=120)
        assert not result.stderr.strip(), result.stderr
        return result.returncode, result.stdout.splitlines()


def day_entry(machine: Machine, project: str, day: date, body: str = "## Summary\nWork.", author: str = "ann", on: str = "box") -> Path:
    return machine.write(f".tackOS/projects/{project}/activity/{day:%Y}/{day}--{author}--{on}.md", (
        f"---\ntitle: {day} {author}@{on}\ntype: activity\nproject: {project}\ndate: {day}\nauthor: {author}\nmachine: {on}\n"
        f"agents: [claude]\nrepos: []\nsessions: [claude:s1]\n---\n\n{body}\n"))


def skill(name: str, extra: str = "", body: str = "") -> str:
    return f"---\nname: {name}\ndescription: The {name} skill.\n{extra}---\n\n{body}\n"


def sound_machine(root: Path) -> Machine:
    machine = Machine(root)
    (root / "gitconfig").write_text(
        f'[user]\n\tname = Ann\n\temail = ann@example.com\n[url "file://{root}/remotes/"]\n\tinsteadOf = {GITHUB}\n'
    )
    machine.command("scutil", 'echo box')
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT)
    machine.write(".tackOS/author", "ann\n")
    machine.write(".tackOS/loadouts/default/credentials", "").chmod(0o600)

    machine.write(".tackOS/layers/tackOS/AGENTS.md", "# tackOS\n")
    machine.write(".tackOS/layers/tackOS/skills/alpha/SKILL.md", skill("alpha", body="See [the guide](./guide.md).\n\n```\n[not a pointer](./absent.md)\n```"))
    machine.write(".tackOS/layers/tackOS/skills/alpha/guide.md", "# Guide\n")
    machine.write(".tackOS/layers/tackOS/skills/recap/SKILL.md", skill("recap", "disable-model-invocation: true\n"))
    machine.write_json(".tackOS/layers/tackOS/agents/claude/settings.json", SETTINGS_FRAGMENT)

    machine.write(".tackOS/layers/work/AGENTS.md", "# workOS\n")
    machine.write_json(".tackOS/layers/work/config/mcp.json", MCP_FRAGMENT)
    machine.write_json(".tackOS/layers/work/external/acme/skills-lock.json", {"version": 2, "skills": {"ext": {"source": "acme/skills", "ref": "v1"}}})
    machine.write(".tackOS/layers/work/external/acme/.gitignore", ".agents/\n")
    machine.write(".tackOS/layers/work/external/acme/.agents/skills/ext/SKILL.md", skill("ext"))

    machine.write(".tackOS/projects/demo/project.md", "---\nproject: demo\nrepos:\n  - github.com/acme/app\ndirs:\n  - ~/work/demo\n---\n")
    machine.write(".tackOS/projects/demo/activity/.keep", "")

    for folder, repo in (("tackOS", "tackOS"), ("work", "tackOS-layer-work")):
        machine.publish(machine.life / "layers" / folder, repo)
    machine.publish(machine.life / "projects" / "demo", "tackOS-project-demo")

    tackos, workos = machine.life / "layers" / "tackOS", machine.life / "layers" / "work"
    skills = {"alpha": tackos / "skills" / "alpha", "recap": tackos / "skills" / "recap", "ext": workos / "external" / "acme" / ".agents" / "skills" / "ext"}
    machine.link(".claude/rules/tackOS.md", tackos / "AGENTS.md")
    machine.link(".claude/rules/work.md", workos / "AGENTS.md")
    for name, target in skills.items():
        machine.link(f".claude/skills/{name}", target)
        machine.link(f".config/opencode/skills/{name}", target)
    (machine.home / ".claude" / "skills" / "mine").mkdir()

    machine.write_json(".claude/settings.json", {"theme": "dark", **SETTINGS_FRAGMENT})
    machine.write_json(".tackOS/applied/claude-settings.json", {"leaves": [
        {"path": ["statusLine", "type"], "value": "command", "prior": {"absent": True}},
        {"path": ["statusLine", "command"], "value": "bash status.sh", "prior": {"absent": True}},
        {"path": ["permissions", "allow", "[]"], "value": "Bash(ls:*)", "prior": {"absent": True}},
    ], "created": []})
    machine.write_json(".claude.json", {"numStartups": 3, "mcpServers": {"playwright": {"type": "stdio", "command": "npx", "args": ["@playwright/mcp@latest"]}}})
    machine.write_json(".tackOS/applied/claude-mcp.json", {"leaves": [
        {"path": ["mcpServers", "playwright", "type"], "value": "stdio", "prior": {"absent": True}},
        {"path": ["mcpServers", "playwright", "command"], "value": "npx", "prior": {"absent": True}},
        {"path": ["mcpServers", "playwright", "args", "[]"], "value": "@playwright/mcp@latest", "prior": {"absent": True}},
    ], "created": []})
    machine.write_json(".config/opencode/opencode.json", {
        "$schema": "https://opencode.ai/config.json",
        "instructions": ["~/.tackOS/layers/tackOS/AGENTS.md", "~/.tackOS/layers/work/AGENTS.md"],
        "commands": COMMANDS,
        "mcp": {"servers": {"playwright": {"type": "local", "command": ["npx", "@playwright/mcp@latest"]}}},
    })
    machine.write_json(".tackOS/applied/opencode.json", {"leaves": [
        {"path": ["instructions", "[]"], "value": "~/.tackOS/layers/tackOS/AGENTS.md", "prior": {"absent": True}},
        {"path": ["instructions", "[]"], "value": "~/.tackOS/layers/work/AGENTS.md", "prior": {"absent": True}},
        *({"path": ["commands", name, key], "value": value, "prior": {"absent": True}} for name, command in COMMANDS.items() for key, value in command.items()),
        {"path": ["mcp", "servers", "playwright", "type"], "value": "local", "prior": {"absent": True}},
        {"path": ["mcp", "servers", "playwright", "command", "[]"], "value": "npx", "prior": {"absent": True}},
        {"path": ["mcp", "servers", "playwright", "command", "[]"], "value": "@playwright/mcp@latest", "prior": {"absent": True}},
    ], "created": ["commands", "mcp"]})
    machine.write(".zshrc", "export OPENCODE_DISABLE_CLAUDE_CODE=1\n")
    return machine


def test_a_hidden_folder_among_the_projects_is_not_a_project(machine: Machine) -> None:
    machine.write(".tackOS/projects/.claude/settings.local.json", "{}")
    assert machine.run()[1][-1] == "Check: ok"


def problems(lines: list[str]) -> list[str]:
    return [line for line in lines if not line.startswith("ok ")]


def test_a_sound_machine_passes_every_check(machine: Machine) -> None:
    code, lines = machine.run()
    assert (code, lines) == (0, [
        "ok    Loadout", "ok    Credentials", "ok    External Skillsets", "ok    Skills", "ok    MCP", "ok    Config",
        "ok    Projects", "ok    Freshness", "ok    Retention", "ok    Wiring", "Check: ok",
    ])


def test_sources_only_swaps_wiring_for_the_collision_check(machine: Machine) -> None:
    code, lines = machine.run("--sources")
    assert code == 0
    assert lines[-2:] == ["ok    Collisions", "Check: ok"]
    assert "ok    Wiring" not in lines


def test_a_broken_loadout_skips_the_checks_that_need_it(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace(f"url: {GITHUB}tackOS\n", f"url: {GITHUB}notlife\n"))
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: layers must be a list of url or folder entries, starting with the tackOS url · fix: fix the file" in lines
    assert [line for line in lines if line.startswith("skip")] == [
        f"skip  {name}: needs a sound Loadout"
        for name in ("External Skillsets", "Skills", "MCP", "Config", "Projects", "Freshness", "Retention", "Wiring")
    ]


def test_a_read_only_layer_is_a_sound_layer(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace(
        f"  - url: {GITHUB}tackOS-layer-work\n", f"  - url: {GITHUB}tackOS-layer-work\n    read-only: true\n"))
    code, lines = machine.run()
    assert (code, problems(lines)) == (0, ["Check: ok"])


def test_a_bare_url_entry_fails_with_its_long_form(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace(f"url: {GITHUB}tackOS-project-demo", f"{GITHUB}tackOS-project-demo"))
    code, lines = machine.run()
    assert code == 1
    assert (f"FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: {GITHUB}tackOS-project-demo is a bare URL"
            f" · fix: write it as url: {GITHUB}tackOS-project-demo") in lines


@pytest.mark.parametrize("entry", [
    f"url: {GITHUB}tackOS-layer-work\n    read-only: sometimes",
    f"url: {GITHUB}tackOS-layer-work\n    branch: main",
    f"url: {GITHUB}tackOS-layer-work\n    folder: work",
], ids=["read-only-not-a-boolean", "unknown-key", "url-and-folder"])
def test_a_layer_entry_holds_one_source_and_at_most_a_read_only_flag(machine: Machine, entry: str) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace(f"url: {GITHUB}tackOS-layer-work", entry))
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: layers must be a list of url or folder entries, starting with the tackOS url · fix: fix the file" in lines


def test_a_project_cannot_be_read_only(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace(
        f"  - url: {GITHUB}tackOS-project-demo\n", f"  - url: {GITHUB}tackOS-project-demo\n    read-only: true\n"))
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: projects must be a list of url or folder entries · fix: fix the file" in lines


def test_a_loadout_that_names_its_machine_fails(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("---\nlayers:", "---\nmachine: box\nlayers:"))
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: machine is taken from the machine · fix: remove the machine line" in lines


def test_a_claim_moves_the_rest_of_a_session_to_the_claimed_project(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    said = lambda text, at: {"type": "assistant", "cwd": str(launch), "timestamp": at,
                             "message": {"content": [{"type": "text", "text": text}]}}
    records = [
        {"type": "user", "cwd": str(launch), "timestamp": "2026-10-01T12:00:00Z"},
        said("Here is the plan.\ntackOS: working on nowhere", "2026-10-01T12:30:00Z"),
        said("tackOS: working on other\nStarting on it.", "2026-10-02T09:00:00Z"),
        {"type": "user", "cwd": str(launch), "timestamp": "2026-10-02T12:00:00Z"},
    ]
    transcript = machine.write(".claude/projects/demo/session.jsonl", "\n".join(json.dumps(r) for r in records))
    old = time.time() - 26 * 86400
    os.utime(transcript, (old, old))
    code, lines = machine.run()
    assert (code, problems(lines)) == (0, [
        ("warn  Retention: demo: no Day Entry for 10-01; transcripts expire from 2026-10-31 · fix: ask the owner "
        "whether to backfill those days, then run Harvest's named-days mode"),
        ("warn  Retention: other: no Day Entry for 10-02; transcripts expire from 2026-11-01 · fix: ask the owner "
        "whether to backfill those days, then run Harvest's named-days mode"),
        "Check: ok",
    ])


def test_a_claimed_stretch_starts_at_the_message_its_claim_answers(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    record = lambda kind, content, at: {"type": kind, "cwd": str(launch), "timestamp": at, "message": {"content": content}}
    records = [
        record("user", "Fix the demo.", "2026-10-01T12:00:00Z"),
        record("assistant", [{"type": "text", "text": "Fixed."}], "2026-10-01T12:30:00Z"),
        record("user", "Now the other one, please.", "2026-10-02T09:00:00Z"),
        record("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}], "2026-10-02T09:01:00Z"),
        record("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}], "2026-10-02T09:02:00Z"),
        record("assistant", [{"type": "text", "text": "tackOS: working on other"}], "2026-10-02T09:03:00Z"),
    ]
    transcript = machine.write(".claude/projects/demo/session.jsonl", "\n".join(json.dumps(r) for r in records))
    old = time.time() - 26 * 86400
    os.utime(transcript, (old, old))
    code, lines = machine.run()
    assert (code, problems(lines)) == (0, [
        ("warn  Retention: demo: no Day Entry for 10-01; transcripts expire from 2026-10-31 · fix: ask the owner "
        "whether to backfill those days, then run Harvest's named-days mode"),
        ("warn  Retention: other: no Day Entry for 10-02; transcripts expire from 2026-11-01 · fix: ask the owner "
        "whether to backfill those days, then run Harvest's named-days mode"),
        "Check: ok",
    ])


def test_retention_ignores_a_claim_harvest_ignores(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/people/loadout.md", f"---\nlayers:\n  - url: {GITHUB}tackOS\nprojects:\n  - folder: side\n---\n")
    machine.write(".tackOS/loadouts/people/credentials", "").chmod(0o600)
    machine.write(".tackOS/loadouts/active", "default\n")
    machine.write(".tackOS/projects/side/project.md", "---\nproject: side\ndirs:\n  - ~/side\n---\n")
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    record = lambda kind, content, at: {"type": kind, "cwd": str(launch), "timestamp": at, "message": {"content": content}}
    records = [
        record("user", "Fix the demo.", "2026-10-01T12:00:00Z"),
        record("assistant", [{"type": "text", "text": "tackOS: working on side\nOn it."}], "2026-10-02T09:00:00Z"),
    ]
    transcript = machine.write(".claude/projects/demo/session.jsonl", "\n".join(json.dumps(r) for r in records))
    old = time.time() - 26 * 86400
    os.utime(transcript, (old, old))
    code, lines = machine.run()
    assert (code, problems(lines)) == (0, [
        ("warn  Retention: demo: no Day Entry for 10-02; transcripts expire from 2026-11-01 · fix: ask the owner "
        "whether to backfill those days, then run Harvest's named-days mode"),
        "Check: ok",
    ])


def test_retention_leaves_alone_a_session_its_agent_keeps_for_more_than_five_days(machine: Machine) -> None:
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    day_ago = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    records = [{"type": "user", "cwd": str(launch), "timestamp": day_ago, "message": {"content": "Fix the demo."}}]
    machine.write(".claude/projects/demo/session.jsonl", "\n".join(json.dumps(r) for r in records))
    assert "ok    Retention" in machine.run()[1]


def test_retention_leaves_alone_a_stretch_that_routes_to_no_project(machine: Machine) -> None:
    launch = machine.home / "elsewhere"
    launch.mkdir(parents=True)
    records = [{"type": "user", "cwd": str(launch), "timestamp": "2026-10-01T12:00:00Z", "message": {"content": "Tidy up."}}]
    transcript = machine.write(".claude/projects/elsewhere/session.jsonl", "\n".join(json.dumps(r) for r in records))
    old = time.time() - 26 * 86400
    os.utime(transcript, (old, old))
    assert "ok    Retention" in machine.run()[1]


def test_stretches_cut_a_session_at_each_claim_route_each_part_and_say_why_a_claim_is_ignored(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    record = lambda kind, content, at: {"type": kind, "cwd": str(launch), "timestamp": at, "sessionId": "s1", "message": {"content": content}}
    records = [
        record("user", "Fix the demo.", "2026-10-01T12:00:00Z"),
        record("assistant", [{"type": "text", "text": "Fixed."}], "2026-10-01T12:30:00Z"),
        record("user", "Now the other one, please.", "2026-10-02T09:00:00Z"),
        record("assistant", [{"type": "text", "text": "tackOS: working on other\nStarting."}], "2026-10-02T09:03:00Z"),
        record("assistant", [{"type": "text", "text": "Also:\ntackOS: working on nowhere"}], "2026-10-02T09:04:00Z"),
        record("assistant", [{"type": "text", "text": "And:\ntackOS: working on side"}], "2026-10-02T09:05:00Z"),
    ]
    machine.write(".tackOS/projects/side/project.md", "---\nproject: side\ndirs:\n  - ~/side\n---\n")
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--stretches", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, [
        "claude:s1  default  demo  2026-10-01T12:00  2026-10-01T12:30  ~/work/demo/api",
        "claude:s1  default  other  2026-10-02T09:00  2026-10-02T09:05  ~/work/demo/api",
        "ignored claude:s1  2026-10-02T09:04  nowhere  no such Project",
        "ignored claude:s1  2026-10-02T09:05  side  outside default",
        "Stretches: 2, 2 ignored claims",
    ])


def test_a_claim_line_and_a_claim_command_for_one_project_cut_once_and_a_claim_command_for_no_project_is_ignored(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    record = lambda kind, content, at: {"type": kind, "cwd": str(launch), "timestamp": at, "sessionId": "s1", "message": {"content": content}}
    claim = lambda id, name: [{"type": "tool_use", "id": id, "name": "Bash", "input": {"command": f"uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --claim {name}"}}]
    records = [
        record("user", "Fix the demo.", "2026-10-01T12:00:00Z"),
        record("assistant", [{"type": "text", "text": "Fixed."}], "2026-10-01T12:30:00Z"),
        record("user", "Now the other one, please.", "2026-10-02T09:00:00Z"),
        record("assistant", [{"type": "text", "text": "tackOS: working on other"}], "2026-10-02T09:01:00Z"),
        record("assistant", claim("k1", "other"), "2026-10-02T09:02:00Z"),
        record("assistant", [{"type": "text", "text": "Starting."}], "2026-10-02T09:03:00Z"),
        record("assistant", claim("k2", "nowhere"), "2026-10-02T09:04:00Z"),
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--stretches", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, [
        "claude:s1  default  demo  2026-10-01T12:00  2026-10-01T12:30  ~/work/demo/api",
        "claude:s1  default  other  2026-10-02T09:00  2026-10-02T09:04  ~/work/demo/api",
        "ignored claude:s1  2026-10-02T09:04  nowhere  no such Project",
        "Stretches: 2, 1 ignored claim",
    ])


def test_a_command_that_only_mentions_the_claim_command_claims_nothing(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    record = lambda content, at: {"type": "assistant", "cwd": str(launch), "timestamp": at, "sessionId": "s1", "message": {"content": content}}
    run = lambda id, command: [{"type": "tool_use", "id": id, "name": "Bash", "input": {"command": command}}]
    records = [
        {"type": "user", "cwd": str(launch), "timestamp": "2026-10-01T12:00:00Z", "sessionId": "s1", "message": {"content": "Fix the demo."}},
        record(run("g", 'grep -rn "check.py --claim other" docs'), "2026-10-01T12:01:00Z"),
        record(run("c", "check.py --claim other; echo done"), "2026-10-01T12:02:00Z"),
        record(run("p", "python3 - <<'EOF'\nprint('check.py --claim <project>')\nEOF"), "2026-10-01T12:03:00Z"),
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--stretches", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, [
        "claude:s1  default  demo  2026-10-01T12:00  2026-10-01T12:03  ~/work/demo/api",
        "Stretches: 1",
    ])


def test_harvest_plan_gives_each_projects_window_its_stretches_and_what_is_unmatched_or_ignored_since_the_last_harvest(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n  - folder: old\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    machine.write(".tackOS/projects/old/project.md", "---\nproject: old\ndirs:\n  - ~/attic\n---\n")
    machine.write(".tackOS/projects/old/activity/2026/2026-08-30--ann--box.md", "---\ndate: 2026-08-30\n---\n")
    machine.write(".tackOS/projects/demo/activity/2026/2026-09-30--ann--box.md", "---\ndate: 2026-09-30\n---\n")
    machine.write(".tackOS/projects/demo/activity/2026/2026-10-01--ann--box.md", "---\ndate: 2026-10-01\nthrough: 2026-10-01T12:15\n---\n")
    machine.write(".tackOS/projects/demo/activity/2026/2026-10-02--bob--box.md", "---\ndate: 2026-10-02\nthrough: 2026-10-02T09:30\n---\n")
    launch, scratch = machine.home / "work" / "demo" / "api", machine.home / "scratch"
    launch.mkdir(parents=True)
    scratch.mkdir()
    record = lambda session, cwd, kind, content, at: {"type": kind, "cwd": str(cwd), "timestamp": at, "sessionId": session, "message": {"content": content}}
    sessions = {
        "s0": [record("s0", launch, "user", "Old work.", "2026-10-01T08:00:00Z"), record("s0", launch, "assistant", [{"type": "text", "text": "Done."}], "2026-10-01T08:10:00Z")],
        "s1": [
            record("s1", launch, "user", "Fix the demo.", "2026-10-01T12:00:00Z"),
            record("s1", launch, "assistant", [{"type": "text", "text": "Fixed."}], "2026-10-01T12:30:00Z"),
            record("s1", launch, "user", "Now the other one, please.", "2026-10-02T09:00:00Z"),
            record("s1", launch, "assistant", [{"type": "text", "text": "tackOS: working on other\nStarting."}], "2026-10-02T09:03:00Z"),
            record("s1", launch, "assistant", [{"type": "text", "text": "Also:\ntackOS: working on nowhere"}], "2026-10-02T09:04:00Z"),
        ],
        "s2": [record("s2", scratch, "user", "Try a thing.", "2026-10-01T15:00:00Z"), record("s2", scratch, "assistant", [{"type": "text", "text": "Tried."}], "2026-10-01T15:05:00Z")],
        "s3": [record("s3", scratch, "user", "Reported last time.", "2026-10-01T09:00:00Z"),
               record("s3", scratch, "assistant", [{"type": "text", "text": "tackOS: working on nowhere"}], "2026-10-01T09:01:00Z")],
    }
    for session, records in sessions.items():
        machine.write(f".claude/projects/demo/{session}.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--harvest-plan", "2026-10-02T10:00", env={"TZ": "UTC"}) == (0, [
        "now 2026-10-02T10:00",
        "author ann",
        "machine box",
        "window demo 2026-10-01T12:15 2026-10-01..2026-10-02",
        "window old 2026-08-31T00:00 2026-09-02..2026-10-02",
        "lost old 2026-08-31..2026-09-01",
        "window other 2026-09-02T00:00 2026-09-02..2026-10-02",
        "stretch claude:s1  default  demo  2026-10-01T12:00  2026-10-01T12:30  ~/work/demo/api",
        "stretch claude:s1  default  other  2026-10-02T09:00  2026-10-02T09:04  ~/work/demo/api",
        "unmatched claude:s2  default  2026-10-01T15:00  2026-10-01T15:05  ~/scratch",
        "ignored claude:s1  2026-10-02T09:04  nowhere  no such Project",
        "Harvest plan: 3 windows, 2 stretches, 0 late, 1 unmatched, 1 ignored claim",
    ])


def test_harvest_plan_lists_as_late_each_stretch_that_routes_to_a_project_only_since_its_last_harvest(machine: Machine) -> None:
    demo = machine.life / "projects" / "demo"
    machine.git(demo, "commit", "-q", "--amend", "--no-edit", "--date", "2026-09-01T00:00:00Z")
    machine.write(".tackOS/projects/demo/project.md", "---\nproject: demo\nrepos:\n  - github.com/acme/app\ndirs:\n  - ~/work/demo\n  - ~/lab\n---\n")
    machine.git(demo, "commit", "-q", "-am", "add the lab", "--date", "2026-10-01T20:00:00Z")
    machine.write(".tackOS/projects/demo/activity/2026/2026-10-01--ann--box.md", "---\ndate: 2026-10-01\nthrough: 2026-10-01T18:00\nsessions: [claude:kept]\n---\n")
    work, lab = machine.home / "work" / "demo", machine.home / "lab"
    work.mkdir(parents=True)
    lab.mkdir()
    sessions = {
        "kept": (work, "2026-10-01T09:00", [(0, True, "Fix it."), (30, False, "Fixed.")]),
        "dropped": (work, "2026-10-01T11:00", [(0, True, "Hello?"), (5, False, "Hi.")]),
        "missed": (lab, "2026-10-01T14:00", [(0, True, "Try the lab."), (10, False, "Tried.")]),
        "claimed": (lab, "2026-10-01T15:00", [(0, True, "Back to the demo."), (1, False, "tackOS: working on demo\nOk.")]),
        "spanning": (lab, "2026-10-01T17:00", [(0, True, "Start."), (960, False, "Done.")]),
        "new": (lab, "2026-10-02T08:00", [(0, True, "More."), (10, False, "Ok.")]),
    }
    for session, (launch, start, turns) in sessions.items():
        talk(machine, session, launch, datetime.fromisoformat(start + ":00+00:00"), turns)
    assert machine.run("--harvest-plan", "2026-10-02T10:00", env={"TZ": "UTC"}) == (0, [
        "now 2026-10-02T10:00",
        "author ann",
        "machine box",
        "window demo 2026-10-01T18:00 2026-10-01..2026-10-02",
        "stretch claude:new  default  demo  2026-10-02T08:00  2026-10-02T08:10  ~/lab",
        "late claude:missed  default  demo  2026-10-01T14:00  2026-10-01T14:10  ~/lab",
        "late claude:spanning  default  demo  2026-10-01T17:00  2026-10-02T09:00  ~/lab",
        "Harvest plan: 1 window, 1 stretch, 2 late, 0 unmatched, 0 ignored claims",
    ])

def test_extract_prints_what_harvest_reads_from_a_projects_stretches(machine: Machine) -> None:
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    record = lambda kind, content, minute: {"type": kind, "cwd": str(launch), "gitBranch": "main", "sessionId": "s1",
                                            "timestamp": f"2026-10-01T12:{minute:02d}:00Z", "message": {"content": content}}
    use = lambda id, name, **given: {"type": "tool_use", "id": id, "name": name, "input": given}
    result = lambda id, text, error=False: [{"type": "tool_result", "tool_use_id": id, "content": text, "is_error": error}]
    records = [
        record("user", "Fix the demo.", 0),
        record("assistant", [{"type": "thinking", "thinking": "secret"}, {"type": "text", "text": "On it."}], 1),
        record("assistant", [use("e", "Edit", file_path=str(launch / "src" / "Main.kt"))], 2),
        record("user", result("e", "ok"), 2),
        record("assistant", [use("c", "Bash", command="git add -A && git commit -q -m \"feat: fix the demo\"")], 3),
        record("user", result("c", ""), 3),
        record("assistant", [use("p", "Bash", command="git push -q")], 4),
        record("user", result("p", "rejected", error=True), 4),
        record("user", "<command-message>tackOS-recap</command-message>\n<command-name>/tackOS-recap</command-name>", 5),
        record("user", "Base directory for this skill: /x/tackOS-recap\n\nRun Harvest.", 5),
        record("assistant", [{"type": "text", "text": "# Recap of every Project"}], 9),
        record("user", "Pick 1.", 10),
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, [
        "## 2026-10-01",
        "claude:s1  ~/work/demo/api  main",
        "12:00 owner: Fix the demo.",
        "12:01 agent: On it.",
        "12:02 edit: ~/work/demo/api/src/Main.kt",
        "12:03 commit ok: feat: fix the demo",
        "12:04 push failed",
        "12:10 owner: Pick 1.",
        "Extract: demo, 1 day, 1 stretch",
    ])


def test_extract_leaves_out_a_harvest_run_up_to_the_owners_next_message(machine: Machine) -> None:
    launch = machine.home / "work" / "demo"
    launch.mkdir(parents=True)
    record = lambda kind, content, minute, **marks: {"type": kind, "cwd": str(launch), "sessionId": "s1",
                                                     "timestamp": f"2026-10-01T12:{minute:02d}:00Z", "message": {"content": content}, **marks}
    records = [
        record("user", "Fix the demo.", 0),
        record("user", "<command-message>tackOS-harvest</command-message>\n<command-name>/tackOS-harvest</command-name>", 1),
        record("user", "Base directory for this skill: /x/tackOS-harvest\n\nHarvest.", 1, isMeta=True),
        record("assistant", [{"type": "tool_use", "id": "c", "name": "Bash", "input": {"command": 'git commit -q -m "harvest: 2026-10-01 me@box"'}}], 2),
        record("user", [{"type": "tool_result", "tool_use_id": "c", "content": "", "is_error": False}], 2),
        record("assistant", [{"type": "text", "text": "Harvest is done."}], 3),
        record("user", "Carry on.", 4),
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:-1] == [
        "12:00 owner: Fix the demo.",
        "12:04 owner: Carry on.",
    ]


def test_extract_leaves_out_a_harvest_run_the_agent_starts_by_loading_the_skill(machine: Machine) -> None:
    launch = machine.home / "work" / "demo"
    launch.mkdir(parents=True)
    record = lambda kind, content, minute, **marks: {"type": kind, "cwd": str(launch), "sessionId": "s1",
                                                     "timestamp": f"2026-10-01T12:{minute:02d}:00Z", "message": {"content": content}, **marks}
    records = [
        record("user", "Fix the demo, then log it.", 0, origin={"kind": "human"}),
        record("assistant", [{"type": "tool_use", "id": "s", "name": "Skill", "input": {"skill": "tackOS-harvest"}}], 1),
        record("user", [{"type": "tool_result", "tool_use_id": "s", "content": "Launching skill: tackOS-harvest"}], 1),
        record("user", "Base directory for this skill: /x/tackOS-harvest\n\nHarvest.", 1, isMeta=True),
        record("assistant", [{"type": "text", "text": "Harvest is done."}], 3),
        record("user", "Carry on.", 4, origin={"kind": "human"}),
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:-1] == [
        "12:00 owner: Fix the demo, then log it.",
        "12:04 owner: Carry on.",
    ]


def test_extract_leaves_out_what_the_harness_sends_in_the_owners_place(machine: Machine) -> None:
    launch = machine.home / "work" / "demo"
    launch.mkdir(parents=True)
    human = {"kind": "human"}
    record = lambda text, minute, **marks: {"type": "user", "cwd": str(launch), "sessionId": "s1",
                                            "timestamp": f"2026-10-01T12:{minute:02d}:00Z", "message": {"content": text}, **marks}
    records = [
        record("Fix the demo.", 0, origin=human),
        record("<local-command-caveat>The command below was run directly.</local-command-caveat>", 1, isMeta=True),
        record("<command-name>/clear</command-name>\n<command-message>clear</command-message>\n<command-args></command-args>", 1),
        record("<local-command-stdout>Set model to Opus</local-command-stdout>", 2),
        record("<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>", 3,
               origin={"kind": "task-notification", "producer": "session-task"}),
        record("[Request interrupted by user]", 4),
        record("<command-message>cp</command-message>\n<command-name>/cp</command-name>\n<command-args>the fix</command-args>", 5, origin=human),
        record("Carry on.", 6),
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:-1] == [
        "12:00 owner: Fix the demo.",
        "12:05 owner: /cp the fix",
        "12:06 owner: Carry on.",
    ]


def test_a_reply_that_claims_two_projects_splits_at_its_second_claim(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo"
    launch.mkdir(parents=True)
    records = [
        {"type": "user", "cwd": str(launch), "sessionId": "s1", "timestamp": "2026-10-01T10:00:00Z", "message": {"content": "A and B are done."}},
        {"type": "assistant", "cwd": str(launch), "sessionId": "s1", "timestamp": "2026-10-01T10:01:00Z", "message": {"content": [{"type": "text", "text":
            "tackOS: working on other\n\nA is done.\n\ntackOS: working on demo\n\nB is done."}]}},
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--extract", "other", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:4] == [
        "10:00 owner: A and B are done.", "10:01 agent: tackOS: working on other A is done."]
    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:3] == ["10:01 agent: tackOS: working on demo B is done."]


def test_extract_gives_each_commit_in_one_command_its_own_subject_and_the_branch_git_printed(machine: Machine) -> None:
    launch = machine.home / "work" / "demo"
    launch.mkdir(parents=True)
    record = lambda kind, content: {"type": kind, "cwd": str(launch), "sessionId": "s1", "timestamp": "2026-10-01T10:00:00Z", "message": {"content": content}}
    records = [
        record("assistant", [{"type": "tool_use", "id": "c", "name": "Bash", "input": {"command": 'git commit -q -m "feat: one" && git -C ../b commit -q -m "feat: two"'}}]),
        record("user", [{"type": "tool_result", "tool_use_id": "c", "content": "", "is_error": False}]),
        record("assistant", [{"type": "tool_use", "id": "d", "name": "Bash", "input": {"command": "git commit -F msg && git -C ../b commit -F msg"}}]),
        record("user", [{"type": "tool_result", "tool_use_id": "d", "content": "[main 1a2b3c4] feat: three\n 1 file changed\n[slow-kettles (root-commit) 5d6e7f8] feat: four", "is_error": False}]),
    ]
    machine.write(".claude/projects/demo/s1.jsonl", "\n".join(json.dumps(r) for r in records))
    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:6] == [
        "10:00 commit ok: feat: one", "10:00 commit ok: feat: two", "10:00 commit ok on main: feat: three", "10:00 commit ok on slow-kettles: feat: four"]


def test_extract_reads_only_the_projects_stretches_inside_the_window_by_day(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo"
    launch.mkdir(parents=True)
    said = lambda session, kind, text, at: {"type": kind, "cwd": str(launch), "sessionId": session, "timestamp": at,
                                             "message": {"content": text if kind == "user" else [{"type": "text", "text": text}]}}
    first = [said("a", "user", "Old news.", "2026-10-01T08:00:00Z"), said("a", "user", "Start the demo.", "2026-10-01T10:00:00Z")]
    second = [said("b", "user", "Carry on.", "2026-10-02T10:00:00Z"), said("b", "assistant", "Done.", "2026-10-02T10:01:00Z"),
              said("b", "assistant", "tackOS: working on other", "2026-10-02T10:02:00Z"), said("b", "user", "Other work.", "2026-10-02T10:03:00Z")]
    machine.write(".claude/projects/demo/a.jsonl", "\n".join(json.dumps(r) for r in first))
    machine.write(".claude/projects/demo/b.jsonl", "\n".join(json.dumps(r) for r in second))
    assert machine.run("--extract", "demo", "2026-10-01T09:00:00Z", env={"TZ": "UTC"}) == (0, [
        "## 2026-10-01",
        "claude:a  ~/work/demo",
        "10:00 owner: Start the demo.",
        "## 2026-10-02",
        "claude:b  ~/work/demo",
        "10:00 owner: Carry on.",
        "10:01 agent: Done.",
        "Extract: demo, 2 days, 2 stretches",
    ])


def test_the_machine_name_falls_back_to_the_short_hostname(machine: Machine) -> None:
    machine.command("scutil", "exit 1")
    machine.command("hostname", '[ "$1" = "-s" ] && echo other')
    leave_old_transcript(machine)
    day_entry(machine, "demo", date(2026, 10, 2), on="other")
    assert problems(machine.run()[1]) == ["Check: ok"]


def test_a_machine_without_a_name_fails(machine: Machine) -> None:
    machine.command("scutil", "exit 1")
    machine.command("hostname", "exit 1")
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: this machine has no name · fix: set one, per sync's Machine name section" in lines


def loosen_credentials(machine: Machine) -> None:
    (machine.life / "loadouts" / "default" / "credentials").chmod(0o644)


def drop_root_credentials(machine: Machine) -> None:
    (machine.life / "loadouts" / "default" / "credentials").unlink()


def drop_helper(machine: Machine) -> None:
    machine.git(machine.life / "layers" / "work", "config", "--unset-all", "credential.helper")


def break_frontmatter(machine: Machine) -> None:
    machine.write(".tackOS/layers/tackOS/skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Acme: the alpha skill.\n---\n")


def rename_skill(machine: Machine) -> None:
    machine.write(".tackOS/layers/tackOS/skills/alpha/SKILL.md", skill("beta"))


def drop_pointer_target(machine: Machine) -> None:
    (machine.life / "layers" / "tackOS" / "skills" / "alpha" / "guide.md").unlink()


def duplicate_skill(machine: Machine) -> None:
    machine.write(".tackOS/layers/work/skills/alpha/SKILL.md", skill("alpha"))


def uninstall_external(machine: Machine) -> None:
    (machine.life / "layers" / "work" / "external" / "acme" / ".agents" / "skills" / "ext" / "SKILL.md").unlink()
    (machine.life / "layers" / "work" / "external" / "acme" / ".agents" / "skills" / "ext").rmdir()


def ambiguous_server(machine: Machine) -> None:
    machine.write_json(".tackOS/layers/work/config/mcp.json", {**MCP_FRAGMENT, "both": {"command": "x", "url": "https://x"}})


def unlisted_project(machine: Machine) -> None:
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\nrepos:\n  - git@github.com:ACME/app.git\n---\n")


def owner_edits_setting(machine: Machine) -> None:
    machine.write_json(".claude/settings.json", {"theme": "dark", **SETTINGS_FRAGMENT, "statusLine": {"type": "command", "command": "bash mine.sh"}})


def unmanaged_collision(machine: Machine) -> None:
    (machine.home / ".config" / "opencode" / "skills" / "alpha").unlink()
    (machine.home / ".config" / "opencode" / "skills" / "alpha").mkdir()


def drop_profile_export(machine: Machine) -> None:
    machine.write(".zshrc", "")


def list_absent_git_layer(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:", f"  - url: {GITHUB}tackOS-layer-gone\nprojects:"))


def list_absent_local_layer(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:", "  - folder: local\nprojects:"))


def list_absent_folder_project(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: garden\n"))


FAILURES: list[tuple[Callable[[Machine], None], str]] = [
    (list_absent_git_layer, "FAIL  Loadout: ~/.tackOS/layers/gone is missing · fix: /tackOS-sync"),
    (list_absent_local_layer, "FAIL  Loadout: ~/.tackOS/layers/local is missing · fix: make the folder, since sync never makes a Local Layer"),
    (list_absent_folder_project, "FAIL  Loadout: ~/.tackOS/projects/garden is missing · fix: make the folder with a project.md, since sync never makes a folder Project"),

    (loosen_credentials, "FAIL  Credentials: ~/.tackOS/loadouts/default/credentials has mode 644 · fix: chmod 600 ~/.tackOS/loadouts/default/credentials"),
    (drop_root_credentials, "FAIL  Credentials: ~/.tackOS/loadouts/default/credentials is missing · fix: the token, per sync's Credentials section"),
    (drop_helper, "FAIL  Credentials: ~/.tackOS/layers/work: credential helper is not set · fix: /tackOS-sync"),
    (break_frontmatter, "FAIL  Skills: ~/.tackOS/layers/tackOS/skills/alpha/SKILL.md: frontmatter is not valid YAML (mapping values are not allowed here) · fix: quote any value that holds ': '"),
    (rename_skill, "FAIL  Skills: ~/.tackOS/layers/tackOS/skills/alpha/SKILL.md: name is not alpha · fix: fix the name"),
    (drop_pointer_target, "FAIL  Skills: ~/.tackOS/layers/tackOS/skills/alpha/SKILL.md: pointer ./guide.md does not exist · fix: fix the pointer"),
    (duplicate_skill, "FAIL  Skills: skill name alpha is used by ~/.tackOS/layers/tackOS/skills/alpha, ~/.tackOS/layers/work/skills/alpha · fix: rename one"),
    (uninstall_external, "FAIL  External Skillsets: ~/.tackOS/layers/work/external/acme: ext is not installed · fix: /tackOS-sync"),
    (ambiguous_server, "FAIL  MCP: ~/.tackOS/layers/work/config/mcp.json: both needs exactly one of command or url · fix: fix the entry"),
    (unlisted_project, "FAIL  Projects: ~/.tackOS/projects/other is not in any Loadout · fix: add it to a Loadout or remove it"),
    (unlisted_project, "FAIL  Projects: github.com/acme/app is in more than one Project · fix: keep it in one Project"),
    (owner_edits_setting, "FAIL  Wiring: conflict in ~/.claude/settings.json: statusLine.command no longer holds bash status.sh · fix: edit the fragment or the output"),
    (unmanaged_collision, "FAIL  Wiring: unmanaged ~/.config/opencode/skills/alpha holds a Loadout name · fix: move it aside, then run /tackOS-sync"),
    (drop_profile_export, "FAIL  Wiring: no shell profile exports OPENCODE_DISABLE_CLAUDE_CODE=1 · fix: add the export to the profile and open a new terminal"),
]


@pytest.mark.parametrize("fault, expected", FAILURES, ids=[fault.__name__ for fault, _ in FAILURES])
def test_each_fault_fails_with_its_fix(machine: Machine, fault: Callable[[Machine], None], expected: str) -> None:
    fault(machine)
    code, lines = machine.run()
    assert code == 1
    assert expected in lines
    assert lines[-1].startswith("Check: ") and lines[-1] != "Check: ok"


def test_drift_lists_what_the_harness_holds_and_no_layer_declares(machine: Machine) -> None:
    assert machine.run("--drift") == (0, [
        'drift  ~/.claude/settings.json: theme "dark"',
        'drift  ~/.config/opencode/opencode.json: $schema "https://opencode.ai/config.json"',
        "drift  ~/.claude/skills/mine: unmanaged skill",
        "Drift: 3 items",
    ])


def add_local_layer(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:", "  - folder: local\nprojects:"))
    machine.write_json(".tackOS/layers/local/agents/claude/settings.json", {"theme": "dark"})
    record = json.loads((machine.life / "applied" / "claude-settings.json").read_text())
    machine.write_json(".tackOS/applied/claude-settings.json", {**record, "leaves": [
        *record["leaves"], {"path": ["theme"], "value": "dark", "prior": {"found": True}}]})


def test_a_local_layer_declares_a_setting_without_a_remote(machine: Machine) -> None:
    add_local_layer(machine)
    assert machine.run() == (0, [
        "ok    Loadout", "ok    Credentials", "ok    External Skillsets", "ok    Skills", "ok    MCP", "ok    Config",
        "ok    Projects", "ok    Freshness", "ok    Retention", "ok    Wiring", "Check: ok",
    ])
    assert 'drift  ~/.claude/settings.json: theme "dark"' not in machine.run("--drift")[1]


def test_drift_finds_harness_additions_and_owner_edits_but_not_agent_owned_entries(machine: Machine) -> None:
    machine.write_json(".claude/settings.json", {
        **SETTINGS_FRAGMENT,
        "statusLine": {"type": "command", "command": "bash mine.sh"},
        "permissions": {"allow": ["Bash(ls:*)", "Bash(make:*)"]},
    })
    machine.write_json(".claude.json", {"numStartups": 3, "mcpServers": {
        "playwright": {"type": "stdio", "command": "npx", "args": ["@playwright/mcp@latest"]},
        "linear": {"type": "http", "url": "https://mcp.linear.app/mcp"},
    }})
    (machine.home / ".claude" / "skills" / "synced").mkdir()
    (machine.home / ".claude" / "skills" / "mine").rmdir()
    machine.write_json(".config/opencode/opencode.json", {
        **json.loads((machine.home / ".config" / "opencode" / "opencode.json").read_text()), "$schema": None,
    })
    assert machine.run("--drift") == (0, [
        'drift  ~/.claude/settings.json: statusLine.command "bash mine.sh"',
        'drift  ~/.claude/settings.json: permissions.allow[] "Bash(make:*)"',
        'drift  ~/.claude.json: mcpServers.linear {"type": "http", "url": "https://mcp.linear.app/mcp"}',
        "drift  ~/.config/opencode/opencode.json: $schema null",
        "Drift: 4 items",
    ])


def test_drift_reads_only_the_wired_agents(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("agents: [claude, opencode]", "agents: [opencode]"))
    assert machine.run("--drift") == (0, [
        'drift  ~/.config/opencode/opencode.json: $schema "https://opencode.ai/config.json"',
        "Drift: 1 item",
    ])


def test_a_fragment_that_does_not_parse_stops_a_sources_only_run(machine: Machine) -> None:
    machine.write(".tackOS/layers/tackOS/agents/claude/settings.json", '{"permissions": {"allow": ["Bash(ls:*)",]}}')
    code, lines = machine.run("--sources")
    failures = [line for line in lines if line.startswith("FAIL")]
    assert code == 1
    assert len(failures) == 1
    assert failures[0].startswith("FAIL  Config: ~/.tackOS/layers/tackOS/agents/claude/settings.json does not parse (")
    assert failures[0].endswith(" · fix: fix the file")


def test_a_collision_stops_a_sources_only_run(machine: Machine) -> None:
    unmanaged_collision(machine)
    code, lines = machine.run("--sources")
    assert code == 1
    assert "FAIL  Collisions: unmanaged ~/.config/opencode/skills/alpha holds a Loadout name · fix: move it aside, then run /tackOS-sync" in lines


def test_gaps_that_sync_closes_are_one_stale_warning(machine: Machine) -> None:
    (machine.home / ".claude" / "skills" / "alpha").unlink()
    machine.write(".tackOS/layers/work/skills/fresh/SKILL.md", skill("fresh"))
    code, lines = machine.run()
    assert code == 0
    assert problems(lines) == [
        ("warn  Wiring: stale, run /tackOS-sync (5 gaps: missing ~/.claude/skills/alpha; "
        "missing ~/.claude/skills/fresh; missing ~/.config/opencode/skills/fresh; "
        "~/.config/opencode/opencode.json: commands.fresh.description not applied; …)"),
        "Check: ok",
    ]


def test_a_new_managed_setting_is_stale_until_sync_applies_it(machine: Machine) -> None:
    machine.write_json(".tackOS/layers/tackOS/agents/claude/settings.json", {**SETTINGS_FRAGMENT, "tui": "fullscreen"})
    code, lines = machine.run()
    assert (code, problems(lines)) == (0, [
        "warn  Wiring: stale, run /tackOS-sync (1 gap: ~/.claude/settings.json: tui not applied)", "Check: ok",
    ])


def test_a_layer_behind_its_remote_warns(machine: Machine) -> None:
    clone = machine.root / "elsewhere"
    subprocess.run(["git", "clone", "-q", f"{GITHUB}tackOS-layer-work", str(clone)], env=machine.env(), check=True)
    (clone / "NEWS.md").write_text("news\n")
    machine.git(clone, "add", "NEWS.md")
    machine.git(clone, "commit", "-q", "-m", "news")
    machine.git(clone, "push", "-q")
    code, lines = machine.run()
    assert (code, problems(lines)) == (0, [
        "warn  Freshness: ~/.tackOS/layers/work is 1 commit behind · fix: /tackOS-recap or /tackOS-sync", "Check: ok",
    ])


def leave_old_transcript(machine: Machine) -> None:
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    records = [
        {"type": "user", "cwd": str(launch), "timestamp": "2026-10-01T12:00:00Z"},
        {"type": "assistant", "cwd": str(launch), "timestamp": "2026-10-02T12:00:00Z"},
    ]
    transcript = machine.write(".claude/projects/demo/session.jsonl", "\n".join(json.dumps(r) for r in records))
    old = time.time() - 26 * 86400
    os.utime(transcript, (old, old))


def test_an_old_transcript_without_a_day_entry_warns(machine: Machine) -> None:
    leave_old_transcript(machine)
    code, lines = machine.run()
    assert (code, problems(lines)) == (0, [
        ("warn  Retention: demo: no Day Entry for 10-02; transcripts expire from 2026-11-01 · fix: ask the owner "
        "whether to backfill those days, then run Harvest's named-days mode"),
        "Check: ok",
    ])
    day_entry(machine, "demo", date(2026, 10, 2))
    assert machine.run() == (0, [
        "ok    Loadout", "ok    Credentials", "ok    External Skillsets", "ok    Skills", "ok    MCP", "ok    Config",
        "ok    Projects", "ok    Freshness", "ok    Retention", "ok    Wiring", "Check: ok",
    ])


def test_a_dropped_value_the_owner_edited_is_a_conflict(machine: Machine) -> None:
    machine.write_json(".tackOS/layers/tackOS/agents/claude/settings.json", {"permissions": SETTINGS_FRAGMENT["permissions"]})
    machine.write_json(".claude/settings.json", {"theme": "dark", **SETTINGS_FRAGMENT, "statusLine": {"type": "command", "command": "bash mine.sh"}})
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Wiring: conflict in ~/.claude/settings.json: statusLine.command no longer holds bash status.sh" \
           " · fix: edit the fragment or the output" in lines


def test_values_left_from_an_emptied_fragment_are_stale(machine: Machine) -> None:
    machine.write_json(".tackOS/layers/tackOS/agents/claude/settings.json", {})
    code, lines = machine.run()
    assert (code, [line for line in lines if "Wiring" in line]) == (0, [
        ("warn  Wiring: stale, run /tackOS-sync (3 gaps: ~/.claude/settings.json: statusLine.type is no longer managed; "
        "~/.claude/settings.json: statusLine.command is no longer managed; ~/.claude/settings.json: permissions.allow[] is no longer managed)"),
    ])


def test_private_lists_each_line_that_names_a_project(machine: Machine) -> None:
    draft = machine.write("draft.md", "Layer: work\nRun the tests in demo first.\nThe ACME/app build broke.\nA demo-style example and an apple.\n")
    assert machine.run("--private", str(draft)) == (1, [
        "private  line 2: demo",
        "private  line 3: acme",
        "private  line 3: app",
        "Private: 3 items",
    ])


def test_private_passes_a_draft_that_names_only_layers(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("agents:", "  - folder: tackos\nagents:"))
    machine.write(".tackOS/projects/tackos/project.md", f"---\nproject: tackos\nrepos:\n  - {GITHUB}tackOS-layer-work\ndirs:\n  - ~/.tackOS\n---\n")
    draft = machine.write("draft.md", "Layer: work\nA fault in the tackOS machinery, in tackOS-layer-work.\n")
    assert machine.run("--private", str(draft)) == (0, ["Private: none"])


LAYERS_HEADER = ["| Layer | Source | State | Rules | Skills | External Skillsets |", "|---|---|---|---|---|---|"]
PROJECTS_HEADER = ["| Project | Repos | Dirs | Latest Day Entry |", "|---|---|---|---|"]


def test_overview_tables_each_layer_with_its_skills_and_skillsets_then_each_project(machine: Machine) -> None:
    assert machine.run("--overview") == (0, [
        "## Layers, in Loadout order",
        "",
        *LAYERS_HEADER,
        "| tackOS | daviddenton/tackOS | writable | ✓ | alpha, recap |  |",
        "| work | daviddenton/tackOS-layer-work | writable | ✓ |  | acme (acme/skills, v1): ext |",
        "",
        "## Projects",
        "",
        *PROJECTS_HEADER,
        "| demo | github.com/acme/app | ~/work/demo | none |",
    ])


def test_overview_marks_read_only_layers_and_unpinned_skillsets_and_gives_each_ruleset_a_row(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace(f"  - url: {GITHUB}tackOS-layer-work\n", f"  - url: {GITHUB}tackOS-layer-work\n    read-only: true\n"))
    machine.write(".tackOS/layers/work/kotlin/skills/kotlin-style/SKILL.md", skill("kotlin-style"))
    machine.write_json(".tackOS/layers/work/kotlin/external/loose/skills-lock.json", {"version": 2, "skills": {"free": {"source": "loose/skills"}}})

    status, lines = machine.run("--overview")

    assert status == 0
    work = lines.index("| work | daviddenton/tackOS-layer-work | **read-only** | ✓ |  | acme (acme/skills, v1): ext |")
    assert lines[work + 1] == "| work › kotlin |  |  |  | kotlin-style | loose (loose/skills, **unpinned**): free |"


def test_overview_names_each_projects_latest_day_entry(machine: Machine) -> None:
    machine.write(".tackOS/projects/demo/activity/2026/2026-11-28--ann--box.md", "---\n---\n")
    machine.write(".tackOS/projects/demo/activity/2026/2026-11-29--bob--lap.md", "---\n---\n")

    assert machine.run("--overview")[1][-1] == "| demo | github.com/acme/app | ~/work/demo | 2026-11-29 bob@lap |"


def child(extends: str = "default", body: str = "") -> str:
    return f"---\nextends: {extends}\n{body}---\n"


def test_a_loadout_whose_parent_is_missing_fails(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md", child("boss"))
    machine.write(".tackOS/loadouts/active", "manager\n")
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: ~/.tackOS/loadouts/boss/loadout.md is missing · fix: /tackOS-sync" in lines


def test_a_loadout_that_extends_itself_through_its_chain_fails(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/a/loadout.md", child("b"))
    machine.write(".tackOS/loadouts/b/loadout.md", child("a"))
    machine.write(".tackOS/loadouts/active", "a\n")
    _code, lines = machine.run()
    assert "FAIL  Loadout: Loadout a extends itself through a · fix: fix the extends lines" in lines


def test_a_child_loadout_that_lists_tackOS_fails(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md", child(body=f"layers:\n  - url: {GITHUB}tackOS\n"))
    machine.write(".tackOS/loadouts/active", "manager\n")
    _code, lines = machine.run()
    assert ("FAIL  Loadout: ~/.tackOS/loadouts/manager/loadout.md: layers must be a list of url or folder entries,"
            " without tackOS, which the root lists · fix: fix the file") in lines


def test_a_layer_or_project_listed_twice_in_a_chain_fails(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md",
                  child(body=f"layers:\n  - url: {GITHUB}tackOS-layer-work\nprojects:\n  - url: {GITHUB}tackOS-project-demo\n"))
    machine.write(".tackOS/loadouts/active", "manager\n")
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: layer work is listed more than once · fix: list it only where it is first needed" in lines
    assert "FAIL  Loadout: Project demo is listed more than once · fix: list it only where it is first needed" in lines


def test_a_project_only_another_loadout_lists_is_not_unlisted(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md", child(body="projects:\n  - folder: team\n"))
    machine.write(".tackOS/projects/team/project.md", "---\nproject: team\ndirs:\n  - ~/team\n---\n")
    machine.write(".tackOS/loadouts/active", "default\n")
    _code, lines = machine.run()
    assert "ok    Projects" in lines, lines


def test_a_project_no_loadout_lists_is_unlisted(machine: Machine) -> None:
    machine.write(".tackOS/projects/team/project.md", "---\nproject: team\ndirs:\n  - ~/team\n---\n")
    _code, lines = machine.run()
    assert "FAIL  Projects: ~/.tackOS/projects/team is not in any Loadout · fix: add it to a Loadout or remove it" in lines


def test_claim_accepts_a_project_of_the_active_loadout(machine: Machine) -> None:
    assert machine.run("--claim", "demo") == (0, ["Claimed: demo"])


def test_claim_refuses_a_project_outside_the_active_loadout_and_names_the_ones_it_has(machine: Machine) -> None:
    machine.write(".tackOS/projects/side/project.md", "---\nproject: side\ndirs:\n  - ~/side\n---\n")
    assert machine.run("--claim", "side") == (1, ["Claimed: nothing; side is not a Project of default, which has demo"])


def test_switch_makes_a_sound_loadout_active_and_logs_it(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md", child())
    assert machine.run("--switch", "manager") == (0, ["Switched: none -> manager"])
    assert (machine.life / "loadouts" / "active").read_text() == "manager\n"
    log = (machine.life / "loadouts" / "switches.log").read_text().splitlines()
    assert len(log) == 1 and log[0].endswith(" manager")


def test_switch_refuses_a_loadout_that_does_not_resolve_and_changes_nothing(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md", child("boss"))
    code, lines = machine.run("--switch", "manager")
    assert code == 1
    assert lines == ["FAIL  Loadout: ~/.tackOS/loadouts/boss/loadout.md is missing · fix: /tackOS-sync", "Switched: nothing"]
    assert not (machine.life / "loadouts" / "active").exists()
    assert not (machine.life / "loadouts" / "switches.log").exists()


def rename_default(machine: Machine, name: str) -> None:
    """Renames the Loadout, then sets each repo's helper from --helpers, as sync does."""
    (machine.life / "loadouts" / "default").rename(machine.life / "loadouts" / name)
    for line in machine.run("--helpers")[1]:
        repo, helper = line.split(" ", 1)
        machine.git(machine.home / repo.removeprefix("~/"), "config", "--replace-all", "credential.helper", "")
        machine.git(machine.home / repo.removeprefix("~/"), "config", "--add", "credential.helper", helper)


def test_with_one_loadout_and_no_active_file_that_loadout_is_active_whatever_its_name(machine: Machine) -> None:
    rename_default(machine, "dev")
    assert machine.run()[1][-1] == "Check: ok"
    machine.write(".tackOS/loadouts/manager/loadout.md", child("dev"))
    machine.write(".tackOS/loadouts/active", "dev\n")
    assert machine.run("--switch", "manager") == (0, ["Switched: dev -> manager"])


def test_with_several_loadouts_and_no_active_file_the_check_asks_for_a_switch(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md", child())
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Loadout: several Loadouts and none active · fix: run /tackOS-switch <name>" in lines
    assert machine.run("--switch", "manager") == (0, ["Switched: none -> manager"])


SWITCHES = "2026-11-30T09:00:00+00:00 dev\n2026-11-30T14:00:00+01:00 manager\n2026-11-30T18:00:00+00:00 dev\n"


@pytest.mark.parametrize("at, expected", [
    ("2026-11-29T23:00:00+00:00", "dev"),
    ("2026-11-30T12:59:59Z", "dev"),
    ("2026-11-30T13:00:00Z", "manager"),
    ("2026-11-30T19:30:00+01:00", "dev"),
])
def test_loadout_at_names_the_loadout_active_at_a_time(machine: Machine, at: str, expected: str) -> None:
    machine.write(".tackOS/loadouts/switches.log", SWITCHES)
    assert machine.run("--loadout-at", at) == (0, [expected])


def test_loadout_at_reads_a_time_with_no_offset_as_local_time(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    machine.write(".tackOS/loadouts/switches.log", SWITCHES)
    monkeypatch.setenv("TZ", "Europe/Paris")
    assert machine.run("--loadout-at", "2026-11-30T13:30:00") == (0, ["dev"])
    assert machine.run("--loadout-at", "2026-11-30T14:30:00") == (0, ["manager"])


def test_loadout_at_without_a_switch_log_names_the_active_loadout(machine: Machine) -> None:
    assert machine.run("--loadout-at", "2026-11-30T12:00:00Z") == (0, ["default"])


def test_recap_days_is_seven_unless_the_nearest_loadout_in_the_chain_sets_it(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/manager/loadout.md", child(body="recap-days: 3\n"))
    machine.write(".tackOS/loadouts/lead/loadout.md", child("manager"))
    machine.write(".tackOS/loadouts/intern/loadout.md", child("lead", body="recap-days: 14\n"))
    assert [machine.run("--recap-data", name)[1][-1] for name in ("default", "manager", "lead", "intern")] == [
        f"Recap data: {days} days, 0 Projects, 0 open threads" for days in (7, 3, 3, 14)]


def test_recap_days_must_be_a_positive_whole_number(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("agents:", "recap-days: 0\nagents:"))
    assert "FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: recap-days must be a whole number of days, 1 or more · fix: fix the file" in machine.run()[1]
    assert machine.run("--recap-data", "default")[0] == 1


def test_recap_data_of_a_loadout_that_does_not_resolve_fails(machine: Machine) -> None:
    code, lines = machine.run("--recap-data", "boss")
    assert (code, lines) == (1, ["FAIL  Loadout: ~/.tackOS/loadouts/boss/loadout.md is missing · fix: /tackOS-sync"])


MANAGER_WITH_LAYER = f"---\nextends: default\nlayers:\n  - url: {GITHUB}tackOS-layer-team\n---\n"


def add_manager_with_its_own_credentials(machine: Machine) -> Path:
    machine.write(".tackOS/layers/team/AGENTS.md", "# team\n")
    machine.publish(machine.life / "layers" / "team", "tackOS-layer-team")
    machine.write(".tackOS/loadouts/manager/loadout.md", MANAGER_WITH_LAYER)
    own = machine.write(".tackOS/loadouts/manager/credentials", "")
    own.chmod(0o600)
    machine.write(".tackOS/loadouts/active", "default\n")
    return machine.life / "layers" / "team"


def test_helpers_points_each_repo_at_the_credentials_of_the_loadout_that_lists_it(machine: Machine) -> None:
    add_manager_with_its_own_credentials(machine)
    code, lines = machine.run("--helpers")
    assert code == 0
    assert lines == [
        "~/.tackOS/layers/tackOS store --file ~/.tackOS/loadouts/default/credentials",
        "~/.tackOS/layers/team store --file ~/.tackOS/loadouts/manager/credentials",
        "~/.tackOS/layers/work store --file ~/.tackOS/loadouts/default/credentials",
        "~/.tackOS/projects/demo store --file ~/.tackOS/loadouts/default/credentials",
    ]


def test_a_repo_whose_helper_is_not_its_loadouts_credentials_fails(machine: Machine) -> None:
    add_manager_with_its_own_credentials(machine)
    code, lines = machine.run()
    assert code == 1
    assert "FAIL  Credentials: ~/.tackOS/layers/team: credential helper is not set · fix: /tackOS-sync" in lines


def test_a_repo_set_to_its_loadouts_credentials_passes(machine: Machine) -> None:
    team = add_manager_with_its_own_credentials(machine)
    machine.git(team, "config", "--replace-all", "credential.helper", "")
    machine.git(team, "config", "--add", "credential.helper", "store --file ~/.tackOS/loadouts/manager/credentials")
    assert problems(machine.run()[1]) == ["Check: ok"]


def test_a_loadouts_credentials_must_be_private(machine: Machine) -> None:
    add_manager_with_its_own_credentials(machine)
    (machine.life / "loadouts" / "manager" / "credentials").chmod(0o644)
    lines = machine.run()[1]
    assert ("FAIL  Credentials: ~/.tackOS/loadouts/manager/credentials has mode 644"
            " · fix: chmod 600 ~/.tackOS/loadouts/manager/credentials") in lines


CAREER = f"---\nlayers:\n  - url: {GITHUB}tackOS\nprojects: []\n---\n"


def test_a_repo_two_loadouts_list_uses_the_active_loadouts_credentials(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/career/loadout.md", CAREER)
    machine.write(".tackOS/loadouts/career/credentials", "").chmod(0o600)
    machine.write(".tackOS/loadouts/active", "default\n")
    assert "~/.tackOS/layers/tackOS store --file ~/.tackOS/loadouts/default/credentials" in machine.run("--helpers")[1]
    assert problems(machine.run()[1]) == ["Check: ok"]

    machine.write(".tackOS/loadouts/active", "career\n")
    assert "~/.tackOS/layers/tackOS store --file ~/.tackOS/loadouts/career/credentials" in machine.run("--helpers")[1]


def test_a_repo_the_active_loadout_does_not_list_uses_the_first_listing_loadout(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/career/loadout.md", CAREER)
    machine.write(".tackOS/loadouts/career/credentials", "").chmod(0o600)
    machine.write(".tackOS/loadouts/active", "career\n")
    assert "~/.tackOS/layers/work store --file ~/.tackOS/loadouts/default/credentials" in machine.run("--helpers")[1]


def test_a_child_without_its_own_credentials_uses_its_parents(machine: Machine) -> None:
    add_manager_with_its_own_credentials(machine)
    (machine.life / "loadouts" / "manager" / "credentials").unlink()
    assert "~/.tackOS/layers/team store --file ~/.tackOS/loadouts/default/credentials" in machine.run("--helpers")[1]


def talk(machine: Machine, session: str, launch: Path, start: datetime, turns: list[tuple[int, bool, str]]) -> None:
    def record(minute: int, owner: bool, text: str) -> dict[str, Any]:
        at = (start + timedelta(minutes=minute)).astimezone(UTC).isoformat().replace("+00:00", "Z")
        return {"type": "user" if owner else "assistant", "cwd": str(launch), "sessionId": session, "timestamp": at,
                "message": {"content": text if owner else [{"type": "text", "text": text}]}}
    launch.mkdir(parents=True, exist_ok=True)
    machine.write(f".claude/projects/x/{session}.jsonl", "\n".join(json.dumps(record(*turn)) for turn in turns))


def test_report_gives_each_loadouts_hours_by_project_and_counts_the_owners_switches(machine: Machine) -> None:
    today = datetime.now().astimezone().replace(hour=9, minute=0, second=0, microsecond=0)
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    machine.write(".tackOS/loadouts/career/loadout.md", f"---\nlayers:\n  - url: {GITHUB}tackOS\nprojects: []\n---\n")
    machine.write(".tackOS/loadouts/switches.log",
                  f"{(today - timedelta(days=30)).isoformat()} default\n{(today + timedelta(hours=3)).isoformat()} career\n")
    machine.write(".tackOS/loadouts/active", "career\n")
    talk(machine, "a", machine.home / "work" / "demo", today, [
        (0, True, "Start."), (10, False, "Ok."), (20, True, "More."), (30, False, "Done."),
        (35, True, "Now the other one."), (36, False, "tackOS: working on other\nOn it."), (45, True, "And?"), (59, False, "Done."),
        (60, True, "Back to the demo."), (61, False, "tackOS: working on demo\nBack."), (66, True, "Good."),
        (170, True, "After lunch."), (171, False, "Ok."),
    ])
    talk(machine, "b", machine.home / "scratch", today, [(70, True, "Try a thing."), (76, False, "Tried."), (82, True, "Again."), (150, True, "Later.")])
    talk(machine, "c", machine.home / "x", today + timedelta(hours=4), [(0, True, "One."), (10, True, "Two."), (20, True, "Three."), (200, True, "Four."), (210, True, "Five.")])
    talk(machine, "old", machine.home / "work" / "demo", today - timedelta(days=10), [(0, True, "Long ago."), (10, True, "Still.")])

    assert machine.run("--report") == (0, [
        "default  2 sessions  1.3h  72%",
        "  demo       0.6h  48%",
        "  other      0.5h  37%",
        "  unmatched  0.2h  15%",
        "  3 switches, longest on one Project 0.5h (demo)",
        "career   1 session   0.5h  28%",
        "  unmatched  0.5h  100%",
        "  0 switches, longest on one Project 0.3h (unmatched)",
        "Report: 7 days, 3 sessions, 5 stretches, 1.8h",
    ])


def pin_work(machine: Machine, entry: str) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md",
                  LOADOUT.replace(f"  - url: {GITHUB}tackOS-layer-work\n", f"  - url: {GITHUB}tackOS-layer-work\n{entry}"))


def tag_work(machine: Machine, tag: str) -> Path:
    work = machine.life / "layers" / "work"
    machine.git(work, "tag", tag)
    return work


def test_a_layer_checked_out_at_its_tag_passes(machine: Machine) -> None:
    tag_work(machine, "v1")
    pin_work(machine, "    ref: refs/tags/v1\n")
    assert problems(machine.run()[1]) == ["Check: ok"]


def test_a_layer_checked_out_on_its_branch_ref_passes(machine: Machine) -> None:
    pin_work(machine, "    ref: refs/heads/main\n    read-only: true\n")
    assert problems(machine.run()[1]) == ["Check: ok"]


def test_a_layer_moved_off_its_tag_fails(machine: Machine) -> None:
    work = tag_work(machine, "v1")
    (work / "later.md").write_text("later\n")
    machine.git(work, "add", "-A")
    machine.git(work, "commit", "-q", "-m", "later")
    pin_work(machine, "    ref: refs/tags/v1\n")
    assert "FAIL  Loadout: ~/.tackOS/layers/work is not checked out at refs/tags/v1 · fix: /tackOS-sync" in machine.run()[1]


def test_a_branch_ref_not_checked_out_fails(machine: Machine) -> None:
    pin_work(machine, "    ref: refs/heads/stable\n")
    assert "FAIL  Loadout: ~/.tackOS/layers/work is not checked out at refs/heads/stable · fix: /tackOS-sync" in machine.run()[1]


REF_FAULTS = [
    ("    ref: refs/tags/v9\n",
     "FAIL  Loadout: ~/.tackOS/layers/work does not have refs/tags/v9 · fix: /tackOS-sync"),
    ("    ref: refs/tags/v1\n    read-only: true\n",
     f"FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: {GITHUB}tackOS-layer-work is read-only through its tag or SHA ref · fix: remove the read-only line"),
    ("    ref: v1\n",
     f"FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: {GITHUB}tackOS-layer-work ref v1 is not refs/tags/<name>, refs/heads/<name> or a commit SHA · fix: write refs/tags/v1 or refs/heads/v1"),
]


@pytest.mark.parametrize("entry, expected", REF_FAULTS, ids=["missing tag", "read-only beside a tag", "short ref"])
def test_each_ref_fault_fails_with_its_fix(machine: Machine, entry: str, expected: str) -> None:
    tag_work(machine, "v1")
    pin_work(machine, entry)
    code, lines = machine.run()
    assert code == 1
    assert expected in lines


def test_a_folder_entry_cannot_have_a_ref(machine: Machine) -> None:
    machine.write(".tackOS/layers/local/AGENTS.md", "# local\n")
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:", "  - folder: local\n    ref: refs/heads/main\nprojects:"))
    assert ("FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: folder local cannot have a ref, since it has no git history"
            " · fix: remove the ref line") in machine.run()[1]


def test_refs_lists_the_active_loadouts_repos_with_the_ref_each_asks_for(machine: Machine) -> None:
    tag_work(machine, "v1")
    pin_work(machine, "    ref: refs/tags/v1\n")
    assert machine.run("--refs") == (0, [
        "~/.tackOS/layers/tackOS default",
        "~/.tackOS/layers/work refs/tags/v1",
        "~/.tackOS/projects/demo default",
    ])


def test_a_project_cannot_be_pinned_to_a_tag(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md",
                  LOADOUT.replace(f"  - url: {GITHUB}tackOS-project-demo\n", f"  - url: {GITHUB}tackOS-project-demo\n    ref: refs/tags/v1\n"))
    assert (f"FAIL  Loadout: ~/.tackOS/loadouts/default/loadout.md: Project {GITHUB}tackOS-project-demo cannot be pinned, since Harvest pushes to it"
            " · fix: remove the ref, or use refs/heads/<branch>") in machine.run()[1]


def test_a_layer_pinned_behind_the_latest_tag_warns(machine: Machine) -> None:
    work = tag_work(machine, "v1.9.0")
    machine.git(work, "tag", "v1.10.0")
    machine.git(work, "push", "-q", "origin", "--tags")
    pin_work(machine, "    ref: refs/tags/v1.9.0\n")
    code, lines = machine.run()
    assert code == 0
    assert "warn  Loadout: ~/.tackOS/layers/work refs/tags/v1.9.0 is behind v1.10.0 · fix: /tackOS-upgrade" in lines


def test_a_layer_pinned_to_the_latest_tag_does_not_warn(machine: Machine) -> None:
    work = tag_work(machine, "v1.10.0")
    machine.git(work, "push", "-q", "origin", "--tags")
    pin_work(machine, "    ref: refs/tags/v1.10.0\n")
    assert problems(machine.run()[1]) == ["Check: ok"]


def days_ago(n: int) -> date:
    return date.today() - timedelta(days=n)


def with_other_project(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")


def test_recap_data_orders_projects_by_latest_entry_and_lists_their_open_threads_oldest_first(machine: Machine) -> None:
    with_other_project(machine)
    d1, d2, d3, d4, d20 = days_ago(1), days_ago(2), days_ago(3), days_ago(4), days_ago(20)
    day_entry(machine, "demo", d4, f"## Open threads\n- What should the default timeout be? (since {d4})\n- Should it beep? (since {d4})")
    day_entry(machine, "demo", d2, f"## Decisions\n- Closed: Should it beep? (since {d4})\n\n## Open threads\n- How often should the reminder fire? (since {d2})")
    latest = day_entry(machine, "demo", d1, f"## Where we left it\nSketched.\n\n## Open threads\n- How often should the reminder fire? (since {d2})")
    other = day_entry(machine, "other", d3, f"## Open threads\n- Find a source for cup sizes. (since {d20})")

    assert machine.run("--recap-data", "default") == (0, [
        f"card 1 demo {d1} 1 ~/{latest.relative_to(machine.home)}",
        f"card 2 other {d3} 3 ~/{other.relative_to(machine.home)}",
        f"open 3 {d20} other Find a source for cup sizes.",
        f"open 4 {d2} demo How often should the reminder fire?",
        "Recap data: 7 days, 2 Projects, 2 open threads",
    ])


def test_recap_data_folds_the_latest_days_entries_and_lists_a_shared_thread_once(machine: Machine) -> None:
    d1, d5 = days_ago(1), days_ago(5)
    ann = day_entry(machine, "demo", d1, f"## Open threads\n- Is ticket 9 needed? (since {d5})")
    bob = day_entry(machine, "demo", d1, f"## Open threads\n- Is ticket 9 needed? (since {d5})\n- Who owns the release?", author="bob", on="lap")

    assert machine.run("--recap-data", "default") == (0, [
        f"card 1 demo {d1} 1 ~/{ann.relative_to(machine.home)} ~/{bob.relative_to(machine.home)}",
        f"open 2 {d5} demo Is ticket 9 needed?",
        f"open 3 {d1} demo Who owns the release?",
        "Recap data: 7 days, 1 Project, 2 open threads",
    ])


def test_recap_data_leaves_out_a_project_with_no_entry_in_its_loadouts_recap_days(machine: Machine) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("---\nlayers:", "---\nrecap-days: 3\nlayers:"))
    day_entry(machine, "demo", days_ago(3), "## Open threads\n- An old question.")

    assert machine.run("--recap-data", "default") == (0, ["Recap data: 3 days, 0 Projects, 0 open threads"])


def test_a_day_entry_whose_frontmatter_does_not_match_its_path_fails(machine: Machine) -> None:
    entry = day_entry(machine, "demo", days_ago(1))
    entry.write_text(entry.read_text().replace("author: ann", "author: bob").replace("sessions: [claude:s1]\n", ""))

    code, lines = machine.run()
    assert (code, problems(lines)) == (1, [
        f"FAIL  Projects: ~/{entry.relative_to(machine.home)}: author does not match its path · fix: fix the frontmatter",
        f"FAIL  Projects: ~/{entry.relative_to(machine.home)}: no sessions · fix: fix the frontmatter",
        "Check: 2 failures",
    ])


def test_a_day_entry_that_is_not_an_activity_or_has_no_frontmatter_fails(machine: Machine) -> None:
    note = day_entry(machine, "demo", days_ago(1))
    note.write_text(note.read_text().replace("type: activity", "type: note"))
    bare = day_entry(machine, "demo", days_ago(2))
    bare.write_text("## Summary\nWork.\n")

    code, lines = machine.run()
    assert (code, problems(lines)) == (1, [
        f"FAIL  Projects: ~/{bare.relative_to(machine.home)}: no frontmatter · fix: fix the frontmatter",
        f"FAIL  Projects: ~/{note.relative_to(machine.home)}: type must be activity · fix: fix the frontmatter",
        "Check: 2 failures",
    ])
