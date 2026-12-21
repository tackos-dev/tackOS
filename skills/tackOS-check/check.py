#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "tomli-w>=1"]
# ///
from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import cache, reduce
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import unquote, urlparse

import tomli_w
import yaml

HOME = Path.home()
LIFE = HOME / ".tackOS"
LAYERS = LIFE / "layers"
PROJECTS = LIFE / "projects"
LOADOUTS = LIFE / "loadouts"
SYNC = "/tackOS-sync"
TOKEN = "the token, per sync's Credentials section"
FRONT = re.compile(r"\A---\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
FENCE = re.compile(r"^[ \t]*(```|~~~)[^\n]*\n.*?^[ \t]*\1", re.DOTALL | re.MULTILINE)
INLINE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\[[^\]]*\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)")
TICKED = re.compile(r"`(\.\.?/[^`\s]+\.md)`")
NOT_RELATIVE = re.compile(r"^([a-z][a-z0-9+.-]*:|#|/|~)", re.IGNORECASE)
SKIPPED_DIRS = ("evals", "node_modules")
MISSING = object()


@dataclass(frozen=True)
class Finding:
    level: str
    detail: str
    fix: str = ""


def fail(detail: str, fix: str = "") -> Finding:
    return Finding("fail", detail, fix)


def warn(detail: str, fix: str = "") -> Finding:
    return Finding("warn", detail, fix)


def stale(detail: str) -> Finding:
    return Finding("stale", detail)


@dataclass(frozen=True)
class EntryKind:
    """What differs between a layer entry and a Project entry in a Loadout."""
    noun: str
    key: str
    prefix: str
    root: Path
    flags: frozenset[str]
    pinnable: bool
    folder_fix: str


LAYER = EntryKind("layer", "layers", "tackOS-layer-", LAYERS, frozenset({"read-only"}), True,
                  "make the folder, since sync never makes a Local Layer")
PROJECT = EntryKind("Project", "projects", "tackOS-project-", PROJECTS, frozenset(), False,
                    "make the folder with a project.md, since sync never makes a folder Project")


@dataclass(frozen=True)
class Entry:
    """One layer or Project a Loadout lists: a git repo (source is its url) or a folder (source is "folder")."""
    kind: EntryKind
    name: str
    is_git: bool
    source: str
    ref: str = ""
    read_only_flag: bool = False

    @property
    def path(self) -> Path:
        return self.kind.root / self.name

    @property
    def read_only(self) -> bool:
        return self.read_only_flag or is_pinned(self.ref)

    @property
    def missing_fix(self) -> str:
        """Sync clones a git entry but never makes a folder one, so the owner makes it."""
        return SYNC if self.is_git else self.kind.folder_fix


@dataclass(frozen=True)
class Loadout:
    author: str
    machine: str
    layers: tuple[Entry, ...]
    projects: tuple[Entry, ...]
    agents: tuple[str, ...]


@dataclass(frozen=True)
class Skill:
    name: str
    path: Path
    external: bool
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def on_slash_menu(self) -> bool:
        """The owner can run every skill by name, unless it sets user-invocable: false, as in Claude Code."""
        return str(self.meta.get("user-invocable", "")).lower() != "false"

    @property
    def owner_only(self) -> bool:
        """A Command: only the owner runs it, by name, and the agent never loads it on its own."""
        return str(self.meta.get("disable-model-invocation", "")).lower() == "true"


@dataclass(frozen=True)
class ExternalSkillset:
    path: Path
    lock: dict[str, Any] | None
    lock_error: str

    @property
    def installed(self) -> Path:
        return self.path / ".agents" / "skills"


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    repos: frozenset[str]
    dirs: tuple[str, ...]


def tilde(path: Path | str) -> str:
    text = str(path)
    return "~" + text[len(str(HOME)):] if text == str(HOME) or text.startswith(str(HOME) + os.sep) else text


