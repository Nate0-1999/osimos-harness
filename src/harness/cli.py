"""The public ``osimos`` console interface."""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TextIO
from urllib.parse import urlencode

from harness._shared.installation import installation_conflict
from harness.deploy import DeployError
from harness.lifecycle import LifecycleError
from harness.onboarding import (
    OnboardingError,
    backup_osimos,
    doctor_osimos,
    init_osimos,
    load_config,
    open_osimos,
    osimos_home,
    require_adoption,
    restore_osimos,
    up_osimos,
    update_osimos,
)
from harness.seed_identity import seed_batch_uid
from harness.t3_install import prepare as prepare_t3


def build_parser() -> argparse.ArgumentParser:
    """Build the enacted owner command surface."""

    parser = argparse.ArgumentParser(
        prog="osimos",
        description="Osimos local harness and Memory Palace",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    from harness.targets import add_commands

    add_commands(commands)
    adoption = commands.add_parser("adopt", help="copy an existing Nocturne home into Osimos")
    adoption.add_argument("--source", type=Path, help="path to the original home")
    init = commands.add_parser("init", help="initialize Harness, optionally with a Palace")
    mode = init.add_mutually_exclusive_group()
    mode.add_argument("--no-memory", action="store_true", help="run Harness standalone")
    mode.add_argument(
        "--with-memory", action="store_true", help="connect local Memory to this home"
    )
    init.add_argument(
        "--verification", action="store_true", help="create a disposable verification identity"
    )
    init.add_argument(
        "--remote",
        metavar="SPINE_URL",
        help="connect this daemon to an existing remote Palace",
    )
    init.add_argument(
        "--offline", action="store_true", help="use local models without a provider key"
    )
    init.add_argument("--local-model", default="qwen3:1.7b")
    init.add_argument("--embedding-model", default="qwen3-embedding:4b")
    init.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    up = commands.add_parser("up", help="start Harness and any configured Palace")
    up.add_argument(
        "--no-open",
        action="store_true",
        help="start without opening the browser",
    )
    commands.add_parser("open", help="open the running local Osimos UI")
    phone = commands.add_parser("phone", help="manage private access for one phone")
    phone.add_argument(
        "action", nargs="?", choices=("on", "status", "revoke", "off"), default="status"
    )
    commands.add_parser("backup", help="save a verified Palace backup")
    restore = commands.add_parser("restore", help="inspect and restore a local Palace backup")
    restore.add_argument("backup_id", help="verified backup generation to restore")
    seed = commands.add_parser("seed", help="add Markdown documents to the Palace review queue")
    seed.add_argument("paths", nargs="+", help="Markdown files or glob patterns")
    t3 = commands.add_parser("t3", help="manage the local subscription server")
    t3_actions = t3.add_subparsers(dest="t3_action", required=True)
    t3_actions.add_parser("open", help="open the private conversation window")
    t3_actions.add_parser(
        "install", help="install the pinned, verified server inside this Osimos home"
    )
    commands.add_parser("doctor", help="inspect Palace health and startup readiness")
    palace = commands.add_parser("palace", help="create, choose and remove named Palaces")
    palace_commands = palace.add_subparsers(dest="palace_action", required=True)
    palace_commands.add_parser("list", help="list your Palaces")
    for action, summary in (
        ("new", "create a new Palace in your cloud project"),
        ("use", "choose the Palace Osimos uses next start"),
        ("drop", "delete a Palace and all its memories"),
    ):
        palace_commands.add_parser(action, help=summary).add_argument("name", help="Palace name")
    commands.add_parser("update", help="update both packages to the latest published release")
    export = commands.add_parser("export", help="save every memory and its lineage in one file")
    export.add_argument("path", type=Path)
    import_command = commands.add_parser("import", help="restore a memory file into another Palace")
    import_command.add_argument("path", type=Path)
    jobs = commands.add_parser(
        "jobs",
        help="save, monitor and run workflow recipes",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        # M3EX-23: the recipe format, where the owner looks for it.
        epilog="""recipe JSON:
  name, prompt, folder, model_policy   text, required (model_policy: e.g. elbow)
  budget_usd                           dollars per run, above 0
  exit_condition                       shell command that must succeed in folder
  tools                                "pydantic" (default) or "none"
  memory_scope                         "workspace" (default) or "none"
  cron                                 five-field cron line in UTC, or omit
  trigger, trigger_path                "file" + path, "queue" or "palace", or omit
  allow                                walls a run may cross unattended: "remote",
                                       "credentials", "workspace:<folder>"; asked once at save
example:
  {"name": "Nightly tests", "prompt": "Run the tests and fix what fails.",
   "folder": "~/code/app", "model_policy": "elbow", "budget_usd": 0.5,
   "exit_condition": "npm test", "cron": "0 3 * * *"}""",
    )
    jobs.add_argument("action", choices=["list", "save", "run", "stop"])
    jobs.add_argument("target", nargs="?", help="recipe JSON file, bundle folder, job ID or run ID")
    jobs.add_argument("--job-id", help="update this saved recipe when using save")
    jobs.add_argument("--yes", action="store_true", help="confirm the recipe's declared grants")
    jobs.add_argument("--daemon-url", help="override the selected home’s daemon URL")
    workflow = commands.add_parser(
        "workflow",
        help="make, check and pack a workflow bundle folder",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""a bundle folder:
  workflow.json     the recipe (see `osimos jobs --help`), with "folder": "."
  .agents/skills/   SKILL.md folders the workflow's agent can load
  tools/            your executables; the agent runs one as `osimos tool run <name> [args]`
  keys.example      the NAMES of the keys the tools need; values go in the vault
check: the recipe is valid, every tool runs --help, every named key is in the vault.
pack:  one .tar in the current folder and its sha256 digest, the bundle's identity.""",
    )
    workflow.add_argument("action", choices=["new", "check", "pack"])
    workflow.add_argument("folder", type=Path)
    vault = commands.add_parser(
        "vault", help="store one key for a workflow's tools; the value is read from stdin"
    )
    vault.add_argument("action", choices=["set"])
    vault.add_argument("workflow", help="the workflow's name")
    vault.add_argument("name", help="the key's name, as keys.example lists it")
    tool = commands.add_parser(
        "tool", help="run a tool of the bundle in the current folder with its vault keys"
    )
    tool.add_argument("action", choices=["run"])
    tool.add_argument("name")
    tool.add_argument("arguments", nargs=argparse.REMAINDER)
    deploy = commands.add_parser("deploy", help="reconcile the fixed D1 cloud foundation")
    deploy.add_argument(
        "--dry-run",
        action="store_true",
        help="inspect and print the complete plan without mutation",
    )
    return parser


def _run_cloud_deploy(*, dry_run: bool, openrouter_key: str, home: Path) -> None:
    from harness.deploy import run_cloud_deploy

    run_cloud_deploy(dry_run=dry_run, openrouter_key=openrouter_key, home=home)


def seed_osimos(paths: Sequence[str], *, stdout: TextIO = sys.stdout) -> int:
    """Send Markdown files through the running daemon's canonical seed pipeline."""

    matched: list[Path] = []
    for pattern in paths:
        candidates = sorted(Path(value) for value in glob.glob(pattern, recursive=True))
        if not candidates and Path(pattern).exists():
            candidates = [Path(pattern)]
        if not candidates:
            raise OnboardingError(f"No Markdown files matched {pattern!r}.")
        matched.extend(path for path in candidates if path.is_file())
    files = list(dict.fromkeys(path.resolve() for path in matched))
    if not files:
        raise OnboardingError("No Markdown files were found.")

    for path in files:
        if path.suffix.lower() not in {".md", ".markdown"}:
            raise OnboardingError(f"{path.name} is not a Markdown file.")
    daemon_url = load_config().local_url
    for path in files:
        markdown = path.read_text(encoding="utf-8")
        if not markdown.strip():
            raise OnboardingError(f"{path.name} is empty.")
        if len(markdown.encode("utf-8")) > 24 * 1024:
            raise OnboardingError(f"{path.name} is larger than 24 KiB.")
        body = json.dumps(
            {
                "batch_uid": str(seed_batch_uid(path.name, markdown)),
                "source_name": path.name,
                "markdown": markdown,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{daemon_url}/v1/seeds",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120.0) as response:
                result = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise OnboardingError(f"{path.name} could not be added to the review queue.") from exc
        except (OSError, TimeoutError, urllib.error.URLError) as exc:
            raise OnboardingError("Osimos isn't running — run `osimos up` first.") from exc
        count = len(result.get("cards", []))
        print(f"{path.name}: {count} memories are waiting for review.", file=stdout)
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO = sys.stdout,
    stderr: TextIO = sys.stderr,
) -> int:
    """Dispatch one public command and normalize safe operator errors."""

    if conflict := installation_conflict():
        print(conflict, file=stderr)
        return 2
    args = build_parser().parse_args(argv)
    try:
        if args.command not in {"init", "adopt"}:
            require_adoption()
        if args.command == "init":
            init_osimos(
                remote=args.remote,
                with_memory=args.with_memory,
                no_memory=args.no_memory,
                verification=args.verification,
                offline=args.offline,
                local_model=args.local_model,
                embedding_model=args.embedding_model,
                model_url=args.model_url,
                stdout=stdout,
            )
            prepare_t3(osimos_home(), stdout=stdout)
        elif args.command == "adopt":
            from harness.adoption import adopt

            config = adopt(args.source)
            print(f"Adopted {osimos_home()}. Selected Palace: {config.palace_name}.", file=stdout)
        elif args.command == "up":
            from harness.onboarding import check_profile_package

            check_profile_package(osimos_home())
            if update_osimos(stdout=stdout):
                os.execv(
                    sys.executable,
                    [
                        sys.executable,
                        "-m",
                        "harness.cli",
                        "up",
                        *(["--no-open"] if args.no_open else []),
                    ],
                )
            with ThreadPoolExecutor(max_workers=1) as worker:
                preparation = worker.submit(prepare_t3, osimos_home(), stdout=stdout)
                up_osimos(open_browser=not args.no_open, stdout=stdout)
                preparation.result()
        elif args.command == "update":
            update_osimos(stdout=stdout, announce_current=True)
        elif args.command == "open":
            open_osimos(stdout=stdout)
        elif args.command == "phone":
            from harness.phone import phone_osimos

            phone_osimos(load_config(), stdout, args.action)
        elif args.command == "backup":
            backup_osimos(stdout=stdout)
        elif args.command == "restore":
            return restore_osimos(args.backup_id, stdout=stdout)
        elif args.command == "seed":
            return seed_osimos(args.paths, stdout=stdout)
        elif args.command == "t3" and args.t3_action == "open":
            import httpx

            config = load_config()
            try:
                with httpx.Client(trust_env=False, timeout=100) as client:
                    response = client.post(
                        f"http://127.0.0.1:{config.daemon_port}/v1/t3/front/open",
                        headers={"X-Osimos-Window": config.machine_id},
                    )
                    response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise OnboardingError(
                    exc.response.json().get("detail", "T3 could not open.")
                ) from None
            except httpx.HTTPError:
                raise OnboardingError("The local daemon is unavailable. Run osimos up.") from None
            print(
                "T3’s terminal, Git, file controls and Add environment are your own actions.",
                file=stdout,
            )
        elif args.command == "t3":
            from harness.t3_install import InstallError, install

            try:
                folder = install(osimos_home())
            except (InstallError, OSError) as exc:
                raise OnboardingError(str(exc)) from None
            print(f"T3 installed in {folder}.", file=stdout)
        elif args.command == "doctor":
            return doctor_osimos(stdout=stdout)
        elif args.command == "palace":
            from harness.palaces import palace_osimos

            return palace_osimos(args.palace_action, getattr(args, "name", None), stdout=stdout)
        elif args.command in {"export", "import"}:
            return memory_archive_osimos(args.command, args.path, stdout=stdout)
        elif args.command == "jobs":
            from harness.jobs_cli import jobs_osimos

            return jobs_osimos(args, stdout=stdout)
        elif args.command in {"target", "targets", "push", "promote", "rollback"}:
            from harness.targets import targets_osimos

            return targets_osimos(args, stdout=stdout)
        elif args.command in {"workflow", "vault", "tool"}:
            from harness.jobs_cli import bundle_osimos

            return bundle_osimos(args, stdout=stdout)
        elif args.command == "deploy":
            config = load_config()
            if config.palace_name != "main":
                raise OnboardingError("Select your main Palace before running `osimos deploy`.")
            _run_cloud_deploy(
                dry_run=args.dry_run,
                openrouter_key=config.openrouter_api_key,
                home=config.home,
            )
        else:  # pragma: no cover - argparse owns the closed command set
            raise AssertionError(f"unhandled command: {args.command}")
    except (DeployError, LifecycleError, OnboardingError) as exc:
        print(f"osimos: {exc}", file=stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


def memory_archive_osimos(action: str, path: Path, *, stdout: TextIO = sys.stdout) -> int:
    """FL-172: one private portable file, using the configured Palace identity."""
    config = load_config()
    if action == "export" and not path.parent.is_dir():
        raise OnboardingError(f"There is no folder at {path.parent}; create it or choose another.")
    if action == "export" and path.exists():
        raise OnboardingError(f"{path} already exists; choose a new file name.")
    try:
        data = path.read_bytes() if action == "import" else None
    except OSError as exc:
        raise OnboardingError(f"Could not read the memory archive at {path}.") from exc
    if data is not None:
        _validated_archive(data, config.principal_id)
    query = urlencode({"principal_id": config.principal_id})
    request = urllib.request.Request(
        f"{config.spine_url}/v1/memories/{action}?{query}",
        data=data,
        method="POST" if data is not None else "GET",
        headers={
            "Authorization": f"Bearer {config.spine_token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = response.read()
            omitted = response.headers.get(
                "X-Osimos-Omitted-Curator-Cards",
                response.headers.get("X-Nocturne-Omitted-Curator-Cards", "0"),
            )
    except urllib.error.HTTPError as exc:
        from spine.problems import ProblemDetail

        message = f"The Palace rejected the memory {action} request (HTTP {exc.code})."
        with exc:
            try:
                problem = ProblemDetail.model_validate_json(exc.read())
            except (OSError, ValueError):
                raise OnboardingError(message) from exc
        raise OnboardingError(f"{message} {problem.detail}") from exc
    except OSError as exc:
        raise OnboardingError(f"Could not reach the Palace for memory {action}.") from exc
    if action == "export":
        archive = _validated_archive(payload, config.principal_id)
        try:
            with os.fdopen(
                os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
            ) as handle:
                json.dump(archive.model_dump(mode="json"), handle, ensure_ascii=False, indent=2)
                handle.write("\n")
        except OSError as exc:
            raise OnboardingError(f"Could not write the memory archive at {path}.") from exc
        print(f"Saved {len(archive.memories)} memories with lineage to {path}.", file=stdout)
        if omitted != "0":
            print(f"Curator cards left out with incomplete review history: {omitted}.", file=stdout)
    else:
        try:
            count = json.loads(payload)["memories"]
        except (ValueError, KeyError, TypeError) as exc:
            raise OnboardingError("The Palace returned an invalid memory import receipt.") from exc
        print(f"Imported {count} memories with lineage.", file=stdout)
    return 0


def _validated_archive(data: bytes, principal_id: str):
    from pydantic import ValidationError
    from spine.portability import MemoryArchive, PortabilityService

    try:
        archive = MemoryArchive.model_validate_json(data)
        PortabilityService.validate_archive(principal_id, archive)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        field = ".".join(map(str, error["loc"])) or "JSON"
        raise OnboardingError(f"Invalid memory archive ({field}): {error['msg']}") from exc
    except ValueError as exc:
        raise OnboardingError(str(exc)) from exc
    return archive


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
