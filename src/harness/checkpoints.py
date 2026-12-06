"""ADR-016: a shadow git directory over the workspace, outside its real history."""

import asyncio
import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
from contextlib import contextmanager, suppress
from itertools import islice
from pathlib import Path

DEFAULT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_FILES = 4096
DEFAULT_TIMEOUT_SECONDS = 2.0


class CheckpointSkipped(Exception):
    """A turn can proceed without a rewind point."""


class WorkspaceCheckpoints:
    def __init__(
        self,
        root: Path,
        max_bytes: int = DEFAULT_MAX_BYTES,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_files: int = DEFAULT_MAX_FILES,
    ) -> None:
        self.root = root
        self.max_bytes = max_bytes
        self.timeout_seconds = timeout_seconds
        self.max_files = max_files
        self._writer_fd: int | None = None

    def _directory(self, workspace: str) -> Path:
        return self.root / hashlib.sha256(os.fsencode(workspace)).hexdigest()

    def _git(self, workspace: str, *arguments: str, paths: bytes | None = None) -> str:
        directory = self._directory(workspace)
        result = subprocess.run(
            [
                "git",
                f"--git-dir={directory}",
                f"--work-tree={workspace}",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "gc.auto=0",
                "-c",
                "user.name=Osimos checkpoints",
                "-c",
                "user.email=checkpoint@localhost",
                *arguments,
            ],
            cwd=workspace,
            capture_output=True,
            input=paths,
            env={**os.environ, "GIT_INDEX_FILE": str(directory / "capture-index")},
            pass_fds=() if self._writer_fd is None else (self._writer_fd,),
        )
        if not (paths is not None and result.returncode == 1):
            result.check_returncode()
        return os.fsdecode(result.stdout).removesuffix("\n")

    async def capture(self, workspace: str, message: str) -> tuple[str, str | None]:
        """One deadline covers enumeration, filesystem reads, Git and its clean filters."""
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-IS",
            __file__,
            str(self.root),
            workspace,
            message,
            str(self.max_bytes),
            str(self.max_files),
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            stdout, _ = await asyncio.wait_for(child.communicate(), self.timeout_seconds)
        except (TimeoutError, asyncio.CancelledError) as exc:
            # Git handles TERM by releasing its index lock. Include any filter descendants.
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(child.pid, sig)
                except ProcessLookupError:
                    break
                if sig == signal.SIGTERM:
                    await asyncio.sleep(0.05)
            # A filesystem stalled in the kernel must not hold the turn during reaping.
            with suppress(TimeoutError):
                await asyncio.wait_for(child.wait(), 0.1)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise CheckpointSkipped(
                f"the {self.timeout_seconds:g}-second time limit expired."
            ) from exc
        if child.returncode == 2 and stdout:
            reason, folder = json.loads(stdout)
            label = "the workspace"
            if folder is not None:
                directory = self._directory(folder)
                directory.mkdir(exist_ok=True)
                with suppress(FileExistsError):
                    (directory / "size-warning").touch(exist_ok=False)
                    label = " ".join(
                        os.fsencode(folder).decode("utf-8", "backslashreplace").splitlines()
                    )
            raise CheckpointSkipped(f"{label} {reason}")
        if child.returncode or not stdout.strip():
            raise CheckpointSkipped("Git could not save the workspace.")
        commit, _, head = stdout.decode().strip().partition(" ")
        return commit, head or None

    def _check_size(self, workspace: str) -> None:
        # Git collects and sorts the untracked tree even when ls-files stdout is piped.
        # Enumerate lazily and let Git decide ignore rules for one small batch at a time.
        unreadable = 0

        def unreadable_count():
            return f"{unreadable} unreadable " + ("entry" if unreadable == 1 else "entries")

        def limit(kind):
            detail = f" ({unreadable_count()} skipped)" if unreadable else ""
            return CheckpointSkipped(f"exceeds the checkpoint {kind} limit{detail}.")

        def children(directory):
            nonlocal unreadable
            try:
                with os.scandir(directory) as entries:
                    yield from (entry for entry in entries if entry.name != ".git")
            except PermissionError:
                unreadable += 1
            except (FileNotFoundError, NotADirectoryError):
                pass

        pending = [children(workspace)]

        def entries():
            while pending:
                entry = next(pending[-1], None)
                if entry is None:
                    pending.pop()
                else:
                    yield entry

        inspected = size = 0
        has_index = (self._directory(workspace) / "capture-index").is_file()
        indexed_tree = None
        try:
            while batch := list(islice(entries(), 256)):
                inspected += len(batch)
                if inspected > self.max_files:
                    raise limit("file-count")
                names = ["./" + os.path.relpath(e.path, workspace) for e in batch]
                ignored = self._git(
                    workspace,
                    "check-ignore",
                    "-z",
                    "--stdin",
                    paths=b"".join(os.fsencode(name) + b"\0" for name in names),
                )
                excluded = set(ignored.split("\0"))
                pruned = []
                for entry, name in zip(batch, names, strict=True):
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if name in excluded or os.path.exists(os.path.join(entry.path, ".git")):
                                if has_index:
                                    pruned.append(name)
                            else:
                                pending.append(children(entry.path))
                        elif name not in excluded:
                            size += entry.stat(follow_symlinks=False).st_size
                            if size > self.max_bytes:
                                raise limit("size")
                    except PermissionError:
                        unreadable += 1
                    except (FileNotFoundError, NotADirectoryError):
                        continue
                if pruned:
                    # A new ignore rule or nested project cannot hide already tracked files.
                    indexed_tree = indexed_tree or self._git(workspace, "write-tree")
                    records = self._git(
                        workspace,
                        "--literal-pathspecs",
                        "ls-tree",
                        "-z",
                        indexed_tree,
                        "--",
                        *pruned,
                    )
                    for record in records.split("\0"):
                        mode, _, path = record.partition("\t")
                        if mode.startswith("040000 tree "):
                            pending.append(children(os.path.join(workspace, path)))
        finally:
            for directory in pending:
                directory.close()

        if unreadable:
            raise CheckpointSkipped(f"contains {unreadable_count()}.")

    @contextmanager
    def _index(self, workspace: str):
        """Only promote a completed index. Git inherits the writer lock through termination."""
        directory = self._directory(workspace)
        directory.mkdir(parents=True, exist_ok=True)
        index = directory / "capture-index"
        complete = directory / "complete-index"
        fd = os.open(directory, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self._writer_fd = fd
            self._git(workspace, "init", "--quiet")
            # No writer of this private index survives the flock. Leave Git's index.lock alone.
            index.with_suffix(".lock").unlink(missing_ok=True)
            index.unlink(missing_ok=True)
            if complete.exists():
                shutil.copyfile(complete, index)
            elif self._git(workspace, "rev-parse", "--revs-only", "HEAD"):
                self._git(workspace, "read-tree", "HEAD")
            yield
            os.replace(index, complete)
        finally:
            self._writer_fd = None
            os.close(fd)

    def _snapshot(self, workspace: str, message: str, *, bounded: bool = False) -> str:
        """Preserve nonignored file state without moving the real repo's HEAD or index."""
        if bounded:
            self._check_size(workspace)
        self._git(workspace, "add", "--all", "--", ".")
        self._git(workspace, "commit", "--quiet", "--allow-empty", "-m", message)
        return self._git(workspace, "rev-parse", "HEAD")

    def restore(self, workspace: str, checkpoint: str) -> str:
        """Retain the abandoned file state before restoring the selected turn."""
        with self._index(workspace):
            abandoned = self._snapshot(workspace, "Before rewind")
            self._git(workspace, "read-tree", "--reset", "-u", checkpoint)
        return abandoned

    @staticmethod
    def repository_head(workspace: str) -> str | None:
        """M3W6B-49: the real repository's HEAD, so a rewind can name commits it leaves in place."""
        result = subprocess.run(
            ["git", "-C", workspace, "rev-parse", "--verify", "--quiet", "HEAD"],
            capture_output=True,
            text=True,
        )
        return result.stdout.strip() or None if result.returncode == 0 else None

    @staticmethod
    def commits_since(workspace: str, head: str) -> list[str]:
        """The real repository's commits after `head`, newest first, as `<short sha> <subject>`."""
        result = subprocess.run(
            ["git", "-C", workspace, "log", "--format=%h %s", f"{head}..HEAD"],
            capture_output=True,
            text=True,
        )
        return result.stdout.splitlines() if result.returncode == 0 else []


if __name__ == "__main__":
    root, workspace, message, limit, files = sys.argv[1:]
    store = WorkspaceCheckpoints(Path(root), int(limit), max_files=int(files))
    try:
        with store._index(workspace):
            commit = store._snapshot(workspace, message, bounded=True)
        print(commit, store.repository_head(workspace) or "")
    except CheckpointSkipped as exc:
        inside = (
            subprocess.run(
                ["git", "-C", workspace, "rev-parse", "--is-inside-work-tree"],
                capture_output=True,
            ).stdout.strip()
            == b"true"
        )
        print(json.dumps([str(exc), None if inside else os.path.realpath(workspace)]))
        sys.exit(2)