def run(args: list[str], cwd: Path | None = None, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args, cwd=cwd, check=False, capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        return subprocess.CompletedProcess(args, 1, "", str(error))


def git(repo: Path | str, *args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return run(["git", "-C", str(repo), *args], timeout=timeout)


def plural(n: int, noun: str, nouns: str | None = None) -> str:
    return f"{n} {noun if n == 1 else nouns or noun + 's'}"


def parallel(function: Callable[[Any], Any], items: Iterable[Any]) -> list[Any]:
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(function, items))


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def same(left: Any, right: Any) -> bool:
    return canonical(left) == canonical(right)


def short(value: Any, limit: int = 60) -> str:
    text = value if isinstance(value, str) else canonical(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def frontmatter(path: Path) -> tuple[dict[str, Any] | None, str]:
    return frontmatter_of(path.read_text(encoding="utf-8"))


def frontmatter_of(text: str) -> tuple[dict[str, Any] | None, str]:
    match = FRONT.match(text)
    if not match:
        return None, "no frontmatter"
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as error:
        return None, f"frontmatter is not valid YAML ({str(error).splitlines()[0]})"
    return (data, "") if isinstance(data, dict) else (None, "frontmatter is not a mapping")


def lenient_frontmatter(path: Path) -> dict[str, Any]:
    data, _ = frontmatter(path)
    if data is not None:
        return data
    match = FRONT.match(path.read_text(encoding="utf-8"))
    pairs = re.findall(r"^([\w-]+):[ \t]*(.*)$", match.group(1), re.MULTILINE) if match else []
    return {key: value.strip().strip("\"'") for key, value in pairs}


def read_toml(path: Path) -> tuple[Any, str]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")), ""
    except FileNotFoundError:
        return MISSING, ""
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        return MISSING, f"{tilde(path)} does not parse ({error})"


def read_document(path: Path) -> tuple[Any, str]:
    """A config file or fragment, in the format its extension names."""
    return read_toml(path) if path.suffix == ".toml" else read_json(path)


def read_json(path: Path) -> tuple[Any, str]:
    """An empty file reads as an empty document: Antigravity creates its MCP config that way."""
    try:
        text = path.read_text(encoding="utf-8")
        return (json.loads(text) if text.strip() else {}), ""
    except FileNotFoundError:
        return MISSING, ""
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        return MISSING, f"{tilde(path)} does not parse ({error})"


def repo_name(url: str) -> str:
    return url.rstrip("/").split("/")[-1].removesuffix(".git")


def normalise_repo(url: str) -> str:
    text = re.sub(r"^[a-z]+://", "", url.strip().lower())
    text = re.sub(r"^[^@/]+@", "", text)
    text = re.sub(r"^([^/:]+):(?!\d)", r"\1/", text)
    return text.rstrip("/").removesuffix(".git")


def parse_entry(kind: EntryKind, entry: Any) -> Entry | None:
    """{url: <repo>} or {folder: <name>}, plus an optional ref and the kind's flags; None when it is not that shape."""
    if not isinstance(entry, dict):
        return None
    sources = [key for key in ("url", "folder") if key in entry]
    extra = set(entry) - set(sources) - {"ref"}
    if len(sources) != 1 or not isinstance(entry[sources[0]], str) or not extra <= kind.flags:
        return None
    if not all(isinstance(entry[flag], bool) for flag in extra) or not isinstance(entry.get("ref", ""), str):
        return None
    is_git = "url" in entry
    name = repo_name(entry["url"]).removeprefix(kind.prefix) if is_git else entry["folder"]
    return Entry(kind, name, is_git, entry.get("url", "folder"), entry.get("ref", ""), entry.get("read-only", False))


SHA = re.compile(r"[0-9a-f]{7,40}")


def is_pinned(ref: str) -> bool:
    """A tag or a commit cannot be pushed to, so an entry pinned to one is read-only without a flag."""
    return ref.startswith("refs/tags/") or bool(SHA.fullmatch(ref))


def ref_problems(kind: EntryKind, entry: dict[str, Any]) -> list[tuple[str, str]]:
    """What is wrong with an entry's ref: a folder has no history, a ref is written in full, and a pinned entry needs no flag."""
    if "ref" not in entry:
        return []
    ref = entry["ref"]
    if "folder" in entry:
        return [(f"folder {entry['folder']} cannot have a ref, since it has no git history", "remove the ref line")]
    pinned = is_pinned(ref)
    if not (pinned or ref.startswith("refs/heads/")):
        return [(f"{entry['url']} ref {ref} is not refs/tags/<name>, refs/heads/<name> or a commit SHA",
                 f"write refs/tags/{ref} or refs/heads/{ref}")]
    if pinned and not kind.pinnable:
        return [(f"{kind.noun} {entry['url']} cannot be pinned, since Harvest pushes to it", "remove the ref, or use refs/heads/<branch>")]
    if pinned and "read-only" in entry:
        return [(f"{entry['url']} is read-only through its tag or SHA ref", "remove the read-only line")]
    return []


def long_form(entry: Any) -> Any:
    """A bare URL read as its url entry, so that it fails once, as a bare URL, and nowhere else."""
    return {"url": entry} if isinstance(entry, str) else entry


def loadout_names() -> list[str]:
    return sorted(file.parent.name for file in LOADOUTS.glob("*/loadout.md")) if LOADOUTS.is_dir() else []


def active_name() -> str:
    """The Active Loadout's name, or "" when no Loadout is active. With no active file, a machine's only Loadout is active."""
    path = LOADOUTS / "active"
    named = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    loadouts = loadout_names()
    return named or (loadouts[0] if len(loadouts) == 1 else "")


def read_author() -> tuple[str, list[Finding]]:
    path = LIFE / "author"
    author = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    return author, [] if author else [fail("~/.tackOS/author is missing or empty", "write the Day Entry author's name in it")]


@dataclass(frozen=True)
class LoadoutFile:
    name: str
    shown: str
    parent: str | None
    layers: tuple[Entry, ...]
    projects: tuple[Entry, ...]
    agents: tuple[str, ...]
    recap_days: int | None = None


@cache
def read_loadout_file(name: str) -> tuple[LoadoutFile | None, list[Finding]]:
    """One Loadout's own file, parsed once per run, and what is wrong with it. A root lists tackOS first; a child never
    lists it. A file with problems still comes back with the entries that parse, for the machine-wide views (credentials,
    the Project pool), which must not stop at a sibling Loadout that the check reports elsewhere."""
    path = LOADOUTS / name / "loadout.md"
    shown = tilde(path)
    if not path.is_file():
        return None, [fail(f"{shown} is missing", SYNC)]
    data, error = frontmatter(path)
    if data is None:
        return None, [fail(f"{shown}: {error}", "fix the file")]
    parent = data.get("extends")
    is_root = parent is None
    layers, projects = data.get("layers", None if is_root else []), data.get("projects", [])
    agents = data.get("agents", list(DEFAULT_AGENTS) if is_root else [])
    recap_days = data.get("recap-days")
    sound_recap_days = recap_days is None or (isinstance(recap_days, int) and not isinstance(recap_days, bool) and recap_days >= 1)
    edit = "fix the file"
    bare = [entry for entries in (layers, projects) if isinstance(entries, list) for entry in entries if isinstance(entry, str)]
    layers = [long_form(entry) for entry in layers] if isinstance(layers, list) else layers
    projects = [long_form(entry) for entry in projects] if isinstance(projects, list) else projects
    parsed = {kind: [found for entry in (entries if isinstance(entries, list) else []) if (found := parse_entry(kind, entry))]
              for kind, entries in ((LAYER, layers), (PROJECT, projects))}
    sound_layers = isinstance(layers, list) and len(parsed[LAYER]) == len(layers)
    names = [(entry.name, entry.is_git) for entry in parsed[LAYER]] if sound_layers else []
    problems = [
        *([("machine is taken from the machine", "remove the machine line")] if "machine" in data else []),
        *([("author is taken from ~/.tackOS/author", "remove the author line")] if "author" in data else []),
        *([] if is_root or (isinstance(parent, str) and parent) else [("extends must name a Loadout", edit)]),
        *((f"{url} is a bare URL", f"write it as url: {url}") for url in bare),
        *([] if not is_root or (sound_layers and names and names[0] == ("tackOS", True))
          else [("layers must be a list of url or folder entries, starting with the tackOS url", edit)]),
        *([] if is_root or (sound_layers and ("tackOS", True) not in names)
          else [("layers must be a list of url or folder entries, without tackOS, which the root lists", edit)]),
        *([] if isinstance(projects, list) and len(parsed[PROJECT]) == len(projects)
          else [("projects must be a list of url or folder entries", edit)]),
        *(problem for kind, entries in ((LAYER, layers), (PROJECT, projects)) if isinstance(entries, list)
          for entry in entries if isinstance(entry, dict) for problem in ref_problems(kind, entry)),
        *([] if isinstance(agents, list) and (agents or not is_root) and set(agents) <= set(AGENT_NAMES)
          else [(f"agents may name only {', '.join(AGENT_NAMES[:-1])} and {AGENT_NAMES[-1]}", edit)]),
        *([] if sound_recap_days else [("recap-days must be a whole number of days, 1 or more", edit)]),
    ]
    found = [fail(f"{shown}: {problem}", fix) for problem, fix in problems]
    return LoadoutFile(name, shown, parent if isinstance(parent, str) else None,
                       tuple(parsed[LAYER]), tuple(parsed[PROJECT]), tuple(agents) if isinstance(agents, list) else (),
                       recap_days if sound_recap_days else None), found


def read_chain(name: str) -> tuple[list[LoadoutFile], list[Finding]]:
    """A Loadout and its ancestors, root first."""
    chain: list[LoadoutFile] = []
    current: str | None = name
    while current is not None:
        if current in [file.name for file in chain]:
            return [], [fail(f"Loadout {name} extends itself through {current}", "fix the extends lines")]
        file, problems = read_loadout_file(current)
        if file is None or problems:
            return [], problems
        chain.append(file)
        current = file.parent
    return list(reversed(chain)), []


def read_loadout() -> tuple[Loadout | None, list[Finding]]:
    active = active_name()
    if not active:
        return None, [fail("several Loadouts and none active", "run /tackOS-switch <name>")]
    chain, chain_problems = read_chain(active)
    author, author_problems = read_author()
    if chain_problems or author_problems:
        return None, [*author_problems, *chain_problems]
    layers = [entry for file in chain for entry in file.layers]
    projects = [entry for file in chain for entry in file.projects]
    twice = [
        fail(f"{kind} {name} is listed more than once", "list it only where it is first needed")
        for kind, names in (("layer", [entry.name for entry in layers]), ("Project", [entry.name for entry in projects]))
        for name, count in Counter(names).items() if count > 1
    ]
    if twice:
        return None, twice
    agents = tuple(agent for agent in AGENT_NAMES if any(agent in file.agents for file in chain))
    loadout = Loadout(
        author=author,
        machine=machine_name(),
        layers=tuple(layers),
        projects=tuple(projects),
        agents=agents,
    )
    missing = [entry for entry in (*loadout.layers, *loadout.projects) if not entry.path.is_dir()]
    nameless = [] if loadout.machine else [fail("this machine has no name", "set one, per sync's Machine name section")]
    pinned = [entry for entry in (*loadout.layers, *loadout.projects) if entry.ref and entry.path.is_dir()]
    checkouts = [finding for findings in parallel(lambda entry: checkout_findings(entry.path, entry.ref), pinned) for finding in findings]
    return loadout, [*nameless, *(fail(f"{tilde(entry.path)} is missing", entry.missing_fix) for entry in missing), *checkouts]


def checkout_findings(path: Path, ref: str) -> list[Finding]:
    """A clone is at its entry's ref: HEAD at the tag's or SHA's commit, or on the branch."""
    if ref.startswith("refs/heads/"):
        at_ref = git(path, "symbolic-ref", "-q", "HEAD").stdout.strip() == ref
    else:
        wanted = git(path, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}").stdout.strip()
        if not wanted:
            return [fail(f"{tilde(path)} does not have {ref}", SYNC)]
        at_ref = git(path, "rev-parse", "HEAD").stdout.strip() == wanted
    return ([] if at_ref else [fail(f"{tilde(path)} is not checked out at {ref}", SYNC)]) + behind_latest(path, ref)


def behind_latest(path: Path, ref: str) -> list[Finding]:
    """A pin is kept by hand, so the check says when the remote has a newer version tag."""
    if not ref.startswith("refs/tags/"):
        return []
    lines = git(path, "ls-remote", "--tags", "--refs", "--sort=-v:refname", "origin", "v*").stdout.splitlines()
    newest = next((line.partition("\t")[2].removeprefix("refs/tags/") for line in lines), None)
    pinned = ref.removeprefix("refs/tags/")
    if newest is None or newest == pinned or not pinned.startswith("v"):
        return []
    return [warn(f"{tilde(path)} {ref} is behind {newest}", "/tackOS-upgrade")]


def machine_name() -> str:
    """The name Day Entries carry, per sync's Machine name section."""
    asked = (["scutil", "--get", "LocalHostName"], ["hostname", "-s"])
    return next((name for name in (run(args).stdout.strip() for args in asked) if name), "")


def tackos_repos() -> list[Path]:
    roots = [LAYERS, PROJECTS]
    return sorted(child for root in roots if root.is_dir() for child in root.iterdir() if (child / ".git").exists())


def parent_of(name: str) -> str | None:
    file = read_loadout_file(name)[0]
    return file.parent if file else None


def credentials_file(name: str, seen: tuple[str, ...] = ()) -> str:
    """A Loadout's own credentials, else its parent's. A root Loadout always has its own."""
    own = LOADOUTS / name / "credentials"
    parent = parent_of(name)
    if own.is_file() or parent is None or parent in seen:
        return tilde(own)
    return credentials_file(parent, (*seen, name))


def listed_repos(name: str) -> list[Path]:
    """The git repos a Loadout lists itself, not through its parent."""
    file = read_loadout_file(name)[0]
    return [entry.path for entry in (*file.layers, *file.projects) if entry.is_git] if file else []


def repo_credential_files() -> dict[Path, dict[str, str]]:
    """For each pool repo, each Loadout that lists it and the credentials file that Loadout uses."""
    names = loadout_names()
    listing: dict[Path, dict[str, str]] = {}
    for name in names:
        for repo in listed_repos(name):
            listing.setdefault(repo, {})[name] = credentials_file(name)
    return listing


def active_chain_names() -> set[str]:
    active = active_name()
    return {file.name for file in read_chain(active)[0]} if active else set()


def helper_for(repo: Path, listing: dict[Path, dict[str, str]], active: set[str]) -> str | None:
    """A repo several Loadouts list uses the Active Loadout's chain's file, else the first listing Loadout's, by name.
    Switching re-runs sync, so each Loadout's token is used, and proved, while it is active."""
    by = listing.get(repo, {})
    ordered = sorted(by, key=lambda name: (name not in active, name))
    return f"store --file {by[ordered[0]]}" if ordered else None


def repo_credentials(repo: Path, listing: dict[Path, dict[str, str]], active: set[str]) -> list[Finding]:
    origin = git(repo, "config", "--get", "remote.origin.url").stdout.strip()
    helpers = git(repo, "config", "--local", "--get-all", "credential.helper").stdout.splitlines()
    reachable = git(repo, "ls-remote", "origin", "HEAD").returncode == 0
    helper = helper_for(repo, listing, active)
    return [
        *([] if origin.startswith("https://") else [fail(f"{tilde(repo)}: origin is not https ({origin or 'none'})", SYNC)]),
        *([] if helper is None or helpers == ["", helper] else [fail(f"{tilde(repo)}: credential helper is not set", SYNC)]),
        *([] if reachable else [fail(f"{tilde(repo)}: cannot reach origin", TOKEN)]),
    ]


def private_file(path: Path) -> list[Finding]:
    mode = path.stat().st_mode & 0o777
    return [] if mode == 0o600 else [fail(f"{tilde(path)} has mode {mode:o}", f"chmod 600 {tilde(path)}")]


def credential_findings() -> list[Finding]:
    names = loadout_names()
    missing = [fail(f"{tilde(LOADOUTS / name / 'credentials')} is missing", TOKEN)
               for name in names if parent_of(name) is None and not (LOADOUTS / name / "credentials").is_file()]
    own = missing + [finding for file in sorted(LOADOUTS.glob("*/credentials")) for finding in private_file(file)]
    listing, active = repo_credential_files(), active_chain_names()
    return own + [finding for findings in parallel(lambda repo: repo_credentials(repo, listing, active), tackos_repos()) for finding in findings]


def refs() -> int:
    """Each git repo of the Active Loadout and the ref sync checks out in it, or default for its default branch.
    Repos only other Loadouts list keep their checkout until a switch makes theirs active."""
    loadout, _ = read_loadout()
    entries = [*loadout.layers, *loadout.projects] if loadout else []
    for entry in sorted((entry for entry in entries if entry.is_git), key=lambda entry: entry.path):
        print(f"{tilde(entry.path)} {entry.ref or 'default'}")
    return 0 if loadout else 1


def helpers() -> int:
    """Each pool repo and the helper sync sets on it: the credentials of the Loadout that lists it."""
    listing, active = repo_credential_files(), active_chain_names()
    for repo, helper in ((repo, helper_for(repo, listing, active)) for repo in tackos_repos()):
        if helper:
            print(f"{tilde(repo)} {helper}")
    return 0


def walk_dirs(root: Path) -> Iterable[Path]:
    for current, dirs, _ in os.walk(root):
        dirs[:] = sorted(name for name in dirs if not name.startswith(".") and name not in SKIPPED_DIRS)
        yield Path(current)


def find_skillsets(loadout: Loadout) -> list[ExternalSkillset]:
    def load(skillset_dir: Path) -> ExternalSkillset:
        lock, error = read_json(skillset_dir / "skills-lock.json")
        return ExternalSkillset(skillset_dir, None if lock is MISSING else lock, error)

    return [
        load(skillset_dir)
        for layer in loadout.layers
        for folder in walk_dirs(layer.path) if folder.name == "external"
        for skillset_dir in sorted(folder.iterdir()) if (skillset_dir / "skills-lock.json").is_file()
    ]


def find_skills(loadout: Loadout, skillsets: list[ExternalSkillset]) -> list[Skill]:
    personal = [
        Skill(file.parent.name, file.parent, False, lenient_frontmatter(file))
        for layer in loadout.layers
        for folder in walk_dirs(layer.path) if folder.name == "skills"
        for file in sorted(folder.glob("*/SKILL.md"))
    ]
    external = [
        Skill(file.parent.name, file.parent, True, lenient_frontmatter(file))
        for skillset in skillsets
        for file in sorted(skillset.installed.glob("*/SKILL.md"))
    ]
    return personal + external


def lock_entries(skillset: ExternalSkillset) -> dict[str, Any]:
    skills = (skillset.lock or {}).get("skills", {})
    return skills if isinstance(skills, dict) else {}


def publishes_tags(source: str) -> bool:
    return bool(run(["git", "ls-remote", "--tags", f"https://github.com/{source}"]).stdout.strip())


def external_findings(skillsets: list[ExternalSkillset]) -> list[Finding]:
    unpinned = {
        (skillset.path, name): entry.get("source", "")
        for skillset in skillsets
        for name, entry in lock_entries(skillset).items() if not entry.get("ref")
    }
    sources = sorted(set(unpinned.values()))
    tagged = dict(zip(sources, parallel(publishes_tags, sources)))
    return [
        *(fail(error, "fix the lock file") for error in (s.lock_error for s in skillsets) if error),
        *(
            fail(f"{tilde(s.path)}: {name} is not installed", SYNC)
            for s in skillsets for name in lock_entries(s) if not (s.installed / name).is_dir()
        ),
        *(
            fail(f"{tilde(path)}: {name} has no ref, but {source} publishes tags", "pin it to a tag in the lock")
            for (path, name), source in unpinned.items() if tagged.get(source)
        ),
    ]


def pointers(text: str) -> set[str]:
    prose = FENCE.sub("", text)
    links = {target.split("#")[0] for target in LINK.findall(INLINE.sub("", prose)) if not NOT_RELATIVE.match(target)}
    return {target for target in links if target} | set(TICKED.findall(prose))


def personal_skill_findings(skill: Skill) -> list[Finding]:
    file = skill.path / "SKILL.md"
    data, error = frontmatter(file)
    if data is None:
        hint = "quote any value that holds ': '" if "mapping values" in error else "fix the frontmatter"
        return [fail(f"{tilde(file)}: {error}", hint)]
    text = file.read_text(encoding="utf-8")
    return [
        *([] if data.get("name") == skill.name else [fail(f"{tilde(file)}: name is not {skill.name}", "fix the name")]),
        *([] if data.get("description") else [fail(f"{tilde(file)}: no description", "add one")]),
        *(
            fail(f"{tilde(file)}: pointer {target} does not exist", "fix the pointer")
            for target in sorted(pointers(text)) if not (skill.path / target).exists()
        ),
    ]


def skill_findings(skills: list[Skill], skillsets: list[ExternalSkillset]) -> list[Finding]:
    uninstalled = [
        Skill(name, s.path / name, True) for s in skillsets if not s.installed.is_dir() for name in lock_entries(s)
    ]
    everything = skills + uninstalled
    counts = Counter(skill.name for skill in everything)
    return [
        *(finding for skill in skills if not skill.external for finding in personal_skill_findings(skill)),
        *(
            fail(f"skill name {name} is used by {', '.join(tilde(s.path) for s in everything if s.name == name)}",
                 "rename one")
            for name, count in sorted(counts.items()) if count > 1
        ),
    ]


def mcp_findings(loadout: Loadout) -> list[Finding]:
    def check(layer: Entry) -> list[Finding]:
        path = layer.path / MCP_FRAGMENT
        data, error = read_json(path)
        if error:
            return [fail(error, "fix the file")]
        if data is MISSING:
            return []
        if not isinstance(data, dict):
            return [fail(f"{tilde(path)} is not an object", "fix the file")]
        return [
            fail(f"{tilde(path)}: {name} needs exactly one of command or url", "fix the entry")
            for name, entry in data.items()
            if not isinstance(entry, dict) or ("command" in entry) == ("url" in entry)
        ]

    return [finding for layer in loadout.layers for finding in check(layer)]


def projects_any_loadout_lists() -> set[str]:
    """The Project pool is shared: a Project listed by any Loadout belongs, even when that Loadout is not active."""
    return {entry.name for name in loadout_names() for file in [read_loadout_file(name)[0]] if file for entry in file.projects}


def project_from(folder: Path, data: dict[str, Any]) -> Project:
    return Project(folder.name, folder, frozenset(normalise_repo(str(r)) for r in data.get("repos") or []), tuple(str(d) for d in data.get("dirs") or []))


DAY_ENTRY_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})--(.+?)--(.+)")
DAY_ENTRY_FIELDS = ("title", "type", "project", "date", "author", "machine", "agents", "repos", "sessions")
OPEN_THREADS = re.compile(r"^## Open threads[ \t]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
THREAD = re.compile(r"^- (.+?)(?: \(since (\d{4}-\d{2}-\d{2})\))?[ \t]*$", re.MULTILINE)


@dataclass(frozen=True)
class DayEntry:
    """One author and machine's Day Entry for one day of a Project, at the path its Project, day, author and machine give."""
    project: Path
    day: date
    author: str
    machine: str

    @property
    def path(self) -> Path:
        return self.project / "activity" / f"{self.day:%Y}" / f"{self.day:%Y-%m-%d}--{self.author}--{self.machine}.md"

    @staticmethod
    def of(path: Path) -> DayEntry | None:
        named = DAY_ENTRY_NAME.fullmatch(path.stem)
        try:
            return DayEntry(path.parents[2], date.fromisoformat(named.group(1)), named.group(2), named.group(3)) if named else None
        except ValueError:
            return None

    def open_threads(self) -> list[tuple[date, str]]:
        """The Project's open threads as this entry left them, each with its since date, else the entry's own."""
        section = OPEN_THREADS.search(frontmatter_body(self.path.read_text(encoding="utf-8")))
        return [(date.fromisoformat(since) if since else self.day, text.strip())
                for text, since in THREAD.findall(section.group(1) if section else "")]


def frontmatter_body(text: str) -> str:
    match = FRONT.match(text)
    return text[match.end():] if match else text


def day_entries(project: Path, author: str = "*", machine: str = "*") -> list[DayEntry]:
    """A Project's Day Entries, oldest first; an author and machine narrow them to that writer's."""
    found = (DayEntry.of(path) for path in project.glob(f"activity/*/*--{author}--{machine}.md"))
    return sorted((entry for entry in found if entry), key=lambda entry: (entry.day, entry.author, entry.machine))


def day_entry_findings(project: Path) -> list[Finding]:
    """Each Day Entry's frontmatter has every field, and its project, date, author and machine match its path."""
    def problems(entry: DayEntry) -> list[str]:
        data, error = frontmatter(entry.path)
        if data is None:
            return [error]
        named = {"project": project.name, "date": str(entry.day), "author": entry.author, "machine": entry.machine}
        return [
            *(f"{field} does not match its path" for field, value in named.items() if field in data and str(data[field]) != value),
            *([] if data.get("type", "activity") == "activity" else ["type must be activity"]),
            *(f"no {field}" for field in DAY_ENTRY_FIELDS if field not in data),
        ]
    return [fail(f"{tilde(entry.path)}: {problem}", "fix the frontmatter") for entry in day_entries(project) for problem in problems(entry)]


def read_projects(loadout: Loadout) -> tuple[list[Project], list[Finding]]:
    root = PROJECTS
    folders = sorted(child for child in root.iterdir() if child.is_dir() and not child.name.startswith(".")) if root.is_dir() else []
    listed = {ref.path for ref in loadout.projects} | {PROJECTS / name for name in projects_any_loadout_lists()}

    def read(folder: Path) -> tuple[Project | None, list[Finding]]:
        file = folder / "project.md"
        unlisted = [] if folder in listed else [fail(f"{tilde(folder)} is not in any Loadout", "add it to a Loadout or remove it")]
        if not file.is_file():
            return None, unlisted + [fail(f"{tilde(file)} is missing", "add the Project Definition")]
        data, error = frontmatter(file)
        if data is None:
            return None, unlisted + [fail(f"{tilde(file)}: {error}", "fix the frontmatter")]
        repos, dirs = data.get("repos") or [], data.get("dirs") or []
        problems = [
            *([] if data.get("project") else [fail(f"{tilde(file)}: no project", "add it")]),
            *([] if repos or dirs else [fail(f"{tilde(file)}: needs repos or dirs", "add one")]),
        ]
        return project_from(folder, data), unlisted + problems + day_entry_findings(folder)

    results = [read(folder) for folder in folders]
    projects = [project for project, _ in results if project]
    owners = Counter(item for p in projects for item in [*p.repos, *(os.path.expanduser(d).rstrip("/") for d in p.dirs)])
    shared = [
        fail(f"{item} is in more than one Project", "keep it in one Project")
        for item, count in sorted(owners.items()) if count > 1
    ]
    return projects, [finding for _, findings in results for finding in findings] + shared


def behind(repo: Path) -> Finding | None:
    if git(repo, "fetch", "--quiet", "origin", timeout=60).returncode != 0:
        return warn(f"{tilde(repo)}: could not fetch", TOKEN)
    count = git(repo, "rev-list", "--count", "HEAD..@{u}").stdout.strip()
    return warn(f"{tilde(repo)} is {count} commit{'' if count == '1' else 's'} behind", "/tackOS-recap or /tackOS-sync") if count not in ("", "0") else None


def freshness_findings(loadout: Loadout) -> list[Finding]:
    repos = [entry.path for entry in (*loadout.layers, *loadout.projects) if entry.is_git]
    return [finding for finding in parallel(behind, [repo for repo in repos if repo.is_dir()]) if finding]


CLAIM = re.compile(r"^tackOS: working on (\S+)\s*$", re.MULTILINE)


def jsonl_records(path: Path) -> list[dict[str, Any]]:
    """Each line of a transcript that parses to an object; a torn last line is skipped."""
    def parse(line: str) -> Any:
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            return None
    with path.open(encoding="utf-8", errors="replace") as lines:
        return [record for record in map(parse, lines) if isinstance(record, dict)]


@dataclass(frozen=True)
class GitCall:
    kind: str
    ok: bool
    subject: str = ""
    branch: str = ""


@dataclass(frozen=True)
class Message:
    """One message of a session, in the same form for every agent: the owner's, or the agent's text, the files it edited and its git commits and pushes.

    command names the skill the message runs: the owner's, with its arguments as text, or one the harness loads for the agent, with no text."""
    at: datetime
    owner: bool
    text: str
    edits: tuple[str, ...] = ()
    git: tuple[GitCall, ...] = ()
    command: str = ""
    claims: tuple[str, ...] = ()


def owner_message(at: datetime, text: str, runs: re.Pattern[str]) -> Message:
    """The owner's message; when it runs a skill as the agent's pattern shows, its name and its arguments."""
    run = runs.search(text)
    return Message(at, True, (run.group(2) or "").strip(), command=run.group(1)) if run else Message(at, True, text)


@dataclass(frozen=True)
class Session:
    agent: str
    id: str
    launch: str | None
    messages: tuple[Message, ...]
    branch: str | None = None


END_OF_TIME = datetime.max.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Window:
    """When a session was last updated, so an agent reads only the sessions a caller needs."""
    since: datetime
    until: datetime = END_OF_TIME

    def holds(self, timestamp: float) -> bool:
        return self.since.timestamp() <= timestamp <= self.until.timestamp()


@dataclass(frozen=True)
class Stretch:
    session: Session
    project: str
    loadout: str
    first: int
    end: int
    claimed: bool = False

    @property
    def messages(self) -> tuple[Message, ...]:
        return self.session.messages[self.first:self.end]


def split_at_claims(message: Message) -> list[Message]:
    """An agent's message splits before each claim after its first, so a claim later in a reply starts its own stretch; its tool calls stay with the last part."""
    starts = [claim.start() for claim in CLAIM.finditer(message.text)][1:] if not message.owner else []
    if not starts:
        return [message]
    bounds = [0, *starts, len(message.text)]
    parts = [message.text[begin:end] for begin, end in pairwise(bounds)]
    return [*(Message(message.at, False, part) for part in parts[:-1]), dataclasses.replace(message, text=parts[-1])]


def claimed(session: Session) -> Session:
    return dataclasses.replace(session, messages=tuple(part for message in session.messages for part in split_at_claims(message)))


def claims_of(message: Message) -> list[str]:
    """Each Project an agent's message claims: by its claim lines, then by the claim commands it ran."""
    return [*CLAIM.findall(message.text), *message.claims]


def claim_cuts(messages: tuple[Message, ...], names: set[str]) -> tuple[tuple[int, str | None], ...]:
    """Where each stretch begins, and the Project it claims (None before the first claim).

    A claim that opens its reply takes the owner's message it answers into its stretch, since that message asks for the move;
    a claim made later in a reply starts its stretch at the claim."""
    Cuts = tuple[tuple[tuple[int, str | None], ...], int | None]

    def step(state: Cuts, indexed: tuple[int, Message]) -> Cuts:
        cuts, opening = state
        index, message = indexed
        if message.owner:
            return cuts, index
        unanswered = opening if not message.text.strip() else None
        claims = [name for name in claims_of(message) if name in names]
        (cut_at, current) = cuts[-1]
        if not claims or claims[-1] == current:
            return cuts, unanswered
        begins = max(opening if opening is not None else index, cut_at)
        kept = cuts[:-1] if begins == cut_at else cuts
        return (*kept, (begins, claims[-1])), None

    return reduce(step, enumerate(messages), (((0, None),), None))[0]


GIT_CALL = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+(commit|push)\b")
COMMIT_OUTPUT = re.compile(r"^\[(\S+)(?: \(root-commit\))? [0-9a-f]+\] (.+)$", re.MULTILINE)
COMMIT_MESSAGE = re.compile(r"""-m\s+(?:"((?:[^"\\]|\\.)*)"|'([^']*)')""")


def commit_message(command: str) -> str:
    """The first line of the message a commit command gives, heredoc or not."""
    given = COMMIT_MESSAGE.search(command)
    lines = [line.strip() for line in (given.group(1) or given.group(2) if given else "").splitlines() if line.strip()]
    return next((line for line in lines if not line.startswith("$(cat")), "")


def git_calls(command: str, ok: bool, output: str) -> tuple[GitCall, ...]:
    """Each git commit and push in a command, in order. The nth commit takes the nth branch and subject git printed, else the message its own part of the command gives."""
    found = list(GIT_CALL.finditer(command))
    parts = [command[match.start():end] for match, end in zip(found, [later.start() for later in found[1:]] + [len(command)])]
    printed = COMMIT_OUTPUT.findall(output)
    commits = [index for index, match in enumerate(found) if match.group(1) == "commit"]

    def commit(index: int) -> GitCall:
        nth = commits.index(index)
        branch, subject = printed[nth] if nth < len(printed) else ("", commit_message(parts[index]))
        return GitCall("commit", ok, subject, branch)

    return tuple(commit(index) if match.group(1) == "commit" else GitCall(match.group(1), ok) for index, match in enumerate(found))


CLAIM_RUN = re.compile(r"\A\s*(?:uv\s+run\s+(?:-\S+\s+)*)?\S*check\.py\s+--claim\s+([\w.-]+)\s*\Z")


@dataclass(frozen=True)
class ShellRun:
    """One shell command the agent ran, whether it succeeded, and its output, however its agent stores them."""
    command: str
    ok: bool
    output: str


def agent_message(at: datetime, text: str, edits: tuple[str, ...] = (), runs: Iterable[ShellRun] = ()) -> Message:
    """The agent's message, with the git commits and pushes and the claims of the shell commands it ran."""
    ran = tuple(runs)
    return Message(at, False, text, edits, tuple(call for run in ran for call in git_calls(run.command, run.ok, run.output)),
                   claims=tuple(name for run in ran for name in CLAIM_RUN.findall(run.command)))


ToolResult = tuple[bool, str]
CLAUDE_EDITS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}


