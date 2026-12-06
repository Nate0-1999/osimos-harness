"""The sole adapter from Osimos's toolset seam to pydantic-ai-harness.

The preserved compaction prompt/helpers and search derive from pydantic-ai-harness 0.31.0:
Copyright (c) 2026 Pydantic Services Inc. (MIT).

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import ast
import asyncio
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import unicodedata
import warnings
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from difflib import SequenceMatcher, get_close_matches
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ModelRetry
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextContent,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace, WorkspaceUnavailableError
from pydantic_ai_harness import Skills
from pydantic_ai_harness.compaction import (
    SlidingWindowCompaction,
    SummarizingCompaction,
    TieredCompaction,
    compact_now,
    estimate_context_tokens,
    estimate_token_count,
    reinject_pinned,
)
from pydantic_ai_harness.file_system import FileSystemToolset
from pydantic_ai_harness.shell import ShellToolset
from pydantic_core import to_jsonable_python

from harness import memory_installed
from harness._shared.summary import COMPACTION_SUMMARY_PROMPT

if memory_installed():
    from spine.extraction.contracts import (
        ConversationExtraction,
        ConversationResult,
        SegmentMessage,
    )
from harness._shared.tokens import cl100k_token_count
from harness.envelope import generate_ulid
from harness.onboarding import _home_and_receipt, osimos_home, selected_home
from harness.progressive_prompt import rendered_location
from harness.project_path import project_environment, repository_root
from harness.prompt_run import edited, with_home_prompts, wording
from harness.shell_fence import deny_paths, linux_fence, network_filter
from harness.spine_client import (
    ExtractorKeyMissing,
    ExtractorSettingsError,
    SpineClientError,
    SpineResponseError,
    SpineTransportError,
)
from harness.toolset import (
    AgentLocation,
    Crossings,
    PresenceEvent,
    PresenceSink,
    ToolExecutionResult,
    ToolName,
    ToolsetError,
    WorkspaceBoundaryError,
)

# ADR-013: these formerly private helpers are owned here, preserving the 0.31
# transcript and prompt rather than adopting upstream's new compaction format.


def truncate_head(text: str, max_chars: int) -> str:
    """FL-198: retain the page's lead and its existing truncation notice."""
    if len(text) <= max_chars:
        return text
    marker = f"\n[... page text truncated at {max_chars} characters]"
    return text[: max(max_chars - len(marker), 0)] + marker


def is_receipt_part(part: object) -> bool:
    return (
        isinstance(part, UserPromptPart)
        and not isinstance(part.content, str)
        and any(
            isinstance(item, TextContent)
            and item.metadata == "pydantic-ai-harness.compaction.receipt.v1"
            for item in part.content
        )
    )


def _format_messages(messages) -> str:
    lines = []
    for message in messages:
        if isinstance(message, ModelRequest):
            if (message.metadata or {}).get("pydantic-ai-harness.compaction.kept-user-message.v1"):
                continue
            for part in message.parts:
                if isinstance(part, UserPromptPart):
                    content = part.content
                    if not isinstance(content, str):
                        content = " ".join(
                            item if isinstance(item, str) else item.content
                            for item in content
                            if isinstance(item, (str, TextContent))
                        )
                    lines.append(f"User: {content}")
                elif isinstance(part, SystemPromptPart):
                    lines.append(f"System: {part.content}")
                elif isinstance(part, ToolReturnPart):
                    content = str(part.content)
                    if len(content) > 500:
                        content = content[:495] + "[...]"
                    lines.append(f"Tool [{part.tool_name}]: {content}")
        else:
            for part in message.parts:
                if isinstance(part, TextPart):
                    lines.append(f"Assistant: {part.content}")
                elif isinstance(part, ToolCallPart):
                    lines.append(f"Tool Call [{part.tool_name}]: {part.args}")
    return "\n".join(lines)


def _safe_cutoff(messages, cutoff: int) -> bool:
    for index in range(max(0, cutoff - 5), min(len(messages), cutoff + 5)):
        message = messages[index]
        if isinstance(message, ModelResponse):
            ids = {part.tool_call_id for part in message.parts if isinstance(part, ToolCallPart)}
            for reply_index in range(index + 1, len(messages)):
                reply = messages[reply_index]
                if isinstance(reply, ModelRequest) and any(
                    isinstance(part, ToolReturnPart) and part.tool_call_id in ids
                    for part in reply.parts
                ):
                    if (index < cutoff) != (reply_index < cutoff):
                        return False
    return True


def find_safe_cutoff(messages, keep: int) -> int:
    return next(
        (
            index
            for index in range(max(0, len(messages) - keep), -1, -1)
            if _safe_cutoff(messages, index)
        ),
        0,
    )


def find_token_cutoff(messages, target_tokens: int, tokenizer=None) -> int:
    if not messages or estimate_token_count(messages, tokenizer) <= target_tokens:
        return 0
    lo, hi = 0, len(messages)
    while lo < hi:
        mid = (lo + hi) // 2
        if estimate_token_count(messages[mid:], tokenizer) <= target_tokens:
            hi = mid
        else:
            lo = mid + 1
    return find_safe_cutoff(messages, len(messages) - min(lo, len(messages) - 1))


_READ_TOOLS = frozenset({"read", "grep", "find", "ls"})
_WRITE_TOOLS = frozenset({"edit", "write"})
_BOUNDARY_COMMAND = re.compile(
    r"\b(?:git\s+push|gh\s+(?:pr|release)|gcloud|aws|az|kubectl|"
    r"terraform\s+(?:apply|destroy)|curl|wget|ssh|scp|rsync)\b",
    re.IGNORECASE,
)
_CREDENTIAL_COMMAND = re.compile(
    r"(?:^|[\s/])(?:\.env(?:\.[^\s/]*)?|\.ssh|\.aws|\.gnupg|\.kube|"
    r"id_rsa|id_ed25519)(?:[\s/]|$)|^\s*(?:env|printenv|set)\s*$",
    re.IGNORECASE,
)
_CREDENTIAL_SEGMENTS = frozenset({".ssh", ".aws", ".gnupg", ".kube"})
# M3CL2 walk: the default model wrote `cd <repo> && git add …`, which the exception missed.
_GIT_COMMAND = re.compile(r"(?:^\s*|[;&|]\s*)git(?:\s|$)")
_GIT_COMMIT = re.compile(r"\bgit\s+commit\b")
# The forms a shell or tool uses to name a path it could not find (zsh, ls, pytest, git).
_MISSING_PATHS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(?:no such file or directory|file or directory not found): ([^\s:]+)",
        r"([^\s:'\"]*[A-Za-z./][^\s:'\"]*): no such file or directory",
        r"pathspec '([^']+)' did not match",
    )
)
_SHELL_WRITE_REMEDY = (
    "The shell writes only inside {location}. Move to the folder you need to change and "
    "run the command there; git commands on this repository work from any folder inside it."
)
# The forms a tool uses to name a path the fence refused (cat, git, mv, python, zsh).
_REFUSED_PATHS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"([^:'\"()\n]+)['\"]?\)?: (?:operation not permitted|permission denied)",
        r"(?:operation not permitted|permission denied): '([^'\n]+)'",
        r"(?:operation not permitted|permission denied): ([^\s:']+)",
        r"rename (.+) to .+: operation not permitted",
    )
)
_KEYS_REMEDY = (
    "Osimos never reads, moves or changes the owner's keys and sign-ins, and {path} holds "
    "them. Work without its contents, or ask the owner for what this needs."
)
_NO_NETWORK = re.compile(
    r"nodename nor servname|could not resolve host|getaddrinfo|name resolution|"
    r"network is unreachable",
    re.IGNORECASE,
)
_SHELL_NETWORK_REMEDY = (
    "Osimos's shell has no network access, so this command could not download what it "
    "needs. Tell the person to run it once in their own terminal, where downloads work: "
    "cd {location} && {command}"
)


