"""The agent contract: what tackOS promises every agent it wires. Each agent passes it through its own driver."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tomllib
from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_check import LOADOUT, MCP_FRAGMENT, Machine, skill

Server = dict[str, Any]
Turn = tuple[int, bool, str]


class Driver(ABC):
    """How a test reads one agent's wiring on a machine, and leaves things the agent would hold."""
    name: str
    branch = ""
    skills: str
    fragment: str
    old_fragment: str | None

    @abstractmethod
    def rules(self, machine: Machine) -> set[Path]:
        """The AGENTS.md files the agent loads."""

    @abstractmethod
    def slash(self, machine: Machine) -> set[str]:
        """The names the agent offers after /."""

    @abstractmethod
    def model_loads(self, machine: Machine) -> set[str]:
        """The skills the agent may load on its own, without the owner running them by name."""

    @abstractmethod
    def server(self, machine: Machine, name: str) -> Server | None:
        """An MCP server the agent starts, in mcp.json's agent-neutral form."""

    @abstractmethod
    def setting(self, machine: Machine, key: str) -> Any:
        """A top-level value in the agent's main config file."""

    @abstractmethod
    def add_owner_setting(self, machine: Machine) -> str:
        """Adds a setting no layer declares, and gives the drift line that names it."""

    @abstractmethod
    def leave_conversation(self, machine: Machine, session: str, launch: Path, start: datetime, turns: list[Turn], parent: str | None = None) -> None:
        """A session launched in a dir, with each turn's text from the owner or the agent at its minute after start; a parent makes it a sub-agent's."""

    @abstractmethod
    def ran(self, skill: str, args: str) -> str:
        """The text of the owner's message when they run a skill by name, as the agent records it."""

    @abstractmethod
    def leave_work(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        """A session launched in a dir: the owner asks for a fix, then the agent edits src/Main.kt, commits "feat: fix it" and fails to push, a minute apart."""

    @abstractmethod
    def leave_claim(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        """A session launched in a dir: at minute 0 the owner asks to fix the demo, at 30 the agent says it is fixed,
        at 60 the owner asks for the other one, at 62 the agent runs CLAIM_RUN and at 63 it says it is starting."""

    def write_fragment(self, machine: Machine, layer: str, fragment: str, value: dict[str, Any]) -> None:
        machine.write_json(f".tackOS/layers/{layer}/{fragment}", value)

    def skill_links(self, machine: Machine) -> dict[str, Path]:
        folder = machine.home / self.skills
        return {entry.name: Path(os.path.realpath(entry)) for entry in folder.iterdir() if entry.is_symlink()} if folder.is_dir() else {}


CLAIM_RUN = "uv run --script ~/.tackOS/layers/tackOS/skills/tackOS-check/check.py --claim other"


def utc(start: datetime, minute: int) -> str:
    return (start + timedelta(minutes=minute)).astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def read(machine: Machine, relative: str) -> Any:
    path = machine.home / relative
    return json.loads(path.read_text()) if path.is_file() else {}


def owner_only(folder: Path) -> bool:
    """Claude Code and opencode keep a skill whose frontmatter sets disable-model-invocation out of the model's reach."""
    return re.search(r"^disable-model-invocation:\s*true\s*$", (folder / "SKILL.md").read_text(), re.MULTILINE) is not None


def frontmatter_loads(folder: Path) -> set[str]:
    return {entry.name for entry in folder.iterdir() if (entry / "SKILL.md").is_file() and not owner_only(entry)} if folder.is_dir() else set()


class Claude(Driver):
    name = "claude"
    branch = "  main"
    skills = ".claude/skills"
    fragment = "agents/claude/settings.json"
    old_fragment = "config/claude-settings.json"

    def rules(self, machine: Machine) -> set[Path]:
        folder = machine.home / ".claude" / "rules"
        return {Path(os.path.realpath(link)) for link in folder.iterdir() if link.is_symlink()} if folder.is_dir() else set()

    def slash(self, machine: Machine) -> set[str]:
        return set(self.skill_links(machine))

    def model_loads(self, machine: Machine) -> set[str]:
        return frontmatter_loads(machine.home / self.skills)

    def server(self, machine: Machine, name: str) -> Server | None:
        entry = read(machine, ".claude.json").get("mcpServers", {}).get(name)
        if entry is None:
            return None
        return {key: value for key, value in entry.items() if key != "type"}

    def setting(self, machine: Machine, key: str) -> Any:
        return read(machine, ".claude/settings.json").get(key)

    def add_owner_setting(self, machine: Machine) -> str:
        machine.write_json(".claude/settings.json", {**read(machine, ".claude/settings.json"), "tui": "fullscreen"})
        return 'drift  ~/.claude/settings.json: tui "fullscreen"'

    def leave_conversation(self, machine: Machine, session: str, launch: Path, start: datetime, turns: list[Turn], parent: str | None = None) -> None:
        def record(minute: int, owner: bool, text: str) -> dict[str, Any]:
            content: Any = text if owner else [{"type": "text", "text": text}]
            return {"type": "user" if owner else "assistant", "cwd": str(launch), "sessionId": session, "isSidechain": parent is not None,
                    "timestamp": utc(start, minute), "message": {"content": content}}
        machine.write(f".claude/projects/x/{session}.jsonl", "\n".join(json.dumps(record(*turn)) for turn in turns))

    def ran(self, skill: str, args: str) -> str:
        return f"<command-message>{skill}</command-message>\n<command-name>/{skill}</command-name>\n<command-args>{args}</command-args>"

    def leave_work(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        record = lambda kind, content, minute: {"type": kind, "cwd": str(launch), "gitBranch": "main", "sessionId": session,
                                                "timestamp": utc(start, minute), "message": {"content": content}}
        use = lambda id, name, **given: [{"type": "tool_use", "id": id, "name": name, "input": given}]
        result = lambda id, text, error: [{"type": "tool_result", "tool_use_id": id, "content": text, "is_error": error}]
        records = [
            record("user", "Fix it.", 0),
            record("assistant", use("e", "Edit", file_path=str(launch / "src" / "Main.kt")), 1), record("user", result("e", "ok", False), 1),
            record("assistant", use("c", "Bash", command='git commit -q -m "feat: fix it"'), 2), record("user", result("c", "", False), 2),
            record("assistant", use("p", "Bash", command="git push"), 3), record("user", result("p", "rejected", True), 3),
        ]
        machine.write(f".claude/projects/x/{session}.jsonl", "\n".join(json.dumps(r) for r in records))

    def leave_claim(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        record = lambda kind, content, minute: {"type": kind, "cwd": str(launch), "sessionId": session, "timestamp": utc(start, minute), "message": {"content": content}}
        records = [
            record("user", "Fix the demo.", 0),
            record("assistant", [{"type": "text", "text": "Fixed."}], 30),
            record("user", "Now the other one, please.", 60),
            record("assistant", [{"type": "tool_use", "id": "k", "name": "Bash", "input": {"command": CLAIM_RUN}}], 62),
            record("user", [{"type": "tool_result", "tool_use_id": "k", "content": "Claimed: other", "is_error": False}], 62),
            record("assistant", [{"type": "text", "text": "Starting."}], 63),
        ]
        machine.write(f".claude/projects/x/{session}.jsonl", "\n".join(json.dumps(r) for r in records))



class Opencode(Driver):
    name = "opencode"
    skills = ".config/opencode/skills"
    fragment = "agents/opencode/opencode.json"
    old_fragment = "config/opencode.json"
    config = ".config/opencode/opencode.json"

    def rules(self, machine: Machine) -> set[Path]:
        return {Path(entry.replace("~", str(machine.home), 1)) for entry in read(machine, self.config).get("instructions", [])}

    def slash(self, machine: Machine) -> set[str]:
        return set(read(machine, self.config).get("commands", {}))

    def model_loads(self, machine: Machine) -> set[str]:
        return frontmatter_loads(machine.home / self.skills)

    def server(self, machine: Machine, name: str) -> Server | None:
        entry = read(machine, self.config).get("mcp", {}).get("servers", {}).get(name)
        if entry is None:
            return None
        if entry["type"] == "local":
            environment = {"env": entry["environment"]} if "environment" in entry else {}
            return {"command": entry["command"][0], "args": entry["command"][1:], **environment}
        return {key: value for key, value in entry.items() if key != "type"}

    def setting(self, machine: Machine, key: str) -> Any:
        return read(machine, self.config).get(key)

    def add_owner_setting(self, machine: Machine) -> str:
        machine.write_json(self.config, {**read(machine, self.config), "theme": "tokyonight"})
        return 'drift  ~/.config/opencode/opencode.json: theme "tokyonight"'

    def leave_conversation(self, machine: Machine, session: str, launch: Path, start: datetime, turns: list[Turn], parent: str | None = None) -> None:
        self.leave_messages(machine, session, launch, start, [
            (minute, "user", {"text": text}) if owner else (minute, "assistant", {"content": [{"type": "text", "text": text}]})
            for minute, owner, text in turns], parent)

    def ran(self, skill: str, args: str) -> str:
        return f"Load the {skill} skill with your skill tool and follow it. {args}"

    def leave_work(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        tool = lambda name, given, exit: {"type": "tool", "name": name, "state": {"status": "completed", "input": given, "metadata": {"exit": exit},
                                                                                "content": [{"type": "text", "text": "done"}]}}
        self.leave_messages(machine, session, launch, start, [
            (0, "user", {"text": "Fix it."}),
            (1, "assistant", {"content": [tool("edit", {"filePath": str(launch / "src" / "Main.kt")}, None)]}),
            (2, "assistant", {"content": [tool("shell", {"command": 'git commit -q -m "feat: fix it"'}, 0)]}),
            (3, "assistant", {"content": [tool("shell", {"command": "git push"}, 1)]}),
        ])

    def leave_claim(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        said = lambda text: {"content": [{"type": "text", "text": text}]}
        claim = {"type": "tool", "name": "shell", "state": {"status": "completed", "input": {"command": CLAIM_RUN}, "metadata": {"exit": 0},
                                                            "content": [{"type": "text", "text": "Claimed: other"}]}}
        self.leave_messages(machine, session, launch, start, [
            (0, "user", {"text": "Fix the demo."}),
            (30, "assistant", said("Fixed.")),
            (60, "user", {"text": "Now the other one, please."}),
            (62, "assistant", {"content": [claim]}),
            (63, "assistant", said("Starting.")),
        ])

    def leave_messages(self, machine: Machine, session: str, launch: Path, start: datetime, messages: list[tuple[int, str, dict[str, Any]]],
                       parent: str | None = None, inline: bool = False) -> None:
        """As opencode stores them: an agent message's content in session_part rows, or, with inline, in the message itself as older versions did."""
        path = machine.home / ".local" / "share" / "opencode" / "opencode.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        millis = lambda minute: int((start + timedelta(minutes=minute)).timestamp() * 1000)
        message_id = lambda seq: f"{session}-{seq}"
        parted = lambda data: data if inline else data | {"content": []}
        with sqlite3.connect(path) as db:
            db.execute("create table if not exists session_message (id text, session_id text, type text, seq integer, data text)")
            db.execute("create table if not exists session_part (message_id text, session_id text, ordinal integer, type text, data text)")
            db.execute("create table if not exists session_v2 (id text, directory text, parent_id text, time_created integer, time_updated integer)")
            db.execute("insert into session_v2 values (?, ?, ?, ?, ?)", (session, str(launch), parent, millis(messages[0][0]), millis(messages[-1][0])))
            db.executemany("insert into session_message values (?, ?, ?, ?, ?)", [
                (message_id(seq), session, kind, seq, json.dumps(parted(data) | {"time": {"created": millis(minute)}}))
                for seq, (minute, kind, data) in enumerate(messages)])
            db.executemany("insert into session_part values (?, ?, ?, ?, ?)", [
                (message_id(seq), session, ordinal, part["type"], json.dumps(part))
                for seq, (_, _, data) in enumerate(messages) if not inline for ordinal, part in enumerate(data.get("content", []))])



class Codex(Driver):
    name = "codex"
    skills = ".codex/skills"
    fragment = "agents/codex/config.toml"
    old_fragment = None
    config = ".codex/config.toml"

    def toml(self, machine: Machine) -> dict[str, Any]:
        path = machine.home / self.config
        return tomllib.loads(path.read_text()) if path.is_file() else {}

    def rules(self, machine: Machine) -> set[Path]:
        path = machine.home / ".codex" / "AGENTS.md"
        sources = re.findall(r"^<!-- tackOS: from (\S+) -->$", path.read_text(), re.MULTILINE) if path.is_file() else []
        return {Path(source.replace("~", str(machine.home), 1)) for source in sources}

    def slash(self, machine: Machine) -> set[str]:
        return set(self.skill_links(machine))

    def model_loads(self, machine: Machine) -> set[str]:
        """Codex reads a real SKILL.md only, and keeps a skill out of the model's reach when its agents/openai.yaml says so."""
        folder = machine.home / self.skills
        policy = re.compile(r"^\s*allow_implicit_invocation:\s*false\s*$", re.MULTILINE)
        hidden = lambda entry: (entry / "agents" / "openai.yaml").is_file() and policy.search((entry / "agents" / "openai.yaml").read_text())
        return {entry.name for entry in folder.iterdir() if not (entry / "SKILL.md").is_symlink() and not hidden(entry)} if folder.is_dir() else set()

    def server(self, machine: Machine, name: str) -> Server | None:
        entry = self.toml(machine).get("mcp_servers", {}).get(name)
        if entry is None:
            return None
        return {("headers" if key == "http_headers" else key): value for key, value in entry.items()}

    def setting(self, machine: Machine, key: str) -> Any:
        return self.toml(machine).get(key)

    def write_fragment(self, machine: Machine, layer: str, fragment: str, value: dict[str, Any]) -> None:
        machine.write(f".tackOS/layers/{layer}/{fragment}", "".join(f"{key} = {json.dumps(item)}\n" for key, item in value.items()))

    def add_owner_setting(self, machine: Machine) -> str:
        path = machine.home / self.config
        path.write_text('model = "gpt-5"\n' + path.read_text())
        return 'drift  ~/.codex/config.toml: model "gpt-5"'

    def leave_conversation(self, machine: Machine, session: str, launch: Path, start: datetime, turns: list[Turn], parent: str | None = None) -> None:
        folder = machine.home / ".codex" / "sessions" / f"{start:%Y/%m/%d}"
        folder.mkdir(parents=True, exist_ok=True)
        meta = {"timestamp": utc(start, turns[0][0]), "type": "session_meta",
                "payload": {"id": session, "cwd": str(launch)} | ({"parent_thread_id": parent} if parent else {})}
        context = {"timestamp": utc(start, turns[0][0]), "type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>x</environment_context>"}]}}
        said = lambda minute, owner, text: {"timestamp": utc(start, minute), "type": "response_item", "payload": {
            "type": "message", "role": "user" if owner else "assistant", "content": [{"type": "input_text" if owner else "output_text", "text": text}]}}
        lines = [meta, context, *(said(*turn) for turn in turns)]
        (folder / f"rollout-{start:%Y-%m-%dT%H-%M-%S}-{session}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))

    def ran(self, skill: str, args: str) -> str:
        return f"${skill} {args}"

    def leave_work(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        folder = machine.home / ".codex" / "sessions" / f"{start:%Y/%m/%d}"
        folder.mkdir(parents=True, exist_ok=True)
        item = lambda minute, payload: {"timestamp": utc(start, minute), "type": "response_item", "payload": payload}
        shell = lambda minute, id, command: item(minute, {"type": "function_call", "name": "shell", "call_id": id,
                                                          "arguments": json.dumps({"command": ["bash", "-lc", command]})})
        output = lambda minute, id, code: item(minute, {"type": "function_call_output", "call_id": id,
                                                        "output": json.dumps({"output": "done", "metadata": {"exit_code": code}})})
        patch = f"*** Begin Patch\n*** Update File: {launch / 'src' / 'Main.kt'}\n@@\n-a\n+b\n*** End Patch"
        lines = [
            {"timestamp": utc(start, 0), "type": "session_meta", "payload": {"id": session, "cwd": str(launch)}},
            item(0, {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix it."}]}),
            item(1, {"type": "custom_tool_call", "name": "apply_patch", "call_id": "e", "input": patch}),
            shell(2, "c", 'git commit -q -m "feat: fix it"'), output(2, "c", 0),
            shell(3, "p", "git push"), output(3, "p", 1),
        ]
        (folder / f"rollout-{start:%Y-%m-%dT%H-%M-%S}-{session}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))

    def leave_claim(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        folder = machine.home / ".codex" / "sessions" / f"{start:%Y/%m/%d}"
        folder.mkdir(parents=True, exist_ok=True)
        item = lambda minute, payload: {"timestamp": utc(start, minute), "type": "response_item", "payload": payload}
        said = lambda minute, role, text: item(minute, {"type": "message", "role": role, "content": [
            {"type": "input_text" if role == "user" else "output_text", "text": text}]})
        lines = [
            {"timestamp": utc(start, 0), "type": "session_meta", "payload": {"id": session, "cwd": str(launch)}},
            said(0, "user", "Fix the demo."),
            said(30, "assistant", "Fixed."),
            said(60, "user", "Now the other one, please."),
            item(62, {"type": "function_call", "name": "shell", "call_id": "k", "arguments": json.dumps({"command": ["bash", "-lc", CLAIM_RUN]})}),
            item(62, {"type": "function_call_output", "call_id": "k", "output": json.dumps({"output": "Claimed: other", "metadata": {"exit_code": 0}})}),
            said(63, "assistant", "Starting."),
        ]
        (folder / f"rollout-{start:%Y-%m-%dT%H-%M-%S}-{session}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))



class Antigravity(Driver):
    name = "antigravity"
    skills = ".gemini/config/skills"
    fragment = "agents/antigravity/settings.json"
    old_fragment = None
    config = ".gemini/antigravity-cli/settings.json"

    def rules(self, machine: Machine) -> set[Path]:
        path = machine.home / ".gemini" / "config" / "AGENTS.md"
        sources = re.findall(r"^<!-- tackOS: from (\S+) -->$", path.read_text(), re.MULTILINE) if path.is_file() else []
        return {Path(source.replace("~", str(machine.home), 1)) for source in sources}

    def slash(self, machine: Machine) -> set[str]:
        return set(self.skill_links(machine))

    def model_loads(self, machine: Machine) -> set[str]:
        """Antigravity has no switch: the model may load every skill."""
        folder = machine.home / self.skills
        return {entry.name for entry in folder.iterdir()} if folder.is_dir() else set()

    def server(self, machine: Machine, name: str) -> Server | None:
        entry = read(machine, ".gemini/config/mcp_config.json").get("mcpServers", {}).get(name)
        if entry is None:
            return None
        return {("url" if key == "serverUrl" else key): value for key, value in entry.items()}

    def setting(self, machine: Machine, key: str) -> Any:
        return read(machine, self.config).get(key)

    def add_owner_setting(self, machine: Machine) -> str:
        machine.write_json(self.config, {**read(machine, self.config), "agentMode": "plan"})
        return 'drift  ~/.gemini/antigravity-cli/settings.json: agentMode "plan"'

    def leave_conversation(self, machine: Machine, session: str, launch: Path, start: datetime, turns: list[Turn], parent: str | None = None) -> None:
        def step(index: int, turn: Turn) -> dict[str, Any]:
            minute, owner, text = turn
            content = f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>" if owner else text
            return {"step_index": index, "type": "USER_INPUT" if owner else "PLANNER_RESPONSE", "created_at": utc(start, minute), "content": content}
        store = machine.home / ".gemini" / "antigravity-cli"
        machine.write(f".gemini/antigravity-cli/brain/{session}/.system_generated/logs/transcript.jsonl",
                      "".join(json.dumps(step(index, turn)) + "\n" for index, turn in enumerate(turns)))
        with sqlite3.connect(store / "conversation_summaries.db") as db:
            db.execute("create table if not exists conversation_summaries (conversation_id text, workspace_uris text, parent_conversation_id text, last_modified_time text)")
            db.execute("insert into conversation_summaries values (?, ?, ?, ?)", (session, json.dumps([launch.as_uri()]), parent, utc(start, turns[-1][0])))

    def ran(self, skill: str, args: str) -> str:
        return f"/{skill} {args}"

    def leave_work(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        call = lambda name, **given: {"name": name, "args": {key: json.dumps(value) for key, value in given.items()}}
        steps = [
            {"type": "USER_INPUT", "created_at": utc(start, 0), "content": "<USER_REQUEST>\nFix it.\n</USER_REQUEST>"},
            {"type": "PLANNER_RESPONSE", "created_at": utc(start, 1), "content": "", "tool_calls": [call("write_to_file", TargetFile=str(launch / "src" / "Main.kt"))]},
            {"type": "GENERIC", "created_at": utc(start, 1), "content": "Created file."},
            {"type": "PLANNER_RESPONSE", "created_at": utc(start, 2), "content": "", "tool_calls": [call("run_command", CommandLine='git commit -q -m "feat: fix it"')]},
            {"type": "GENERIC", "created_at": utc(start, 2), "content": "Command exited with code 0.\n"},
            {"type": "PLANNER_RESPONSE", "created_at": utc(start, 3), "content": "", "tool_calls": [call("run_command", CommandLine="git push")]},
            {"type": "GENERIC", "created_at": utc(start, 3), "content": "Command exited with code 1.\nrejected"},
        ]
        machine.write(f".gemini/antigravity-cli/brain/{session}/.system_generated/logs/transcript.jsonl",
                      "".join(json.dumps(dict(step, step_index=index)) + "\n" for index, step in enumerate(steps)))
        with sqlite3.connect(machine.home / ".gemini" / "antigravity-cli" / "conversation_summaries.db") as db:
            db.execute("create table if not exists conversation_summaries (conversation_id text, workspace_uris text, parent_conversation_id text, last_modified_time text)")
            db.execute("insert into conversation_summaries values (?, ?, ?, ?)", (session, json.dumps([launch.as_uri()]), None, utc(start, 3)))

    def leave_claim(self, machine: Machine, session: str, launch: Path, start: datetime) -> None:
        asked = lambda minute, text: {"type": "USER_INPUT", "created_at": utc(start, minute), "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>"}
        said = lambda minute, text, calls: {"type": "PLANNER_RESPONSE", "created_at": utc(start, minute), "content": text, "tool_calls": calls}
        steps = [
            asked(0, "Fix the demo."),
            said(30, "Fixed.", []),
            asked(60, "Now the other one, please."),
            said(62, "", [{"name": "run_command", "args": {"CommandLine": json.dumps(CLAIM_RUN)}}]),
            {"type": "GENERIC", "created_at": utc(start, 62), "content": "Command exited with code 0.\nClaimed: other"},
            said(63, "Starting.", []),
        ]
        machine.write(f".gemini/antigravity-cli/brain/{session}/.system_generated/logs/transcript.jsonl",
                      "".join(json.dumps(dict(step, step_index=index)) + "\n" for index, step in enumerate(steps)))
        with sqlite3.connect(machine.home / ".gemini" / "antigravity-cli" / "conversation_summaries.db") as db:
            db.execute("create table if not exists conversation_summaries (conversation_id text, workspace_uris text, parent_conversation_id text, last_modified_time text)")
            db.execute("insert into conversation_summaries values (?, ?, ?, ?)", (session, json.dumps([launch.as_uri()]), None, utc(start, 63)))



DRIVERS: list[Driver] = [Claude(), Opencode(), Codex(), Antigravity()]


def name_agents(machine: Machine, *names: str) -> None:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("agents: [claude, opencode]", f"agents: [{', '.join(names)}]"))


@pytest.fixture(params=DRIVERS, ids=[driver.name for driver in DRIVERS])
def agent(request: pytest.FixtureRequest) -> Driver:
    return request.param


@pytest.fixture
def wired(machine: Machine, agent: Driver) -> Machine:
    """The sound machine with only this agent in the Loadout, synced."""
    name_agents(machine, agent.name)
    assert machine.run("--apply")[0] == 0
    return machine


def test_a_wired_agent_passes_the_check(wired: Machine) -> None:
    code, lines = wired.run()
    assert (code, lines[-2:]) == (0, ["ok    Wiring", "Check: ok"])


def test_every_skill_in_every_layer_reaches_the_agent(wired: Machine, agent: Driver) -> None:
    tackos, work = wired.life / "layers" / "tackOS", wired.life / "layers" / "work"
    wired.write(".tackOS/layers/work/skills/beta/SKILL.md", skill("beta"))

    assert wired.run("--apply")[0] == 0

    sources = {
        "alpha": tackos / "skills" / "alpha",
        "recap": tackos / "skills" / "recap",
        "ext": work / "external" / "acme" / ".agents" / "skills" / "ext",
        "beta": work / "skills" / "beta",
    }
    text = lambda folder: (folder / "SKILL.md").read_text()
    assert {name: text(folder) for name, folder in agent.skill_links(wired).items()} == {name: text(folder) for name, folder in sources.items()}


def test_every_layers_rules_reach_the_agent_and_leave_with_the_file(wired: Machine, agent: Driver) -> None:
    tackos, work = wired.life / "layers" / "tackOS", wired.life / "layers" / "work"
    assert agent.rules(wired) == {tackos / "AGENTS.md", work / "AGENTS.md"}

    (work / "AGENTS.md").unlink()
    assert wired.run("--apply")[0] == 0

    assert agent.rules(wired) == {tackos / "AGENTS.md"}


def test_every_skill_runs_with_a_slash(wired: Machine, agent: Driver) -> None:
    wired.write(".tackOS/layers/tackOS/skills/check/SKILL.md", skill("check"))
    wired.write(".tackOS/layers/tackOS/skills/go/SKILL.md", skill("go", "disable-model-invocation: true\n"))

    assert wired.run("--apply")[0] == 0

    assert {"alpha", "check", "ext", "go", "recap"} <= agent.slash(wired)


def test_an_owner_only_skill_runs_with_a_slash_but_the_agent_never_loads_it(wired: Machine, agent: Driver, request: pytest.FixtureRequest) -> None:
    if agent.name == "antigravity":
        request.applymarker(pytest.mark.xfail(strict=True, reason="Antigravity has no switch that keeps a skill from the model"))
    wired.write(".tackOS/layers/tackOS/skills/go/SKILL.md", skill("go", "disable-model-invocation: true\n"))
    wired.write(".tackOS/layers/tackOS/skills/both/SKILL.md", skill("both"))

    assert wired.run("--apply")[0] == 0

    assert {"go", "both"} <= agent.slash(wired)
    assert (agent.model_loads(wired) & {"go", "recap", "both", "alpha"}) == {"both", "alpha"}


LOCAL = {"command": "npx", "args": ["@acme/mcp"], "env": {"MODE": "ro"}}
REMOTE = {"url": "https://example.com/mcp", "headers": {"X-Team": "core"}}


def add_servers(machine: Machine) -> None:
    machine.write_json(".tackOS/layers/work/config/mcp.json", {**MCP_FRAGMENT, "local": LOCAL, "remote": REMOTE})
    assert machine.run("--apply")[0] == 0


def test_a_setting_in_a_layers_agent_fragment_reaches_the_agent(wired: Machine, agent: Driver) -> None:
    agent.write_fragment(wired, "work", agent.fragment, {"tackosProbe": "on"})

    assert wired.run("--apply")[0] == 0

    assert agent.setting(wired, "tackosProbe") == "on"


def test_a_fragment_in_the_old_config_folder_still_applies_and_warns(wired: Machine, agent: Driver) -> None:
    if agent.old_fragment is None:
        pytest.skip(f"{agent.name} came after the config/ folder")
    agent.write_fragment(wired, "work", agent.old_fragment, {"tackosProbe": "old"})

    assert wired.run("--apply")[0] == 0
    code, lines = wired.run()

    assert agent.setting(wired, "tackosProbe") == "old"
    assert code == 0
    assert f"warn  Config: ~/.tackOS/layers/work/{agent.old_fragment} is in the old place · fix: move it to {agent.fragment}" in lines


def test_each_mcp_server_reaches_the_agent(wired: Machine, agent: Driver) -> None:
    add_servers(wired)

    assert (agent.server(wired, "local"), agent.server(wired, "remote")) == (LOCAL, REMOTE)

    wired.write_json(".tackOS/layers/work/config/mcp.json", {**MCP_FRAGMENT, "remote": REMOTE})
    assert wired.run("--apply")[0] == 0

    assert (agent.server(wired, "local"), agent.server(wired, "remote")) == (None, REMOTE)


def test_an_agent_dropped_from_the_loadout_is_unwired(wired: Machine, agent: Driver) -> None:
    wired.write(".tackOS/layers/tackOS/skills/go/SKILL.md", skill("go", "disable-model-invocation: true\n"))
    add_servers(wired)
    name_agents(wired, *(driver.name for driver in DRIVERS if driver is not agent))

    assert wired.run("--apply")[0] == 0

    assert (agent.skill_links(wired), agent.rules(wired), agent.server(wired, "local")) == ({}, set(), None)
    assert "go" not in agent.slash(wired)
    assert wired.run("--plan") == (0, ["Plan: nothing to do"])


def test_what_the_owner_adds_to_the_agent_is_drift(wired: Machine, agent: Driver) -> None:
    setting = agent.add_owner_setting(wired)
    (wired.home / agent.skills / "scratch").mkdir()

    code, lines = wired.run("--drift")

    assert code == 0
    assert {setting, f"drift  ~/{agent.skills}/scratch: unmanaged skill"} <= set(lines)


REPORT_OF_ONE_DEMO_SESSION = [
    "default  1 session   0.5h  100%",
    "  demo  0.5h  100%",
    "  0 switches, longest on one Project 0.5h (demo)",
    "Report: 7 days, 1 session, 1 stretch, 0.5h",
]


def test_the_report_counts_the_agents_sessions(wired: Machine, agent: Driver) -> None:
    start = datetime.now().astimezone().replace(hour=9, minute=0, second=0, microsecond=0)
    launch = wired.home / "work" / "demo"
    launch.mkdir(parents=True)
    agent.leave_conversation(wired, "s1", launch, start, [(0, True, "Start."), (10, False, "Ok."), (20, True, "More."), (30, False, "Done.")])

    assert wired.run("--report") == (0, REPORT_OF_ONE_DEMO_SESSION)


# Codex reads one global rules file, so sync writes it whole; these are the promises that file brings with it.

@pytest.fixture
def codex(machine: Machine) -> Machine:
    name_agents(machine, "codex")
    assert machine.run("--apply")[0] == 0
    return machine


def test_codex_has_its_rules_in_loadout_order_under_a_header(codex: Machine) -> None:
    text = (codex.home / ".codex" / "AGENTS.md").read_text()

    assert text.splitlines()[0].startswith("<!-- Written by tackOS sync")
    assert text.index("layers/tackOS/AGENTS.md") < text.index("layers/work/AGENTS.md")
    assert (codex.life / "layers" / "work" / "AGENTS.md").read_text() in text


def test_a_layer_edit_makes_codexs_rules_stale_until_sync(codex: Machine) -> None:
    rules = codex.life / "layers" / "work" / "AGENTS.md"
    rules.write_text(rules.read_text() + "\nA new rule.\n")

    assert "warn  Wiring: stale, run /tackOS-sync (1 gap: ~/.codex/AGENTS.md is out of date with the layers)" in codex.run()[1]
    assert codex.run("--apply")[0] == 0
    assert "A new rule." in (codex.home / ".codex" / "AGENTS.md").read_text()


def test_a_codex_rules_file_the_owner_wrote_is_a_collision(machine: Machine) -> None:
    machine.write(".codex/AGENTS.md", "My own rules.\n")
    name_agents(machine, "codex")

    code, lines = machine.run("--apply")

    assert code == 1
    assert "collision  ~/.codex/AGENTS.md is not written by tackOS · fix: move it aside, then plan again" in lines
    assert (machine.home / ".codex" / "AGENTS.md").read_text() == "My own rules.\n"


def test_codexs_override_file_fails_the_check_because_it_hides_the_layers(codex: Machine) -> None:
    codex.write(".codex/AGENTS.override.md", "Override.\n")

    code, lines = codex.run()

    assert code == 1
    assert "FAIL  Wiring: ~/.codex/AGENTS.override.md hides the layers' rules · fix: move it aside" in lines


def test_codexs_own_keys_survive_sync_and_are_not_drift(codex: Machine) -> None:
    path = codex.home / ".codex" / "config.toml"
    path.write_text('[tui]\nscreen_reader_detection_done = true\n\n[projects."/work/repo"]\ntrust_level = "trusted"\n\n'
                    '[hooks.state."~/.codex/config.toml:session_start:0:0"]\ntrusted_hash = "sha256:abc"\n\n' + path.read_text())
    codex.write(".codex/skills/.system/review/SKILL.md", "---\nname: review\ndescription: x\n---\n")

    assert codex.run("--apply")[0] == 0

    assert tomllib.loads(path.read_text())["projects"] == {"/work/repo": {"trust_level": "trusted"}}
    assert codex.run("--drift") == (0, ["Drift: none"])


def test_files_mode_refreshes_codexs_rules_and_nothing_else(codex: Machine) -> None:
    rules = codex.life / "layers" / "work" / "AGENTS.md"
    rules.write_text(rules.read_text() + "\nA new rule.\n")
    codex.write(".tackOS/layers/work/agents/codex/config.toml", 'model = "gpt-5"\n')

    assert codex.run("--files") == (0, ["file  rewrite ~/.codex/AGENTS.md", "Applied: 1 change"])

    assert "A new rule." in (codex.home / ".codex" / "AGENTS.md").read_text()
    assert Codex().setting(codex, "model") is None


def test_a_layer_edit_makes_a_codex_commands_copy_stale_until_files_mode_refreshes_it(codex: Machine) -> None:
    recap = codex.life / "layers" / "tackOS" / "skills" / "recap" / "SKILL.md"
    recap.write_text(recap.read_text() + "\nA new step.\n")

    assert "warn  Wiring: stale, run /tackOS-sync (1 gap: ~/.tackOS/applied/codex-skills/recap/SKILL.md is out of date with the layers)" in codex.run()[1]
    assert codex.run("--files") == (0, ["file  rewrite ~/.tackOS/applied/codex-skills/recap/SKILL.md", "Applied: 1 change"])
    assert (codex.home / ".codex" / "skills" / "recap" / "SKILL.md").read_text() == recap.read_text()


def test_a_skill_that_stops_being_a_command_is_linked_to_its_layer_again_and_its_copy_goes(codex: Machine) -> None:
    recap = codex.life / "layers" / "tackOS" / "skills" / "recap"
    codex.write(".tackOS/layers/tackOS/skills/recap/SKILL.md", skill("recap"))

    assert codex.run("--apply")[0] == 0

    assert Codex().skill_links(codex)["recap"] == recap
    assert "recap" in Codex().model_loads(codex)
    assert not (codex.life / "applied" / "codex-skills").exists()
    assert codex.run("--plan") == (0, ["Plan: nothing to do"])


# Antigravity reads every global rules file in ~/.gemini, and its own skills folder there, so anything else in them is a rival source.

@pytest.fixture
def antigravity(machine: Machine) -> Machine:
    name_agents(machine, "antigravity")
    assert machine.run("--apply")[0] == 0
    return machine


def test_antigravity_has_its_rules_written_whole_and_refreshed_by_files_mode(antigravity: Machine) -> None:
    path = antigravity.home / ".gemini" / "config" / "AGENTS.md"
    assert path.read_text().splitlines()[0].startswith("<!-- Written by tackOS sync")
    rules = antigravity.life / "layers" / "work" / "AGENTS.md"
    rules.write_text(rules.read_text() + "\nA new rule.\n")

    assert antigravity.run("--files") == (0, ["file  rewrite ~/.gemini/config/AGENTS.md", "Applied: 1 change"])
    assert "A new rule." in path.read_text()


@pytest.mark.parametrize("rival", [".gemini/GEMINI.md", ".gemini/AGENTS.md", ".gemini/config/GEMINI.md", ".gemini/skills/old/SKILL.md"])
def test_a_rival_source_in_gemini_fails_the_check(antigravity: Machine, rival: str) -> None:
    antigravity.write(rival, "Left over.\n")

    code, lines = antigravity.run()

    assert code == 1
    assert any(line.startswith(f"FAIL  Wiring: ~/{rival.rsplit('/', 2)[0] if rival.endswith('SKILL.md') else rival}") for line in lines), lines


def test_antigravitys_trusted_workspaces_are_not_drift(antigravity: Machine) -> None:
    antigravity.write_json(".gemini/antigravity-cli/settings.json", {**read(antigravity, ".gemini/antigravity-cli/settings.json"), "trustedWorkspaces": ["/work/repo"]})

    assert antigravity.run("--drift") == (0, ["Drift: none"])


def test_a_layers_antigravity_hooks_are_merged_into_hooks_json(antigravity: Machine) -> None:
    hooks = {"greeting": {"SessionStart": [{"type": "command", "command": "echo hi"}]}}
    antigravity.write_json(".tackOS/layers/work/agents/antigravity/hooks.json", hooks)

    assert antigravity.run("--apply")[0] == 0

    assert read(antigravity, ".gemini/config/hooks.json") == hooks


def test_the_report_counts_a_conversation_from_the_antigravity_app_too(antigravity: Machine) -> None:
    start = datetime.now().astimezone().replace(hour=9, minute=0, second=0, microsecond=0)
    launch = antigravity.home / "work" / "demo"
    launch.mkdir(parents=True)
    Antigravity().leave_conversation(antigravity, "s1", launch, start, [(0, True, "Start."), (10, False, "Ok."), (20, True, "More."), (30, False, "Done.")])
    (antigravity.home / ".gemini" / "antigravity-cli" / "brain").rename(antigravity.home / ".gemini" / "antigravity" / "brain") \
        if (antigravity.home / ".gemini" / "antigravity").mkdir(parents=True, exist_ok=True) is None else None

    assert antigravity.run("--report") == (0, [
        "default  1 session   0.5h  100%",
        "  unmatched  0.5h  100%",
        "  0 switches, longest on one Project 0.5h (unmatched)",
        "Report: 7 days, 1 session, 1 stretch, 0.5h",
    ])


def test_an_empty_config_file_that_antigravity_made_reads_as_empty(machine: Machine) -> None:
    machine.write(".gemini/config/mcp_config.json", "")
    name_agents(machine, "antigravity")

    assert machine.run("--apply")[0] == 0
    assert machine.run()[1][-1] == "Check: ok"


def leave_demo_and_other(machine: Machine) -> Path:
    machine.write(".tackOS/loadouts/default/loadout.md", LOADOUT.replace("projects:\n", "projects:\n  - folder: other\n"))
    machine.write(".tackOS/projects/other/project.md", "---\nproject: other\ndirs:\n  - ~/elsewhere\n---\n")
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    return launch


CLAIMED = [(0, True, "Fix the demo."), (30, False, "Fixed."), (60, True, "Now the other one, please."), (63, False, "tackOS: working on other\nStarting.")]
START = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


def test_stretches_cut_each_agents_session_at_a_claim(machine: Machine, agent: Driver) -> None:
    agent.leave_conversation(machine, "s1", leave_demo_and_other(machine), START, CLAIMED)

    assert machine.run("--stretches", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, [
        f"{agent.name}:s1  default  demo  2026-10-01T12:00  2026-10-01T12:30  ~/work/demo/api",
        f"{agent.name}:s1  default  other  2026-10-01T13:00  2026-10-01T13:03  ~/work/demo/api",
        "Stretches: 2",
    ])


def test_stretches_cut_each_agents_session_where_it_runs_the_claim_command(machine: Machine, agent: Driver) -> None:
    agent.leave_claim(machine, "s1", leave_demo_and_other(machine), START)

    assert machine.run("--stretches", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, [
        f"{agent.name}:s1  default  demo  2026-10-01T12:00  2026-10-01T12:30  ~/work/demo/api",
        f"{agent.name}:s1  default  other  2026-10-01T13:00  2026-10-01T13:03  ~/work/demo/api",
        "Stretches: 2",
    ])


def test_stretches_leave_out_a_sub_agents_session(machine: Machine, agent: Driver) -> None:
    agent.leave_conversation(machine, "child", leave_demo_and_other(machine), START, CLAIMED, parent="s1")

    assert machine.run("--stretches", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, ["Stretches: 0"])


def test_extract_leaves_out_a_recap_run_up_to_the_owners_next_message(machine: Machine, agent: Driver) -> None:
    turns = [(0, True, "Fix the demo."), (1, True, agent.ran("tackOS-recap", "")), (2, False, "# Recap of every Project"), (3, True, "Pick 1.")]
    agent.leave_conversation(machine, "s1", leave_demo_and_other(machine), START, turns)

    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:-1] == [
        "12:00 owner: Fix the demo.",
        "12:03 owner: Pick 1.",
    ]


def test_extract_shows_a_skill_the_owner_ran_by_its_name(machine: Machine, agent: Driver) -> None:
    agent.leave_conversation(machine, "s1", leave_demo_and_other(machine), START, [(0, True, agent.ran("cp", "the fix")), (1, False, "Pushed.")])

    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:-1] == [
        "12:00 owner: /cp the fix",
        "12:01 agent: Pushed.",
    ]


def test_extract_reads_each_agents_edits_commits_and_pushes(machine: Machine, agent: Driver) -> None:
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    agent.leave_work(machine, "w1", launch, START)

    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"}) == (0, [
        "## 2026-10-01",
        f"{agent.name}:w1  ~/work/demo/api{agent.branch}",
        "12:00 owner: Fix it.",
        "12:01 edit: ~/work/demo/api/src/Main.kt",
        "12:02 commit ok: feat: fix it",
        "12:03 push failed",
        "Extract: demo, 1 day, 1 stretch",
    ])


def test_extract_reads_the_agents_side_that_older_opencode_kept_in_the_message(machine: Machine) -> None:
    launch = machine.home / "work" / "demo" / "api"
    launch.mkdir(parents=True)
    Opencode().leave_messages(machine, "s1", launch, START, [
        (0, "user", {"text": "Fix the demo."}),
        (1, "assistant", {"content": [{"type": "text", "text": "Fixed."}]}),
    ], inline=True)

    assert machine.run("--extract", "demo", "2026-09-30T00:00:00Z", env={"TZ": "UTC"})[1][2:-1] == [
        "12:00 owner: Fix the demo.",
        "12:01 agent: Fixed.",
    ]