def claude_results(records: list[dict[str, Any]]) -> dict[str, ToolResult]:
    """Each tool call's outcome by its id: whether it succeeded, and its output's text."""
    def text(content: Any) -> str:
        return content if isinstance(content, str) else "\n".join(str(part.get("text", "")) for part in content or [] if isinstance(part, dict))
    return {part["tool_use_id"]: (not part.get("is_error"), text(part.get("content")))
            for record in records if record["type"] == "user" and isinstance((record.get("message") or {}).get("content"), list)
            for part in record["message"]["content"] if isinstance(part, dict) and part.get("type") == "tool_result"}


def claude_text(record: dict[str, Any]) -> str:
    content = (record.get("message") or {}).get("content", "")
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text")


def session_records(path: Path) -> list[dict[str, Any]]:
    """A Claude transcript's messages."""
    return [r for r in jsonl_records(path) if r.get("type") in ("user", "assistant") and r.get("timestamp")]


HARNESS_TEXT = ("<local-command-", "<command-name>", "<task-notification>", "[Request interrupted by user")


def sent_by_harness(record: dict[str, Any]) -> bool:
    """Text the harness puts in the owner's place. A record with no origin, such as a headless prompt, is told by its opening."""
    origin = record.get("origin")
    if record.get("isMeta") or isinstance(origin, dict) and origin.get("kind") != "human":
        return True
    return origin is None and claude_text(record).lstrip().startswith(HARNESS_TEXT)


def prompted(record: dict[str, Any]) -> bool:
    """A message the owner typed, as opposed to a tool result or other text the harness sent."""
    content = (record.get("message") or {}).get("content", "")
    return record["type"] == "user" and (isinstance(content, str) or any(
        isinstance(part, dict) and part.get("type") == "text" for part in content)) and not sent_by_harness(record)


SKILL_TEXT = "Base directory for this skill:"
CLAUDE_RUN = re.compile(r"<command-name>/(\S+)</command-name>(?:.*?<command-args>(.*?)</command-args>)?", re.DOTALL)


def claude_message(record: dict[str, Any], results: dict[str, ToolResult]) -> Message:
    at, text = instant(record["timestamp"]), claude_text(record)
    if record["type"] == "user" and text.startswith(SKILL_TEXT):
        return Message(at, False, "", command=Path(text[len(SKILL_TEXT):].split("\n", 1)[0].strip()).name)
    owner = prompted(record)
    if owner:
        return owner_message(at, text, CLAUDE_RUN)
    content = (record.get("message") or {}).get("content")
    uses = [part for part in content if isinstance(part, dict) and part.get("type") == "tool_use"] if record["type"] == "assistant" and isinstance(content, list) else []
    edits = tuple(str(use["input"][CLAUDE_EDITS[use["name"]]]) for use in uses if use.get("name") in CLAUDE_EDITS and CLAUDE_EDITS[use["name"]] in (use.get("input") or {}))
    runs = [ShellRun(str((use.get("input") or {}).get("command", "")), *results.get(use.get("id", ""), (False, "")))
            for use in uses if use.get("name") == "Bash"]
    return agent_message(at, text if record["type"] == "assistant" else "", edits, runs)


def claude_session(path: Path) -> Session:
    records = [r for r in session_records(path) if not r.get("isSidechain") and not r.get("isCompactSummary")]
    launch = next((r["cwd"] for r in records if r.get("cwd")), None)
    branch = next((r["gitBranch"] for r in records if r.get("gitBranch")), None)
    results = claude_results(records)
    return Session("claude", path.stem, launch, tuple(claude_message(record, results) for record in records), branch)


def router(projects: list[Project]) -> Callable[[str], Project | None]:
    cache: dict[str, Project | None] = {}

    def by_repo(real: str) -> Project | None:
        if not Path(real).is_dir() or git(real, "rev-parse", "--show-toplevel").returncode != 0:
            return None
        remotes = {normalise_repo(line.split()[1]) for line in git(real, "remote", "-v").stdout.splitlines() if len(line.split()) > 1}
        return next((p for p in projects if p.repos & remotes), None)

    def by_dir(real: str) -> Project | None:
        def inside(entry: str) -> bool:
            base = os.path.realpath(os.path.expanduser(entry))
            return real == base or real.startswith(base.rstrip(os.sep) + os.sep)
        return next((p for p in projects if any(inside(entry) for entry in p.dirs)), None)

    def route(launch: str) -> Project | None:
        real = os.path.realpath(launch)
        if real not in cache:
            cache[real] = by_repo(real) or by_dir(real)
        return cache[real]

    return route


def managed(entry: Path) -> bool:
    if not entry.is_symlink():
        return False
    target = os.path.normpath(os.path.join(entry.parent, os.path.expanduser(os.readlink(entry))))
    return target.startswith(str(LIFE) + os.sep)


@dataclass(frozen=True)
class Change:
    """One step of sync's plan: the line the owner reads, and the action that makes it so.

    A step with no action is a collision: it blocks the whole apply until the owner clears it."""
    line: str
    order: tuple[int, str]
    act: Callable[[], None] | None
    gap: Finding
    collision: bool = False
    conflict: bool = False