def _project_venv(folder: Path, workspace_root: Path) -> Path | None:
    """F197: where uv creates a project's .venv — beside the nearest pyproject.toml from folder
    up to the workspace root."""

    for candidate in (folder, *folder.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate / ".venv"
        if candidate == workspace_root:
            return None
    return None


def _kill_command_group(marker: str) -> None:
    """Kill the process group whose shell carries marker as its $0."""

    listing = subprocess.run(
        ["ps", "-axo", "pgid=,command="], capture_output=True, text=True, check=False
    ).stdout
    for line in listing.splitlines():
        pgid, _, command = line.strip().partition(" ")
        if command.endswith(f" {marker}") and int(pgid) != os.getpgrp():
            try:
                os.killpg(int(pgid), signal.SIGKILL)
            except OSError:
                pass


def _inside(root: Path, target: Path) -> bool:
    return target == root or target.is_relative_to(root)


def _located(cwd: Path, root: Path, supplied: Path) -> Path:
    """INCIDENT M3W5B-04, walked again in M3CL2: standing in tests/ or docs/, the agent named
    paths from the repository root (tests/test_onboarding.py, web) and was told they did not
    exist. A path that names nothing where it stands, but names something from the workspace
    root, means the latter."""

    if supplied.is_absolute():
        return supplied
    here, there = cwd / supplied, root / supplied
    if not here.exists() and (
        there.exists() or (there.parent.is_dir() and not here.parent.is_dir())
    ):
        return there
    return here


def _positional_parameter(command: str) -> str | None:
    """The first $1-style parameter the shell would expand, outside single quotes."""

    quote = None
    index = 0
    while index < len(command):
        character = command[index]
        if character == "\\" and quote != "'":
            index += 2
            continue
        if character in "'\"" and quote in (None, character):
            quote = None if quote == character else character
        elif character == "$" and quote != "'" and (found := re.match(r"\$\d+", command[index:])):
            return found.group()
        index += 1
    return None


def _refuse_destruction(target: Path, original: str, revised: str, said_replace: object) -> None:
    """INCIDENT M3W5B-01: a one-test request rewrote a 1,300-line test file down to 16 lines.
    A change that removes more of a file than it keeps needs the request to say replace;
    files under 20 lines are exempt, so a one-line version bump still just works."""

    lines = len(original.splitlines())
    if said_replace or lines < 20:
        return
    old, new = (re.findall(r"\s+|\S+", text) for text in (original, revised))
    blocks = SequenceMatcher(None, old, new).get_matching_blocks()
    kept = sum(len("".join(old[start : start + size])) for start, _, size in blocks)
    if len(original) - kept <= kept:
        return
    # M3CL2 walk: after this refusal gpt-4.1-mini never found an anchor to add its test, and the
    # last line alone ("    )") appeared 94 times; name the shortest unique ending.
    tail = _unique_ending(original)
    # INCIDENT M3W5B-01: a one-test request rewrote a 1,300-line test file down to 16 lines.
    raise ToolsetError(
        f"Refused: this would remove {100 - kept * 100 // len(original)}% of {target.name} "
        f"({lines} lines). Change only what the request needs with edit; "
        "the whole file is replaced only when the user's request says replace. To add to the "
        f"end, edit with oldText set to its last lines, {tail!r}, and newText set to those "
        "lines followed by what you add."
    )


def _refuse_broken_python(target: Path, original: str | None, revised: str) -> None:
    """M3CL2 walk: an anchor that ended inside a call put gpt-4.1-mini's new test in the middle
    of an existing one; the file stopped parsing and the agent blamed "leftover code" for it.
    F199: a new file (original None) that does not parse is not written either."""

    if target.suffix != ".py":
        return
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            ast.parse(original or "")
        except (SyntaxError, ValueError):
            return
        try:
            ast.parse(revised)
        except SyntaxError as error:
            if original is None:
                # F199 (M4W1B hour): a new test file with an unterminated string was committed.
                raise ToolsetError(
                    f"Refused: {target.name} would not parse as Python ({error.msg}, line "
                    f"{error.lineno}); nothing was written. Fix that line and write it again."
                ) from None
            # INCIDENT M3CL2-walk: a new test landed inside an existing one and broke the file.
            raise ToolsetError(
                f"Refused: after this change {target.name} would not parse as Python "
                f"({error.msg}, line {error.lineno}); the file is unchanged. Make oldText whole "
                "lines that end a statement, so newText does not land inside one."
            ) from None


def _unique_ending(original: str) -> str:
    ending = original.rstrip("\n").splitlines()
    return next(
        (
            "\n".join(ending[-count:])
            for count in range(1, min(len(ending), 12) + 1)
            if original.count("\n".join(ending[-count:])) == 1
        ),
        ending[-1] if ending else "",
    )


def _private_profile_homes(home: Path, *, all_profiles: bool = True) -> set[Path]:
    roots = {home, Path.home() / ".nocturne"}
    base, receipt = _home_and_receipt(home)
    if receipt:
        source = Path(receipt["source"])
        roots.update((base, source, source / home.relative_to(base)))
    if all_profiles:
        roots.add(base)
        if (
            not receipt
            and home.parent.name == "palaces"
            and selected_home(home.parent.parent) == home
        ):
            roots.add(home.parent.parent)
        for root in tuple(roots):
            roots.update(p for p in (root / "palaces").glob("*") if p.is_dir())
    return roots


def _private_paths(home: Path) -> set[Path]:
    return {
        (root / name).resolve()
        for root in _private_profile_homes(home)
        for name in ("env", "vault")
    }


def _credential_path(target: Path) -> bool:
    lowered = [part.lower() for part in target.parts]
    name = target.name.lower()
    return (
        any(part in _CREDENTIAL_SEGMENTS for part in lowered)
        or name == ".env"
        or name.startswith(".env.")
        or bool(re.fullmatch(r"id_rsa|id_ed25519|credentials|service-account.*\.json", name))
        or any(
            part == ".config" and index + 1 < len(lowered) and lowered[index + 1] == "gcloud"
            for index, part in enumerate(lowered)
        )
    )


def _owner_keys(home: Path) -> set[Path]:
    """ADR-015 / M8FC: the owner's own keys and sign-ins. No tool reads or changes them and no
    card opens them: a secret the agent may use is not a secret it may read. Every private
    home's env and vault (the Osimos home, a pre-adoption ~/.nocturne kept for the way back,
    an adopted home's source) and every Symphony settings file in them."""
    keys = _private_paths(home)
    keys.update(
        env for root in _private_profile_homes(home) for env in root.glob("symphonies/*/env")
    )
    keys.update(
        Path.home() / name
        for name in (*_CREDENTIAL_SEGMENTS, ".config/gcloud", ".codex", ".claude", ".claude.json")
    )
    return {path.resolve() for path in keys}


def _fold(path: Path) -> str:
    """M8FC: a Mac's disk does not tell case or accent forms apart; compare names as it does."""
    return unicodedata.normalize("NFD", str(path)).casefold()


def _held(target: Path, keys: set[Path], home: Path) -> Path | None:
    spelled = _fold(target)
    if spelled.endswith("/env") and "/symphonies/" in spelled:
        # A Symphony's settings file is the owner's before it exists.
        if _fold(target.parent.parent) == _fold(home / "symphonies"):
            return target
    return next(
        (key for key in keys if spelled == (held := _fold(key)) or spelled.startswith(held + "/")),
        None,
    )


def key_refusal(target: Path) -> str | None:
    """M8FC: why a tool with no card to ask for refuses this resolved path, or None."""
    home = osimos_home().resolve()
    held = _held(target, _owner_keys(home), home) or (target if _credential_path(target) else None)
    return None if held is None else _KEYS_REMEDY.format(path=held)


def _denied_reads(workspace_root: Path, home: Path) -> set[Path]:
    """ADR-015 / M8FC: the key and sign-in paths no Linux shell command reads: the owner's,
    and the workspace files the read tools refuse by name (macOS: the owner's only, SD-174)."""
    denied = _owner_keys(home)
    # F217: a command assembled at runtime cannot bypass the credential-path wall.
    for root, dirs, files in os.walk(workspace_root):
        here = Path(root)
        denied.update(here / name for name in files if _credential_path(here / name))
        # M8FC: a folder is hidden for its own name (.ssh); a file's name on a folder, such as
        # the model libraries' `credentials` packages, hid code that `import harness` loads.
        folders = [name for name in dirs if _credential_path(here / name / "any")]
        denied.update(here / name for name in folders)
        dirs[:] = [name for name in dirs if name not in folders]
    return {path.resolve() for path in denied}


def _clean_path(raw_path: object, *, default: str | None = None) -> str:
    if raw_path is None and default is not None:
        return default
    cleaned = raw_path.strip()
    return cleaned[1:] if cleaned.startswith("@") else cleaned


def _skill_resources(package: Path) -> tuple[Path, ...]:
    root = package.resolve(strict=True)
    resources: list[Path] = []
    for candidate in sorted(package.rglob("*")):
        if candidate.name == "SKILL.md" or not candidate.is_file():
            continue
        resolved = candidate.resolve(strict=True)
        if _inside(root, resolved):
            resources.append(resolved)
    return tuple(resources)


def _resource_instructions(package: Path) -> str:
    resources = _skill_resources(package)
    if not resources:
        return ""
    root = package.resolve(strict=True)
    lines = [
        "## Bundled resources",
        "",
        f"This skill package is rooted at `{root}`.",
        wording("chat.skill"),
        "Use these absolute paths verbatim; relative paths resolve from the agent's location.",
        "Scripts are resources too: inspect them before running them through the fenced shell.",
        "",
        *[f"- `{resource}`" for resource in resources],
    ]
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class AdoptedSkill:
    """Framework-neutral skill data returned across the ADR-013 import fence."""

    id: str
    description: str | None
    instructions: tuple[str, ...]
    source: str
    version: str


def adopted_skills(directories: Sequence[Path]) -> tuple[AdoptedSkill, ...]:
    """Adopt upstream deferred skills and add model-visible bundled resources."""

    libraries = tuple(path.resolve(strict=True) for path in directories if path.is_dir())
    if not libraries:
        return ()
    # The owned catalog is synchronous, also when called by the running daemon.
    # Upstream now reads skills asynchronously; keep that change inside this seam.
    with ThreadPoolExecutor(max_workers=1) as loader:
        catalog = loader.submit(
            asyncio.run, Skills(libraries).load(LocalWorkspaceBackend(Path.cwd()))
        ).result()
    packages = {
        unicodedata.normalize("NFKC", child.name): child
        for library in libraries
        for child in sorted(library.iterdir())
        if child.is_dir() and (child / "SKILL.md").is_file()
    }
    adopted: list[AdoptedSkill] = []
    for leaf in catalog.skills:
        package = packages[leaf.name]
        instructions = [f"# Skill: {leaf.name}\n\n{leaf.body}"]
        resources = _resource_instructions(package)
        if resources:
            instructions.append(resources)
        digest = hashlib.sha256((package / "SKILL.md").read_bytes())
        for resource in _skill_resources(package):
            digest.update(str(resource.relative_to(package.resolve())).encode())
            digest.update(b"\0")
            digest.update(resource.read_bytes())
        adopted.append(
            AdoptedSkill(
                id=leaf.name,
                description=leaf.description,
                instructions=tuple(instructions),
                source=str(package.resolve()),
                version="sha256:" + digest.hexdigest(),
            )
        )
    return tuple(adopted)


def discover_skill_libraries(
    workspace_root: Path,
    current_location: Path | None = None,
) -> tuple[Path, ...]:
    """Discover libraries from the thread root through its current location. [PLAN M3SK]"""

    locations = [workspace_root]
    if current_location is not None:
        for part in current_location.relative_to(workspace_root).parts:
            locations.append(locations[-1] / part)
    candidates = (
        *(location / folder / "skills" for location in locations for folder in (".agents", ".pi")),
        Path.home() / ".agents" / "skills",
        Path.home() / ".pi" / "agent" / "skills",
    )
    seen: set[Path] = set()
    libraries: list[Path] = []
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        resolved = candidate.resolve(strict=True)
        if resolved not in seen:
            seen.add(resolved)
            libraries.append(resolved)
    return tuple(libraries)


class PydanticHarnessToolset:
    """In-process implementation of Osimos's owned standard-tool contract."""

    def __init__(
        self,
        *,
        location: AgentLocation,
        home: Path | None = None,
        presence_sink: PresenceSink | None,
        crossings: Crossings | None = None,
    ) -> None:
        self._home = (home or osimos_home()).resolve()
        private_homes = _private_profile_homes(self._home, all_profiles=False)
        self._vaults = {(p / "vault").resolve() for p in private_homes}
        self._location = location
        self._presence_sink = presence_sink
        self.crossings = crossings or Crossings()
        self._presence_events: list[PresenceEvent] = []
        self._closed = False
        self._background_shells: dict[str, tuple[ShellToolset, RunContext[Any]]] = {}
        self._scratch: Path | None = None
        self._denied: list[Path] = []
        self._emit("spawn", location.cwd)

    @classmethod
    async def open(
        cls,
        *,
        cwd: Path | None = None,
        home: Path | None = None,
        workspace_root: Path | None = None,
        agent_id: str = "harness-agent",
        machine_id: str = "local-machine",
        session_id: str,
        fence_reads: bool = False,
        presence_sink: PresenceSink | None = None,
        crossings: Crossings | None = None,
    ) -> Self:
        initial_location = (cwd or Path.cwd()).resolve(strict=True)
        root = (workspace_root or initial_location).resolve(strict=True)
        if not _inside(root, initial_location):
            # WALL owner files / ADR015: initial presence cannot exceed the granted workspace.
            raise ValueError("cwd must be inside workspace_root")
        return cls(
            home=home,
            location=AgentLocation(
                agent_id=agent_id,
                machine_id=machine_id,
                session_id=session_id,
                workspace_root=root,
                cwd=initial_location,
                fence_reads=fence_reads,
            ),
            presence_sink=presence_sink,
            crossings=crossings,
        )

    def location(self) -> AgentLocation:
        return self._location

    def presence_events(self) -> tuple[PresenceEvent, ...]:
        return tuple(self._presence_events)

    async def move(self, path: Path) -> AgentLocation:
        self._require_open()
        root = self._location.workspace_root
        target = _located(self._location.cwd, root, path).resolve(strict=True)
        if root.is_relative_to(target) and target != root:
            # INCIDENT M3W5B-05: a miscounted '..' is not a crossing; name the way back.
            raise ToolsetError(
                f"{target} is above this thread's workspace. Its root is {root}; "
                f"move('{root}') goes there."
            )
        if not _inside(root, target):
            if self.crossings.writable(target):
                # F198: an allowed outside folder is written by full path; the agent stays put.
                raise ToolsetError(
                    f"{target} is outside this workspace; the owner allowed writes there, so "
                    "write or edit its files by full path, or run commands on them from here."
                )
            # WALL owner files / ADR015: movement cannot enlarge the write grant.
            raise WorkspaceBoundaryError(
                f"Cannot move outside the workspace {self._location.workspace_root}.",
                "workspace",
                target,
            )
        self._location = AgentLocation(
            agent_id=self._location.agent_id,
            machine_id=self._location.machine_id,
            session_id=self._location.session_id,
            workspace_root=self._location.workspace_root,
            cwd=target,
            fence_reads=self._location.fence_reads,
        )
        self._emit("cwd_change", target)
        return self._location

    async def execute(
        self,
        tool_name: ToolName,
        arguments: Mapping[str, object],
    ) -> ToolExecutionResult:
        self._require_open()
        try:
            if tool_name == "move":
                location = await self.move(Path(_clean_path(arguments.get("path"))))
                content = f"Moved to {location.cwd}."
            else:
                content = await {
                    "bash": self._bash,
                    "start_shell": self._start_shell,
                    "read_shell": self._read_shell,
                    "stop_shell": self._stop_shell,
                    "read": self._read,
                    "write": self._write,
                    "edit": self._edit,
                    "grep": self._grep,
                    "find": self._find,
                    "ls": self._ls,
                }[tool_name](arguments)
        except WorkspaceBoundaryError as exc:
            return ToolExecutionResult(
                tool_name=tool_name,
                content=str(exc),
                success=False,
                boundary=exc.wall,
                boundary_target=exc.target,
            )
        except (ToolsetError, ModelRetry, OSError, ValueError, WorkspaceUnavailableError) as exc:
            return ToolExecutionResult(tool_name=tool_name, content=str(exc), success=False)
        return ToolExecutionResult(tool_name=tool_name, content=content, success=True)

    async def close(self) -> None:
        if self._closed:
            return
        for command_id, (shell, ctx) in self._background_shells.items():
            await shell.stop_command(ctx, command_id)
            await shell.__aexit__()
        self._background_shells.clear()
        if self._scratch is not None:
            shutil.rmtree(self._scratch, ignore_errors=True)
        self._emit("exit", self._location.cwd)
        self._closed = True

    def _require_open(self) -> None:
        if self._closed:
            # WALL owner files / ADR015: writes require a live presence session.
            raise ToolsetError("The workspace toolset is closed.")

    def _emit(self, event: str, path: Path) -> None:
        record = PresenceEvent(
            agent_id=self._location.agent_id,
            machine_id=self._location.machine_id,
            session_id=self._location.session_id,
            event=event,  # type: ignore[arg-type]
            path=path,
            ts=datetime.now(UTC),
        )
        self._presence_events.append(record)
        if self._presence_sink is not None:
            self._presence_sink(record)

    def _target(self, raw_path: object, *, default: str | None = None) -> Path:
        supplied = Path(_clean_path(raw_path, default=default))
        location = self._location
        return _located(location.cwd, location.workspace_root, supplied).resolve(strict=False)

    def _preflight(self, tool_name: str, raw_path: object, *, default: str | None = None) -> Path:
        target = self._target(raw_path, default=default)
        private = _private_paths(self._home)
        # WALL credentials / A-084: copied and retained profiles both need their env masked.
        if target.name == "env" and target in private:
            raise ToolsetError("The Palace env holds private credentials.")
        # WALL credentials / A-084: only a bundle's tools read its vault.
        if any(target.is_relative_to(path) for path in private):
            raise ToolsetError("The vault holds workflow keys; only a bundle's own tools read it.")
        if key := _held(target, _owner_keys(self._home), self._home):
            # WALL credentials / M8FC: the shell's list binds every file tool, by resolved path.
            raise ToolsetError(_KEYS_REMEDY.format(path=key))
        if (
            _credential_path(target)
            and not self.crossings.allowed("credentials")
            # M8FC: edit and write read what they change; a missed anchor quoted a key file's line.
            # A new file is free to make, except inside a key folder.
            and (
                tool_name in _READ_TOOLS
                or target.exists()
                or _credential_path(target.parent / "any")
            )
        ):
            # WALL credentials / ADR015: do not expose credential files through reads.
            raise WorkspaceBoundaryError(
                "That path may contain credentials. Ask the owner before reading it.", "credentials"
            )
        if tool_name in _WRITE_TOOLS and not _inside(self._location.workspace_root, target):
            if self.crossings.writable(target):
                return target  # F198: the owner allowed this outside folder on its card.
            # WALL owner files / F083: route outside-workspace writes to the Deck.
            raise WorkspaceBoundaryError(
                f"That path is outside this workspace: {target}.", "workspace", target.parent
            )
        if tool_name in _WRITE_TOOLS and target.parent != self._location.cwd:
            create = (
                "Create the missing directory with bash mkdir, then "
                if not target.parent.exists()
                else ""
            )
            # WALL owner files / ADR015: require presence in the exact directory being written.
            raise ToolsetError(
                "Modification requires presence in the file's directory. "
                f"{create}Move to {target.parent} first."
            )
        if (
            self._location.fence_reads
            and tool_name in _READ_TOOLS
            and not _inside(self._location.cwd, target)
        ):
            # WALL owner files / ADR015: honor the delegated read boundary.
            raise WorkspaceBoundaryError(
                f"That path is outside this agent's location. Move to {target} first.", "location"
            )
        return target

    @staticmethod
    def _filesystem(
        root: Path,
        *,
        list_limit: int = 1000,
        search_limit: int = 1000,
        find_limit: int = 1000,
    ) -> FileSystemToolset[Any]:
        # WALL money / ADR015: page tool output before it becomes paid model context.
        return FileSystemToolset(
            allowed_patterns=[],
            denied_patterns=[],
            read_only_patterns=[],
            max_read_lines=2000,
            max_list_results=list_limit,
            max_search_results=search_limit,
            max_find_results=find_limit,
        )

    async def _read(self, arguments: Mapping[str, object]) -> str:
        target = self._preflight("read", arguments.get("path"))
        # M8UP: upstream now returns image/PDF attachments; retain our text-only read.
        if target.is_file():
            with target.open("rb") as source:
                if b"\x00" in source.read(8192):
                    self._emit("read", target)
                    return (
                        f"[Binary file: {target.stat().st_size} bytes. "
                        "Use a binary-aware tool to inspect.]"
                    )
        # M3CL2 walk: models send offset 0 by habit; 0 - 1 read from the last line, so a "read
        # from the top" showed one line and gpt-4.1-mini wandered the file for 27 reads.
        offset = max(1, arguments.get("offset", 1))
        limit = arguments.get("limit", 2000)
        result = await self._filesystem(target.parent).read_file(
            target.name,
            offset=offset - 1,
            limit=limit,
            workspace=LocalWorkspaceBackend(target.parent),
        )
        self._emit("read", target)
        return result

    async def _write(self, arguments: Mapping[str, object]) -> str:
        target = self._preflight("write", arguments.get("path"))
        content = arguments.get("content")
        original = None
        if target.is_file():
            original = target.read_text(encoding="utf-8", errors="replace")
            _refuse_destruction(target, original, content, arguments.get("replace"))
        _refuse_broken_python(target, original, content)
        # Presence (or an allowed outside folder, F198) makes the file's folder the root.
        result = await self._filesystem(target.parent).write_file(
            target.name, content, workspace=LocalWorkspaceBackend(target.parent)
        )
        self._emit("write", target)
        return result

    async def _edit(self, arguments: Mapping[str, object]) -> str:
        target = self._preflight("edit", arguments.get("path"))
        edits = arguments.get("edits")
        original = target.read_text(encoding="utf-8")
        spans: list[tuple[int, int, str]] = []
        for item in edits:
            old_text = item.get("oldText")
            new_text = item.get("newText")
            if not isinstance(old_text, str) or not old_text or not isinstance(new_text, str):
                # WALL owner files / ADR015: an empty search would replace unspecified file bytes.
                raise ValueError("each edit requires nonblank oldText and string newText")
            count = original.count(old_text)
            if count != 1:
                # WALL owner files / ADR015: do not guess which occurrence the model meant to edit.
                # M3CL2 walk: the plain refusal left gpt-4.1-mini retrying the same anchor.
                starts = [match.start() for match in re.finditer(re.escape(old_text), original)]
                lines = ", ".join(str(original.count("\n", 0, start) + 1) for start in starts[:5])
                more = ", …" if count > 5 else ""
                where = f" (lines {lines}{more}); include a neighboring line" if count else ""
                if count and original.rstrip().endswith(old_text.rstrip()):
                    # M3CL2 walk: to add after the last line gpt-4.1-mini sent "    )" twice.
                    where += f", or to add to the end use {_unique_ending(original)!r}"
                if not count:
                    # M3CL2 walk: after "found 0 times" the agent wrote a second test file and
                    # reported the edit as made; name the nearest line to copy instead.
                    first = next((line for line in old_text.splitlines() if line.strip()), "")
                    lines_of = original.splitlines()
                    near = get_close_matches(first, lines_of, n=1, cutoff=0.6)
                    where = (
                        f"; the closest line is {lines_of.index(near[0]) + 1}: {near[0].strip()!r}"
                        if near
                        else ""
                    ) + ". Read the lines you mean to change and copy them exactly"
                # WALL owner files / ADR015: never guess which occurrence was meant.
                raise ToolsetError(
                    f"oldText found {count} times; each replacement must be unique "
                    f"in the original file{where}"
                )
            start = original.index(old_text)
            spans.append((start, start + len(old_text), new_text))
        ordered = sorted(spans)
        if any(left[1] > right[0] for left, right in zip(ordered, ordered[1:], strict=False)):
            # WALL owner files / ADR015: overlapping replacements would corrupt file bytes.
            raise ToolsetError("edit replacements overlap in the original file")
        revised = original
        for start, end, replacement in reversed(ordered):
            revised = revised[:start] + replacement + revised[end:]
        _refuse_destruction(target, original, revised, arguments.get("replace"))
        _refuse_broken_python(target, original, revised)
        expected_hash = hashlib.sha256(original.encode()).hexdigest()[:12]
        result = await self._filesystem(target.parent).edit_file(
            target.name,
            original,
            revised,
            expected_hash=expected_hash,
            workspace=LocalWorkspaceBackend(target.parent),
        )
        self._emit("write", target)
        return result

    async def _grep(self, arguments: Mapping[str, object]) -> str:
        target = self._preflight("grep", arguments.get("path"), default=".")
        if not target.exists():
            # M3CL2 walk: a wrong path answered "No matches found." and the agent concluded the
            # doctor tests did not exist: INCIDENT M3W5B-06's false negative, by another road.
            raise ToolsetError(f"No file or folder {target}.")
        pattern = arguments.get("pattern")
        if arguments.get("literal", False):
            pattern = re.escape(pattern)
        if arguments.get("ignoreCase", False):
            pattern = f"(?i:{pattern})"
        glob = arguments.get("glob") if target.is_dir() else None
        if isinstance(glob, str):
            # INCIDENT M3W5B-06: upstream matches globs with fnmatch, where '**/' needs a folder,
            # so '**/*' missed every file directly in the searched folder; fnmatch's '*' already
            # crosses folders, so '*' is the zero-or-more-folders prefix.
            glob = glob.replace("**/", "*")
        context = arguments.get("context", 0)
        limit = arguments.get("limit", 100)
        # ADR-013 / M8UP: 0.71 dispatches to rg/POSIX grep. Preserve 0.31's
        # Python regex semantics and output without requiring another program.
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            # F156 / ADR-013: retain upstream 0.31's invalid-regex refusal verbatim.
            raise ValueError(f"Invalid regex pattern: {exc}") from exc
        results = []
        truncated = False
        keys = _owner_keys(self._home)
        named = not self.crossings.allowed("credentials")
        private = _private_paths(self._home)
        for path in [target] if target.is_file() else sorted(target.rglob("*")):
            relative = path.relative_to(target)
            if any(part.startswith(".") for part in relative.parts):
                continue
            if glob and not fnmatch.fnmatch(str(relative), glob):
                continue
            resolved = path.resolve()
            if (
                not _inside(target, resolved)
                or any(resolved.is_relative_to(p) for p in private)
                or not resolved.is_file()
            ):
                continue
            if _held(resolved, keys, self._home) or (named and _credential_path(resolved)):
                continue  # M8FC: a search of a folder read the key files inside it.
            try:
                raw = resolved.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:8192]:
                continue
            for number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
                if compiled.search(line):
                    if len(results) >= limit:
                        results.append(f"[... truncated at {limit} matches]")
                        truncated = True
                        break
                    results.append(f"{relative}:{number}:{line}")
            if truncated:
                break
        matches = "\n".join(results) if results else "No matches found."
        self._emit("read", target)
        if context == 0 or not matches or matches.startswith("["):
            return matches
        return await self._grep_context(target, matches, context)

    @staticmethod
    async def _grep_context(
        root: Path,
        matches: str,
        context: int,
    ) -> str:
        intervals: dict[str, list[tuple[int, int]]] = {}
        for line in matches.splitlines():
            try:
                path, raw_line, _ = line.rsplit(":", 2)
                line_number = int(raw_line)
            except (ValueError, TypeError):
                continue
            intervals.setdefault(path, []).append(
                (max(1, line_number - context), line_number + context)
            )
        blocks: list[str] = []
        folder = root if root.is_dir() else root.parent
        filesystem = PydanticHarnessToolset._filesystem(root)
        workspace = LocalWorkspaceBackend(folder)
        for path, ranges in intervals.items():
            merged: list[list[int]] = []
            for start, end in sorted(ranges):
                if merged and start <= merged[-1][1] + 1:
                    merged[-1][1] = max(merged[-1][1], end)
                else:
                    merged.append([start, end])
            for start, end in merged:
                text = await filesystem.read_file(
                    path if root.is_dir() else root.name,
                    offset=start - 1,
                    limit=end - start + 1,
                    workspace=workspace,
                )
                if root.is_file():
                    text = text.replace(f"[{root.name} |", "[. |", 1)
                blocks.append(text)
        return "\n--\n".join(blocks) if blocks else matches

    async def _find(self, arguments: Mapping[str, object]) -> str:
        target = self._preflight("find", arguments.get("path"), default=".")
        pattern = arguments.get("pattern")
        limit = arguments.get("limit", 1000)
        result = await self._filesystem(target, find_limit=limit).find_files(
            pattern, path=".", workspace=LocalWorkspaceBackend(target)
        )
        self._emit("read", target)
        keys = _owner_keys(self._home)
        named = not self.crossings.allowed("credentials")
        # M8FC: a search started above a key folder listed what is inside it.
        return "\n".join(
            line
            for line in result.splitlines()
            if not _held(found := (target / line).resolve(), keys, self._home)
            and not (named and _credential_path(found.parent / "any"))
        )

    async def _ls(self, arguments: Mapping[str, object]) -> str:
        target = self._preflight("ls", arguments.get("path"), default=".")
        limit = arguments.get("limit", 500)
        result = await self._filesystem(target, list_limit=limit).list_directory(
            ".", workspace=LocalWorkspaceBackend(target)
        )
        self._emit("read", target)
        return result

    async def _bash(self, arguments: Mapping[str, object]) -> str:
        timeout = arguments.get("timeout")
        tools = self.crossings.tools
        if tools is not None and (call := tools.call(arguments.get("command"))):
            # A-084: a tool the saved bundle declares is the owner's code, not a crossing; it
            # runs outside this fence with its vault's keys. Every other command meets the walls.
            result = await tools.run(
                call,
                cwd=self._location.cwd,
                timeout=float(timeout) if timeout is not None else None,
            )
            self._emit("write", self._location.cwd)
            return result
        shell, ctx, wrapped = self._shell_command(arguments)
        run = asyncio.ensure_future(
            shell.run_command(
                ctx, wrapped, timeout_seconds=float(timeout) if timeout is not None else None
            )
        )
        try:
            result = await asyncio.shield(run)
        except asyncio.CancelledError:
            # INCIDENT F135 (M3EX-13): a stopped turn takes its foreground command with it;
            # upstream waits for the command's own session to exit on cancellation.
            _kill_command_group(wrapped.rsplit(" ", 1)[1])
            await asyncio.gather(run, return_exceptions=True)
            raise
        finally:
            await shell.__aexit__()
        self._emit("write", self._location.cwd)
        root = self._location.workspace_root
        if key := self._key_refused(result):
            # M8FC: the kernel's refusal names no reason; say it is a key, not a write wall.
            result += "\n" + _KEYS_REMEDY.format(path=key)
        elif (
            "operation not permitted" in result.lower() or "read-only file system" in result.lower()
        ):
            # F134 (M3EX-02): the sandbox's refusal names the movement remedy.
            result += "\n" + _SHELL_WRITE_REMEDY.format(location=self._location.cwd)
        if _NO_NETWORK.search(result):
            # F197 (M4W1B hour): a fresh clone's first test run needs downloads; say who can.
            result += "\n" + _SHELL_NETWORK_REMEDY.format(
                location=self._location.cwd, command=arguments.get("command")
            )
        for missing in (
            found.group(1) for pattern in _MISSING_PATHS for found in pattern.finditer(result)
        ):
            if self._location.cwd != root and (root / missing).exists():
                # INCIDENT M3W5B-02, walked again in M3CL2: from tests/, the user's
                # `.venv/bin/python -m pytest tests/...` was "no such file", and the agent built a
                # venv in tests/ and reported pytest missing. Name where the path is.
                result += (
                    f"\n{missing} is in the repository root {root}; run a command written from "
                    f"the root as: cd {root} && {arguments.get('command')}"
                )
                break
        return result

    def _key_refused(self, result: str) -> Path | None:
        """The listed path a command's output says the fence refused, if it says so."""
        names = (
            found.group(1).strip()
            for pattern in _REFUSED_PATHS
            for found in pattern.finditer(result)
        )
        return next((key for name in names if (key := self._key_named(name))), None)

    def _key_named(self, name: str) -> Path | None:
        hit = (self._location.cwd / name).resolve()
        if key := _held(hit, set(self._denied), self._home):
            return key
        parts = Path(name).parts
        return next(
            (
                key
                for key in self._denied
                # A workspace folder holding it; or, after a `cd` this tool cannot see, its end.
                if (hit in key.parents and self._location.workspace_root in hit.parents)
                or (not Path(name).is_absolute() and key.parts[-len(parts) :] == parts)
            ),
            None,
        )

    async def _start_shell(self, arguments: Mapping[str, object]) -> str:
        shell, ctx, wrapped = self._shell_command(arguments)
        try:
            result = await shell.start_command(ctx, wrapped)
        except BaseException:
            await shell.__aexit__()
            raise
        if "\nID: " not in result:
            await shell.__aexit__()
            # A-069: retain only a successfully launched upstream process handle.
            raise ToolsetError(result)
        command_id = result.rsplit("ID: ", 1)[1].strip()
        self._background_shells[command_id] = (shell, ctx)
        self._emit("write", self._location.cwd)
        return f"Started background shell. ID: {command_id}. Use read_shell or stop_shell."

    async def _read_shell(self, arguments: Mapping[str, object]) -> str:
        command_id = str(arguments.get("command_id", ""))
        handle = self._background_shells.get(command_id)
        if handle is None:
            # A-069: a shell handle belongs to its originating thread.
            raise ToolsetError("No background shell with that ID in this thread.")
        shell, ctx = handle
        result = await shell.check_command(ctx, command_id)
        if key := self._key_refused(result):
            result += "\n" + _KEYS_REMEDY.format(path=key)  # M8FC: as a foreground command
        return result

    async def _stop_shell(self, arguments: Mapping[str, object]) -> str:
        command_id = str(arguments.get("command_id", ""))
        handle = self._background_shells.get(command_id)
        if handle is None:
            # A-069: stopping a shell requires this thread's retained handle.
            raise ToolsetError("No background shell with that ID in this thread.")
        shell, ctx = handle
        return await shell.stop_command(ctx, command_id)

    def _outside_directory(self, command: str) -> Path | None:
        try:
            tokens = shlex.split(command)
        except ValueError:
            return None
        for token in tokens:
            if token.startswith(("/", "~", ".")):
                target = (self._location.cwd / Path(token).expanduser()).resolve()
                if target.is_dir() and not _inside(self._location.workspace_root, target):
                    return target
        return None

    def _shell_command(
        self, arguments: Mapping[str, object]
    ) -> tuple[ShellToolset, RunContext[Any], str]:
        command = arguments.get("command")
        if not isinstance(command, str) or not command.strip():
            # A-069: the saved or interactive shell must name actual work.
            raise ToolsetError("A shell command is required.")
        remote = self.crossings.allowed("remote")
        if _BOUNDARY_COMMAND.search(command) and not remote:
            # WALL owner files / ADR015: shell tools cannot publish or escape the project grant.
            raise WorkspaceBoundaryError(
                "That command may leave this project or change remote state. "
                "Ask the owner to run it explicitly outside Osimos.",
                "remote",
            )
        if _CREDENTIAL_COMMAND.search(command) and not self.crossings.allowed("credentials"):
            # WALL credentials / ADR015: shell output must not read credential stores.
            raise WorkspaceBoundaryError(
                "That command may expose credentials. Ask the owner before reading them.",
                "credentials",
            )
        if _GIT_COMMIT.search(command) and (parameter := _positional_parameter(command)):
            # INCIDENT M3W5B-07: "$100" in a double-quoted message reached git as nothing.
            raise ToolsetError(
                f"Refused: the shell would turn {parameter} in this commit message into nothing. "
                "Put the message in single quotes so it reaches git as typed."
            )
        if self._location.fence_reads and (outside := self._outside_directory(command)):
            # WALL owner files / M3SF: a fenced agent never walks directories beyond its root.
            raise WorkspaceBoundaryError(
                f"That command reaches outside this workspace: {outside}. "
                f"Stay inside {self._location.workspace_root}.",
                "location",
            )
        linux = sys.platform == "linux"
        sandbox = (
            Path(shutil.which("bwrap") or "/usr/bin/bwrap")
            if linux
            else Path("/usr/bin/sandbox-exec")
        )
        if not sandbox.is_file():
            # WALL owner files / ADR015: never run an unfenced shell when sandboxing is absent.
            raise ToolsetError(
                "Secure shell is unavailable on this host; use read, edit, and write instead."
            )
        quoted_location = json.dumps(str(self._location.cwd))
        if self._scratch is None:
            # M3SF / M3EX-09: tool scratch (pytest, uv locks) stays out of the owner's repo.
            self._scratch = Path(tempfile.mkdtemp(prefix="osimos-shell-")).resolve()
        repository = repository_root(self._location.cwd) if _GIT_COMMAND.search(command) else None
        # v2.125: git on the enclosing repository works from any folder inside it; _bash
        # logs it with WHERE like every action.
        git_writes = ""
        paths: list[Path] = []
        if repository is not None:
            git_dir = Path(
                subprocess.check_output(
                    ["git", "-C", str(repository), "rev-parse", "--absolute-git-dir"], text=True
                ).strip()
            )
            paths = [git_dir]
            if (git_dir / "commondir").is_file():
                # F154: each worktree owns its index and a private branch namespace,
                # never another worktree's index or the owner's branch refs.
                common = (git_dir / (git_dir / "commondir").read_text().strip()).resolve()
                paths.extend(
                    (
                        common / "objects",
                        common / "refs/heads/osimos-worktrees" / git_dir.name,
                        common / "logs/refs/heads/osimos-worktrees" / git_dir.name,
                    )
                )
            git_writes = "".join(f"(subpath {json.dumps(str(path))}) " for path in paths)
        environment_dir = project_environment(self._location.cwd, self._location.workspace_root)
        # F197 (M4W1B hour): from tests/ the agent could not create the project's .venv; like
        # git's folder, the project's environment is writable from any folder inside it.
        environment_target = environment_dir or _project_venv(
            self._location.cwd, self._location.workspace_root
        )
        environment_writes = (
            ""
            if environment_target is None
            else f"(subpath {json.dumps(str(environment_target))}) "
        )
        # F198: outside folders the owner allowed on a boundary card.
        crossed_writes = "".join(
            f"(subpath {json.dumps(str(folder))}) " for folder in self.crossings.folders()
        )
        # SD-174: on macOS a project's own .env stays readable to the shell, as published, so
        # a dev server or test that loads it starts; Linux keeps its workspace walk (0.1.92).
        self._denied = denied = sorted(
            _denied_reads(self._location.workspace_root, self._home)
            if linux
            else _owner_keys(self._home)
        )
        # M8FC: Seatbelt follows names, so the list also refuses renaming or linking a listed
        # path, or renaming a folder above it, into a name the list does not hold. Size and
        # dates stay readable; that was for git and a tracked .env.example, which since SD-174
        # only Linux lists.
        # json.dumps writes a non-ASCII letter as \u00e9, which Seatbelt reads as another name.
        denied_reads = "".join(
            f"(literal {quoted}) (subpath {quoted}) "
            for quoted in (json.dumps(str(path), ensure_ascii=False) for path in denied)
        )
        denied_moves = "".join(
            f"(literal {json.dumps(str(path), ensure_ascii=False)}) "
            for path in sorted({above for path in denied for above in path.parents})
        )
        # A Symphony's settings file is denied before it exists; bubblewrap cannot do this.
        settings = re.escape(str(self._home / "symphonies"))
        profile = (
            "(version 1) (deny default) (allow process*) (allow file-read*) "
            "(allow sysctl-read) (allow mach-lookup) "
            f"(allow file-write* (literal {quoted_location}) (subpath {quoted_location}) "
            f"{git_writes}{environment_writes}{crossed_writes}"
            '(literal "/dev/null"))'
            f" (allow file-write* (subpath {json.dumps(str(self._scratch))}))"
            f" (deny file-read-data file-write* {denied_reads}"
            f'(regex #"^{settings}/[^/]+/env$"))'
            f" (deny file-write-unlink {denied_moves})"
            # WALL credentials / A-084: workflow key values are read by bundle tools only.
            + "".join(f" (deny file-read* (subpath {json.dumps(str(v))}))" for v in self._vaults)
            # F198: the owner allowed this thread's remote crossing on its card.
            + (" (allow network*)" if remote else "")
        )
        # F135 (M3EX-13): the EXIT trap keeps zsh as the group's parent, named by its $0
        # marker, so a cancelled turn can stop exactly this command.
        marker = f"osimos-command-{generate_ulid()}"
        # M3W5B-02: from a subfolder, python and pytest still resolve to the project's .venv;
        # set after the login profile, which reorders PATH on macOS.
        activate = (
            ""
            if environment_dir is None
            else f"export VIRTUAL_ENV={shlex.quote(str(environment_dir))} "
            f'PATH={shlex.quote(str(environment_dir / "bin"))}:"$PATH"; '
        )
        script = shlex.quote(f"trap : EXIT; {activate}{command}")
        wrapped = f"{sandbox} -p {shlex.quote(profile)} /bin/zsh -lc {script} {marker}"
        if linux:
            # WALL owner files / ADR-015, F217: the same location exceptions as Seatbelt.
            writable = [self._location.cwd, self._scratch, *paths, *self.crossings.folders()]
            if environment_target is not None:
                writable.append(environment_target)
            arguments = linux_fence(writable=writable, remote=remote)
            deny_paths(arguments, set(denied), scratch=self._scratch)
            redirect = ""
            policy = self._scratch / "network.bpf"
            if not policy.exists():
                network_filter(policy)
            arguments.extend(("--ro-bind", str(policy), str(policy)))
            if not remote:
                arguments.extend(("--seccomp", "3"))
                redirect = f"3<{shlex.quote(str(policy))} "
            wrapped = shlex.join(
                [
                    *arguments,
                    "/bin/bash",
                    "--noprofile",
                    "--norc",
                    "-c",
                    f"trap : EXIT; {activate}{command}",
                    marker,
                ]
            )
            wrapped = redirect + wrapped
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
            "LANG": os.environ.get("LANG", "en_US.UTF-8"),
            "TMPDIR": str(self._scratch),
            "NO_COLOR": os.environ.get("NO_COLOR", "1"),
            # F197 (M4W1B hour): uv's cache in ~/.cache is outside the walls; the scratch is not.
            "XDG_CACHE_HOME": str(self._scratch / "cache"),
        }
        # F177 (M4AH): code the agent runs reads the app's home, never the owner's ~/.nocturne.
        environment["OSIMOS_HOME"] = str(self._home)
        for optional in ("LC_ALL", "TERM"):
            if value := os.environ.get(optional):
                environment[optional] = value
        shell = ShellToolset(
            allowed_commands=[],
            denied_commands=[],
            denied_operators=[],
            default_timeout=2_147_483.0,  # WALL money / ADR-015: launched process lifetime.
            max_output_chars=200_000,  # WALL money / F034: tool output enters paid context.
            persist_cwd=False,
            allow_interactive=False,
            env=environment,
        )
        ctx = RunContext(
            deps=None,
            model=None,
            usage=RunUsage(),
            workspace=Workspace(LocalWorkspaceBackend(self._scratch, env=environment)),
        )
        # Upstream's job metadata stays disposable, as the old temporary output files did.
        return shell, ctx, f"cd {shlex.quote(str(self._location.cwd))} && {wrapped}"


