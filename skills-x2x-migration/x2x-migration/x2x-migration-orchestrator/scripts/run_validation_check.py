#!/usr/bin/env python3
"""单条验证命令的执行器，输出带摘要的标准检查证据。"""

from __future__ import annotations

import argparse
import governance as gov
import evidence
import os
import time
import xml.etree.ElementTree as ET
import hashlib
import json
import shlex
import subprocess
import sys
from pathlib import Path


CHECK_KINDS = {
    "static-code",
    "unit-test",
    "integration-test",
    "build",
    "package",
    "install",
    "runtime",
    "ui-structure",
    "ui-runtime",
    "network-smoke",
    "window-insets",
    "window-fullscreen-transition",
}
EXECUTION_PHASES = {"compile", "package", "install", "runtime"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", required=True)
    parser.add_argument("--acceptance-id", action="append", required=True)
    parser.add_argument("--acceptance-check-id", action="append", default=[])
    parser.add_argument("--behavior-contract-id", action="append", default=[])
    parser.add_argument("--layout-contract-id", action="append", default=[])
    parser.add_argument("--kind", choices=sorted(CHECK_KINDS), required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--phase", choices=sorted(EXECUTION_PHASES), required=True)
    parser.add_argument("--cwd", type=Path, required=True)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--junit", action="append", default=[], help="Fresh report relative to cwd, repeatable")
    parser.add_argument("--revision", type=int)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command and args.command[0] == "--":
        args.command = args.command[1:]
    if not args.command:
        parser.error("a command is required after --")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cwd = args.cwd.expanduser().resolve()
    if not cwd.is_dir():
        print(f"validation cwd does not exist: {cwd}", file=sys.stderr)
        return 2
    artifact_root = args.artifact_root.expanduser().resolve()
    artifact_root.mkdir(parents=True, exist_ok=True)

    def artifact_path(path: Path) -> Path:
        resolved = (
            path.expanduser().resolve()
            if path.is_absolute()
            else (artifact_root / path).resolve()
        )
        try:
            resolved.relative_to(artifact_root)
        except ValueError as exc:
            raise ValueError(f"path escapes artifact root: {path}") from exc
        return resolved

    try:
        log_path = artifact_path(args.log)
        output_path = artifact_path(args.output)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.junit or args.revision is not None:
        try:
            state = gov.read(artifact_root / "execution_state.json")
            gov.require(args.revision == state["revision"], "missing or stale --revision")
            reports = [gov.local(cwd, p) for p in args.junit]
            before = [p.stat() if p.is_file() else None for p in reports]
            gov.require(log_path != output_path and not log_path.exists() and not output_path.exists()
                        and not Path(str(log_path) + ".receipt.json").exists(), "use a fresh attempt")
        except (OSError, KeyError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 2
    scope = dict(acceptanceIds=args.acceptance_id, acceptanceCheckIds=args.acceptance_check_id,
                 kind=args.kind, target=args.target)
    request = None
    env = os.environ.copy()
    env.pop("X2X_EVIDENCE_REQUEST", None)
    if args.revision is not None:
        try:
            request = evidence.prepare(artifact_root, state, scope, log_path)
            if request:
                request_file = Path(str(log_path) + ".request.json")
                gov.require(output_path not in (request_file, Path(request["output"]),
                                                 Path(str(log_path) + ".receipt.json")),
                            "check output overlaps evidence")
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with request_file.open("x") as fp:
                    json.dump(request, fp)
                env["X2X_EVIDENCE_REQUEST"] = str(request_file)
        except (ValueError, OSError, KeyError) as exc:
            print(exc, file=sys.stderr)
            return 2
    command_text = shlex.join(args.command)
    started = time.time_ns()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        completed = subprocess.run(
            args.command,
            cwd=cwd, env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        exit_code = completed.returncode
        command_output = completed.stdout
    except OSError as exc:
        exit_code = 127
        command_output = f"{type(exc).__name__}: {exc}\n".encode()

    binding = {}
    if request:
        try:
            token = request["verificationId"]
            name = Path(request["output"]).relative_to(artifact_root).as_posix()
            plan = evidence.routed_plan(artifact_root, state, gov.plan_for(artifact_root, state))
            ref, diagnostics = evidence.measure(artifact_root, plan,
                                                scope, token, name, set(state.get("usedObservations", [])))
            binding.update(verificationId=token, commandExitCode=exit_code, observations=ref,
                           reportSha256=gov.digest(diagnostics))
            command_output += b"\nX2X_EVIDENCE " + json.dumps(diagnostics).encode() + b"\n"
            exit_code = evidence.exit_code(exit_code, diagnostics)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log_path.write_bytes(command_output)
            print("missing or invalid observations:", exc, file=sys.stderr)
            return 2
    header = (
        f"$ {command_text}\n"
        f"cwd={cwd}\n"
        f"target={args.target}\n"
        f"phase={args.phase}\n"
        f"exitCode={exit_code}\n"
        "--- output ---\n"
    ).encode()
    log_path.write_bytes(header + command_output)
    log_sha256 = hashlib.sha256(log_path.read_bytes()).hexdigest()

    check = {
        "id": args.id,
        "acceptanceIds": list(dict.fromkeys(args.acceptance_id)),
        "acceptanceCheckIds": list(dict.fromkeys(args.acceptance_check_id)),
        "kind": args.kind,
        "command": command_text,
        "cwd": str(cwd),
        "target": args.target,
        "executionPhase": args.phase,
        "executed": True,
        "exitCode": exit_code,
        "logPath": log_path.relative_to(artifact_root).as_posix(),
        "logSha256": log_sha256,
    }
    if args.behavior_contract_id:
        check["behaviorContractIds"] = list(
            dict.fromkeys(args.behavior_contract_id)
        )
    if args.layout_contract_id:
        check["layoutContractIds"] = list(dict.fromkeys(args.layout_contract_id))
    if args.junit and exit_code == 0:
        try:
            copies = {}
            for i, name in enumerate(args.junit):
                src = gov.local(cwd, name)
                gov.require(src.stat() != before[i] and src.stat().st_mtime_ns >= started,
                            "stale JUnit XML")
                dst = Path(str(log_path) + f".{i}.xml")
                with dst.open("xb") as fp:
                    fp.write(src.read_bytes())
                copies[dst.relative_to(artifact_root).as_posix()] = gov.sha(dst)
            gov.junit_ids([artifact_root / name for name in copies])
            with Path(str(log_path) + ".junit.json").open("x") as fp:
                json.dump(dict(check=check, revision=args.revision, reports=copies), fp)
        except (OSError, ValueError, ET.ParseError) as exc:
            print(exc, file=sys.stderr)
            return 2
    if args.revision is not None:
        binding.update({k: state[k] for k in ("revision", "contractSha256", "planSha256")})
        with Path(str(log_path) + ".receipt.json").open("x") as fp:
            json.dump(dict(binding, check=check), fp)
    output_path.write_text(
        json.dumps(check, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