def link_changes(targets: dict[Path, Path]) -> list[Change]:
    def make(link: Path, target: Path) -> Callable[[], None]:
        def act() -> None:
            if link.is_symlink():
                link.unlink()
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(target)
        return act

    def wanted(link: Path, target: Path) -> Change | None:
        if not link.is_symlink() and not link.exists():
            return Change(f"link  add {tilde(link)} -> {tilde(target)}", (0, tilde(link)), make(link, target),
                          stale(f"missing {tilde(link)}"))
        if not managed(link):
            return Change(f"collision  {tilde(link)} is not a managed link · fix: move it aside, then plan again", (9, tilde(link)), None,
                          fail(f"unmanaged {tilde(link)} holds a Loadout name", f"move it aside, then run {SYNC}"), collision=True)
        if os.path.realpath(link) != os.path.realpath(target):
            return Change(f"link  repoint {tilde(link)} -> {tilde(target)}", (1, tilde(link)), make(link, target),
                          stale(f"{tilde(link)} points elsewhere"))
        return None

    removed = [
        Change(f"link  remove {tilde(entry)}", (2, tilde(entry)), entry.unlink, stale(f"{tilde(entry)} is no longer in the Loadout"))
        for folder in (folder for agent in AGENTS for folder in agent.link_folders) if folder.is_dir()
        for entry in sorted(folder.iterdir()) if managed(entry) and entry not in targets
    ]
    return [change for change in (wanted(link, target) for link, target in targets.items()) if change] + removed


def file_changes(wanted: dict[Path, str | None]) -> list[Change]:
    """Files sync writes whole, such as a rules file for an agent that reads only one. None means the file should go."""
    def ours(path: Path) -> bool:
        return path.is_file() and (path.is_relative_to(CODEX_COPIES) or path.read_text(encoding="utf-8", errors="replace").startswith(GENERATED))

    def write(path: Path, text: str) -> Callable[[], None]:
        def act() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return act

    def remove(path: Path) -> Callable[[], None]:
        """Also removes each folder of sync's own copies that the file leaves empty."""
        def act() -> None:
            path.unlink()
            for parent in (parent for parent in path.parents if parent.is_relative_to(CODEX_COPIES)):
                if any(parent.iterdir()):
                    return
                parent.rmdir()
        return act

    def change(path: Path, text: str | None) -> Change | None:
        shown = tilde(path)
        if text is None:
            return Change(f"file  remove {shown}", (5, shown), remove(path), stale(f"{shown} is no longer in the Loadout")) if ours(path) else None
        if not path.exists():
            return Change(f"file  write {shown}", (5, shown), write(path, text), stale(f"missing {shown}"))
        if not ours(path):
            return Change(f"collision  {shown} is not written by tackOS · fix: move it aside, then plan again", (9, shown), None,
                          fail(f"{shown} is not written by tackOS", f"move it aside, then run {SYNC}"), collision=True)
        if path.read_text(encoding="utf-8") != text:
            return Change(f"file  rewrite {shown}", (5, shown), write(path, text), stale(f"{shown} is out of date with the layers"))
        return None

    return [found for found in (change(path, text) for path, text in wanted.items()) if found]


def link_findings(targets: dict[Path, Path]) -> list[Finding]:
    return [change.gap for change in link_changes(targets)]


def merge(left: Any, right: Any) -> Any:
    if isinstance(right, (dict, list)) and not right:
        return left
    if isinstance(left, dict) and isinstance(right, dict):
        return {**left, **{key: merge(left[key], value) if key in left else value for key, value in right.items()}}
    if isinstance(left, list) and isinstance(right, list):
        return reduce(lambda acc, item: acc if any(same(item, x) for x in acc) else [*acc, item], right, left)
    return right


def leaves(value: Any, path: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], Any]]:
    if isinstance(value, dict):
        return [leaf for key, child in value.items() for leaf in leaves(child, (*path, key))]
    if isinstance(value, list):
        return [((*path, "[]"), item) for item in value]
    return [(path, value)]


def lookup(document: Any, path: tuple[str, ...]) -> Any:
    return reduce(lambda node, key: node.get(key, MISSING) if isinstance(node, dict) else MISSING, path, document)


def holds(document: Any, path: tuple[str, ...], value: Any) -> bool:
    if path and path[-1] == "[]":
        array = lookup(document, path[:-1])
        return isinstance(array, list) and any(same(item, value) for item in array)
    found = lookup(document, path)
    return found is not MISSING and same(found, value)


def show(path: tuple[str, ...]) -> str:
    return ".".join(path).replace(".[]", "[]")


def fragments(loadout: Loadout, *paths: str) -> tuple[list[Any], list[Finding]]:
    """Each layer's fragments at these paths, in Loadout order, and a failure for each that does not parse."""
    loaded = [read_document(layer.path / path) for layer in loadout.layers for path in paths if path]
    return [data for data, _ in loaded if data is not MISSING], [fail(error, "fix the file") for _, error in loaded if error]


@dataclass(frozen=True)
class ConfigTarget:
    """One agent config file sync merges into, its ownership record, and the managed set it should hold.

    Drift reads only the part of the output that sync may own: all of it, unless the agent keeps its own state there too."""
    output: Path
    record: Path
    wanted: dict[str, Any]
    owned: Callable[[Any], Any] = lambda document: document


@dataclass(frozen=True)
class Wiring:
    """What sync wires into each agent: the Loadout, its skills, and its MCP servers in agent-neutral form."""
    loadout: Loadout
    skills: list[Skill]
    servers: dict[str, Any]


MCP_FRAGMENT = "config/mcp.json"


def wiring_of(loadout: Loadout, skills: list[Skill]) -> Wiring:
    return Wiring(loadout, skills, reduce(merge, fragments(loadout, MCP_FRAGMENT)[0], {}))


def ruled_layers(loadout: Loadout) -> list[Entry]:
    return [layer for layer in loadout.layers if (layer.path / "AGENTS.md").is_file()]


@dataclass(frozen=True)
class Agent:
    """One agent tackOS wires: where its rules, skills and config go, what it needs from the shell, and how its sessions read.

    Adding an agent is adding one of these to AGENTS, and a driver to the agent contract in tests/test_agents.py."""
    name: str
    skills: Path
    link_folders: tuple[Path, ...]
    links: Callable[[Wiring], dict[Path, Path]]
    fragment: str
    old_fragment: str | None
    configs: Callable[[Wiring], list[ConfigTarget]]
    prerequisites: Callable[[], list[Finding]] = list
    keeps: timedelta | None = None
    sessions: Callable[[Window], list[Session]] = lambda window: []
    own_skills: frozenset[str] = frozenset()
    files: Callable[[Wiring], dict[Path, str | None]] = lambda wiring: {}
    more_fragments: tuple[str, ...] = ()


CLAUDE = HOME / ".claude"
CLAUDE_FRAGMENT = "agents/claude/settings.json"
CLAUDE_OLD_FRAGMENT = "config/claude-settings.json"


def claude_links(wiring: Wiring) -> dict[Path, Path]:
    return {
        **{CLAUDE / "rules" / f"{layer.name}.md": layer.path / "AGENTS.md" for layer in ruled_layers(wiring.loadout)},
        **{CLAUDE / "skills" / skill.name: skill.path for skill in wiring.skills},
    }


def claude_server(entry: dict[str, Any]) -> dict[str, Any]:
    if "command" in entry:
        return {"type": "stdio", **{key: entry[key] for key in ("command", "args", "env") if key in entry}}
    return {"type": "http", **{key: entry[key] for key in ("url", "headers") if key in entry}}


def claude_configs(wiring: Wiring) -> list[ConfigTarget]:
    applied = LIFE / "applied"
    return [
        ConfigTarget(CLAUDE / "settings.json", applied / "claude-settings.json", reduce(merge, fragments(wiring.loadout, CLAUDE_OLD_FRAGMENT, CLAUDE_FRAGMENT)[0], {})),
        ConfigTarget(HOME / ".claude.json", applied / "claude-mcp.json",
                     {"mcpServers": {name: claude_server(entry) for name, entry in wiring.servers.items()}},
                     lambda document: {"mcpServers": document.get("mcpServers", {})}),
    ]


@cache
def claude_transcripts() -> dict[str, Path]:
    return {path.stem: path for path in (CLAUDE / "projects").glob("*/*.jsonl")}


def claude_sessions(window: Window) -> list[Session]:
    return [claude_session(path) for path in claude_transcripts().values() if window.holds(path.stat().st_mtime)]


OPENCODE = HOME / ".config" / "opencode"
OPENCODE_FRAGMENT = "agents/opencode/opencode.json"
OPENCODE_OLD_FRAGMENT = "config/opencode.json"
PROFILES = (".zshrc", ".bashrc", ".profile")
OPENCODE_EXPORT = re.compile(r"^\s*export\s+OPENCODE_DISABLE_CLAUDE_CODE=[\"']?1[\"']?\s*$", re.MULTILINE)


OPENCODE_PLUGINS = "agents/opencode/plugins"


def opencode_plugins(loadout: Loadout) -> list[Path]:
    """Each layer's TUI plugin folders: opencode loads every folder in its plugins folder."""
    folders = [layer.path / OPENCODE_PLUGINS for layer in loadout.layers]
    return [plugin for folder in folders if folder.is_dir() for plugin in sorted(folder.iterdir()) if plugin.is_dir()]


def opencode_links(wiring: Wiring) -> dict[Path, Path]:
    return {
        **{OPENCODE / "skills" / skill.name: skill.path for skill in wiring.skills},
        **{OPENCODE / "plugins" / plugin.name: plugin for plugin in opencode_plugins(wiring.loadout)},
    }


def opencode_server(entry: dict[str, Any]) -> dict[str, Any]:
    if "command" in entry:
        environment = {"environment": entry["env"]} if "env" in entry else {}
        return {"type": "local", "command": [entry["command"], *entry.get("args", [])], **environment}
    return {"type": "remote", **{key: entry[key] for key in ("url", "headers") if key in entry}}


OPENCODE_COMMAND = "Load the {} skill with your skill tool and follow it."
OPENCODE_RUN = re.compile(r"\A" + re.escape(OPENCODE_COMMAND).replace(r"\{\}", r"(\S+)") + r"\s*(.*)\Z", re.DOTALL)


def opencode_configs(wiring: Wiring) -> list[ConfigTarget]:
    """opencode reads rules, commands and servers from its one config file, so sync generates them there."""
    commands = {
        skill.name: {
            "description": skill.meta.get("description", ""),
            "template": f"{OPENCODE_COMMAND.format(skill.name)} $ARGUMENTS",
        }
        for skill in wiring.skills if skill.on_slash_menu
    }
    generated = {
        "instructions": [f"{tilde(layer.path)}/AGENTS.md" for layer in ruled_layers(wiring.loadout)],
        "commands": commands,
        "mcp": {"servers": {name: opencode_server(entry) for name, entry in wiring.servers.items()}},
    }
    return [ConfigTarget(OPENCODE / "opencode.json", LIFE / "applied" / "opencode.json",
                         merge(reduce(merge, fragments(wiring.loadout, OPENCODE_OLD_FRAGMENT, OPENCODE_FRAGMENT)[0], {}), generated))]


def opencode_prerequisites() -> list[Finding]:
    """The export makes opencode read only what tackOS wires and ignore ~/.claude."""
    texts = [(HOME / name).read_text(encoding="utf-8", errors="replace") for name in PROFILES if (HOME / name).is_file()]
    exported = any(OPENCODE_EXPORT.search(text) for text in texts)
    return [] if exported else [fail("no shell profile exports OPENCODE_DISABLE_CLAUDE_CODE=1",
                                     "add the export to the profile and open a new terminal")]


CODEX = HOME / ".codex"
CODEX_FRAGMENT = "agents/codex/config.toml"
# Not ~/.agents/skills, which opencode reads too, so a machine with both would list every skill twice.
CODEX_SKILLS = CODEX / "skills"
GENERATED = "<!-- Written by tackOS sync from your layers' AGENTS.md files. Edit the layers, not this file. -->"


# Codex keeps a skill from the model only through a file in the skill's folder, and reads no SKILL.md that is a link,
# so sync gives each Command a copy of its own there.
CODEX_COPIES = LIFE / "applied" / "codex-skills"
CODEX_POLICY = "policy:\n  allow_implicit_invocation: false\n"


def codex_links(wiring: Wiring) -> dict[Path, Path]:
    return {CODEX_SKILLS / skill.name: CODEX_COPIES / skill.name if skill.owner_only else skill.path for skill in wiring.skills}


def visible_files(folder: Path) -> list[Path]:
    """Each file under the folder, as a path relative to it, leaving out hidden files and folders."""
    paths = (path.relative_to(folder) for path in sorted(folder.rglob("*")) if path.is_file())
    return [path for path in paths if not any(part.startswith(".") for part in path.parts)]


def codex_copies(wiring: Wiring) -> dict[Path, str | None]:
    """Each Command's files, with Codex's policy file, and nothing for a copied file that no Command holds any more."""
    def files(skill: Skill) -> dict[Path, str]:
        copy = CODEX_COPIES / skill.name
        return {**{copy / path: (skill.path / path).read_text(encoding="utf-8") for path in visible_files(skill.path)},
                copy / "agents" / "openai.yaml": CODEX_POLICY}
    wanted = {path: text for skill in wiring.skills if skill.owner_only for path, text in files(skill).items()}
    held = {path: None for path in CODEX_COPIES.rglob("*") if path.is_file()} if CODEX_COPIES.is_dir() else {}
    return {**held, **wanted}


def codex_files(wiring: Wiring) -> dict[Path, str | None]:
    return {**rules_file(CODEX / "AGENTS.md")(wiring), **codex_copies(wiring)}


def rules_file(path: Path) -> Callable[[Wiring], dict[Path, str | None]]:
    """For an agent that reads its rules from one file, not a link per layer: sync writes the layers' rules into it, in Loadout order."""
    def files(wiring: Wiring) -> dict[Path, str | None]:
        layers = ruled_layers(wiring.loadout)
        sections = [f"<!-- tackOS: from {tilde(layer.path / 'AGENTS.md')} -->\n{(layer.path / 'AGENTS.md').read_text(encoding='utf-8').rstrip()}\n"
                    for layer in layers]
        return {path: "\n".join([GENERATED + "\n", *sections]) if layers else None}
    return files


def codex_server(entry: dict[str, Any]) -> dict[str, Any]:
    if "command" in entry:
        return {key: entry[key] for key in ("command", "args", "env") if key in entry}
    return {"url": entry["url"], **({"http_headers": entry["headers"]} if "headers" in entry else {})}


CODEX_STATE = (("projects",), ("hooks", "state"), ("tui", "screen_reader_detection_done"))


def codex_owned(document: Any) -> Any:
    """Codex keeps its own state in its config (each folder's trust, each hook's trust, a one-off TUI check), so that is never drift."""
    return reduce(lambda node, path: cut(node, path, None) if lookup(node, path) is not MISSING else node, CODEX_STATE, document)