def message_tokens(messages) -> int:
    """The cl100k size of a request's messages, for the turn budget (M3CL2)."""
    return estimate_token_count(messages, cl100k_token_count)


def own_history(messages):
    """D.2 153: worker returns do not contribute to the main thread's fill."""
    return [
        replace(
            message,
            parts=[
                part
                for part in message.parts
                if not isinstance(part, ToolReturnPart) or part.tool_name != "delegate_task"
            ],
        )
        if isinstance(message, ModelRequest)
        else message
        for message in messages
    ]


def located_transcript(messages):
    """SD-072: label each message with an id and the folder the agent stood in for it."""
    lines, locations, location = [], {}, None
    for index, message in enumerate(messages):
        # A request records the location it was given; a restored turn carries its stamp.
        location = (
            rendered_location(getattr(message, "instructions", None))
            or (message.metadata or {}).get("location")
            or location
        )
        if text := _format_messages([message]):
            lines.append(f"[m{index}]\n{text}")
            locations[f"m{index}"] = location
    return "\n".join(lines), locations


class CompactionPolicy(BaseModel):
    """Per-thread strategy and model-portable fill policy, persisted in the journal."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    strategy: Literal["truncate", "memories-then-drop", "human-and-final-only"] = (
        "memories-then-drop"
    )
    policy: Literal["performance", "cost"] = "performance"
    # D.2 153: the trigger is a finite fraction of the active model's window.
    fraction: float = Field(default=0.8, gt=0, lt=1, allow_inf_nan=False)
    # D.2 177 (v2.133): the last share of the conversation is kept word for word.
    keep: float = Field(default=0.2, ge=0, lt=1, allow_inf_nan=False)
    instructions: str = COMPACTION_SUMMARY_PROMPT
    manual_instructions: bool = False
    plan: bool = False

    @model_validator(mode="before")
    @classmethod
    def recognize_legacy_instructions(cls, values):
        # Older journals copied the shipped words into every policy, including unedited ones.
        if isinstance(values, dict) and "manual_instructions" not in values:
            words = values.get("instructions")
            if isinstance(words, str) and words != COMPACTION_SUMMARY_PROMPT:
                shipped = "a4455b0172d14dc961ce4c7c7d56dc1233b5239915af9895d6b00061bfa52f1d"
                return {
                    **values,
                    "manual_instructions": hashlib.sha256(words.encode()).hexdigest() != shipped,
                }
        return values


class PlanCompactionQuestions(Exception):
    def __init__(self, questions):
        self.questions = questions
        super().__init__(
            "Before I compact this plan:\n"
            + "\n".join(f"{index}. {question}" for index, question in enumerate(questions, 1))
        )


class _HumanFinalCompaction(SlidingWindowCompaction):
    """Our drop strategy in the package slot; pins, pair safety and receipts are upstream."""

    async def compact(self, messages, ctx):
        # Keep the in-flight tool exchange intact, as well as the last final answer.
        cutoff = find_safe_cutoff(messages, 1)
        final = next(
            (
                message
                for message in reversed(messages)
                if isinstance(message, ModelResponse)
                and any(isinstance(part, TextPart) for part in message.parts)
                and not any(isinstance(part, ToolCallPart) for part in message.parts)
            ),
            None,
        )
        retained = []
        for index, message in enumerate(messages):
            if index >= cutoff or message is final:
                retained.append(message)
            elif isinstance(message, ModelRequest):
                parts = [
                    part
                    for part in message.parts
                    if isinstance(part, (UserPromptPart, SystemPromptPart))
                    and not is_receipt_part(part)
                ]
                if parts:
                    retained.append(
                        message if parts == message.parts else replace(message, parts=parts)
                    )
        retained = reinject_pinned(messages, retained)
        if self._without_receipts(retained) == self._without_receipts(messages):
            return messages
        retained = self._without_receipts(retained)
        return [self._receipt_message(self._dropped_messages(messages, retained), ctx), *retained]


class _PreparedSummary(SummarizingCompaction):
    summary: str = ""

    async def _summarize(self, messages, ctx, *, previous_summary=None):
        return self.summary


def _dropped_positions(messages, retained):
    # Equal messages can straddle a cut. The window keeps original objects from the tail.
    remaining = Counter(map(id, retained))
    dropped = set()
    for index in reversed(range(len(messages))):
        identity = id(messages[index])
        if remaining[identity]:
            remaining[identity] -= 1
        else:
            dropped.add(f"m{index}")
    return dropped


class _MemoryStrategy:
    def __init__(self, owner):
        self.owner = owner

    @with_home_prompts(lambda strategy: getattr(strategy.owner.agent, "prompt_home", None))
    async def compact(self, messages, ctx):
        owner = self.owner
        if owner.completed:
            return messages
        before = estimate_context_tokens(messages, cl100k_token_count)
        options = dict(
            max_messages=1,
            keep_tokens=max(1, int(before * owner.policy.keep)),
            tokenizer=cl100k_token_count,
            receipts=True,
            preserve_first_user_message=False,
        )
        strategy = owner.policy.strategy
        # v2.133 amends v2.118a: memories first, then the rest summarized, the tail kept.
        summarized = strategy == "memories-then-drop"
        engine = (
            _PreparedSummary(**options)
            if summarized
            else SlidingWindowCompaction(**options)
            if strategy == "truncate"
            else _HumanFinalCompaction(**options)
        )
        # A no-op must not manufacture extraction events on every subsequent tool step.
        if summarized:
            if find_token_cutoff(messages, options["keep_tokens"], cl100k_token_count) <= 0:
                return messages
            proposed = await SlidingWindowCompaction(**options).compact(messages, ctx)
        else:
            proposed = await engine.compact(messages, ctx)
            if proposed == messages:
                return messages
        dropped = _dropped_positions(messages, proposed)
        started = {
            "event_kind": "compaction_started",
            "before_tokens": before,
            "strategy": strategy,
        }
        if dropped:
            await owner.emit.event(started)
        owner.original_history = list(messages)
        history = own_history(messages)
        transcript, locations = located_transcript(history)
        journal = owner.journal
        pending = journal.plan_compaction(str(ctx.deps.thread_id))
        if owner.policy.plan and pending.get("status") != "answered":
            questions = pending.get("questions") if pending.get("status") == "waiting" else None
            if questions is None:
                questions = await owner.agent.compaction_questions(
                    transcript,
                    model=ctx.model,
                    usage=ctx.usage,
                    model_settings=owner.model_settings,
                    on_result=owner.on_result,
                )
                journal.append_plan_compaction(
                    str(ctx.deps.thread_id), status="waiting", questions=questions
                )
            # WALL attention / PLAN M6CP: preserve the plan until its questions are answered.
            raise PlanCompactionQuestions(questions)
        if owner.policy.plan:
            transcript += "\nPlan clarification before compaction:\n" + json.dumps(pending)
        thread = str(ctx.deps.thread_id)
        if owner.service is None:
            if summarized:
                template = wording("compaction.summary")
                if owner.policy.manual_instructions:
                    template += "\n" + owner.policy.instructions.replace("{", "{{").replace(
                        "}", "}}"
                    )
                if owner.policy.plan:
                    template += "\nPlan clarification: " + json.dumps(pending).replace(
                        "{", "{{"
                    ).replace("}", "}}")
                proposed = await SummarizingCompaction(
                    **options, summary_prompt=template, model_settings=owner.model_settings
                ).compact(messages, ctx)
            if proposed == messages:
                return messages
            owner.history, owner.completed = proposed, True
            journal.append_compaction_history(
                thread, owner.emit.run_id, to_jsonable_python(proposed)
            )
            if owner.policy.plan:
                journal.append_plan_compaction(
                    thread,
                    status="completed",
                    questions=pending["questions"],
                    answer=pending["answer"],
                )
            await owner.emit.event(
                {
                    "event_kind": "compaction_completed",
                    "before_tokens": before,
                    "after_tokens": estimate_token_count(proposed, cl100k_token_count),
                    "strategy": "summarize" if summarized else strategy,
                }
            )
            return proposed
        project, location = journal.thread_feet(thread)
        segment = ConversationExtraction(
            principal_id=owner.service._principal_id,
            host="harness",
            thread=thread,
            reason="compaction",
            tail=owner.emit.run_id,
            machine_id=owner.service._machine_id,
            project_key=project,
            location=location,
            instructions=owner.policy.instructions if owner.policy.manual_instructions else None,
            manual_instructions=owner.policy.manual_instructions,
            fallback_instructions=wording("compaction.summary")
            if edited("compaction.summary")
            else None,
            memory_size=owner.service._agent.memory_max_tokens,
            clarification=json.dumps(pending) if owner.policy.plan else None,
            messages=[
                SegmentMessage(
                    id=f"m{i}",
                    text=text,
                    location=locations.get(f"m{i}"),
                    role="assistant"
                    if isinstance(message, ModelResponse)
                    else "tool"
                    if any(isinstance(part, ToolReturnPart) for part in message.parts)
                    else "user",
                )
                for i, message in enumerate(history)
                if (text := _format_messages([message]))
            ],
        )
        deferred = False
        extracted = False
        extraction_error = None
        event_uid = generate_ulid()
        try:
            result = await owner.service.submit(segment)
        except (SpineTransportError, SpineResponseError) as exc:
            if isinstance(exc, SpineResponseError) and exc.status_code not in {
                403,
                404,
                408,
                429,
                500,
                502,
                503,
                504,
            }:
                raise
            if not dropped:
                return messages
            if isinstance(exc, ExtractorSettingsError):
                extraction_error = exc.public_message
            queued = [message for message in segment.messages if message.id in dropped]
            if queued and not isinstance(exc, ExtractorKeyMissing):
                if owner.service._outbox is None:
                    raise
                payload = {
                    "segment": segment.model_copy(update={"messages": queued}).model_dump(
                        mode="json", exclude_none=True
                    ),
                    "event_uid": event_uid,
                }
                if isinstance(exc, ExtractorSettingsError):
                    payload["blocked_configuration"] = exc.configuration
                owner.service._outbox.enqueue(
                    "extraction", "Conversation waiting for memory extraction", payload
                )
                deferred = True
            result = ConversationResult(
                thread=thread, tail=owner.emit.run_id, cards=[], duplicate_count=0
            )
        else:
            extracted = True
            if summarized:
                engine.summary = result.working_summary + "\n\n" + "\n".join(result.open_loops)
                proposed = await engine.compact(messages, ctx)
                summarized_drops = _dropped_positions(messages, proposed)
                if summarized_drops and not dropped:
                    await owner.emit.event(started)
                dropped = summarized_drops
        if not dropped:
            return messages
        owner.completed = True
        owner.history = proposed
        generation = result.policy
        owner.journal.append_compaction_history(
            str(ctx.deps.thread_id),
            owner.emit.run_id,
            to_jsonable_python(proposed),
        )
        owner.journal.append_compaction_record(
            str(ctx.deps.thread_id),
            {
                "run_id": owner.emit.run_id,
                "event_uid": event_uid,
                "strategy": strategy,
                "extraction_deferred": deferred,
                **({"extraction_error": extraction_error} if extraction_error else {}),
                **(
                    {"model": result.model, "fallback_from": result.fallback_from}
                    if result.fallback_from
                    else {}
                ),
                "span": [
                    {"id": f"m{index}", "text": text, "kept": f"m{index}" not in dropped}
                    for index, message in enumerate(history)
                    if (text := _format_messages([message]))
                ],
                "facts": result.facts,
                "working_summary": result.working_summary,
                "policy": generation,
                "plan_clarification": pending if owner.policy.plan else None,
            },
        )
        if owner.policy.plan:
            journal.append_plan_compaction(
                str(ctx.deps.thread_id),
                status="completed",
                questions=pending["questions"],
                answer=pending["answer"],
            )
        await owner.emit.event(
            {
                "event_kind": "compaction_memories",
                "candidate_count": len(result.cards),
                "working_summary": result.working_summary,
                "open_loops": result.open_loops,
            }
        )
        await owner.emit.event(
            {
                "event_kind": "compaction_completed",
                "before_tokens": before,
                "after_tokens": estimate_token_count(proposed, cl100k_token_count),
                "event_uid": event_uid,
                "strategy": strategy,
            }
        )
        if not extracted:
            return proposed
        try:
            await owner.service.notify_compaction(event_uid, ctx.deps.thread_id, transcript, result)
        except SpineClientError:
            await owner.emit.event(
                {
                    "event_kind": "compaction_optimizer_unavailable",
                    "message": "History compacted; the Palace could not start optimization.",
                }
            )
        return proposed


class MemoryCompaction(TieredCompaction):
    """Upstream escalation/usage accounting with our queue-before-drop strategy."""

    def __init__(
        self,
        service,
        emit,
        window=None,
        on_result=None,
        *,
        policy=None,
        model_settings=None,
        journal=None,
        agent=None,
    ):
        self.policy = policy or CompactionPolicy()
        self.service, self.emit, self.on_result = service, emit, on_result
        self.journal = journal if journal is not None else service._journal
        self.agent = agent if agent is not None else getattr(service, "_agent", None)
        self.model_settings = model_settings
        self.completed = False
        self.history = []
        self.original_history = []
        super().__init__(
            tiers=[_MemoryStrategy(self)],
            target_fraction=self.policy.fraction,
            context_window=window,
            tokenizer=cl100k_token_count,
        )

    def compaction_transcript_handle(self):
        return self.emit.run_id

    async def before_model_request(self, ctx, request_context):
        messages = request_context.messages
        worker_tokens = estimate_token_count(messages, self.tokenizer) - estimate_token_count(
            own_history(messages),
            self.tokenizer,
        )
        # D.2 153: worker bulk cannot cause the main thread's entropy event.
        own_tokens = (
            estimate_context_tokens(
                messages,
                self.tokenizer,
                model_request_parameters=request_context.model_request_parameters,
            )
            - worker_tokens
        )
        target = self._target(request_context.model)
        if target is None or own_tokens <= target:
            return request_context
        return await super().before_model_request(ctx, request_context)

    async def manual(self, messages, *, model, deps, usage):
        return await compact_now(
            self.tiers[0],
            list(messages),
            model=model,
            deps=deps,
            usage=usage,
            tokenizer=self.tokenizer,
        )