def codex_configs(wiring: Wiring) -> list[ConfigTarget]:
    generated = {"mcp_servers": {name: codex_server(entry) for name, entry in wiring.servers.items()}}
    return [ConfigTarget(CODEX / "config.toml", LIFE / "applied" / "codex-config.json",
                         merge(reduce(merge, fragments(wiring.loadout, CODEX_FRAGMENT)[0], {}), generated), codex_owned)]


def codex_prerequisites() -> list[Finding]:
    override = CODEX / "AGENTS.override.md"
    hides = override.is_file() and override.read_text(encoding="utf-8", errors="replace").strip()
    return [fail(f"{tilde(override)} hides the layers' rules", "move it aside")] if hides else []


OPENCODE_EDITS = ("edit", "write", "multiedit", "patch")


def edited_path(given: dict[str, Any]) -> str | None:
    return next((str(given[key]) for key in ("filePath", "path") if key in given), None)


def opencode_message(kind: str, data: str, stored_parts: list[str]) -> Message | None:
    """An agent message's parts are in its own content in older opencode, and in session_part rows in newer."""
    value = json.loads(data)
    created = (value.get("time") or {}).get("created")
    if not isinstance(created, (int, float)):
        return None
    at = datetime.fromtimestamp(created / 1000, UTC).astimezone()
    if kind == "user":
        return owner_message(at, str(value.get("text", "")), OPENCODE_RUN)
    content = [*(value.get("content") or []), *map(json.loads, stored_parts)] if kind == "assistant" else []
    parts = [part for part in content if isinstance(part, dict)]
    tools = [(str(part.get("name", "")), part.get("state") or {}) for part in parts if part.get("type") == "tool"]
    text = "\n".join(part.get("text", "") for part in parts if part.get("type") == "text")
    edits = tuple(path for name, state in tools if name in OPENCODE_EDITS for path in [edited_path(state.get("input") or {})] if path)
    runs = [ShellRun(str((state.get("input") or {}).get("command", "")),
                     state.get("status") == "completed" and (state.get("metadata") or {}).get("exit") in (0, None),
                     "\n".join(str(item.get("text", "")) for item in state.get("content") or [] if isinstance(item, dict)))
            for name, state in tools if name in ("shell", "bash")]
    return agent_message(at, text, edits, runs)


def opencode_sessions(window: Window) -> list[Session]:
    """Top-level sessions updated in the window, read-only, as Harvest reads opencode's database."""
    path = HOME / ".local" / "share" / "opencode" / "opencode.db"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        if not db.execute("select 1 from sqlite_master where name = 'session_v2'").fetchone():
            return []
        heads = db.execute("select id, directory from session_v2 where parent_id is null and time_updated between ? and ?",
                           (window.since.timestamp() * 1000, window.until.timestamp() * 1000)).fetchall()
        has_parts = db.execute("select 1 from sqlite_master where name = 'session_part'").fetchone() is not None
        parts_of = lambda message: [data for (data,) in db.execute(
            "select data from session_part where message_id = ? order by ordinal", (message,))] if has_parts else []
        rows = {id: [(kind, data, parts_of(message)) for message, kind, data in db.execute(
            "select id, type, data from session_message where session_id = ? order by seq", (id,)).fetchall()] for id, _ in heads}
    return [Session("opencode", id, directory, tuple(m for m in (opencode_message(*row) for row in rows[id]) if m)) for id, directory in heads]


PATCHED_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)
EXIT_CODE = re.compile(r"exit(?:ed with)? code:?\s*(-?\d+)", re.IGNORECASE)


def exited_ok(output: str) -> bool:
    """A command's outcome from its output: an exit code in it, else success."""
    try:
        code = ((json.loads(output) or {}).get("metadata") or {}).get("exit_code")
    except (json.JSONDecodeError, AttributeError):
        found = EXIT_CODE.search(output)
        code = int(found.group(1)) if found else 0
    return code in (0, None)


def codex_command(payload: dict[str, Any]) -> str:
    try:
        given = json.loads(payload.get("arguments") or "{}").get("command") if payload.get("type") == "function_call" else (payload.get("action") or {}).get("command")
    except (json.JSONDecodeError, AttributeError):
        given = None
    if isinstance(given, list) and len(given) == 3 and given[1] in ("-c", "-lc"):
        return str(given[2])
    return " ".join(map(str, given)) if isinstance(given, list) else str(given or "")


CODEX_RUN = re.compile(r"\A\$(\S+)\s*(.*)\Z", re.DOTALL)


def codex_message(record: dict[str, Any], outputs: dict[str, str]) -> Message | None:
    """A message, edit or command line, leaving out the context Codex adds itself; event lines repeat the messages, so they are not read."""
    payload = record.get("payload") or {}
    kind = payload.get("type")
    if record.get("type") != "response_item" or not record.get("timestamp"):
        return None
    at = instant(record["timestamp"])
    if kind == "custom_tool_call" and payload.get("name") == "apply_patch":
        return Message(at, False, "", tuple(PATCHED_FILE.findall(str(payload.get("input", "")))))
    if kind in ("function_call", "local_shell_call"):
        output = outputs.get(str(payload.get("call_id")), "")
        return agent_message(at, "", runs=[ShellRun(codex_command(payload), exited_ok(output), output)])
    if kind != "message" or payload.get("role") not in ("user", "assistant"):
        return None
    text = "\n".join(str(item.get("text", "")) for item in payload.get("content") or [] if isinstance(item, dict))
    if payload["role"] == "assistant":
        return Message(at, False, text)
    return None if text.startswith(("<environment_context>", "# AGENTS.md instructions")) else owner_message(at, text, CODEX_RUN)


def codex_session(path: Path) -> Session | None:
    records = jsonl_records(path)
    meta = next((record.get("payload") or {} for record in records if record.get("type") == "session_meta"), None)
    if meta is None or meta.get("parent_thread_id"):
        return None
    outputs = {str(payload.get("call_id")): str(payload.get("output", "")) for payload in (record.get("payload") or {} for record in records)
               if payload.get("type") in ("function_call_output", "custom_tool_call_output")}
    return Session("codex", str(meta.get("id")), meta.get("cwd"), tuple(m for m in (codex_message(record, outputs) for record in records) if m))


def codex_sessions(window: Window) -> list[Session]:
    paths = [path for path in (CODEX / "sessions").glob("*/*/*/rollout-*.jsonl") if window.holds(path.stat().st_mtime)]
    return [session for session in map(codex_session, paths) if session]


GEMINI = HOME / ".gemini"
ANTIGRAVITY = GEMINI / "antigravity-cli"
ANTIGRAVITY_SKILLS = GEMINI / "config" / "skills"
ANTIGRAVITY_FRAGMENT = "agents/antigravity/settings.json"
ANTIGRAVITY_HOOKS = "agents/antigravity/hooks.json"
# Antigravity loads every one of these beside tackOS's, so anything in them is a rival to the layers.
GEMINI_RIVALS = (GEMINI / "GEMINI.md", GEMINI / "AGENTS.md", GEMINI / "config" / "GEMINI.md")


def antigravity_links(wiring: Wiring) -> dict[Path, Path]:
    return {ANTIGRAVITY_SKILLS / skill.name: skill.path for skill in wiring.skills}


def antigravity_server(entry: dict[str, Any]) -> dict[str, Any]:
    if "command" in entry:
        return {key: entry[key] for key in ("command", "args", "env") if key in entry}
    return {"serverUrl": entry["url"], **({"headers": entry["headers"]} if "headers" in entry else {})}


def antigravity_owned(document: Any) -> Any:
    """Antigravity records the folders you trust in its settings, so that part is its own, never drift."""
    return {key: value for key, value in document.items() if key != "trustedWorkspaces"}


def antigravity_configs(wiring: Wiring) -> list[ConfigTarget]:
    applied = LIFE / "applied"
    return [
        ConfigTarget(ANTIGRAVITY / "settings.json", applied / "antigravity-settings.json",
                     reduce(merge, fragments(wiring.loadout, ANTIGRAVITY_FRAGMENT)[0], {}), antigravity_owned),
        ConfigTarget(GEMINI / "config" / "mcp_config.json", applied / "antigravity-mcp.json",
                     {"mcpServers": {name: antigravity_server(entry) for name, entry in wiring.servers.items()}}),
        ConfigTarget(GEMINI / "config" / "hooks.json", applied / "antigravity-hooks.json",
                     reduce(merge, fragments(wiring.loadout, ANTIGRAVITY_HOOKS)[0], {})),
    ]


def antigravity_prerequisites() -> list[Finding]:
    def holds(path: Path) -> bool:
        return path.is_file() and bool(path.read_text(encoding="utf-8", errors="replace").strip())
    files = [fail(f"{tilde(path)} loads beside the layers' rules", "move its rules into a layer, then move it aside") for path in GEMINI_RIVALS if holds(path)]
    skills = GEMINI / "skills"
    folder = [fail(f"{tilde(skills)} loads beside the layers' skills", "move its skills into a layer, then move it aside")] \
        if skills.is_dir() and any(not entry.name.startswith(".") for entry in skills.iterdir()) else []
    return [*files, *folder]


def first_folder(uris: Any) -> str | None:
    """The first file:// URI in a conversation's workspace_uris, as a path."""
    found = re.search(r"file://[^\s\"',\]]+", str(uris or ""))
    return unquote(urlparse(found.group()).path) if found else None


def antigravity_index(store: Path) -> dict[str, tuple[str | None, str | None]]:
    """Each conversation's launch dir and parent. The index does not open in place, so a copy of it is read."""
    index = store / "conversation_summaries.db"
    if not index.is_file():
        return {}
    with tempfile.TemporaryDirectory() as folder:
        for part in (Path(f"{index}{suffix}") for suffix in ("", "-wal", "-shm")):
            if part.is_file():
                shutil.copy(part, Path(folder) / part.name)
        with closing(sqlite3.connect(Path(folder) / index.name)) as db:
            rows = db.execute("select conversation_id, workspace_uris, parent_conversation_id from conversation_summaries").fetchall()
    return {str(id): (first_folder(uris), parent or None) for id, uris, parent in rows}


ANTIGRAVITY_RUN = re.compile(r"\A/(\S+)\s*(.*)\Z", re.DOTALL)
ANTIGRAVITY_READS = re.compile(r"read|view|list|search|grep|find", re.IGNORECASE)


def antigravity_args(call: dict[str, Any]) -> dict[str, Any]:
    """A tool call's arguments, each of which Antigravity stores as JSON text."""
    def decode(value: Any) -> Any:
        try:
            return json.loads(value) if isinstance(value, str) else value
        except json.JSONDecodeError:
            return value
    return {key: decode(value) for key, value in (call.get("args") or {}).items()}


def antigravity_messages(steps: list[dict[str, Any]]) -> tuple[Message, ...]:
    """The owner's requests and the agent's responses, each tool call paired with the next result step in order."""
    calls = [call for step in steps if step.get("type") == "PLANNER_RESPONSE" for call in step.get("tool_calls") or [] if isinstance(call, dict)]
    output_of_call = dict(zip(map(id, calls), (str(step.get("content", "")) for step in steps if step.get("type") == "GENERIC")))

    def message(step: dict[str, Any]) -> Message | None:
        kind, content = step.get("type"), str(step.get("content", ""))
        if kind not in ("USER_INPUT", "PLANNER_RESPONSE") or not step.get("created_at"):
            return None
        at = instant(step["created_at"])
        if kind == "USER_INPUT":
            request = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", content, re.DOTALL)
            return owner_message(at, request.group(1) if request else content, ANTIGRAVITY_RUN)
        own = [(call, antigravity_args(call)) for call in step.get("tool_calls") or [] if isinstance(call, dict)]
        edits = tuple(str(value) for call, given in own if not ANTIGRAVITY_READS.search(str(call.get("name", "")))
                      for key, value in given.items() if key.endswith(("File", "Path")) and isinstance(value, str))
        runs = [ShellRun(str(given.get("CommandLine", "")), exited_ok(output), output)
                for call, given in own if call.get("name") == "run_command" for output in [output_of_call.get(id(call), "")]]
        return agent_message(at, content, edits, runs)

    return tuple(m for m in map(message, steps) if m)


def antigravity_sessions(window: Window) -> list[Session]:
    """Top-level conversations from the CLI and the desktop app; one the index does not know has no launch dir."""
    def store_sessions(store: Path) -> list[Session]:
        transcripts = [path for path in (store / "brain").glob("*/.system_generated/logs/transcript.jsonl") if window.holds(path.stat().st_mtime)]
        index = antigravity_index(store) if transcripts else {}

        def session(path: Path) -> Session | None:
            id = path.parents[2].name
            launch, parent = index.get(id, (None, None))
            return None if parent else Session("antigravity", id, launch, antigravity_messages(jsonl_records(path)))

        return [found for found in map(session, transcripts) if found]
    return [session for store in (ANTIGRAVITY, GEMINI / "antigravity") for session in store_sessions(store)]


AGENTS: tuple[Agent, ...] = (
    Agent("claude", skills=CLAUDE / "skills", link_folders=(CLAUDE / "rules", CLAUDE / "skills"), links=claude_links,
          fragment=CLAUDE_FRAGMENT, old_fragment=CLAUDE_OLD_FRAGMENT, configs=claude_configs, keeps=timedelta(days=30), sessions=claude_sessions,
          own_skills=frozenset({"synced"})),
    Agent("opencode", skills=OPENCODE / "skills", link_folders=(OPENCODE / "skills", OPENCODE / "plugins"), links=opencode_links,
          fragment=OPENCODE_FRAGMENT, old_fragment=OPENCODE_OLD_FRAGMENT, configs=opencode_configs, prerequisites=opencode_prerequisites,
          sessions=opencode_sessions),
    Agent("codex", skills=CODEX_SKILLS, link_folders=(CODEX_SKILLS,), links=codex_links, fragment=CODEX_FRAGMENT, old_fragment=None,
          configs=codex_configs, sessions=codex_sessions, prerequisites=codex_prerequisites, files=codex_files),
    Agent("antigravity", skills=ANTIGRAVITY_SKILLS, link_folders=(ANTIGRAVITY_SKILLS,), links=antigravity_links, fragment=ANTIGRAVITY_FRAGMENT,
          old_fragment=None, configs=antigravity_configs, sessions=antigravity_sessions, prerequisites=antigravity_prerequisites,
          files=rules_file(GEMINI / "config" / "AGENTS.md"), more_fragments=(ANTIGRAVITY_HOOKS,)),
)
AGENT_NAMES = tuple(agent.name for agent in AGENTS)
# A root Loadout with no agents line keeps the agents tackOS wired before it knew more, so a new agent is opt-in.
DEFAULT_AGENTS = ("claude", "opencode")


def wired(loadout: Loadout) -> list[Agent]:
    return [agent for agent in AGENTS if agent.name in loadout.agents]


def file_targets(wiring: Wiring) -> dict[Path, str | None]:
    """An agent dropped from the Loadout keeps its files' paths with nothing wanted, so sync removes what it wrote."""
    wired_agents = wired(wiring.loadout)
    return {path: text if agent in wired_agents else None for agent in AGENTS for path, text in agent.files(wiring).items()}


def link_targets(wiring: Wiring) -> dict[Path, Path]:
    return {link: target for agent in wired(wiring.loadout) for link, target in agent.links(wiring).items()}


def prerequisite_findings(loadout: Loadout) -> list[Finding]:
    return [finding for agent in wired(loadout) for finding in agent.prerequisites()]


def fragment_findings(loadout: Loadout) -> list[Finding]:
    """Each agent fragment that does not parse, and each one still in the old config/ folder, which is read until the owner moves it."""
    unparsed = [finding for agent in AGENTS for finding in fragments(loadout, agent.old_fragment, agent.fragment, *agent.more_fragments)[1]]
    old = [warn(f"{tilde(layer.path / agent.old_fragment)} is in the old place", f"move it to {agent.fragment}")
           for agent in AGENTS if agent.old_fragment for layer in loadout.layers if (layer.path / agent.old_fragment).is_file()]
    return [*unparsed, *old]


def config_targets(wiring: Wiring) -> list[ConfigTarget]:
    """An agent dropped from the Loadout keeps its targets with nothing managed, so its record is released."""
    wired_agents = wired(wiring.loadout)
    return [target if agent in wired_agents else dataclasses.replace(target, wanted={})
            for agent in AGENTS for target in agent.configs(wiring)]


RETENTION_WARNING = timedelta(days=5)


def retention_findings(loadout: Loadout, projects: list[Project]) -> list[Finding]:
    """Each Project with a stretch, as Harvest finds it, in a session its agent deletes within RETENTION_WARNING, and no Day Entry for its last day."""
    now = datetime.now().astimezone()
    keeping = [agent for agent in AGENTS if agent.keeps]
    keeps = {agent.name: agent.keeps or timedelta() for agent in keeping}
    named = {project.name: project for project in projects}

    def gap(stretch: Stretch) -> tuple[str, date, date] | None:
        kept, project = keeps[stretch.session.agent], named.get(stretch.project)
        day = stretch.messages[-1].at.astimezone().date()
        expiring = stretch.session.messages[-1].at + kept - RETENTION_WARNING <= now
        entry = project and DayEntry(project.path, day, loadout.author, loadout.machine).path
        return (stretch.project, day, day + kept) if expiring and entry and not entry.is_file() else None

    gaps = [found for found in map(gap, find_stretches(Window(datetime.min.replace(tzinfo=UTC), now - min(keeps.values()) + RETENTION_WARNING), projects, keeping)[0]) if found]
    by_project = {name: [(day, expires) for project, day, expires in gaps if project == name] for name in sorted({name for name, _, _ in gaps})}
    return [
        warn(
            f"{name}: no Day Entry for {', '.join(f'{day:%m-%d}' for day in sorted({day for day, _ in found}))}; "
            f"transcripts expire from {min(expires for _, expires in found):%Y-%m-%d}",
            "ask the owner whether to backfill those days, then run Harvest's named-days mode",
        )
        for name, found in by_project.items()
    ]


def config_outputs(wiring: Wiring) -> list[Finding]:
    """The Wiring check's config findings: the gaps in sync's own plan, so the two never disagree."""
    def findings(target: ConfigTarget) -> list[Finding]:
        if not target.output.exists() and leaves(target.wanted):
            return [stale(f"{tilde(target.output)} is not applied")]
        return [change.gap for change in config_plan(target)[0]]
    return [finding for target in config_targets(wiring) for finding in findings(target)]


def recorded_leaves(record_path: Path) -> list[tuple[tuple[str, ...], Any]]:
    record, _ = read_json(record_path)
    return [(tuple(leaf["path"]), leaf["value"]) for leaf in record.get("leaves", [])] if isinstance(record, dict) else []


def unrecorded(value: Any, recorded: list[tuple[tuple[str, ...], Any]], path: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], Any]]:
    """The shallowest parts of an output that no ownership record holds: whole subtrees where nothing is recorded."""
    if value in ({}, []):
        return []
    if path and not any(p[:len(path)] == path for p, _ in recorded):
        return [(path, value)]
    if isinstance(value, dict):
        return [item for key, child in value.items() for item in unrecorded(child, recorded, (*path, key))]
    if isinstance(value, list):
        return [((*path, "[]"), item) for item in value if not any(p == (*path, "[]") and same(v, item) for p, v in recorded)]
    return [] if any(p == path and same(v, value) for p, v in recorded) else [(path, value)]


def config_drift(target: ConfigTarget) -> list[str]:
    document, _ = read_document(target.output)
    if not isinstance(document, dict):
        return []
    return [f"{tilde(target.output)}: {show(path)} {json.dumps(value)}"
            for path, value in unrecorded(target.owned(document), recorded_leaves(target.record))]


def skill_drift(agent: Agent) -> list[str]:
    entries = sorted(agent.skills.iterdir()) if agent.skills.is_dir() else []
    return [
        f"{tilde(entry)}: unmanaged skill"
        for entry in entries if not managed(entry) and entry.name not in agent.own_skills and not entry.name.startswith(".")
    ]


def drift(wiring: Wiring) -> list[str]:
    agents = wired(wiring.loadout)
    return [
        *(item for agent in agents for target in agent.configs(wiring) for item in config_drift(target)),
        *(item for agent in agents for item in skill_drift(agent)),
    ]


def drift_report(loadout: Loadout) -> int:
    items = drift(wiring_of(loadout, find_skills(loadout, find_skillsets(loadout))))
    for item in items:
        print(f"drift  {item}")
    print(f"Drift: {len(items)} item{'' if len(items) == 1 else 's'}" if items else "Drift: none")
    return 0


def dir_names(directory: str) -> list[str]:
    """The folders that name a Project: all below the first under home, which is a generic root such as dev."""
    path = Path(os.path.expanduser(directory))
    if not path.is_relative_to(HOME):
        return [path.name]
    parts = path.relative_to(HOME).parts
    return list(parts[1:] or parts)


def private_names(loadout: Loadout, projects: list[Project]) -> list[str]:
    """Every name that identifies a Project, except one a layer also has, since proposals name their layer."""
    layer_names = {name for layer in loadout.layers for name in (layer.name.lower(), f"tackos-layer-{layer.name.lower()}")}
    names = {
        name.lstrip(".").lower()
        for project in projects
        for name in [project.name, *(part for repo in project.repos for part in repo.split("/")[1:]), *(n for d in project.dirs for n in dir_names(d))]
    }
    return sorted((name for name in names if name and name not in layer_names), key=len, reverse=True)


def private_report(loadout: Loadout, draft: Path) -> int:
    projects, _ = read_projects(loadout)
    names = private_names(loadout, projects)
    alternatives = "|".join(map(re.escape, names)) or "(?!)"
    pattern = re.compile(rf"(?<![\w-])({alternatives})(?![\w-])", re.IGNORECASE)
    hits = [
        (number, name)
        for number, line in enumerate(draft.read_text().splitlines(), start=1)
        for name in dict.fromkeys(match.lower() for match in pattern.findall(line))
    ]
    for number, name in hits:
        print(f"private  line {number}: {name}")
    print(f"Private: {len(hits)} item{'' if len(hits) == 1 else 's'}" if hits else "Private: none")
    return 1 if hits else 0


def owner_part(layer: Entry, folder: Path) -> str:
    """The Ruleset a skills or external folder sits in, by its folder below the layer, or "" for the layer itself."""
    relative = folder.parent.relative_to(layer.path)
    return "" if relative == Path(".") else str(relative)


def row(*cells: str) -> str:
    return f"| {' | '.join(cells)} |"


def table(header: tuple[str, ...], rows: list[str]) -> list[str]:
    return [row(*header), "|" + "---|" * len(header), *rows]


def short_source(source: str) -> str:
    return source.removeprefix("https://github.com/")


def skillset_summary(skillset: ExternalSkillset) -> str:
    entries = lock_entries(skillset)
    sources = sorted({str(entry.get("source", "?")) for entry in entries.values()})
    refs = sorted({str(entry["ref"]) for entry in entries.values() if entry.get("ref")}) or ["**unpinned**"]
    return f"{skillset.path.name} ({', '.join(sources)}, {', '.join(refs)}): {', '.join(sorted(entries))}"


def layer_rows(layer: Entry, skills: list[Skill], skillsets: list[ExternalSkillset]) -> list[str]:
    """The layer's row, then one row per Ruleset in it, each with the skills and skillsets in that part."""
    personal = [(owner_part(layer, s.path.parent), s.name) for s in skills if not s.external and s.path.is_relative_to(layer.path)]
    own_skillsets = [(owner_part(layer, s.path.parent), skillset_summary(s)) for s in skillsets if s.path.is_relative_to(layer.path)]

    def part_cells(part: str) -> tuple[str, str]:
        return (", ".join(name for owner, name in personal if owner == part),
                "; ".join(summary for owner, summary in own_skillsets if owner == part))

    rulesets = sorted({owner for owner, _ in [*personal, *own_skillsets] if owner})
    state = "**read-only**" if layer.read_only else "writable"
    rules = "✓" if (layer.path / "AGENTS.md").is_file() else ""
    return [
        row(layer.name, short_source(layer.source), state, rules, *part_cells("")),
        *(row(f"{layer.name} › {ruleset}", "", "", "", *part_cells(ruleset)) for ruleset in rulesets),
    ]


def latest_entry(project: Project) -> str:
    entries = day_entries(project.path)
    return f"{entries[-1].day} {entries[-1].author}@{entries[-1].machine}" if entries else "none"


def project_row(project: Project) -> str:
    return row(project.name, ", ".join(sorted(project.repos)), ", ".join(project.dirs), latest_entry(project))


def overview_report(loadout: Loadout) -> int:
    skillsets = find_skillsets(loadout)
    skills = find_skills(loadout, skillsets)
    projects, _ = read_projects(loadout)
    lines = [
        "## Layers, in Loadout order",
        "",
        *table(("Layer", "Source", "State", "Rules", "Skills", "External Skillsets"),
               [line for layer in loadout.layers for line in layer_rows(layer, skills, skillsets)]),
        "",
        "## Projects",
        "",
        *table(("Project", "Repos", "Dirs", "Latest Day Entry"), [project_row(project) for project in projects]),
    ]
    print("\n".join(lines))
    return 0


def put(node: Any, path: tuple[str, ...], value: Any) -> Any:
    """`node` with `value` set at `path`, appended when the path ends in an array element; containers are made as needed."""
    if not path:
        return value
    base = node if isinstance(node, dict) else {}
    head, rest = path[0], path[1:]
    child = base.get(head, MISSING)
    if rest == ("[]",):
        return {**base, head: [*(child if isinstance(child, list) else []), value]}
    return {**base, head: put({} if child is MISSING else child, rest, value)}


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def write_document(path: Path, value: Any) -> None:
    """A config file, in the format its extension names. TOML comes back without the owner's comments."""
    if path.suffix != ".toml":
        return write_json(path, value)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tomli_w.dumps(value), encoding="utf-8")


def cut(node: Any, path: tuple[str, ...], value: Any) -> Any:
    """`node` without the leaf at `path`: the key, or the first array element equal to `value`."""
    head, rest = path[0], path[1:]
    if not rest:
        return {key: child for key, child in node.items() if key != head}
    if rest == ("[]",):
        array = node[head]
        at = next(index for index, item in enumerate(array) if same(item, value))
        return {**node, head: [*array[:at], *array[at + 1:]]}
    return {**node, head: cut(node[head], rest, value)}


class Step(NamedTuple):
    """One change to an output: the plan line, the gap the Wiring check reports for it, and the edit it makes."""
    line: str
    gap: str
    edit: Callable[[Any], Any]


Leaf = dict[str, Any]  # an ownership record entry: path, value applied, prior


def element(path: tuple[str, ...]) -> bool:
    return path[-1:] == ("[]",)


def same_leaf(path: tuple[str, ...], value: Any, other_path: tuple[str, ...], other: Any) -> bool:
    """Scalars are one leaf per path; array elements are one leaf per value."""
    return other_path == path and (not element(path) or same(other, value))


def prior_in(document: Any, path: tuple[str, ...], value: Any) -> dict[str, Any]:
    if element(path):
        return {"found": True} if holds(document, path, value) else {"absent": True}
    current = lookup(document, path)
    if current is MISSING:
        return {"absent": True}
    return {"found": True} if same(current, value) else {"replaced": current}


def release_step(leaf: Leaf) -> Step:
    path, value, before = tuple(leaf["path"]), leaf["value"], leaf["prior"]
    gap = f"{show(path)} is no longer managed"
    if "found" in before:
        return Step(f"release {show(path)} {json.dumps(value)}, the owner had it", gap, lambda doc: doc)
    if "replaced" in before:
        return Step(f"restore {show(path)} {json.dumps(before['replaced'])}", gap, lambda doc: put(doc, path, before["replaced"]))
    return Step(f"remove {show(path)} {json.dumps(value)}", gap, lambda doc: cut(doc, path, value))


def change_step(leaf: Leaf, value: Any) -> Step:
    path = tuple(leaf["path"])
    return Step(f"change {show(path)} {json.dumps(leaf['value'])} to {json.dumps(value)}", f"{show(path)} changed in a fragment",
                lambda doc: put(doc, path, value))


def settle_step(leaf: Leaf, value: Any) -> Step:
    path = tuple(leaf["path"])
    return Step(f"own {show(path)} {json.dumps(value)}, the owner set it", f"{show(path)} changed in a fragment", lambda doc: doc)


def new_step(path: tuple[str, ...], value: Any, before: dict[str, Any]) -> Step:
    gap = f"{show(path)} {short(value)} not applied" if element(path) else f"{show(path)} not applied"
    if "found" in before:
        return Step(f"own {show(path)} {json.dumps(value)}, already there", gap, lambda doc: doc)
    if "replaced" in before:
        return Step(f"replace {show(path)} {json.dumps(before['replaced'])} with {json.dumps(value)}", gap, lambda doc: put(doc, path, value))
    return Step(f"add {show(path)} {json.dumps(value)}", gap, lambda doc: put(doc, path, value))


def renewed(leaf: Leaf, value: Any) -> Leaf:
    """A kept leaf after its fragment value changed: a found value becomes one sync replaced."""
    before = {"replaced": leaf["value"]} if "found" in leaf["prior"] else leaf["prior"]
    return {**leaf, "value": value, "prior": before}


def tidy(document: Any, created: list[tuple[str, ...]]) -> Any:
    """`document` without the containers sync created that are now empty, deepest first."""
    def drop_empty(doc: Any, container: tuple[str, ...]) -> Any:
        return cut(doc, container, None) if lookup(doc, container) in ({}, []) else doc
    return reduce(drop_empty, sorted(created, key=len, reverse=True), document)


@dataclass(frozen=True)
class Merge:
    """Sync's record algorithm applied to one output: the steps it takes, the leaves in conflict, and what it writes."""
    steps: list[Step]
    conflicts: list[Leaf]
    document: Any
    record: dict[str, Any]


def merge_plan(document: Any, record: dict[str, Any], wanted: dict[str, Any]) -> Merge:
    target = leaves(wanted)
    entries: list[Leaf] = record["leaves"]

    def fragment_value(leaf: Leaf) -> Any:
        return next(value for path, value in target if path == tuple(leaf["path"]))

    def intact(leaf: Leaf) -> bool:
        return holds(document, tuple(leaf["path"]), leaf["value"])

    def managed(leaf: Leaf) -> bool:
        return any(same_leaf(tuple(leaf["path"]), leaf["value"], path, value) for path, value in target)

    def changed(leaf: Leaf) -> bool:
        return not element(tuple(leaf["path"])) and intact(leaf) and not same(fragment_value(leaf), leaf["value"])

    def settled(leaf: Leaf) -> bool:
        path = tuple(leaf["path"])
        return managed(leaf) and not element(path) and not intact(leaf) and holds(document, path, fragment_value(leaf))

    def recorded(leaf: Leaf) -> Leaf:
        if changed(leaf):
            return renewed(leaf, fragment_value(leaf))
        if settled(leaf):
            return {**leaf, "value": fragment_value(leaf)}
        return leaf

    kept = [leaf for leaf in entries if managed(leaf)]
    new = [(path, value, prior_in(document, path, value)) for path, value in target
           if not any(same_leaf(path, value, tuple(leaf["path"]), leaf["value"]) for leaf in entries)]
    steps = [
        *(release_step(leaf) for leaf in entries if not managed(leaf) and intact(leaf)),
        *(change_step(leaf, fragment_value(leaf)) for leaf in kept if changed(leaf)),
        *(settle_step(leaf, fragment_value(leaf)) for leaf in kept if settled(leaf)),
        *(new_step(*leaf) for leaf in new),
    ]
    made = [prefix for path, _, before in new if "found" not in before
            for prefix in (path[:size] for size in range(1, len(path))) if lookup(document, prefix) is MISSING]
    created = list(dict.fromkeys([*(tuple([entry] if isinstance(entry, str) else entry) for entry in record.get("created", [])), *made]))
    updated = tidy(reduce(lambda doc, step: step.edit(doc), steps, document), created)
    written = {**record, "created": [list(container) for container in created if lookup(updated, container) is not MISSING], "leaves": [
        *(recorded(leaf) for leaf in kept),
        *({"path": list(path), "value": value, "prior": before} for path, value, before in new),
    ]}
    return Merge(steps, [leaf for leaf in entries if not intact(leaf) and not settled(leaf)], updated, written)


def config_plan(target: ConfigTarget) -> tuple[list[Change], list[Callable[[], None]]]:
    document, output_error = read_document(target.output)
    record, record_error = read_json(target.record)
    broken = [error for error in (output_error, record_error) if error]
    if broken:
        fixes = {output_error: "fix the file", record_error: SYNC}
        return [Change(f"collision  {error} · fix: fix the file, then plan again", (9, error), None, fail(error, fixes[error]), collision=True)
                for error in broken], []
    merged = merge_plan({} if document is MISSING else document, {"leaves": [], "created": []} if record is MISSING else record, target.wanted)
    output = tilde(target.output)

    def conflict(index: int, leaf: Leaf) -> Change:
        path, value = show(tuple(leaf["path"])), leaf["value"]
        return Change(f"conflict  {output}: {path} no longer holds {json.dumps(value)} · fix: edit the fragment or the output",
                      (4, f"{output}\0{index:06d}"), None,
                      fail(f"conflict in {output}: {path} no longer holds {short(value)}", "edit the fragment or the output"), conflict=True)

    changes = [Change(f"config  {output}: {step.line}", (3, f"{output}\0{index:06d}"), None, stale(f"{output}: {step.gap}"))
               for index, step in enumerate(merged.steps)]
    conflicts = [conflict(index, leaf) for index, leaf in enumerate(merged.conflicts)]
    writes = [lambda: write_document(target.output, merged.document), lambda: write_json(target.record, merged.record)]
    return [*changes, *conflicts], writes if merged.steps else []


def plan(loadout: Loadout, files_only: bool = False) -> tuple[list[Change], list[Callable[[], None]]]:
    """Sync's whole plan; or, for the recap after a pull, only the written files of wired agents, which copy layer content."""
    wiring = wiring_of(loadout, find_skills(loadout, find_skillsets(loadout)))
    if files_only:
        changes = file_changes({path: text for path, text in file_targets(wiring).items() if text is not None})
        return sorted(changes, key=lambda change: change.order), [change.act for change in changes if change.act]
    links = [*link_changes(link_targets(wiring)), *file_changes(file_targets(wiring))]
    configs = [config_plan(target) for target in config_targets(wiring)]
    changes = [*links, *(change for found, _ in configs for change in found)]
    acts = [*(change.act for change in links if change.act), *(act for _, writes in configs for act in writes)]
    return sorted(changes, key=lambda change: change.order), acts


def plan_report(loadout: Loadout, apply: bool, files_only: bool = False) -> int:
    changes, acts = plan(loadout, files_only)
    collisions = sum(change.collision for change in changes)
    conflicts = sum(change.conflict for change in changes)
    counted = len(changes) - collisions - conflicts
    for change in changes:
        print(change.line)
    applying = apply and not collisions
    for act in acts if applying else []:
        act()
    head = plural(counted, "change") if counted and (applying or not apply) else ("nothing" if apply else "nothing to do")
    tail = "".join(f", {plural(n, noun)}" for n, noun in ((collisions, "collision"), (conflicts, "conflict")) if n)
    print(f"{'Applied' if apply else 'Plan'}: {head}{tail}")
    return 1 if collisions else 0


def switch_line(name: str) -> str:
    """One line of switches.log: Harvest finds a session's Loadout from the last switch before it started."""
    return f"{datetime.now().astimezone().isoformat(timespec='seconds')} {name}\n"


def instant(text: str) -> datetime:
    """A time with no offset is the machine's local time."""
    return datetime.fromisoformat(text).astimezone()


def loadout_name_at(moment: datetime) -> str:
    """The Loadout a session started at this moment ran under: the last switch before it, else the first one logged."""
    path = LOADOUTS / "switches.log"
    lines = path.read_text(encoding="utf-8").split("\n") if path.is_file() else []
    switches = sorted((instant(when), name) for when, _, name in (line.partition(" ") for line in lines if line.strip()))
    if not switches:
        return active_name()
    return next((name for when, name in reversed(switches) if when <= moment), switches[0][1])


def loadout_at(at: str) -> int:
    print(loadout_name_at(instant(at)))
    return 0


IDLE = timedelta(minutes=15)


def active_hours(times: list[datetime]) -> float:
    """Time between consecutive records, leaving out any gap longer than IDLE, so a session left open overnight counts no more than its work."""
    return sum(((later - earlier) for earlier, later in pairwise(times) if later - earlier <= IDLE), timedelta()).total_seconds() / 3600


@dataclass(frozen=True)
class Moment:
    """One message on the report's timeline: when, whose, and the stretch's Loadout and Project."""
    at: datetime
    owner: bool
    loadout: str
    project: str
    session: str
    active: timedelta


def moments(stretches: list[Stretch], since: datetime) -> list[Moment]:
    """Each message since then, with the active time before it: the gap from the session's previous message, unless that gap is idle."""
    def active(messages: tuple[Message, ...], index: int) -> timedelta:
        gap = messages[index].at - messages[index - 1].at if index and messages[index - 1].at >= since else IDLE * 2
        return gap if gap <= IDLE else timedelta()
    return sorted((Moment(stretch.session.messages[index].at, stretch.session.messages[index].owner, stretch.loadout, stretch.project,
                          f"{stretch.session.agent}:{stretch.session.id}", active(stretch.session.messages, index))
                   for stretch in stretches for index in range(stretch.first, stretch.end) if stretch.session.messages[index].at >= since),
                  key=lambda moment: moment.at)


def runs(timeline: list[Moment]) -> list[list[Moment]]:
    """The messages in runs on one Project, each broken by a change of Project or an idle gap."""
    def extend(found: list[list[Moment]], moment: Moment) -> list[list[Moment]]:
        last = found[-1][-1] if found else None
        joins = last is not None and last.project == moment.project and moment.at - last.at <= IDLE
        return [*found[:-1], [*found[-1], moment]] if joins else [*found, [moment]]
    return reduce(extend, timeline, [])


def switches(owner: list[Moment]) -> list[Moment]:
    """Each owner message that changes Project within IDLE of the one before: a context change."""
    return [later for earlier, later in pairwise(owner) if later.project != earlier.project and later.at - earlier.at <= IDLE]


def hours(span: timedelta) -> str:
    return f"{span.total_seconds() / 3600:.1f}h"


def share(part: timedelta, whole: timedelta) -> int:
    return round(100 * part / whole) if whole else 0


def loadout_report(loadout: Loadout, days: int) -> int:
    """Sessions, active hours and Projects per Loadout over the last days, from this machine's sessions routed as Harvest routes them."""
    since = local_midnight(datetime.now().astimezone().date() - timedelta(days=days - 1))
    stretches = [stretch for stretch in find_stretches(Window(since), read_projects(loadout)[0])[0]]
    timeline = moments(stretches, since)
    owner = [moment for moment in timeline if moment.owner]
    total = sum((moment.active for moment in timeline), timedelta())
    names = sorted({moment.loadout for moment in timeline}, key=lambda name: -sum((m.active for m in timeline if m.loadout == name), timedelta()))
    width = max(map(len, names), default=0)

    def block(name: str) -> list[str]:
        mine = [moment for moment in timeline if moment.loadout == name]
        spent = sum((moment.active for moment in mine), timedelta())
        by_project = {project: sum((m.active for m in mine if m.project == project), timedelta()) for project in {m.project for m in mine}}
        projects = sorted(by_project, key=lambda project: (-by_project[project], project))
        wide = max(map(len, projects))
        longest = max((run for run in runs(timeline) if run[0].loadout == name), key=lambda run: run[-1].at - run[0].at, default=None)
        focus = f", longest on one Project {hours(longest[-1].at - longest[0].at)} ({longest[0].project})" if longest else ""
        count = len({moment.session for moment in mine})
        return [
            f"{name:<{width}}  {count} {'session ' if count == 1 else 'sessions'}  {hours(spent)}  {share(spent, total)}%",
            *(f"  {project:<{wide}}  {hours(by_project[project])}  {share(by_project[project], spent)}%" for project in projects),
            f"  {plural(sum(1 for moment in switches(owner) if moment.loadout == name), 'switch', 'switches')}{focus}",
        ]

    for line in [*(line for name in names for line in block(name)),
                 (f"Report: {days} days, {plural(len({m.session for m in timeline}), 'session')}, "
                 f"{plural(len(stretches), 'stretch', 'stretches')}, {hours(total)}")]:
        print(line)
    return 0


IgnoredClaim = tuple[Session, Message, str, str]


@cache
def names_of(loadout: str) -> frozenset[str]:
    """The Projects a session under this Loadout can claim: its own and its parents'."""
    return frozenset(entry.name for file in read_chain(loadout)[0] for entry in file.projects)


def claim(name: str) -> int:
    """Changes nothing: the command, as the agent's session stores it, is the claim that Harvest reads."""
    loadout = active_name()
    known = names_of(loadout)
    if name not in known:
        print(f"Claimed: nothing; {name} is not a Project of {loadout}, which has {', '.join(sorted(known))}")
        return 1
    print(f"Claimed: {name}")
    return 0


def find_stretches(window: Window, projects: list[Project], agents: Iterable[Agent] = AGENTS) -> tuple[list[Stretch], list[IgnoredClaim]]:
    """Every stretch with a message since the window opens, of the agents' sessions updated in it, cut at claims and routed as Harvest's Routing section says.

    A session routes among its own Loadout's Projects, that Loadout being the one active at its first message."""
    @cache
    def route_in(loadout: str) -> Callable[[str], Project | None]:
        return router([project for project in projects if project.name in names_of(loadout)])

    def cut(session: Session) -> list[Stretch]:
        loadout = loadout_name_at(session.messages[0].at)
        routed = route_in(loadout)(session.launch) if session.launch else None
        cuts = claim_cuts(session.messages, set(names_of(loadout)))
        ends = [begins for begins, _ in cuts[1:]] + [len(session.messages)]
        return [Stretch(session, claim or (routed.name if routed else "unmatched"), loadout, begins, end, claim is not None)
                for (begins, claim), end in zip(cuts, ends) if end > begins]

    existing = {project.name for project in projects}

    def ignored(session: Session) -> list[IgnoredClaim]:
        loadout = loadout_name_at(session.messages[0].at)
        known = names_of(loadout)
        return [(session, message, name, f"outside {loadout}" if name in existing else "no such Project")
                for message in session.messages if not message.owner and message.at >= window.since
                for name in claims_of(message) if name not in known]

    sessions = sorted((claimed(s) for agent in agents for s in agent.sessions(window) if s.messages), key=lambda s: s.messages[0].at)
    stretches = [stretch for session in sessions for stretch in cut(session) if stretch.messages[-1].at >= window.since]
    return stretches, [claim for session in sessions for claim in ignored(session)]


def minute(at: datetime) -> str:
    return at.astimezone().strftime("%Y-%m-%dT%H:%M")


def stretch_line(stretch: Stretch, project: bool = True) -> str:
    session, messages = stretch.session, stretch.messages
    return (f"{session.agent}:{session.id}  {stretch.loadout}  {f'{stretch.project}  ' if project else ''}{minute(messages[0].at)}  {minute(messages[-1].at)}"
            f"  {tilde(session.launch) if session.launch else '-'}")


def ignored_line(claim: IgnoredClaim) -> str:
    session, message, name, reason = claim
    return f"ignored {session.agent}:{session.id}  {minute(message.at)}  {name}  {reason}"


def stretches_report(loadout: Loadout, since: str) -> int:
    stretches, ignored = find_stretches(Window(instant(since)), read_projects(loadout)[0])
    for line in [*map(stretch_line, stretches), *map(ignored_line, ignored)]:
        print(line)
    tail = f", {plural(len(ignored), 'ignored claim')}" if ignored else ""
    print(f"Stretches: {len(stretches)}{tail}")
    return 0


FALLBACK_DAYS = 30


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time()).astimezone()


def watermark(project: Project, author: str, machine: str) -> datetime | None:
    """Where this author and machine's newest Day Entry stops: its through time, else the end of its day."""
    entries = day_entries(project.path, author, machine)
    if not entries:
        return None
    through = (frontmatter(entries[-1].path)[0] or {}).get("through")
    if isinstance(through, datetime):
        return through.astimezone()
    if isinstance(through, str):
        return instant(through)
    return local_midnight(entries[-1].day + timedelta(days=1))


def day_range(first: date, last: date) -> str:
    return f"{first}" if first == last else f"{first}..{last}"


def defined_at(project: Project, at: datetime) -> Project:
    """The Project as its project.md was committed at that time. Without a commit that old, or without history (a folder Project), it is as it is now."""
    top = git(project.path, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()) != project.path.resolve():
        return project
    versions = (line.split() for line in git(project.path, "log", "--format=%H %aI", "--", "project.md").stdout.splitlines())
    commit = next((sha for sha, when in versions if instant(when) <= at), None)
    data = frontmatter_of(git(project.path, "show", f"{commit}:project.md").stdout)[0] if commit else None
    return project_from(project.path, data) if data else project


def harvested_sessions(project: Project, author: str, machine: str) -> frozenset[str]:
    """Every session this author and machine's Day Entries of the Project name."""
    return frozenset(str(session) for entry in day_entries(project.path, author, machine)
                     for session in (frontmatter(entry.path)[0] or {}).get("sessions") or [])


def late_stretches(stretches: list[Stretch], projects: list[Project], marks: dict[str, datetime | None], author: str, machine: str) -> list[Stretch]:
    """Stretches before a Project's watermark that its launch dir routes there only since then, so no Harvest read them for it.
    A stretch the Project's definition at its watermark already routed there was read and dropped, or folded in."""
    by_name = {project.name: project for project in projects}

    @cache
    def then(name: str) -> Callable[[str], Project | None]:
        mark = marks[name]
        return router([defined_at(by_name[name], mark)] if mark else [])

    @cache
    def listed(name: str) -> frozenset[str]:
        return harvested_sessions(by_name[name], author, machine)

    def late(stretch: Stretch) -> bool:
        mark = marks.get(stretch.project)
        return (mark is not None and not stretch.claimed and stretch.session.launch is not None and stretch.messages[0].at < mark
                and f"{stretch.session.agent}:{stretch.session.id}" not in listed(stretch.project)
                and then(stretch.project)(stretch.session.launch) is None)
    return [stretch for stretch in stretches if late(stretch)]


def harvest_plan_report(loadout: Loadout, now_text: str | None) -> int:
    """Harvest's step 1: the time it reads up to, who and where it writes as, each Project's window, and the stretches it keeps.
    Unmatched stretches and ignored claims belong to no window, so only those since the last Harvest on this machine are new."""
    now = instant(now_text) if now_text else datetime.now().astimezone().replace(second=0, microsecond=0)
    fallback = local_midnight(now.date() - timedelta(days=FALLBACK_DAYS))
    keeps = now.date() - min((agent.keeps for agent in AGENTS if agent.keeps), default=now - fallback)
    projects = sorted(read_projects(loadout)[0], key=lambda project: project.name)
    marks = {project.name: watermark(project, loadout.author, loadout.machine) for project in projects}
    windows = {name: start for name, start in ((name, mark or fallback) for name, mark in marks.items()) if start < now}
    last_harvest = max((mark for mark in marks.values() if mark), default=fallback)
    stretches, ignored = find_stretches(Window(fallback), projects) if windows else ([], [])
    late = late_stretches(stretches, projects, marks, loadout.author, loadout.machine)
    kept = [stretch for stretch in stretches if stretch.project in windows and stretch.messages[-1].at >= windows[stretch.project] and stretch not in late]
    unmatched = [stretch for stretch in stretches if stretch.project == "unmatched" and stretch.messages[-1].at >= last_harvest]
    ignored = [claim for claim in ignored if claim[1].at >= last_harvest]

    def window_lines(name: str, start: datetime) -> list[str]:
        first = start.date()
        return [f"window {name} {minute(start)} {day_range(max(first, keeps), now.date())}",
                *([f"lost {name} {day_range(first, keeps - timedelta(days=1))}"] if first < keeps else [])]

    lines = [
        f"now {minute(now)}", f"author {loadout.author}", f"machine {loadout.machine}",
        *(line for name, start in windows.items() for line in window_lines(name, start)),
        *(f"stretch {stretch_line(stretch)}" for stretch in kept),
        *(f"late {stretch_line(stretch)}" for stretch in late),
        *(f"unmatched {stretch_line(stretch, project=False)}" for stretch in unmatched),
        *map(ignored_line, ignored),
        (f"Harvest plan: {plural(len(windows), 'window')}, {plural(len(kept), 'stretch', 'stretches')}, {len(late)} late, {len(unmatched)} unmatched, "
        f"{plural(len(ignored), 'ignored claim')}"),
    ]
    for line in lines:
        print(line)
    return 0


LOG_SKILLS = frozenset({"tackOS-recap", "tackOS-morning", "tackOS-harvest"})


def harvested(messages: tuple[Message, ...]) -> list[Message]:
    """The messages Harvest reads: none from a recap or Harvest run up to the owner's next message, and no skill the harness loads for the agent."""
    def step(state: tuple[list[Message], bool], message: Message) -> tuple[list[Message], bool]:
        kept, skipping = state
        if message.command in LOG_SKILLS or skipping and not message.owner:
            return kept, True
        if message.command and not message.owner:
            return kept, skipping
        return [*kept, message], False
    return reduce(step, messages, ([], False))[0]


def said(message: Message) -> str:
    plain = f"/{message.command} {message.text}" if message.command else message.text
    one_line = " ".join(plain.split())
    return one_line if len(one_line) <= 2000 else one_line[:2000] + "…"


def extract_lines(message: Message) -> list[str]:
    at = message.at.astimezone().strftime("%H:%M")
    return [
        *([f"{at} {'owner' if message.owner else 'agent'}: {said(message)}"] if message.command or message.text.strip() else []),
        *(f"{at} edit: {tilde(path)}" for path in message.edits),
        *(f"{at} {call.kind} {'ok' if call.ok else 'failed'}{f' on {call.branch}' if call.branch else ''}{f': {call.subject}' if call.subject else ''}"
          for call in message.git),
    ]


def extract_report(loadout: Loadout, project: str, since: str) -> int:
    """What Harvest step 2 reads from one Project's stretches since then, by local day."""
    start = instant(since)
    stretches = [stretch for stretch in find_stretches(Window(start), read_projects(loadout)[0])[0] if stretch.project == project]
    read = [(message.at.astimezone().date(), index, message) for index, stretch in enumerate(stretches)
            for message in harvested(stretch.messages) if message.at >= start]
    days = sorted({day for day, _, _ in read})

    def header(session: Session) -> str:
        return f"{session.agent}:{session.id}  {tilde(session.launch) if session.launch else '-'}{f'  {session.branch}' if session.branch else ''}"

    def day_lines(day: date) -> list[str]:
        indexes = sorted({index for on, index, _ in read if on == day})
        return [f"## {day}", *(line for index in indexes for line in [
            header(stretches[index].session),
            *(line for on, at, message in read if on == day and at == index for line in extract_lines(message)),
        ])]

    for line in (line for day in days for line in day_lines(day)):
        print(line)
    print(f"Extract: {project}, {plural(len(days), 'day')}, {plural(len({index for _, index, _ in read}), 'stretch', 'stretches')}")
    return 0


def reported_chain(name: str) -> tuple[list[LoadoutFile], bool]:
    """A Loadout's chain, printing each problem as a Loadout line; the flag says whether it resolved."""
    chain, problems = read_chain(name)
    for finding in problems:
        print(finding_line("Loadout", finding))
    return chain, not problems


RECAP_DAYS = 7


def recap_data(name: str) -> int:
    """What the recap shows for a Loadout: each Project's latest day of entries within its recap days, newest first, then their open threads, oldest first.
    The recap days come from the nearest Loadout in the chain that sets them."""
    chain, resolved = reported_chain(name)
    if not resolved:
        return 1
    days = next((file.recap_days for file in reversed(chain) if file.recap_days is not None), RECAP_DAYS)
    today = datetime.now().astimezone().date()
    recent = {project: [entry for entry in day_entries(PROJECTS / project) if entry.day > today - timedelta(days=days)]
              for project in dict.fromkeys(entry.name for file in chain for entry in file.projects)}
    latest = {project: [entry for entry in entries if entry.day == entries[-1].day] for project, entries in recent.items() if entries}
    cards = sorted(latest.items(), key=lambda card: (-card[1][0].day.toordinal(), card[0]))
    raised = [(project, text, day) for project, entries in cards for entry in entries for day, text in entry.open_threads()]
    threads = sorted({(min(d for p, t, d in raised if (p, t) == (project, text)), project, text) for project, text, _ in raised})
    lines = [
        *(f"card {n} {project} {entries[0].day} {(today - entries[0].day).days} {' '.join(tilde(entry.path) for entry in entries)}"
          for n, (project, entries) in enumerate(cards, 1)),
        *(f"open {n} {day} {project} {text}" for n, (day, project, text) in enumerate(threads, len(cards) + 1)),
        f"Recap data: {days} days, {plural(len(cards), 'Project')}, {plural(len(threads), 'open thread')}",
    ]
    for line in lines:
        print(line)
    return 0


def switch(name: str) -> int:
    """Makes a Loadout active and logs the switch; sync then rewires the agents."""
    if not reported_chain(name)[1]:
        print("Switched: nothing")
        return 1
    before = active_name() or "none"
    (LOADOUTS / "active").write_text(f"{name}\n", encoding="utf-8")
    with (LOADOUTS / "switches.log").open("a", encoding="utf-8") as log:
        log.write(switch_line(name))
    print(f"Switched: {before} -> {name}")
    return 0


LABELS = {"fail": "FAIL", "warn": "warn", "skip": "skip"}


def finding_line(section: str, finding: Finding) -> str:
    return f"{LABELS[finding.level]}  {section}: {finding.detail}" + (f" · fix: {finding.fix}" if finding.fix else "")


def report(sections: list[tuple[str, list[Finding]]]) -> int:
    for name, findings in sections:
        shown = [finding for finding in findings if finding.level != "stale"]
        gaps = [finding.detail for finding in findings if finding.level == "stale"]
        if not findings:
            print(f"ok    {name}")
        for finding in shown:
            print(finding_line(name, finding))
        if gaps:
            listed = "; ".join(gaps[:4]) + ("; …" if len(gaps) > 4 else "")
            print(f"warn  {name}: stale, run {SYNC} ({len(gaps)} gap{'' if len(gaps) == 1 else 's'}: {listed})")
    failures = sum(finding.level == "fail" for _, findings in sections for finding in findings)
    print("Check: ok" if not failures else f"Check: {failures} failure{'s' if failures > 1 else ''}")
    return 1 if failures else 0


def main(argv: list[str]) -> int:
    if "--loadout-at" in argv:
        return loadout_at(argv[argv.index("--loadout-at") + 1])
    if "--refs" in argv:
        return refs()
    if "--helpers" in argv:
        return helpers()
    if "--recap-data" in argv:
        return recap_data(argv[argv.index("--recap-data") + 1])
    if "--switch" in argv:
        return switch(argv[argv.index("--switch") + 1])
    if "--claim" in argv:
        return claim(argv[argv.index("--claim") + 1])
    sources_only = "--sources" in argv
    loadout, loadout_problems = read_loadout()
    if "--extract" in argv and loadout is not None:
        at = argv.index("--extract")
        return extract_report(loadout, argv[at + 1], argv[at + 2])
    if "--report" in argv and loadout is not None:
        return loadout_report(loadout, int(argv[argv.index("--days") + 1]) if "--days" in argv else 7)
    if "--harvest-plan" in argv and loadout is not None:
        at = argv.index("--harvest-plan")
        return harvest_plan_report(loadout, argv[at + 1] if len(argv) > at + 1 and not argv[at + 1].startswith("--") else None)
    if "--stretches" in argv and loadout is not None:
        return stretches_report(loadout, argv[argv.index("--stretches") + 1])
    if "--drift" in argv and loadout is not None:
        return drift_report(loadout)
    if "--overview" in argv and loadout is not None:
        return overview_report(loadout)
    if "--private" in argv and loadout is not None:
        return private_report(loadout, Path(argv[argv.index("--private") + 1]))
    if "--files" in argv and loadout is not None:
        return plan_report(loadout, apply=True, files_only=True)
    if ("--plan" in argv or "--apply" in argv) and loadout is not None:
        return plan_report(loadout, apply="--apply" in argv)
    head = [("Loadout", loadout_problems), ("Credentials", credential_findings())]
    rest = ["External Skillsets", "Skills", "MCP", "Config", "Projects", "Freshness", "Retention", "Collisions" if sources_only else "Wiring"]
    if loadout is None:
        return report(head + [(name, [Finding("skip", "needs a sound Loadout")]) for name in rest])
    skillsets = find_skillsets(loadout)
    skills = find_skills(loadout, skillsets)
    projects, project_problems = read_projects(loadout)
    wiring = wiring_of(loadout, skills)
    links = link_findings(link_targets(wiring)) + [change.gap for change in file_changes(file_targets(wiring))]
    checks = (
        [("Collisions", [finding for finding in links if finding.level == "fail"])]
        if sources_only
        else [("Wiring", links + prerequisite_findings(loadout) + config_outputs(wiring))]
    )
    return report(head + [
        ("External Skillsets", external_findings(skillsets)),
        ("Skills", skill_findings(skills, skillsets)),
        ("MCP", mcp_findings(loadout)),
        ("Config", fragment_findings(loadout)),
        ("Projects", project_problems),
        ("Freshness", freshness_findings(loadout)),
        ("Retention", retention_findings(loadout, projects)),
        *checks,
    ])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
