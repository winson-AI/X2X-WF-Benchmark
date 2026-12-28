#!/usr/bin/env python3
"""X2X 两层迁移循环的通用运行控制器。"""

from __future__ import annotations

import argparse
import audit_findings
import slice_evaluation
import workflow_slices
import build_groups
import case_quality
import evidence
import governance as gov
import implementation_trace
import iteration
import metric_closure
import replay
import repair_context
import scenario_inputs
import scenario_retrospect
from runtime_coverage import Coverage
import slice_context
import slice_planning
import capability_plan
import dom_knowledge
import target_regression
import skill_paths
import xml.etree.ElementTree as ET
import hashlib
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any



STATE_NAME = "execution_state.json"
WORK_PACKET_NAME = "work_packet.json"
LEDGER_NAME = "implementation_ledger.json"
FINAL_RESULT_NAME = "validation_result.json"

WORKFLOW_STATUSES = {
    "running",
    "yielded",
    "needs_replan",
    "waiting_external",
    "final_ready",
    "final_validating",
    "complete",
    "invalid",
}
SLICE_STATUSES = {
    "not_started",
    "ready",
    "in_progress",
    "validating",
    "implemented",
    "externally_blocked",
    "needs_replan",
}
EXTERNAL_BLOCKER_KINDS = {
    "missing_sdk",
    "missing_artifact",
    "missing_credentials",
    "missing_device",
    "unavailable_service",
    "other_external",
}
EXECUTION_PHASES = frozenset({"compile", "package", "install", "runtime"})
PROOF_TYPES = frozenset({"behavior", "ui", "layout", "platform"})
UI_COVERAGE_LOG_PREFIX = "X2X_UI_COVERAGE "


class LoopError(RuntimeError):
    """A control-plane invariant failed."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = gov.strict_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LoopError(f"missing JSON artifact: {path}") from exc
    except ValueError as exc:
        raise LoopError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise LoopError(f"JSON artifact must be an object: {path}")
    return value


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _run_artifact_validator(
    kind: str,
    artifact: Path,
    context,
) -> None:
    validator = Path(__file__).resolve().with_name("validate_migration_artifacts.py")
    if not validator.is_file():
        raise LoopError(f"missing semantic artifact validator: {validator}")
    process = subprocess.run(
        [
            sys.executable or "python3",
            str(validator),
            "--kind",
            kind,
            "--profile", str(context.profile),
            str(artifact),
        ],
        cwd=str(artifact.parent),
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        detail = (process.stdout + process.stderr).strip()
        raise LoopError(
            f"{kind} semantic validation failed with exit {process.returncode}: {detail}"
        )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_to_target(path: Path, target: Path) -> str:
    resolved = path.expanduser().resolve()
    try:
        return resolved.relative_to(target).as_posix()
    except ValueError as exc:
        raise LoopError(f"artifact must live under target root: {resolved}") from exc


def _emit(result: str, **fields: Any) -> None:
    payload = {"result": result, **fields}
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _require_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise LoopError(f"{name} must be a non-empty string")
    return value


def _require_string_list(value: Any, name: str, *, non_empty: bool = False) -> list[str]:
    if not isinstance(value, list):
        raise LoopError(f"{name} must be an array")
    if non_empty and not value:
        raise LoopError(f"{name} must be non-empty")
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item:
            raise LoopError(f"{name}[{index}] must be a non-empty string")
        result.append(item)
    if len(result) != len(set(result)):
        raise LoopError(f"{name} contains duplicates")
    return result


def _contract_model(contract: dict[str, Any], knowledge) -> dict[str, Any]:
    slices = contract.get("slices")
    acceptances = contract.get("acceptanceItems")
    behaviors = contract.get("behaviorContracts", [])
    if not isinstance(slices, list) or not slices:
        raise LoopError("contract.slices must be a non-empty array")
    if not isinstance(acceptances, list) or not acceptances:
        raise LoopError("contract.acceptanceItems must be a non-empty array")

    slice_by_id: dict[str, dict[str, Any]] = {}
    acceptance_by_id: dict[str, dict[str, Any]] = {}
    owner_by_acceptance: dict[str, str] = {}
    behavior_by_id: dict[str, dict[str, Any]] = {}

    if not isinstance(behaviors, list):
        raise LoopError("contract.behaviorContracts must be an array")
    for index, item in enumerate(behaviors):
        if not isinstance(item, dict):
            raise LoopError(f"contract.behaviorContracts[{index}] must be an object")
        behavior_id = _require_string(
            item.get("id"), f"behaviorContracts[{index}].id"
        )
        if behavior_id in behavior_by_id:
            raise LoopError(f"duplicate behavior contract id: {behavior_id}")
        knowledge_tags = _require_string_list(
            item.get("knowledgeTags", []),
            f"behaviorContracts[{index}].knowledgeTags",
        )
        unsupported = sorted(set(knowledge_tags) - knowledge.keys())
        if unsupported:
            raise LoopError(
                f"behavior contract {behavior_id} has unsupported knowledge tags: "
                + ", ".join(unsupported)
            )
        normalized_behavior = dict(item)
        normalized_behavior["knowledgeTags"] = knowledge_tags
        behavior_by_id[behavior_id] = normalized_behavior

    for index, item in enumerate(acceptances):
        if not isinstance(item, dict):
            raise LoopError(f"contract.acceptanceItems[{index}] must be an object")
        acceptance_id = _require_string(item.get("id"), f"acceptanceItems[{index}].id")
        if acceptance_id in acceptance_by_id:
            raise LoopError(f"duplicate acceptance id: {acceptance_id}")
        acceptance_by_id[acceptance_id] = item

    for index, item in enumerate(slices):
        if not isinstance(item, dict):
            raise LoopError(f"contract.slices[{index}] must be an object")
        slice_id = _require_string(item.get("id"), f"slices[{index}].id")
        gov.require(Path(slice_id).name == slice_id and slice_id not in (".", ".."),
                    "unsafe slice ID")
        if slice_id in slice_by_id:
            raise LoopError(f"duplicate slice id: {slice_id}")
        depends_on = _require_string_list(
            item.get("dependsOn"), f"slices[{index}].dependsOn"
        )
        acceptance_ids = _require_string_list(
            item.get("acceptanceIds"),
            f"slices[{index}].acceptanceIds",
            non_empty=True,
        )
        if not isinstance(item.get("gates"), list) or not item["gates"]:
            raise LoopError(f"slices[{index}].gates must be a non-empty array")
        normalized = dict(item)
        normalized["dependsOn"] = depends_on
        normalized["acceptanceIds"] = acceptance_ids
        knowledge_tags = _require_string_list(
            item.get("knowledgeTags", []),
            f"slices[{index}].knowledgeTags",
        )
        unsupported = sorted(set(knowledge_tags) - knowledge.keys())
        if unsupported:
            raise LoopError(
                f"slice {slice_id} has unsupported knowledge tags: "
                + ", ".join(unsupported)
            )
        behavior_contract_ids = _require_string_list(
            item.get("behaviorContractIds", []),
            f"slices[{index}].behaviorContractIds",
        )
        for behavior_id in behavior_contract_ids:
            if behavior_id not in behavior_by_id:
                raise LoopError(
                    f"slice {slice_id} references missing behavior contract: {behavior_id}"
                )
        normalized["knowledgeTags"] = knowledge_tags
        normalized["behaviorContractIds"] = behavior_contract_ids
        slice_by_id[slice_id] = normalized
        for acceptance_id in acceptance_ids:
            if acceptance_id not in acceptance_by_id:
                raise LoopError(
                    f"slice {slice_id} references missing acceptance: {acceptance_id}"
                )
            if acceptance_id in owner_by_acceptance:
                raise LoopError(
                    f"acceptance {acceptance_id} has multiple owners: "
                    f"{owner_by_acceptance[acceptance_id]}, {slice_id}"
                )
            owner_by_acceptance[acceptance_id] = slice_id

    missing_owners = sorted(set(acceptance_by_id) - set(owner_by_acceptance))
    if missing_owners:
        raise LoopError(
            "acceptance items without a slice owner: " + ", ".join(missing_owners)
        )
    for slice_id, item in slice_by_id.items():
        for dependency in item["dependsOn"]:
            if dependency not in slice_by_id:
                raise LoopError(
                    f"slice {slice_id} depends on missing slice: {dependency}"
                )
            if dependency == slice_id:
                raise LoopError(f"slice {slice_id} cannot depend on itself")

    topology = contract.get("migrationTopology")
    if isinstance(topology, dict) and isinstance(topology.get("orderedSliceIds"), list):
        ordered = _require_string_list(
            topology["orderedSliceIds"],
            "migrationTopology.orderedSliceIds",
            non_empty=True,
        )
    else:
        ordered = [item["id"] for item in slices]
    if set(ordered) != set(slice_by_id):
        raise LoopError(
            "migrationTopology.orderedSliceIds must exactly match contract slice ids"
        )

    visited: set[str] = set()
    visiting: set[str] = set()

    def visit(slice_id: str) -> None:
        if slice_id in visiting:
            raise LoopError(f"slice dependency cycle includes: {slice_id}")
        if slice_id in visited:
            return
        visiting.add(slice_id)
        for dependency in slice_by_id[slice_id]["dependsOn"]:
            visit(dependency)
        visiting.remove(slice_id)
        visited.add(slice_id)

    for slice_id in ordered:
        visit(slice_id)

    ui_coverage_by_subject: dict[str, set[str]] = {}
    for acceptance in acceptances:
        if not isinstance(acceptance, dict):
            continue
        for subject in acceptance.get("subjectRefs", []):
            if not isinstance(subject, dict):
                continue
            subject_id = subject.get("id")
            subject_kind = subject.get("kind")
            if isinstance(subject_id, str) and isinstance(subject_kind, str):
                ui_coverage_by_subject.setdefault(subject_id, set()).add(
                    f"{subject_kind}:{subject_id}"
                )

    ui_contract = contract.get("uiContract")
    if isinstance(ui_contract, dict):
        def node_coverage(node: dict[str, Any]) -> set[str]:
            node_id = node.get("id")
            coverage: set[str] = set()
            if isinstance(node_id, str) and node_id:
                coverage.add(f"node:{node_id}")
            for child in node.get("children", []):
                if isinstance(child, dict):
                    coverage.update(node_coverage(child))
            if isinstance(node_id, str) and node_id:
                ui_coverage_by_subject[node_id] = set(coverage)
            return coverage

        for screen in ui_contract.get("screens", []):
            if not isinstance(screen, dict):
                continue
            screen_id = screen.get("id")
            screen_coverage: set[str] = set()
            if isinstance(screen_id, str) and screen_id:
                screen_coverage.add(f"screen:{screen_id}")
            root = screen.get("root")
            if isinstance(root, dict):
                screen_coverage.update(node_coverage(root))
            for attachment in screen.get("attachments", []):
                if not isinstance(attachment, dict):
                    continue
                attachment_id = attachment.get("id")
                attachment_coverage: set[str] = set()
                if isinstance(attachment_id, str) and attachment_id:
                    attachment_coverage.add(f"surface:{attachment_id}")
                attachment_root = attachment.get("root")
                if isinstance(attachment_root, dict):
                    attachment_coverage.update(node_coverage(attachment_root))
                if isinstance(attachment_id, str) and attachment_id:
                    ui_coverage_by_subject[attachment_id] = attachment_coverage
                screen_coverage.update(attachment_coverage)
            if isinstance(screen_id, str) and screen_id:
                ui_coverage_by_subject[screen_id] = screen_coverage

    return {
        "knowledge": knowledge,
        "sliceById": slice_by_id,
        "acceptanceById": acceptance_by_id,
        "behaviorById": behavior_by_id,
        "ownerByAcceptance": owner_by_acceptance,
        "orderedSliceIds": ordered,
        "uiCoverageBySubject": ui_coverage_by_subject,
    }


def _state_map(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    items = state.get("sliceStates")
    if not isinstance(items, list):
        raise LoopError("execution_state.sliceStates must be an array")
    result: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise LoopError(f"execution_state.sliceStates[{index}] must be an object")
        slice_id = _require_string(item.get("sliceId"), f"sliceStates[{index}].sliceId")
        if slice_id in result:
            raise LoopError(f"duplicate slice state: {slice_id}")
        result[slice_id] = item
    return result


def _external_details(value, name):
    items = _require_string_list(value, name, non_empty=True)
    for item in items:
        gov.text(item.strip(), name)
    return items


def _validate_external_blocker(
    blocker: Any,
    acceptance_ids: set[str],
    name: str,
) -> dict[str, Any]:
    if not isinstance(blocker, dict):
        raise LoopError(f"{name} must be an object")
    acceptance_id = _require_string(blocker.get("acceptanceId"), f"{name}.acceptanceId")
    if acceptance_id not in acceptance_ids:
        raise LoopError(f"{name}.acceptanceId is not owned by the active slice")
    kind = _require_string(blocker.get("kind"), f"{name}.kind")
    if kind not in EXTERNAL_BLOCKER_KINDS:
        raise LoopError(f"{name}.kind is not an allowed external blocker kind")
    for key in ("reason", "unblockCondition"):
        field = f"{name}.{key}"
        gov.text(_require_string(blocker.get(key), field).strip(), field)
    for key in ("evidence", "resumeCommands"):
        _external_details(blocker.get(key), f"{name}.{key}")
    return blocker


def _validate_state(
    state: dict[str, Any],
    contract_path: Path,
    contract: dict[str, Any],
    model: dict[str, Any],
) -> None:
    if state.get("artifactKind") != "execution_state":
        raise LoopError("expected execution state")
    if state.get("contractSha256") != _sha256(contract_path):
        raise LoopError("contract hash changed; re-analysis or an audited contract revision is required")
    if not isinstance(state.get("revision"), int) or state["revision"] < 0:
        raise LoopError("execution_state.revision must be a non-negative integer")
    if state.get("workflowStatus") not in WORKFLOW_STATUSES:
        raise LoopError("execution_state.workflowStatus is invalid")
    active_slice = state.get("activeSliceId")
    if active_slice is not None and active_slice not in model["sliceById"]:
        raise LoopError(f"active slice is not in contract: {active_slice}")
    active_acceptances = _require_string_list(
        state.get("activeAcceptanceIds"),
        "execution_state.activeAcceptanceIds",
    )
    if active_slice is None and active_acceptances:
        raise LoopError("activeAcceptanceIds must be empty when activeSliceId is null")
    if active_slice is not None:
        owned = set(model["sliceById"][active_slice]["acceptanceIds"])
        if not set(active_acceptances).issubset(owned):
            raise LoopError("activeAcceptanceIds contains ids not owned by activeSliceId")
    if not isinstance(state.get("maxAttemptsPerFailure"), int):
        raise LoopError("maxAttemptsPerFailure must be an integer")
    if state["maxAttemptsPerFailure"] < 1:
        raise LoopError("maxAttemptsPerFailure must be at least 1")

    states = _state_map(state)
    if set(states) != set(model["sliceById"]):
        raise LoopError("execution_state slice ids must exactly match contract slice ids")
    active_count = 0
    for slice_id, item in states.items():
        status = item.get("status")
        if status not in SLICE_STATUSES:
            raise LoopError(f"invalid status for slice {slice_id}: {status}")
        if status in {"in_progress", "validating", "needs_replan"}:
            active_count += 1
            if active_slice != slice_id:
                raise LoopError(
                    f"slice {slice_id} is {status} but is not the active slice"
                )
        for field in ("attempts", "consecutiveFailureCount"):
            if not isinstance(item.get(field), int) or item[field] < 0:
                raise LoopError(f"slice {slice_id}.{field} must be non-negative")
        signature = item.get("lastFailureSignature")
        if signature is not None and not isinstance(signature, str):
            raise LoopError(f"slice {slice_id}.lastFailureSignature must be string or null")
        blockers = item.get("externalBlockers")
        if not isinstance(blockers, list):
            raise LoopError(f"slice {slice_id}.externalBlockers must be an array")
        for index, blocker in enumerate(blockers):
            _validate_external_blocker(
                blocker,
                set(model["sliceById"][slice_id]["acceptanceIds"]),
                f"sliceStates[{slice_id}].externalBlockers[{index}]",
            )
    if active_count > 1:
        raise LoopError("only one slice may be active")
    if active_slice is not None and active_count != 1:
        raise LoopError("activeSliceId requires one in_progress, validating or needs_replan slice")
    if not isinstance(state.get("reopenQueue"), list):
        raise LoopError("execution_state.reopenQueue must be an array")
    final = state.get("finalBlockers", [])
    gov.require(isinstance(final, list) and all(isinstance(row, dict) and row.get("acceptanceId")
                in model["ownerByAcceptance"] and row.get("ownerSlice") == model["ownerByAcceptance"][row["acceptanceId"]]
                for row in final), "invalid final external blockers")
    if not isinstance(state.get("replanHistory"), list):
        raise LoopError("execution_state.replanHistory must be an array")
    external_resume_history = state.get("externalResumeHistory", [])
    if not isinstance(external_resume_history, list):
        raise LoopError("execution_state.externalResumeHistory must be an array")
    for index, item in enumerate(external_resume_history):
        prefix = f"execution_state.externalResumeHistory[{index}]"
        if not isinstance(item, dict):
            raise LoopError(f"{prefix} must be an object")
        if item.get("scope") not in {"slice", "final"}:
            raise LoopError(f"{prefix}.scope must be slice or final")
        slice_id = item.get("sliceId")
        if slice_id is not None and slice_id not in model["sliceById"]:
            raise LoopError(f"{prefix}.sliceId is not in the contract")
        acceptance_ids = _require_string_list(
            item.get("acceptanceIds"),
            f"{prefix}.acceptanceIds",
            non_empty=True,
        )
        if not set(acceptance_ids).issubset(model["acceptanceById"]):
            raise LoopError(f"{prefix}.acceptanceIds contains unknown ids")
        _require_string_list(
            item.get("evidence"),
            f"{prefix}.evidence",
            non_empty=True,
        )
        _require_string(item.get("recordedAt"), f"{prefix}.recordedAt")
    _require_string(state.get("lastAction"), "execution_state.lastAction")
    _require_string(state.get("updatedAt"), "execution_state.updatedAt")
    _require_string(state.get("resumeCommand"), "execution_state.resumeCommand")


def _paths(args) -> dict[str, Path]:
    migration_dir = args.context.root
    return {
        "migrationDir": migration_dir,
        "state": migration_dir / STATE_NAME,
        "workPacket": migration_dir / WORK_PACKET_NAME,
        "ledger": migration_dir / LEDGER_NAME,
        "finalResult": migration_dir / FINAL_RESULT_NAME,
        "sliceResults": migration_dir / "slice-validation-results",
    }


def _load_context(args) -> tuple[
    dict[str, Path],
    dict[str, Any],
    Path,
    dict[str, Any],
    dict[str, Any],
]:
    target = args.target
    paths = _paths(args)
    state = _read_json(paths["state"])
    args.context.verify(state)
    _, last = gov.history(paths["migrationDir"])
    gov.require(last and gov.same(state, last["state"]), "state diverged from journal; use recover")
    if last["packet"] is not None:
        packet = _read_json(paths["workPacket"])
        gov.require(gov.same(packet, last["packet"]), "work packet is stale or changed; use recover")
    contract_ref = _require_string(state.get("contractRef"), "execution_state.contractRef")
    contract_path = (target / contract_ref).resolve()
    try:
        contract_path.relative_to(target)
    except ValueError as exc:
        raise LoopError("execution_state.contractRef escapes target root") from exc
    gov.require(contract_path == paths["migrationDir"] / "migration_contract.json", "invalid contract path")
    contract = _read_json(contract_path)
    model = _contract_model(contract, args.context.knowledge(contract))
    model["routeDocuments"] = args.context.route["documents"]
    _validate_state(state, contract_path, contract, model)
    gov.require(state["shards"] == gov.shard_hashes(paths["migrationDir"], contract), "contract shard changed")
    model["plan"] = _current_plan(paths["migrationDir"], state)
    import workflow_evaluation
    gov.require("workflowPlan" in state, "missing required x2x-eval plan, replan the migration")
    workflow_evaluation.check(state["workflowPlan"])
    replay.ensure_retained(state, model["plan"], paths["migrationDir"])
    audit_findings.retain(state, model["plan"], paths["migrationDir"])
    return paths, state, contract_path, contract, model


def _current_plan(root, state):
    plan = gov.plan_for(root, state)
    for spec in plan["paths"]:
        scenario_inputs.validate(spec, root)
    return plan


def _resume_command(profile: Path) -> str:
    return " ".join(
        [
            shlex.quote(sys.executable or "python3"),
            shlex.quote(str(Path(__file__).resolve())),
            "--profile",
            shlex.quote(str(profile)),
            "resume",
        ]
    )


def _new_slice_state(slice_id: str) -> dict[str, Any]:
    return {
        "sliceId": slice_id,
        "status": "not_started",
        "attempts": 0,
        "consecutiveFailureCount": 0,
        "lastFailureSignature": None,
        "externalBlockers": [],
    }


def _mark_ready_states(
    state: dict[str, Any],
    model: dict[str, Any],
) -> None:
    states = _state_map(state)
    for slice_id in model["orderedSliceIds"]:
        item = states[slice_id]
        if item["status"] != "not_started":
            continue
        dependencies = model["sliceById"][slice_id]["dependsOn"]
        if all(states[dependency]["status"] == "implemented" for dependency in dependencies):
            item["status"] = "ready"


def _commands_from(value: Any) -> list[str]:
    commands: list[str] = []
    if isinstance(value, dict):
        command = value.get("command")
        if isinstance(command, str) and command:
            commands.append(command)
        for child in value.values():
            commands.extend(_commands_from(child))
    elif isinstance(value, list):
        for child in value:
            commands.extend(_commands_from(child))
    return commands


def _knowledge_refs_for_slice(
    slice_contract: dict[str, Any],
    model: dict[str, Any],
    planning=None,
) -> list[dict[str, Any]]:
    reasons_by_tag: dict[str, set[str]] = {}
    slice_id = str(slice_contract["id"])
    for tag in slice_contract.get("knowledgeTags", []):
        reasons_by_tag.setdefault(tag, set()).add(f"slice:{slice_id}")
    for behavior_id in slice_contract.get("behaviorContractIds", []):
        behavior = model["behaviorById"][behavior_id]
        for tag in behavior.get("knowledgeTags", []):
            reasons_by_tag.setdefault(tag, set()).add(f"behavior:{behavior_id}")
    if planning:
        for row in planning["cases"].values():
            for tag in row["knowledge"].keys() - row["knowledgeFiles"].keys():
                reasons_by_tag.setdefault(tag, set()).add("requirement:" + row["requirementId"])
    return [
        {
            "id": tag,
            "path": model["knowledge"][tag],
            "reasonRefs": sorted(reasons),
        }
        for tag, reasons in sorted(reasons_by_tag.items())
    ]


def _required_checks_for_acceptances(
    acceptance_ids: list[str],
    model: dict[str, Any],
) -> list[dict[str, str]]:
    required: list[dict[str, str]] = []
    for acceptance_id in acceptance_ids:
        acceptance = model["acceptanceById"][acceptance_id]
        validation = acceptance.get("validation")
        if not isinstance(validation, list):
            raise LoopError(f"acceptance {acceptance_id}.validation must be an array")
        for index, check in enumerate(validation):
            prefix = f"acceptance {acceptance_id}.validation[{index}]"
            if not isinstance(check, dict):
                raise LoopError(f"{prefix} must be an object")
            check_id = _require_string(check.get("id"), f"{prefix}.id")
            kind = _require_string(check.get("kind"), f"{prefix}.kind")
            targets = _require_string_list(
                check.get("requiredTargets"),
                f"{prefix}.requiredTargets",
                non_empty=True,
            )
            for target in targets:
                required.append(
                    {
                        "acceptanceId": acceptance_id,
                        "acceptanceCheckId": check_id,
                        "kind": kind,
                        "target": target,
                    }
                )
    return required


def _build_work_packet(
    state: dict[str, Any],
    contract: dict[str, Any],
    model: dict[str, Any],
    *,
    phase: str,
) -> dict[str, Any]:
    slice_id = state.get("activeSliceId")
    if not isinstance(slice_id, str):
        raise LoopError("cannot build a work packet without an active slice")
    slice_contract = model["sliceById"][slice_id]
    acceptance_ids = state["activeAcceptanceIds"]
    acceptance_items = [
        model["acceptanceById"][acceptance_id]
        for acceptance_id in acceptance_ids
    ]
    commands = _commands_from(slice_contract.get("gates", []))
    # Business payloads in an oracle may also contain a field called command.
    commands.extend(check["command"] for item in acceptance_items for check in item["validation"]
                    if isinstance(check.get("command"), str) and check["command"])
    commands = list(dict.fromkeys(commands))
    planning = (slice_planning.work(model["plan"], acceptance_ids, slice_id, model.get("routeDocuments", ()))
                if "planning" in model["plan"] else None)
    packet = {
        "artifactKind": "work_packet",
        "contractRef": state["contractRef"],
        "stateRevision": state["revision"],
        "sliceId": slice_id,
        "phase": phase,
        "planSha256": state["planSha256"],
        "taskWaves": gov.waves(gov.scope(model["plan"], acceptance_ids)["tasks"]),
        "repairGroups": replay.groups(state, acceptance_ids),
        "pathIds": [p["id"] for p in model["plan"]["paths"] if p["acceptanceId"] in acceptance_ids],
        "acceptanceIds": acceptance_ids,
        "dependsOn": slice_contract["dependsOn"],
        "gateDefinitions": slice_contract.get("gates", []),
        "requiredCommands": commands,
        "requiredChecks": _required_checks_for_acceptances(acceptance_ids, model),
        "knowledgeRefs": _knowledge_refs_for_slice(slice_contract, model, planning),
        "constraints": [
            "Mutate only the target workspace and only for this slice.",
            "Do not advance, close, or reclassify another slice.",
            "Resolve data, source, review, model, probe and environment findings before changing implementation.",
            "Update ledger mappings only after production code and evidence exist.",
            "Request independent slice validation before any implemented transition.",
        ],
        "generatedAt": _utc_now(),
    }
    packet["requiredEvaluation"] = workflow_slices.work(state, model["plan"])
    if planning:
        packet["planning"] = planning
    if issues := audit_findings.work(state):
        packet["auditFindings"] = issues
    if evaluation := slice_evaluation.work(state, model["plan"]):
        packet["evaluation"] = evaluation
    return packet


def _validate_work_packet(
    document: dict[str, Any],
    state: dict[str, Any],
    model: dict[str, Any],
) -> None:
    required = {
        "artifactKind",
        "contractRef",
        "stateRevision",
        "sliceId",
        "phase", "planSha256", "taskWaves", "pathIds", "repairGroups", "requiredChecks", "knowledgeRefs",
        "acceptanceIds",
        "dependsOn",
        "gateDefinitions",
        "requiredCommands",
        "constraints",
        "generatedAt",
    }
    if "planning" in model["plan"]:
        required.add("planning")
        expected = slice_planning.work(model["plan"], state["activeAcceptanceIds"], state["activeSliceId"],
                                       model.get("routeDocuments", ()))
        gov.require(gov.same(expected, document.get("planning")), "work packet planning mismatch")
    if issues := audit_findings.work(state):
        required.add("auditFindings")
        gov.require(gov.same(issues, document.get("auditFindings")), "work packet audit mismatch")
    if evaluation := slice_evaluation.work(state, model["plan"]):
        required.add("evaluation")
        gov.require(gov.same(evaluation, document.get("evaluation")), "work packet evaluation mismatch")
    required.add("requiredEvaluation")
    gov.require(gov.same(workflow_slices.work(state, model["plan"]), document.get("requiredEvaluation")),
                "work packet required evaluation mismatch")
    if required != document.keys():
        raise LoopError("work packet keys do not match schema")
    if document.get("artifactKind") != "work_packet":
        raise LoopError("expected work packet")
    if document.get("contractRef") != state["contractRef"]:
        raise LoopError("work packet contractRef does not match execution state")
    if document.get("stateRevision") != state["revision"]:
        raise LoopError("work packet is stale")
    slice_id = state.get("activeSliceId")
    if document.get("sliceId") != slice_id:
        raise LoopError("work packet does not target the active slice")
    validating = _state_map(state)[slice_id]["status"] == "validating"
    if validating != (document.get("phase") == "validation"):
        raise LoopError("work packet phase does not match slice status")
    if document.get("phase") not in {"implementation", "remediation", "validation"}:
        raise LoopError("work packet phase is invalid")
    acceptance_ids = _require_string_list(
        document.get("acceptanceIds"),
        "workPacket.acceptanceIds",
        non_empty=True,
    )
    if acceptance_ids != state["activeAcceptanceIds"]:
        raise LoopError("work packet acceptance ids do not match execution state")
    owned = set(model["sliceById"][slice_id]["acceptanceIds"])
    if not set(acceptance_ids).issubset(owned):
        raise LoopError("work packet contains acceptance ids outside the active slice")
    projected = _build_work_packet(state, {}, model, phase=document["phase"])
    for field in ("planSha256", "taskWaves", "pathIds", "repairGroups", "gateDefinitions", "requiredCommands", "knowledgeRefs"):
        gov.require(document[field] == projected[field], "invalid work packet " + field)
    depends_on = _require_string_list(
        document.get("dependsOn"),
        "workPacket.dependsOn",
    )
    if depends_on != model["sliceById"][slice_id]["dependsOn"]:
        raise LoopError("work packet dependency ids do not match the contract")
    if not isinstance(document.get("gateDefinitions"), list):
        raise LoopError("workPacket.gateDefinitions must be an array")
    _require_string_list(
        document.get("requiredCommands"),
        "workPacket.requiredCommands",
    )
    required_checks = document.get("requiredChecks")
    if required_checks is not None:
        if not isinstance(required_checks, list):
            raise LoopError("workPacket.requiredChecks must be an array")
        expected_checks = _required_checks_for_acceptances(acceptance_ids, model)
        if required_checks != expected_checks:
            raise LoopError(
                "workPacket.requiredChecks does not match the contract check-target matrix"
            )
    knowledge_refs = document.get("knowledgeRefs", [])
    if not isinstance(knowledge_refs, list):
        raise LoopError("workPacket.knowledgeRefs must be an array")
    seen_knowledge: set[str] = set()
    for index, knowledge_ref in enumerate(knowledge_refs):
        prefix = f"workPacket.knowledgeRefs[{index}]"
        if not isinstance(knowledge_ref, dict):
            raise LoopError(f"{prefix} must be an object")
        if set(knowledge_ref) != {"id", "path", "reasonRefs"}:
            raise LoopError(f"{prefix} keys do not match the knowledge reference schema")
        tag = _require_string(knowledge_ref.get("id"), f"{prefix}.id")
        if tag not in model["knowledge"]:
            raise LoopError(f"{prefix}.id is unsupported")
        if tag in seen_knowledge:
            raise LoopError(f"duplicate work packet knowledge id: {tag}")
        seen_knowledge.add(tag)
        expected_path = model["knowledge"][tag]
        if knowledge_ref.get("path") != expected_path:
            raise LoopError(f"{prefix}.path must be {expected_path}")
        _require_string_list(
            knowledge_ref.get("reasonRefs"),
            f"{prefix}.reasonRefs",
            non_empty=True,
        )
    _require_string_list(
        document.get("constraints"),
        "workPacket.constraints",
        non_empty=True,
    )
    _require_string(document.get("generatedAt"), "workPacket.generatedAt")


def _save_state(
    paths: dict[str, Path],
    state: dict[str, Any],
    action: str,
) -> None:
    state["revision"] += 1
    state["updatedAt"] = _utc_now()
    state["lastAction"] = action


def _queue_owner(state, slice_id, aids, reason):
    """Replace only this owner's work. A local result cannot clear a different slice."""
    state["reopenQueue"] = [q for q in state["reopenQueue"] if q["ownerSlice"] != slice_id]
    state["reopenQueue"].extend(dict(acceptanceId=aid, ownerSlice=slice_id, reason=reason)
                                for aid in aids)


def _needs_diagnosis(state, model, slice_state):
    """Narrow diagnosis to exhausted items and preserve the remaining repair scope."""
    exhausted = replay.exhausted(state)
    exhausted.update(slice_evaluation.exhausted(state))
    exhausted.update(r["acceptanceId"] for r in state["pendingReplays"]
                     if repair_context.needs_diagnosis(r.get("eventRepair", {})))
    for fid in audit_findings.replan(state, model["plan"]):
        exhausted.update(state["auditFindings"][fid]["acceptanceIds"])
    active = state["activeAcceptanceIds"]
    due = [aid for aid in active if aid in exhausted]
    if not due and slice_state["consecutiveFailureCount"] < state["maxAttemptsPerFailure"]:
        return False
    slice_id = state["activeSliceId"]
    queued = {row["acceptanceId"] for row in state["reopenQueue"] if row["ownerSlice"] == slice_id}
    state["reopenQueue"].extend(
        dict(acceptanceId=aid, ownerSlice=slice_id, reason="resume invalidated slice after diagnosis")
        for aid in active if aid not in queued and aid not in due)
    slice_state["status"] = "needs_replan"
    state["activeAcceptanceIds"] = due or active
    state["workflowStatus"] = "needs_replan"
    return True


def _activate_next(
    state: dict[str, Any],
    model: dict[str, Any],
    *,
    failed_ids: list[str] | None = None,
) -> tuple[str, str | None]:
    if state.get("activeSliceId") is not None:
        raise LoopError("cannot activate another slice while one is active")
    _mark_ready_states(state, model)
    states = _state_map(state)
    for slice_id in model["orderedSliceIds"]:
        if states[slice_id]["status"] == "ready":
            states[slice_id]["status"] = "in_progress"
            state["activeSliceId"] = slice_id
            owned = model["sliceById"][slice_id]["acceptanceIds"]
            # The first owner repairs the failed subset. Invalidated downstream slices
            # retain their full scope, even if diagnosis temporarily narrows it.
            selected = [aid for aid in owned if aid in failed_ids] if failed_ids else []
            state["activeAcceptanceIds"] = selected or list(owned)
            if _needs_diagnosis(state, model, states[slice_id]):
                return "NEEDS_REPLAN", slice_id
            state["workflowStatus"] = "running"
            return "WORK_READY", slice_id

    statuses = {item["status"] for item in states.values()}
    if statuses == {"implemented"} and state.get("finalBlockers"):
        state["workflowStatus"] = "waiting_external"
        return "WAITING_EXTERNAL", None
    if statuses == {"implemented"}:
        state["workflowStatus"] = "final_ready"
        return "FINAL_READY", None
    if "needs_replan" in statuses:
        state["workflowStatus"] = "needs_replan"
        return "NEEDS_REPLAN", None
    if "externally_blocked" in statuses:
        state["workflowStatus"] = "waiting_external"
        return "WAITING_EXTERNAL", None
    state["workflowStatus"] = "invalid"
    return "INVALID_STATE", None


def _result_payload(
    paths: dict[str, Path],
    state: dict[str, Any],
    result: str,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "state": str(paths["state"]),
        "revision": state["revision"],
        "workflowStatus": state["workflowStatus"],
        "activeSliceId": state["activeSliceId"],
        "activeAcceptanceIds": state["activeAcceptanceIds"],
        "resumeCommand": state["resumeCommand"],
    }
    payload.update(planSha256=state["planSha256"], contractSha256=state["contractSha256"])
    if pending := replay.final_blockers(state):
        payload["finalBlockers"] = pending
    if result in {"WAITING_EXTERNAL", "STATUS"}:
        payload["blockedBySlice"] = {s["sliceId"]: s["externalBlockers"] for s in state["sliceStates"]
                                     if s["externalBlockers"]}
    if "auditFindings" in state:
        payload["auditFindings"] = state["auditFindings"]
    if "workflowPlan" in state:
        payload["requiredEvaluation"] = dict(skill="x2x-eval", plan=gov.digest(state["workflowPlan"]),
            paths={key: {k: v for k, v in item.items() if k != "receipts"}
                   for key, item in state.get("workflowFeedback", {}).items()})
    if "evaluation" in state:
        payload["evaluation"] = slice_evaluation.report(state)
    if result in {"WORK_READY", "SLICE_VALIDATION_REQUIRED"}:
        payload["workPacket"] = str(paths["workPacket"])
    if extra:
        payload.update(extra)
    return payload


def _persist_transition(
    paths: dict[str, Path],
    state: dict[str, Any],
    contract: dict[str, Any],
    model: dict[str, Any],
    *,
    action: str,
    result: str,
    phase: str = "implementation",
    extra: dict[str, Any] | None = None,
) -> None:
    _save_state(paths, state, action)
    packet = None
    if result in {"WORK_READY", "SLICE_VALIDATION_REQUIRED", "YIELDED"} and state["activeSliceId"]:
        if result == "SLICE_VALIDATION_REQUIRED":
            phase = "validation"
        elif result == "YIELDED":
            phase = _read_json(paths["workPacket"])["phase"]
        packet = _build_work_packet(state, contract, model, phase=phase)
    gov.commit(paths, state, packet, _write_json_atomic, scenarios=model.get("scenarioRound"))
    _emit(result, **_result_payload(paths, state, result, extra=extra))


def _behavior_coverage_refs(behavior: dict[str, Any]) -> set[str]:
    refs = {"trigger", "execution"}
    for item in behavior.get("inputs", []):
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            refs.add(f"input:{item['name']}")
    for field, prefix in (
        ("callEdges", "callEdge"),
        ("dataFlows", "dataFlow"),
        ("outcomes", "outcome"),
    ):
        for item in behavior.get(field, []):
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                refs.add(f"{prefix}:{item['id']}")
    for outcome in behavior.get("outcomes", []):
        if not isinstance(outcome, dict):
            continue
        for effect in outcome.get("effects", []):
            if isinstance(effect, dict) and isinstance(effect.get("id"), str):
                refs.add(f"effect:{effect['id']}")
    return refs


def _observed_ui_coverage(log_path: Path, subject_id: str) -> set[str]:
    observed: set[str] = set()
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise LoopError(f"cannot read UI evidence log: {log_path}") from exc
    for line in lines:
        if not line.startswith((UI_COVERAGE_LOG_PREFIX, "A2C_UI_COVERAGE ")):
            continue
        try:
            item = json.loads(line.partition(" ")[2])
        except json.JSONDecodeError as exc:
            raise LoopError(
                f"invalid {UI_COVERAGE_LOG_PREFIX.strip()} record in {log_path}"
            ) from exc
        if not isinstance(item, dict) or item.get("subjectId") != subject_id:
            continue
        observed.update(
            _require_string_list(
                item.get("coverageRefs"),
                f"UI coverage record for {subject_id}.coverageRefs",
                non_empty=True,
            )
        )
    return observed


def _required_proof_subjects(
    acceptance: dict[str, Any],
) -> set[tuple[str, str]]:
    required: set[tuple[str, str]] = set()
    acceptance_kind = acceptance.get("kind")
    subject_refs = acceptance.get("subjectRefs", [])
    if not isinstance(subject_refs, list):
        raise LoopError(f"acceptance {acceptance.get('id')}.subjectRefs must be an array")
    ui_subject_kinds = {
        "screen",
        "surface",
        "node",
        "state",
        "state_effect",
        "navigation",
    }
    for subject in subject_refs:
        if not isinstance(subject, dict):
            continue
        subject_kind = subject.get("kind")
        subject_id = subject.get("id")
        if not isinstance(subject_id, str) or not subject_id:
            continue
        if subject_kind == "behavior":
            required.add(("behavior", subject_id))
        elif subject_kind == "layout":
            required.add(("layout", subject_id))
        elif subject_kind == "platform":
            required.add(("platform", subject_id))
        elif acceptance_kind in {"ui", "navigation"} and subject_kind in ui_subject_kinds:
            required.add(("ui", subject_id))
    if acceptance_kind in {"ui", "navigation"}:
        for layout_id in acceptance.get("layoutContractIds", []):
            if isinstance(layout_id, str) and layout_id:
                required.add(("layout", layout_id))
    return required


def _validate_slice_result(
    result: dict[str, Any],
    state: dict[str, Any],
    model: dict[str, Any],
    artifact_root: Path,
) -> tuple[str, dict[str, dict[str, Any]], list[dict[str, Any]]]:
    if result.get("artifactKind") != "slice_validation_result":
        raise LoopError("expected slice validation result with fresh checks")
    if result.get("contractRef") != state["contractRef"]:
        raise LoopError("slice result contractRef does not match execution state")
    if result.get("stateRevision") != state["revision"]:
        raise LoopError(
            "stale slice result: stateRevision does not match execution state"
        )
    slice_id = state.get("activeSliceId")
    if result.get("sliceId") != slice_id:
        raise LoopError("slice result does not target the active slice")
    verdict = result.get("verdict")
    if verdict not in {"APPROVE", "REJECT", "BLOCKED"}:
        raise LoopError("slice result verdict is invalid")
    expected = set(model["sliceById"][slice_id]["acceptanceIds"])

    checks_raw = result.get("checks")
    if not isinstance(checks_raw, list):
        raise LoopError("slice result checks must be an array")
    checks_by_id: dict[str, dict[str, Any]] = {}
    check_log_paths: dict[str, Path] = {}
    check_required_keys = {
        "id",
        "acceptanceIds",
        "acceptanceCheckIds",
        "kind",
        "command",
        "cwd",
        "target",
        "executionPhase",
        "executed",
        "exitCode",
        "logPath",
        "logSha256",
    }
    check_allowed_keys = {
        *check_required_keys,
        "behaviorContractIds",
        "layoutContractIds",
    }
    specs_by_acceptance: dict[str, dict[str, dict[str, Any]]] = {}
    for acceptance_id in expected:
        acceptance = model["acceptanceById"][acceptance_id]
        validation = acceptance.get("validation")
        if not isinstance(validation, list) or not validation:
            raise LoopError(f"acceptance {acceptance_id}.validation must be non-empty")
        specs: dict[str, dict[str, Any]] = {}
        for spec_index, spec in enumerate(validation):
            if not isinstance(spec, dict):
                raise LoopError(
                    f"acceptance {acceptance_id}.validation[{spec_index}] must be an object"
                )
            spec_id = _require_string(
                spec.get("id"),
                f"acceptance {acceptance_id}.validation[{spec_index}].id",
            )
            if spec_id in specs:
                raise LoopError(
                    f"acceptance {acceptance_id} has duplicate validation id {spec_id}"
                )
            specs[spec_id] = spec
        specs_by_acceptance[acceptance_id] = specs

    artifact_root = artifact_root.expanduser().resolve()
    for index, check in enumerate(checks_raw):
        prefix = f"checks[{index}]"
        if not isinstance(check, dict):
            raise LoopError(f"{prefix} must be an object")
        if not check_required_keys.issubset(check) or not set(check).issubset(
            check_allowed_keys
        ):
            raise LoopError(f"{prefix} keys do not match the normalized check schema")
        check_id = _require_string(check.get("id"), f"{prefix}.id")
        if check_id in checks_by_id:
            raise LoopError(f"duplicate slice check id: {check_id}")
        acceptance_ids = _require_string_list(
            check.get("acceptanceIds"),
            f"{prefix}.acceptanceIds",
            non_empty=True,
        )
        if not set(acceptance_ids).issubset(expected):
            raise LoopError(f"{prefix}.acceptanceIds contains ids outside the active slice")
        acceptance_check_ids = _require_string_list(
            check.get("acceptanceCheckIds"),
            f"{prefix}.acceptanceCheckIds",
            non_empty=True,
        )
        kind = _require_string(check.get("kind"), f"{prefix}.kind")
        target = _require_string(check.get("target"), f"{prefix}.target")
        for acceptance_id in acceptance_ids:
            matching_specs = [
                specs_by_acceptance[acceptance_id][spec_id]
                for spec_id in acceptance_check_ids
                if spec_id in specs_by_acceptance[acceptance_id]
            ]
            if not matching_specs:
                raise LoopError(
                    f"{prefix} does not name a contract check for {acceptance_id}"
                )
            if not any(
                spec.get("kind") == kind
                and target in spec.get("requiredTargets", [])
                for spec in matching_specs
            ):
                raise LoopError(
                    f"{prefix} kind/target does not match a contract check for "
                    f"{acceptance_id}"
                )
        _require_string(check.get("command"), f"{prefix}.command")
        _require_string(check.get("cwd"), f"{prefix}.cwd")
        if check.get("executionPhase") not in EXECUTION_PHASES:
            raise LoopError(f"{prefix}.executionPhase is invalid")
        executed = check.get("executed")
        if not isinstance(executed, bool):
            raise LoopError(f"{prefix}.executed must be boolean")
        exit_code = check.get("exitCode")
        if exit_code is not None and (
            not isinstance(exit_code, int) or isinstance(exit_code, bool)
        ):
            raise LoopError(f"{prefix}.exitCode must be integer or null")
        if executed and exit_code is None:
            raise LoopError(f"{prefix}.executed=true requires an exitCode")
        if not executed and exit_code is not None:
            raise LoopError(f"{prefix}.executed=false requires exitCode=null")
        for field in ("behaviorContractIds", "layoutContractIds"):
            if field in check:
                _require_string_list(check[field], f"{prefix}.{field}")
        log_ref = _require_string(check.get("logPath"), f"{prefix}.logPath")
        log_relative = Path(log_ref)
        if log_relative.is_absolute() or ".." in log_relative.parts:
            raise LoopError(f"{prefix}.logPath must stay under the migration artifact root")
        log_path = (artifact_root / log_relative).resolve()
        try:
            log_path.relative_to(artifact_root)
        except ValueError as exc:
            raise LoopError(
                f"{prefix}.logPath escapes the migration artifact root"
            ) from exc
        if not log_path.is_file():
            raise LoopError(f"{prefix}.logPath does not exist: {log_ref}")
        declared_hash = _require_string(
            check.get("logSha256"),
            f"{prefix}.logSha256",
        )
        if len(declared_hash) != 64 or any(
            char not in "0123456789abcdef" for char in declared_hash
        ):
            raise LoopError(f"{prefix}.logSha256 must be lowercase SHA-256")
        if _sha256(log_path) != declared_hash:
            raise LoopError(f"{prefix}.logSha256 does not match the raw log")
        checks_by_id[check_id] = check
        check_log_paths[check_id] = log_path

    acceptance_results = result.get("acceptanceResults")
    if not isinstance(acceptance_results, list):
        raise LoopError("slice result acceptanceResults must be an array")
    by_id: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(acceptance_results):
        if not isinstance(item, dict):
            raise LoopError(f"acceptanceResults[{index}] must be an object")
        acceptance_id = _require_string(
            item.get("acceptanceId"),
            f"acceptanceResults[{index}].acceptanceId",
        )
        if acceptance_id in by_id:
            raise LoopError(f"duplicate slice acceptance result: {acceptance_id}")
        status = item.get("status")
        if status not in {"PASS", "FAIL", "BLOCKED"}:
            raise LoopError(f"invalid result status for {acceptance_id}")
        check_ids = _require_string_list(
            item.get("checkIds"),
            f"acceptanceResults[{index}].checkIds",
        )
        unknown_checks = sorted(set(check_ids) - set(checks_by_id))
        if unknown_checks:
            raise LoopError(
                f"acceptance {acceptance_id} references unknown checks: "
                + ", ".join(unknown_checks)
            )
        for check_id in check_ids:
            if acceptance_id not in checks_by_id[check_id]["acceptanceIds"]:
                raise LoopError(
                    f"check {check_id} is not scoped to acceptance {acceptance_id}"
                )
        if status in {"PASS", "FAIL"} and not check_ids:
            raise LoopError(f"{status} acceptance {acceptance_id} requires checkIds")
        successful = [
            check_id
            for check_id in check_ids
            if checks_by_id[check_id]["executed"]
            and checks_by_id[check_id]["exitCode"] == 0
        ]
        if status == "PASS" and len(successful) != len(check_ids):
            raise LoopError(
                f"PASS acceptance {acceptance_id} references an unsuccessful check"
            )
        if status == "FAIL" and len(successful) == len(check_ids):
            raise LoopError(
                f"FAIL acceptance {acceptance_id} requires a failed or unexecuted check"
            )
        if status == "PASS":
            for spec_id, spec in specs_by_acceptance[acceptance_id].items():
                spec_kind = spec.get("kind")
                targets = _require_string_list(
                    spec.get("requiredTargets"),
                    f"acceptance {acceptance_id}.validation[{spec_id}].requiredTargets",
                    non_empty=True,
                )
                for required_target in targets:
                    matrix_closed = any(
                        acceptance_id in checks_by_id[check_id]["acceptanceIds"]
                        and spec_id
                        in checks_by_id[check_id]["acceptanceCheckIds"]
                        and checks_by_id[check_id]["kind"] == spec_kind
                        and checks_by_id[check_id]["target"] == required_target
                        and checks_by_id[check_id]["executed"]
                        and checks_by_id[check_id]["exitCode"] == 0
                        for check_id in check_ids
                    )
                    if not matrix_closed:
                        raise LoopError(
                            f"PASS acceptance {acceptance_id} is missing successful "
                            f"check {spec_id} for target {required_target}"
                        )
        _require_string(
            item.get("responsibleLayer"),
            f"acceptanceResults[{index}].responsibleLayer",
        )
        _require_string_list(
            item.get("rerunCommands"),
            f"acceptanceResults[{index}].rerunCommands",
        )
        by_id[acceptance_id] = item

    if set(by_id) != expected:
        raise LoopError(
            "slice result acceptance ids must exactly match the active slice"
        )

    proofs_raw = result.get("proofs", [])
    if not isinstance(proofs_raw, list):
        raise LoopError("slice result proofs must be an array")
    proofs_by_subject: dict[tuple[str, str], dict[str, Any]] = {}
    allowed_proof_subjects: set[tuple[str, str]] = set()
    for acceptance_id in expected:
        allowed_proof_subjects.update(
            _required_proof_subjects(model["acceptanceById"][acceptance_id])
        )
    for index, proof in enumerate(proofs_raw):
        prefix = f"proofs[{index}]"
        if not isinstance(proof, dict):
            raise LoopError(f"{prefix} must be an object")
        if set(proof) != {"type", "subjectId", "coverageRefs", "checkIds"}:
            raise LoopError(f"{prefix} keys do not match the proof schema")
        proof_type = _require_string(proof.get("type"), f"{prefix}.type")
        if proof_type not in PROOF_TYPES:
            raise LoopError(f"{prefix}.type is unsupported")
        subject_id = _require_string(proof.get("subjectId"), f"{prefix}.subjectId")
        subject_key = (proof_type, subject_id)
        if subject_key not in allowed_proof_subjects:
            raise LoopError(f"{prefix} is not scoped to an active acceptance subject")
        if subject_key in proofs_by_subject:
            raise LoopError(
                f"duplicate {proof_type} proof for subject {subject_id}"
            )
        coverage_refs = set(
            _require_string_list(
                proof.get("coverageRefs"),
                f"{prefix}.coverageRefs",
                non_empty=True,
            )
        )
        proof_check_ids = _require_string_list(
            proof.get("checkIds"),
            f"{prefix}.checkIds",
            non_empty=True,
        )
        unknown_checks = sorted(set(proof_check_ids) - set(checks_by_id))
        if unknown_checks:
            raise LoopError(
                f"{prefix} references unknown checks: " + ", ".join(unknown_checks)
            )
        if any(
            not checks_by_id[check_id]["executed"]
            or checks_by_id[check_id]["exitCode"] != 0
            for check_id in proof_check_ids
        ):
            raise LoopError(f"{prefix} may reference only successful checks")
        if proof_type == "behavior":
            behavior = model["behaviorById"].get(subject_id)
            if behavior is None:
                raise LoopError(f"{prefix}.subjectId is not a behavior contract")
            required_coverage = _behavior_coverage_refs(behavior)
            unknown_coverage = coverage_refs - required_coverage
            missing_coverage = required_coverage - coverage_refs
            if unknown_coverage:
                raise LoopError(
                    f"{prefix}.coverageRefs contains unknown behavior refs: "
                    + ", ".join(sorted(unknown_coverage))
                )
            if missing_coverage:
                raise LoopError(
                    f"{prefix}.coverageRefs misses behavior refs: "
                    + ", ".join(sorted(missing_coverage))
                )
            if any(
                subject_id
                not in checks_by_id[check_id].get("behaviorContractIds", [])
                for check_id in proof_check_ids
            ):
                raise LoopError(
                    f"{prefix} checks must declare behaviorContractIds={subject_id}"
                )
        elif proof_type == "ui":
            required_coverage = model["uiCoverageBySubject"].get(subject_id)
            if not required_coverage:
                raise LoopError(
                    f"{prefix}.subjectId has no source-backed UI coverage model"
                )
            unknown_coverage = coverage_refs - required_coverage
            missing_coverage = required_coverage - coverage_refs
            if unknown_coverage:
                raise LoopError(
                    f"{prefix}.coverageRefs contains unknown UI refs: "
                    + ", ".join(sorted(unknown_coverage))
                )
            if missing_coverage:
                raise LoopError(
                    f"{prefix}.coverageRefs misses UI refs: "
                    + ", ".join(sorted(missing_coverage))
                )
            if any(
                checks_by_id[check_id].get("kind")
                not in {"ui-structure", "ui-runtime"}
                for check_id in proof_check_ids
            ):
                raise LoopError(
                    f"{prefix} must reference only ui-structure or ui-runtime checks"
                )
            observed_coverage: set[str] = set()
            for check_id in proof_check_ids:
                observed_coverage.update(
                    _observed_ui_coverage(
                        check_log_paths[check_id],
                        subject_id,
                    )
                )
            if observed_coverage != required_coverage:
                missing_observed = required_coverage - observed_coverage
                unknown_observed = observed_coverage - required_coverage
                details: list[str] = []
                if missing_observed:
                    details.append(
                        "missing " + ", ".join(sorted(missing_observed))
                    )
                if unknown_observed:
                    details.append(
                        "unknown " + ", ".join(sorted(unknown_observed))
                    )
                raise LoopError(
                    f"{prefix} UI evidence log does not close observed coverage: "
                    + "; ".join(details)
                )
        elif proof_type == "layout" and any(
            subject_id not in checks_by_id[check_id].get("layoutContractIds", [])
            for check_id in proof_check_ids
        ):
            raise LoopError(
                f"{prefix} checks must declare layoutContractIds={subject_id}"
            )
        proofs_by_subject[subject_key] = proof

    for acceptance_id, item in by_id.items():
        if item["status"] != "PASS":
            continue
        required_subjects = _required_proof_subjects(
            model["acceptanceById"][acceptance_id]
        )
        for proof_type, subject_id in required_subjects:
            proof = proofs_by_subject.get((proof_type, subject_id))
            if proof is None:
                raise LoopError(
                    f"PASS acceptance {acceptance_id} requires a scoped "
                    f"{proof_type} proof for {subject_id}"
                )
            if not any(
                check_id in item["checkIds"]
                and acceptance_id in checks_by_id[check_id]["acceptanceIds"]
                for check_id in proof["checkIds"]
            ):
                raise LoopError(
                    f"{proof_type} proof for {subject_id} has no check scoped to "
                    f"acceptance {acceptance_id}"
                )
            has_semantic_check = False
            for check_id in proof["checkIds"]:
                if check_id not in item["checkIds"]:
                    continue
                check = checks_by_id[check_id]
                for spec_id in check["acceptanceCheckIds"]:
                    spec = specs_by_acceptance[acceptance_id].get(spec_id)
                    if not isinstance(spec, dict):
                        continue
                    oracle = spec.get("oracle")
                    if (
                        isinstance(oracle, dict)
                        and oracle.get("type") != "exit_code"
                    ):
                        has_semantic_check = True
                        break
                if has_semantic_check:
                    break
            if not has_semantic_check:
                raise LoopError(
                    f"{proof_type} proof for {subject_id} must reference a "
                    "contract check with a semantic oracle"
                )

    statuses = {item["status"] for item in by_id.values()}
    derived = (
        "REJECT"
        if "FAIL" in statuses
        else "BLOCKED"
        if "BLOCKED" in statuses
        else "APPROVE"
    )
    if verdict != derived:
        raise LoopError(f"slice verdict {verdict} contradicts derived verdict {derived}")

    blockers_raw = result.get("externalBlockers")
    if not isinstance(blockers_raw, list):
        raise LoopError("slice result externalBlockers must be an array")
    blockers = [
        _validate_external_blocker(blocker, expected, f"externalBlockers[{index}]")
        for index, blocker in enumerate(blockers_raw)
    ]
    blocked_ids = {
        acceptance_id
        for acceptance_id, item in by_id.items()
        if item["status"] == "BLOCKED"
    }
    blocker_ids = {item["acceptanceId"] for item in blockers}
    if verdict == "BLOCKED" and blocker_ids != blocked_ids:
        raise LoopError(
            "externalBlockers must exactly cover BLOCKED acceptance results"
        )
    if verdict != "BLOCKED" and blockers:
        raise LoopError("externalBlockers are allowed only for a BLOCKED verdict")
    return verdict, by_id, blockers


def _failure_signature(
    result: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
) -> str:
    declared = result.get("failureSignature")
    if isinstance(declared, str) and declared:
        return declared
    basis = [
        {
            "acceptanceId": acceptance_id,
            "layer": item.get("responsibleLayer"),
            "rerunCommands": item.get("rerunCommands", []),
        }
        for acceptance_id, item in sorted(by_id.items())
        if item.get("status") == "FAIL"
    ]
    return hashlib.sha256(
        json.dumps(basis, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _clear_failure(slice_state):
    slice_state["consecutiveFailureCount"] = 0
    slice_state["lastFailureSignature"] = None
    slice_state.pop("lastFailureScope", None)


def _validate_ledger_for_verdict(
    paths: dict[str, Path],
    by_id: dict[str, dict[str, Any]],
    verdict: str,
) -> None:
    entries = gov.ledger_entries(paths["migrationDir"])
    missing = sorted(set(by_id) - set(entries))
    if missing:
        raise LoopError("ledger is missing active slice entries: " + ", ".join(missing))
    if verdict == "APPROVE":
        wrong = sorted(
            acceptance_id
            for acceptance_id in by_id
            if entries[acceptance_id].get("status") != "implemented"
        )
        if wrong:
            raise LoopError(
                "APPROVE requires implemented ledger entries: " + ", ".join(wrong)
            )
    elif verdict == "BLOCKED":
        wrong: list[str] = []
        for acceptance_id, result in by_id.items():
            expected = "implemented" if result["status"] == "PASS" else "blocked"
            if entries[acceptance_id].get("status") != expected:
                wrong.append(f"{acceptance_id}={expected}")
        if wrong:
            raise LoopError(
                "BLOCKED verdict contradicts ledger statuses: " + ", ".join(wrong)
            )


def _dependents(model: dict[str, Any], roots: set[str]) -> set[str]:
    """Reopen transitive consumers, including reviewed regression links outside the build DAG."""
    consumers = {key: set() for key in model["sliceById"]}
    for sid, item in model["sliceById"].items():
        for parent in item["dependsOn"]:
            consumers[parent].add(sid)
    if "planning" in model.get("plan", {}):
        owners = model["ownerByAcceptance"]
        decisions = model["plan"]["planning"]["target"]["decisions"]
        for cid, row in decisions.items():
            consumers[owners[cid]].update(owners[other] for other in row.get("regressionCaseIds", []))
    result = set(roots)
    pending = list(roots)
    while pending:
        affected = consumers[pending.pop()] - result
        result.update(affected)
        pending.extend(affected)
    return result


def _all_checks(model):
    return _required_checks_for_acceptances(list(model["acceptanceById"]), model)


def _verify_baseline(paths, target, state, model, document, aids):
    plan = model["plan"]
    case_quality.approval(document)
    entries = gov.ledger_entries(paths["migrationDir"])
    if "planning" in plan:
        slice_planning.verify_targets(plan, target, entries, aids, paths["migrationDir"])
    implementation_trace.checkpoint(paths["migrationDir"], target, plan, state, aids, verify=True)
    gov.require(gov.baseline(plan, target, aids) == state["baseline"], "code changed during verification")
    gov.bind_production(state, plan, paths["migrationDir"], entries, aids, verify=True)
    gov.verify_assets(plan, target, paths["migrationDir"], aids)
    gov.verify_tests(plan, state, paths["migrationDir"], document.get("checks", []), aids)
    gov.verify_observations(plan, state, paths["migrationDir"], document.get("checks", []), aids)


def _coverage(ctx, plan, contract, *, frozen=None):
    report = evidence.source_report(ctx.cfg, ctx.base, plan["tasks"], ctx.pinned)
    implementation_trace.validate_plan(ctx, plan, report)
    if report is None:
        return None
    gov.require(report["status"] == "ACCOUNTED", "unresolved source facts; run coverage --plan")
    declared = {item["path"]: item["sha256"] for item in contract["sourceEvidence"]}
    gov.require(all(declared.get(path) == stamp for path, stamp in report["sources"].items()),
                "include scanned files in contract sourceEvidence")
    sources = {item["id"]: item for item in contract["sourceEvidence"]}
    owners = {task["id"]: task["acceptanceId"] for task in plan["tasks"]}
    refs = {item["id"]: item["sourceEvidenceIds"] for item in contract["acceptanceItems"]}
    for fact in report["facts"]:
        for task in report["mappings"].get(fact["id"], ()):
            aid = owners[task]
            gov.require(any(sources[ref]["path"] == fact["file"]
                            and sources[ref].get("lineStart", 1) <= fact["line"]
                            <= sources[ref].get("lineEnd", fact["line"]) for ref in refs[aid]),
                        f"source fact outside acceptance evidence: {fact['id']} / {aid}")
    if frozen:
        path = gov.local(ctx.root, "frozen/" + frozen + ".json")
        gov.require(gov.sha(path) == frozen and report == gov.read(path), "source coverage changed")
        return frozen
    path = gov.local(ctx.root, "source-coverage.json")
    _write_json_atomic(path, report)
    return gov.snapshot(ctx.root, path)


def command_plan(args):
    paths = _paths(args)
    root = paths["migrationDir"]
    contract_file = gov.local(root, "migration_contract.json")
    generate = not contract_file.exists()
    if generate:
        gov.require(args.context.project, "missing migration contract")
        contract = slice_planning.contract_from(args.context)
    else:
        contract = _read_json(contract_file)
    model = _contract_model(contract, args.context.knowledge(contract))
    out = gov.local(root, "plan.json")
    gov.require(not out.exists() and not paths["state"].exists(), "plan exists; edit draft or revise")
    discovery = evidence.source_report(args.context.cfg, args.context.base, None)
    if discovery is not None:
        _write_json_atomic(gov.local(root, "source-candidates.json"), discovery)
    draft = gov.draft(contract, _all_checks(model))
    if args.context.project:
        slice_planning.populate(draft, args.context.project, model, contract)
    if generate:
        _write_json_atomic(contract_file, contract)
    _write_json_atomic(out, draft)
    _emit("PLAN_DRAFT", path=str(out))


def command_recover(args):
    target = args.target
    paths = _paths(args)
    root = paths["migrationDir"]
    _, event = gov.history(root)
    gov.require(event, "no committed state")
    state = event["state"]
    args.context.verify(state)
    plan = _current_plan(root, state)
    audit_findings.retain(state, plan, root)
    contract = gov.local(root, "migration_contract.json")
    source = gov.local(root, "frozen/" + state["contractSha256"] + ".json")
    gov.require(gov.sha(source) == state["contractSha256"], "corrupt contract snapshot")
    if not contract.exists() or gov.sha(contract) != state["contractSha256"]:
        if contract.exists():
            gov.snapshot(root, contract)
        gov.restore(source, contract)
    gov.project(paths, event, _write_json_atomic)
    _emit("RECOVERED", revision=state["revision"], resumeCommand=state["resumeCommand"])


def _reopen(paths, state, contract, model, affected, action, blockers=(), *, stalled=False):
    invalid = _dependents(model, {model["ownerByAcceptance"][a] for a in affected})
    # A scope revision invalidates measurements, but cannot restore external prerequisites.
    if "finalBlockers" not in state and replay.final_blockers(state):
        state["finalBlockers"] = state["reopenQueue"]
        state["reopenQueue"] = []
    if state["activeSliceId"]:
        gov.require(state["activeSliceId"] in invalid, "finish the unrelated active slice first")
    for sid, item in _state_map(state).items():
        if sid in invalid and item["status"] != "externally_blocked":
            item["status"] = "not_started"
    state.update(activeSliceId=None, activeAcceptanceIds=[])
    if not model.get("scenarioRound"):
        state["baseline"] = {}
    for blocker in blockers:
        owner = model["ownerByAcceptance"][blocker["acceptanceId"]]
        item = _state_map(state)[owner]
        item["status"] = "externally_blocked"
        item["externalBlockers"].append(blocker)
    queued = {row["acceptanceId"] for row in state["reopenQueue"]}
    state["reopenQueue"].extend(dict(acceptanceId=a, ownerSlice=model["ownerByAcceptance"][a],
                                    reason=action) for a in sorted(set(affected) - queued))
    result, active = _activate_next(state, model)
    if active and stalled:
        _state_map(state)[active]["status"] = state["workflowStatus"] = "needs_replan"
        result = "NEEDS_REPLAN"
    _persist_transition(paths, state, contract, model, action=action, result=result,
                        phase="remediation" if active in invalid else "implementation",
                        extra={"invalidatedSliceIds": sorted(invalid)})


def command_iterate(args):
    """Reopen only the affected closure. Never synthesize an approval or reset budgets."""
    import assessment
    paths, state, _, contract, model = _load_context(args)
    gov.require(state["workflowStatus"] == "complete", "finish the current workflow first")
    report = _read_json(args.assessment)
    link = iteration.verify(report, assessment.locked_slices(args.context))
    root = paths["migrationDir"]
    stamp = _seal_iteration(root, state, args.assessment, link)
    if not link["requiresChange"] and "planning" in model["plan"]:
        refresh = iteration.source_refresh(link, model["plan"]["paths"])
        if refresh:
            slice_planning.supplement_source(args.context, state, model["plan"], refresh=refresh)
    state.pop("implementationTraceSha256", None)
    state.pop("targetRegression", None)
    _reopen(paths, state, contract, model, link["acceptanceIds"], "iteration:" + stamp,
            stalled=link["requiresChange"])


def command_revise(args):
    target = args.target
    paths, state, contract_path, contract, model = _load_context(args)
    root = paths["migrationDir"]
    gov.require(state["workflowStatus"] in {"running", "needs_replan", "waiting_external", "final_ready"}
                and not any(s["status"] == "validating" for s in state["sliceStates"]),
                "cannot revise while validating or completed")
    change = _read_json(args.change)
    candidate = gov.local(root, "candidate.json")
    proposed = gov.local(root, "candidate-plan.json")
    new, plan = _read_json(candidate), _read_json(proposed)
    affected = gov.check_change(change, state, contract, new, model["plan"], plan, model)
    _run_artifact_validator("contract", candidate, args.context)
    model = _contract_model(new, args.context.knowledge(new))
    model["routeDocuments"] = args.context.route["documents"]
    gov.validate_plan(plan, model, _all_checks(model), target, root, args.context.cfg)
    if "planning" in args.context.cfg:
        slice_planning.validate(plan, gov.plan_for(root, state)["planning"], model, target)
        slice_planning.verify_inputs(plan, target)
    else:
        gov.require("planning" not in plan, "enable planning in the profile")
    if state.get("iterationSha256"):
        updated = {p["id"]: p for p in plan["paths"]}
        for original in gov.plan_for(root, state)["paths"]:
            pid = original["id"]
            gov.require(pid in updated and iteration.retains(original, updated[pid]),
                        "retain iteration path and checks: " + pid)
    for spec in plan["paths"]:
        dom_knowledge.select(args.context.route, spec)
    if args.context.route.get("executionReceipts"):
        probes = capability_plan.probe(args.context.cfg, plan["paths"], args.context.base, args.context.pinned,
                                       route=args.context.route)
        state["executionReceipts"] = probes
        args.context.route["executionReceipts"] = probes
    model["plan"] = plan
    replay.ensure_retained(state, plan)
    audit_findings.retain(state, plan)
    state["coverageSha256"] = _coverage(args.context, plan, new)
    slice_evaluation.freeze(args.context, state, plan, _write_json_atomic)
    if "planning" in plan:
        slice_planning.supplement_source(args.context, state, plan)
    state.pop("implementationTraceSha256", None)
    state["planSha256"] = gov.snapshot(root, proposed)
    state["contractSha256"] = gov.snapshot(root, candidate)
    gov.require(gov.same(gov.read(root / "frozen" / (state["contractSha256"] + ".json")), new)
                and gov.same(gov.plan_for(root, state), plan), "candidate changed while reviewing")
    state["authors"] = sorted(set(state["authors"]) | {t["author"] for t in plan["tasks"]})
    state["records"].append(gov.snapshot(root, args.change))
    _reopen(paths, state, new, model, affected, "revision:" + change["id"])


def command_findings(args):
    paths, state, _, contract, model = _load_context(args)
    gov.require(state["workflowStatus"] == "final_validating", "not in final review")
    report = _read_json(args.report)
    gov.bound(report, state)
    gov.independent_auditor(report, state, model["plan"])
    case_quality.completed(report, verdict=True)
    stamp = gov.sha(args.report)
    affected = audit_findings.record(state, model, report, stamp)
    blocked = {aid for item in report["openFindings"] if item.get("category") == "ENVIRONMENT"
               for aid in item["acceptanceIds"]}
    blockers = report.get("externalBlockers", [])
    gov.require(isinstance(blockers, list) and {b["acceptanceId"] for b in blockers} == blocked,
                "environment findings require matching externalBlockers")
    for blocker in blockers:
        _validate_external_blocker(blocker, blocked, "audit blocker")
    frozen = gov.local(paths["migrationDir"], "frozen/" + stamp + ".json")
    gov.require(gov.snapshot(paths["migrationDir"], args.report) == stamp and gov.same(gov.read(frozen), report),
                "audit report changed while reviewing")
    state["records"].append(stamp)
    _reopen(paths, state, contract, model, affected, "audit_findings", blockers)


def _seal_iteration(root, state, file, link):
    stamp = gov.snapshot(root, file)
    gov.require(gov.digest(gov.read(gov.local(root, "frozen/" + stamp + ".json"))) == link["assessmentSha256"],
                "assessment changed during dispatch")
    state["records"].append(stamp)
    state["iterationSha256"] = stamp
    return stamp


def command_init(args: argparse.Namespace) -> None:
    target = args.target
    paths = _paths(args)
    if paths["state"].exists() or gov.history(paths["migrationDir"])[1]:
        raise LoopError(
            f"execution state already exists: {paths['state']} (resume or recover)"
        )
    contract_path = gov.local(paths["migrationDir"], "migration_contract.json")
    contract = _read_json(contract_path)
    _run_artifact_validator("contract", contract_path, args.context)
    model = _contract_model(contract, args.context.knowledge(contract))
    root = paths["migrationDir"]
    plan_file = gov.local(root, "plan.json")
    plan = _read_json(plan_file)
    gov.validate_plan(plan, model, _all_checks(model), target, root, args.context.cfg)
    if args.context.project:
        slice_planning.check_contract(args.context.project, contract)
        slice_planning.validate(plan, args.context.project, model, target)
    else:
        gov.require("planning" not in plan, "enable planning in the profile")
    model["plan"] = plan
    contract_ref = _relative_to_target(contract_path, target)
    parent = None
    if args.from_assessment or args.previous_profile or args.approve_scope:
        gov.require(args.from_assessment and args.previous_profile and args.approve_scope and args.context.project,
                    "scope replan requires previous profile, assessment, approval and planning")
        parent = iteration.bind_slices(args.context, plan, contract, args.previous_profile, _read_json(args.from_assessment),
                                       args.approve_scope, args.max_attempts)
    args.context.materialize(contract)
    model["routeDocuments"] = args.context.route["documents"]
    for spec in plan["paths"]:
        dom_knowledge.select(args.context.route, spec)
    probes = capability_plan.probe(args.context.cfg, plan["paths"], args.context.base, args.context.pinned,
                                   route=args.context.route)
    if probes:
        args.context.route["executionReceipts"] = probes
    initial = dict(revision=0)
    slice_evaluation.freeze(args.context, initial, plan, _write_json_atomic)
    measured = slice_planning.measure_source(args.context, plan, parent=parent) if args.context.project else []
    state: dict[str, Any] = {
        **initial,
        "artifactKind": "execution_state",
        "contractRef": contract_ref,
        "contractSha256": gov.snapshot(root, contract_path),
        "planSha256": gov.snapshot(root, plan_file),
        "coverageSha256": _coverage(args.context, plan, contract),
        "pendingReplays": [],
        "usedObservations": measured,
        "authors": sorted({t["author"] for t in plan["tasks"]}),
        "baseline": {},
        "records": [],
        "shards": gov.shard_hashes(root, contract),
        "workflowStatus": "running",
        "activeSliceId": None,
        "activeAcceptanceIds": [],
        "maxAttemptsPerFailure": args.max_attempts,
        "sliceStates": [
            _new_slice_state(slice_id)
            for slice_id in model["orderedSliceIds"]
        ],
        "reopenQueue": [],
        "replanHistory": [],
        "externalResumeHistory": [],
        "lastAction": "init",
        "updatedAt": _utc_now(),
        "resumeCommand": _resume_command(args.context.profile),
        "profileSha256": args.context.digest,
        "artifactPair": args.context.pair,
        "routeSha256": args.context.freeze(contract, _write_json_atomic),
    }
    if parent:
        _seal_iteration(root, state, args.from_assessment, parent)
    if args.context.project:
        snapshot = model["plan"]["planning"]["target"]
        if snapshot.get("regressions"):
            state["targetProbeKinds"] = {}
            state["targetBaseline"] = target_regression.measure(
                snapshot, target, args.context.base, levels=state["targetProbeKinds"])
            if parent:
                gov.require(all(state["targetBaseline"].get(k) == v for k, v in parent["targetBaseline"].items()),
                            "target regression baseline changed across plans")
        # Some knowledge selections acquire their local paths only during freezing.
        model["knowledge"] = args.context.knowledge(contract)
        args.context.verify(state)
    result, _ = _activate_next(state, model)
    _persist_transition(
        paths,
        state,
        contract,
        model,
        action="init",
        result=result,
    )


def command_resume(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    workflow_status = state["workflowStatus"]
    active_slice = state["activeSliceId"]
    states = _state_map(state)

    if workflow_status == "complete":
        import assessment
        report = assessment.locked_slices(args.context)
        extra = {k: report[k] for k in ("evidenceStatus", "projectDelivery", "iteration") if k in report}
        _emit("COMPLETE", **_result_payload(paths, state, "COMPLETE", extra=extra))
        return
    if workflow_status == "waiting_external":
        _emit(
            "WAITING_EXTERNAL",
            **_result_payload(paths, state, "WAITING_EXTERNAL"),
        )
        return
    if workflow_status == "final_ready":
        _emit("FINAL_READY", **_result_payload(paths, state, "FINAL_READY"))
        return
    if workflow_status == "final_validating":
        _emit(
            "FINAL_VALIDATION_REQUIRED",
            **_result_payload(
                paths,
                state,
                "FINAL_VALIDATION_REQUIRED",
                extra={"resultPath": str(paths["finalResult"])},
            ),
        )
        return
    if workflow_status == "needs_replan":
        _emit("NEEDS_REPLAN", **_result_payload(paths, state, "NEEDS_REPLAN"))
        return
    if workflow_status == "invalid":
        _emit("INVALID_STATE", **_result_payload(paths, state, "INVALID_STATE"))
        return
    if active_slice is not None:
        active_status = states[active_slice]["status"]
        if active_status == "validating":
            if workflow_status == "yielded":
                state["workflowStatus"] = "running"
                _persist_transition(paths, state, contract, model, action="resume_validation",
                    result="SLICE_VALIDATION_REQUIRED",
                    extra={"resultPath": str(paths["sliceResults"] / f"{active_slice}-r{state['revision']+1}.json")})
                return
            result_path = (
                paths["sliceResults"]
                / f"{active_slice}-r{state['revision']}.json"
            )
            _emit(
                "SLICE_VALIDATION_REQUIRED",
                **_result_payload(
                    paths,
                    state,
                    "SLICE_VALIDATION_REQUIRED",
                    extra={"resultPath": str(result_path)},
                ),
            )
            return
        if active_status in {"in_progress", "needs_replan"}:
            packet = _read_json(paths["workPacket"])
            _validate_work_packet(packet, state, model)
            if workflow_status == "yielded":
                state["workflowStatus"] = "running"
                _persist_transition(
                    paths,
                    state,
                    contract,
                    model,
                    action="resume_after_yield",
                    result="WORK_READY",
                    phase=packet["phase"],
                )
                return
            _emit("WORK_READY", **_result_payload(paths, state, "WORK_READY"))
            return

    result, _ = _activate_next(state, model)
    _persist_transition(
        paths,
        state,
        contract,
        model,
        action="resume_select_next",
        result=result,
    )


def command_request_validation(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    slice_id = state.get("activeSliceId")
    if not isinstance(slice_id, str):
        raise LoopError("no active slice to validate")
    slice_state = _state_map(state)[slice_id]
    if state["workflowStatus"] != "running" or slice_state["status"] != "in_progress":
        raise LoopError("active slice must be in_progress before validation")
    packet = _read_json(paths["workPacket"])
    _validate_work_packet(packet, state, model)
    _run_artifact_validator("ledger", paths["ledger"], args.context)
    entries = gov.ledger_entries(paths["migrationDir"])
    missing = sorted(
        set(model["sliceById"][slice_id]["acceptanceIds"]) - set(entries)
    )
    if missing:
        raise LoopError(
            "ledger must contain every active slice acceptance before validation: "
            + ", ".join(missing)
        )
    slice_state["status"] = "validating"
    state["workflowStatus"] = "running"
    state["activeAcceptanceIds"] = list(model["sliceById"][slice_id]["acceptanceIds"])
    evidence.require_ready(p for p in model["plan"]["paths"] if p["acceptanceId"] in state["activeAcceptanceIds"])
    gov.verify_assets(model["plan"], target, paths["migrationDir"], state["activeAcceptanceIds"])
    state["baseline"] = gov.baseline(model["plan"], target, state["activeAcceptanceIds"])
    for replay_item in state["pendingReplays"]:
        aid = replay_item["acceptanceId"]
        if "eventRepair" in replay_item and aid in state["activeAcceptanceIds"]:
            previous = replay_item["eventRepair"]["targetFiles"]
            gov.require(any(state["baseline"].get(k) != v for k, v in previous.items()),
                        "edit event path implementation before preview: " + replay_item["pathId"])
    gov.bind_production(state, model["plan"], paths["migrationDir"], entries, state["activeAcceptanceIds"])
    implementation_trace.checkpoint(paths["migrationDir"], target, model["plan"], state,
                                    state["activeAcceptanceIds"], mobile=args.context.adapter == "mobile")
    target_regression.verify_slice(state, args.context, model["plan"])
    _persist_transition(paths, state, contract, model, action="request_slice_validation",
                        result="SLICE_VALIDATION_REQUIRED",
                        extra={"resultPath": str(paths["sliceResults"] / f"{slice_id}-r{state['revision']+1}.json")})


def _record_replay(root, state, model, document, findings, passed):
    plan = model["plan"]
    scenario_retrospect.record(root, state, model, document, findings, passed=passed)
    active = {row["acceptanceId"] for row in document["acceptanceResults"]}
    tracked = [p for p in plan["paths"] if p["acceptanceId"] in active and repair_context.tracked(p)]
    pending = {r["pathId"]: r["eventRepair"] for r in state["pendingReplays"] if "eventRepair" in r}
    if any(p["id"] in pending or p["id"] in model.get("goalReports", {}) or findings.get(p["id"], {}).get("route") == "IMPLEMENTATION"
           or repair_context.mixed_failure(findings.get(p["id"], {})) for p in tracked):
        gov.require(model["scenarioRound"], "missing event path repair evidence")
        current = model["scenarioRound"]["outcomes"]
        measured = {pid for pid, row in current.items() if row.get("goals") and pid not in pending}
        if measured:
            prior = {}
            if state.get("iterationSha256") and "routeSha256" in state:
                inherited = slice_context.frozen_route(root, state).get("metricHistory", {})
                prior.update({pid: inherited[pid] for pid in measured if pid in inherited})

            def collect(event):
                for pid, row in (event.get("scenarioRound") or {}).get("outcomes", {}).items():
                    if pid in measured and row.get("status") == "PASS" and row.get("goals"):
                        prior[pid] = row

            gov.history(root, collect)
            for pid, row in prior.items():
                repair_context.preview(row, current[pid])
        repair_context.reconcile(tracked, model["scenarioRound"], pending, accepted=passed)
    replay.record(state, plan, document, findings, passed=passed)
    for item in state["pendingReplays"]:
        if item["pathId"] in pending:
            failed = pending[item["pathId"]]
            if "targetFiles" not in failed:
                tests = implementation_trace.test_files(root, root.parent, plan)
                files = {k: state["baseline"].get(k) for t in plan["tasks"]
                         if t["acceptanceId"] == item["acceptanceId"] for k in t["writeFiles"] if k not in tests}
                failed = dict(failed, targetFiles=files)
            item["eventRepair"] = failed
    audit_findings.annotate(state, findings)


def command_verify_current(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    slice_id = state.get("activeSliceId")
    if not isinstance(slice_id, str):
        raise LoopError("no active slice to verify")
    slice_state = _state_map(state)[slice_id]
    if state["workflowStatus"] != "running" or slice_state["status"] != "validating":
        raise LoopError("active slice must be validating")
    result_path = Path(args.result).expanduser().resolve()
    result_document = _read_json(result_path)
    verdict, by_id, blockers = _validate_slice_result(
        result_document,
        state,
        model,
        paths["migrationDir"],
    )
    if args.context.adapter == "generic" and verdict == "APPROVE":
        from validate_migration_artifacts import verify_checks
        _run_artifact_validator("ledger", paths["ledger"], args.context)
        verify_checks(paths["migrationDir"], state, model, result_document)
    _validate_ledger_for_verdict(paths, by_id, verdict)
    if verdict == "APPROVE":
        _verify_baseline(paths, target, state, model, result_document, state["activeAcceptanceIds"])
    tracker = Coverage.for_slice(paths["migrationDir"], state, model["plan"], state["activeAcceptanceIds"])
    findings = evidence.verify_paths(paths["migrationDir"], state, model["plan"],
                                     result_document, state["activeAcceptanceIds"], tracker,
                                     goal_reports=model.setdefault("goalReports", {}),
                                     samples=model.setdefault("verifiedSamples", {}))
    _record_replay(paths["migrationDir"], state, model, result_document, findings, verdict == "APPROVE")
    state["records"].append(gov.snapshot(paths["migrationDir"], result_path))
    affected = slice_evaluation.assess(paths["migrationDir"], state, model, result_document,
                                       passed=verdict == "APPROVE")
    tracker.write_slice(paths["migrationDir"], state, verdict == "APPROVE")
    slice_state["attempts"] += 1

    if affected:
        _reopen(paths, state, contract, model, affected, "slice_evaluation:" + slice_id)
        return
    if verdict == "APPROVE":
        slice_state["status"] = "implemented"
        _clear_failure(slice_state)
        slice_state["externalBlockers"] = []
        state["activeSliceId"] = None
        state["activeAcceptanceIds"] = []
        state["reopenQueue"] = [
            item
            for item in state["reopenQueue"]
            if item.get("ownerSlice") != slice_id
        ]
        result_name, _ = _activate_next(state, model)
        _persist_transition(
            paths,
            state,
            contract,
            model,
            action=f"slice_approved:{slice_id}",
            result=result_name,
        )
        return

    if verdict == "BLOCKED":
        slice_state["status"] = "externally_blocked"
        slice_state["externalBlockers"] = blockers
        _clear_failure(slice_state)
        state["activeSliceId"] = None
        state["activeAcceptanceIds"] = []
        result_name, _ = _activate_next(state, model)
        _persist_transition(
            paths,
            state,
            contract,
            model,
            action=f"slice_externally_blocked:{slice_id}",
            result=result_name,
            extra={"externalBlockers": blockers},
        )
        return

    signature = _failure_signature(result_document, by_id)
    # Preserve the validator's signature for reports. Its retry scope excludes transient run IDs.
    scope = gov.digest(sorted((p["pathId"], p["route"], p["remediations"])
                              for p in state["pendingReplays"] if p["lastFailure"] == state["revision"]))
    if signature == slice_state["lastFailureSignature"] and scope == slice_state.get("lastFailureScope"):
        slice_state["consecutiveFailureCount"] += 1
    else:
        slice_state["lastFailureSignature"] = signature
        slice_state["lastFailureScope"] = scope
        slice_state["consecutiveFailureCount"] = 1
    failed_ids = [
        acceptance_id
        for acceptance_id, item in by_id.items()
        if item["status"] == "FAIL"
    ]
    state["activeAcceptanceIds"] = failed_ids
    _queue_owner(state, slice_id, failed_ids, "slice validator rejected the acceptance")
    if _needs_diagnosis(state, model, slice_state):
        _persist_transition(
            paths,
            state,
            contract,
            model,
            action=f"slice_needs_replan:{slice_id}",
            result="NEEDS_REPLAN",
            extra={
                "failureSignature": signature,
                "failedAcceptanceIds": failed_ids,
            },
        )
        return

    slice_state["status"] = "in_progress"
    state["workflowStatus"] = "running"
    _persist_transition(
        paths,
        state,
        contract,
        model,
        action=f"slice_rejected:{slice_id}",
        result="WORK_READY",
        phase="remediation",
        extra={
            "failureSignature": signature,
            "failedAcceptanceIds": failed_ids,
        },
    )


def command_replan(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    slice_id = state.get("activeSliceId")
    if not isinstance(slice_id, str):
        raise LoopError("no active slice to replan")
    slice_state = _state_map(state)[slice_id]
    if slice_state["status"] != "needs_replan":
        raise LoopError("active slice is not in needs_replan")
    due = audit_findings.replan(state, model["plan"])
    for action in due.values():
        gov.require(action == "REPLAN", "audit requires " + action + " before implementation")
    strategy = gov.text(args.strategy, "strategy").strip()
    gov.require(not any(h["sliceId"] == slice_id and h["strategy"].strip() == strategy
                        for h in state["replanHistory"]), "repeated strategy")
    diagnosis = _read_json(args.diagnosis)
    gov.bound(diagnosis, state)
    for field in ("symptom", "hypothesis", "owner", "evidence", "nextAction"):
        gov.text(diagnosis[field], field)
    ids = _require_string_list(diagnosis["acceptanceIds"], "diagnosis.acceptanceIds", non_empty=True)
    gov.require(diagnosis["confidence"] in {"confirmed","suspected","unknown"}
                and set(ids) == set(state["activeAcceptanceIds"]),
                "invalid diagnosis scope")
    if diagnosis["confidence"] == "confirmed":
        gov.text(diagnosis["confirmedCause"], "confirmedCause")
    stamp = gov.snapshot(paths["migrationDir"], args.diagnosis)
    frozen = gov.local(paths["migrationDir"], "frozen/" + stamp + ".json")
    gov.require(gov.same(gov.read(frozen), diagnosis), "diagnosis changed while reviewing")
    state["records"].append(stamp)
    state["replanHistory"].append(
        {
            "sliceId": slice_id,
            "strategy": strategy,
            "recordedAt": _utc_now(),
        }
    )
    slice_state["status"] = "in_progress"
    _clear_failure(slice_state)
    state["workflowStatus"] = "running"
    replay.reset_exhausted(state, state["activeAcceptanceIds"])
    slice_evaluation.exhausted(state, reset=True)
    for fid in due:
        row = state["auditFindings"][fid]
        owners = row.setdefault("replannedOwners", [])
        owners.append(slice_id)
        if set(owners) == set(row["owners"]):
            row["attempts"] = 0
            del row["replannedOwners"]
    # Renew only diagnosed budgets, then restore all work still owed by this owner.
    pending = set(ids)
    pending.update(p["acceptanceId"] for p in state["pendingReplays"])
    pending.update(q["acceptanceId"] for q in state["reopenQueue"] if q["ownerSlice"] == slice_id)
    pending.update(aid for issue in state.get("auditFindings", {}).values() if issue["status"] == "OPEN"
                   for aid in issue["acceptanceIds"])
    state["activeAcceptanceIds"] = [aid for aid in model["sliceById"][slice_id]["acceptanceIds"] if aid in pending]
    _persist_transition(
        paths,
        state,
        contract,
        model,
        action=f"slice_replanned:{slice_id}",
        result="WORK_READY",
        phase="remediation",
    )


def command_resume_external(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    if state["workflowStatus"] != "waiting_external":
        raise LoopError("resume-external requires workflowStatus waiting_external")
    if state.get("activeSliceId") is not None:
        raise LoopError("resume-external requires no active slice")
    evidence = _external_details(args.evidence, "resume-external.evidence")
    for proof in evidence:
        case_quality.evidence_text(proof, "resume-external.evidence")

    def restored(ids):
        selected = args.acceptance_id or (ids if len(ids) == 1 else [])
        gov.require(selected and len(set(selected)) == len(selected) and set(selected) <= set(ids),
                    "specify blocked acceptance IDs with --acceptance-id")
        return selected

    history = state.setdefault("externalResumeHistory", [])
    if not isinstance(history, list):
        raise LoopError("execution_state.externalResumeHistory must be an array")
    states = _state_map(state)

    if args.final:
        if any(item["status"] != "implemented" for item in states.values()):
            raise LoopError(
                "final external resume requires every slice to remain implemented"
            )
        pending = replay.final_blockers(state)
        gov.require(pending, "no final-validation external blockers are recorded")
        blocked_acceptance_ids = restored([item["acceptanceId"] for item in pending])
        remaining = [q for q in pending if q["acceptanceId"] not in blocked_acceptance_ids]
        state["finalBlockers"] = remaining
        history.append(
            {
                "scope": "final",
                "sliceId": None,
                "acceptanceIds": blocked_acceptance_ids,
                "evidence": evidence,
                "recordedAt": _utc_now(),
            }
        )
        state["workflowStatus"] = "waiting_external" if remaining else "final_ready"
        state["reopenQueue"] = []
        _persist_transition(
            paths,
            state,
            contract,
            model,
            action="external_prerequisite_resumed:final",
            result="WAITING_EXTERNAL" if remaining else "FINAL_READY",
            extra={
                "resumedAcceptanceIds": blocked_acceptance_ids,
                "resumeEvidence": evidence,
            },
        )
        return

    slice_id = _require_string(args.slice, "resume-external.slice")
    if slice_id not in states:
        raise LoopError(f"resume-external slice is not in the contract: {slice_id}")
    slice_state = states[slice_id]
    if slice_state["status"] != "externally_blocked":
        raise LoopError(f"slice {slice_id} is not externally_blocked")
    dependencies = model["sliceById"][slice_id]["dependsOn"]
    if not all(states[dependency]["status"] == "implemented" for dependency in dependencies):
        raise LoopError(f"slice {slice_id} dependencies are no longer implemented")
    blocked_acceptance_ids = list(dict.fromkeys(
        blocker["acceptanceId"] for blocker in slice_state["externalBlockers"]))
    if not blocked_acceptance_ids:
        raise LoopError(f"slice {slice_id} has no recorded external blockers")
    blocked_acceptance_ids = restored(blocked_acceptance_ids)
    history.append(
        {
            "scope": "slice",
            "sliceId": slice_id,
            "acceptanceIds": blocked_acceptance_ids,
            "evidence": evidence,
            "recordedAt": _utc_now(),
        }
    )
    remaining = [b for b in slice_state["externalBlockers"] if b["acceptanceId"] not in blocked_acceptance_ids]
    slice_state["externalBlockers"] = remaining
    pending = {q["acceptanceId"] for q in state["reopenQueue"] if q["ownerSlice"] == slice_id}
    pending.update(blocked_acceptance_ids)
    due = [a for a in model["sliceById"][slice_id]["acceptanceIds"] if a in pending]
    _queue_owner(state, slice_id, due, "external prerequisite restored, rerun implementation gates")
    if remaining:
        _persist_transition(paths, state, contract, model, action="external_prerequisite_resumed:partial",
                            result="WAITING_EXTERNAL", extra={"resumedAcceptanceIds": blocked_acceptance_ids})
        return
    slice_state["status"] = "in_progress"
    _clear_failure(slice_state)
    state["workflowStatus"] = "running"
    state["activeSliceId"] = slice_id
    state["activeAcceptanceIds"] = due
    # Restoring a device cannot clear a simultaneous scope or test-design finding.
    if any(slice_id in issue["owners"] for issue in state.get("auditFindings", {}).values()):
        state["activeAcceptanceIds"] = list(model["sliceById"][slice_id]["acceptanceIds"])
    _needs_diagnosis(state, model, slice_state)
    _persist_transition(
        paths,
        state,
        contract,
        model,
        action=f"external_prerequisite_resumed:{slice_id}",
        result="NEEDS_REPLAN" if state["workflowStatus"] == "needs_replan" else "WORK_READY",
        phase="remediation",
        extra={
            "resumedAcceptanceIds": blocked_acceptance_ids,
            "resumeEvidence": evidence,
        },
    )


def command_yield(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    if state["workflowStatus"] in {"complete", "waiting_external", "invalid"}:
        raise LoopError(f"cannot yield workflow in {state['workflowStatus']}")
    reason = _require_string(args.reason, "reason")
    if state["workflowStatus"] != "running" or not state["activeSliceId"]:
        raise LoopError("yield only during implementation or validation; other stages resume directly")
    state["workflowStatus"] = "yielded"
    _persist_transition(
        paths,
        state,
        contract,
        model,
        action=f"yield:{reason}",
        result="YIELDED",
    )


def _final_acceptance_results(
    document: dict[str, Any],
    model: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    results = document.get("acceptanceResults")
    if not isinstance(results, list):
        raise LoopError("validation_result.acceptanceResults must be an array")
    by_id: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(results):
        if not isinstance(item, dict):
            raise LoopError(f"acceptanceResults[{index}] must be an object")
        acceptance_id = _require_string(
            item.get("acceptanceId"),
            f"acceptanceResults[{index}].acceptanceId",
        )
        if acceptance_id in by_id:
            raise LoopError(f"duplicate final acceptance result: {acceptance_id}")
        if item.get("status") not in {"PASS", "FAIL", "BLOCKED"}:
            raise LoopError(f"invalid final status for acceptance {acceptance_id}")
        owner = item.get("ownerSlice")
        if owner != model["ownerByAcceptance"].get(acceptance_id):
            raise LoopError(
                f"final ownerSlice mismatch for acceptance {acceptance_id}"
            )
        by_id[acceptance_id] = item
    if set(by_id) != set(model["acceptanceById"]):
        raise LoopError(
            "final acceptance results must exactly match contract acceptance ids"
        )
    return by_id


def command_can_finalize(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, _, model = _load_context(args)
    states = _state_map(state)
    non_implemented = [
        {"sliceId": slice_id, "status": states[slice_id]["status"]}
        for slice_id in model["orderedSliceIds"]
        if states[slice_id]["status"] != "implemented"
    ]
    if non_implemented:
        statuses = {item["status"] for item in non_implemented}
        result = "NOT_FINAL_READY"
        if (
            "externally_blocked" in statuses
            and not statuses.intersection(
                {"ready", "in_progress", "validating", "needs_replan"}
            )
        ):
            result = "WAITING_EXTERNAL"
        _emit(
            result,
            **_result_payload(
                paths,
                state,
                result,
                extra={"nonImplementedSlices": non_implemented},
            ),
        )
        return
    result = "WAITING_EXTERNAL" if replay.final_blockers(state) else "FINAL_READY"
    _emit(result, **_result_payload(paths, state, result))


def command_request_final_validation(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    states = _state_map(state)
    if state.get("activeSliceId") is not None:
        raise LoopError("cannot request final validation while a slice is active")
    if any(item["status"] != "implemented" for item in states.values()):
        raise LoopError("final validation requires every slice to be implemented")
    gov.require(not replay.final_blockers(state), "unresolved final external blockers")
    if state["workflowStatus"] not in {"final_ready", "yielded"}:
        raise LoopError(
            f"cannot request final validation from {state['workflowStatus']}"
        )
    evidence.require_ready(model["plan"]["paths"])
    state["baseline"] = gov.baseline(model["plan"], target, model["ownerByAcceptance"])
    entries = gov.ledger_entries(paths["migrationDir"])
    gov.bind_production(state, model["plan"], paths["migrationDir"], entries, model["ownerByAcceptance"], final=True)
    implementation_trace.checkpoint(paths["migrationDir"], target, model["plan"], state,
                                    model["ownerByAcceptance"], mobile=args.context.adapter == "mobile")
    target_regression.verify_slice(state, args.context, model["plan"], final=True)
    state["workflowStatus"] = "final_validating"
    _persist_transition(
        paths,
        state,
        contract,
        model,
        action="request_final_validation",
        result="FINAL_VALIDATION_REQUIRED",
        extra={"resultPath": str(paths["finalResult"])},
    )


def command_apply_final(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, contract, model = _load_context(args)
    states = _state_map(state)
    if state["workflowStatus"] != "final_validating":
        raise LoopError(
            "apply-final-result requires a prior request-final-validation transition"
        )
    if any(item["status"] != "implemented" for item in states.values()):
        raise LoopError("final validation is allowed only after every slice is implemented")
    result_path = Path(args.result).expanduser().resolve()
    gov.require(result_path == paths["finalResult"], "use canonical validation_result.json")
    _run_artifact_validator("result", result_path, args.context)
    document = _read_json(result_path)
    final_status = document.get("finalStatus")
    if final_status not in {"PASS", "PARTIAL", "FAIL", "BLOCKED"}:
        raise LoopError("validation_result.finalStatus is invalid")
    by_id = _final_acceptance_results(document, model)
    failed_ids = [
        acceptance_id
        for acceptance_id, item in by_id.items()
        if item["status"] == "FAIL"
    ]
    blocked_ids = [
        acceptance_id
        for acceptance_id, item in by_id.items()
        if item["status"] == "BLOCKED"
    ]

    tracker = Coverage.for_slice(paths["migrationDir"], state, model["plan"], model["ownerByAcceptance"])
    verified_builds = {}
    findings = evidence.verify_paths(paths["migrationDir"], state, model["plan"],
                                     document, model["ownerByAcceptance"], tracker,
                                     verified_builds=verified_builds, goal_reports=model.setdefault("goalReports", {}),
                                     samples=model.setdefault("verifiedSamples", {}))
    _record_replay(paths["migrationDir"], state, model, document, findings, final_status == "PASS")
    if final_status == "PASS":
        missing = metric_closure.incomplete(model["plan"]["paths"], model["scenarioRound"])
        gov.require(not missing, "incomplete final metric evidence: " + str(missing))
        _coverage(args.context, model["plan"], contract, frozen=state["coverageSha256"])
        gov.require(not state["pendingReplays"], "original samples still pending")
        if failed_ids or blocked_ids:
            raise LoopError("final PASS contradicts non-PASS acceptance results")
        gov.require(result_path == paths["finalResult"], "use canonical validation_result.json")
        _verify_baseline(paths, target, state, model, document, model["ownerByAcceptance"])
        audit = gov.local(paths["migrationDir"], "audit.json")
        review = _read_json(audit)
        closed = gov.review(model["plan"], state, paths["migrationDir"], result_path, review)
        if closed:
            state["auditFindings"] = closed
        build_groups.check_audit(paths["migrationDir"], verified_builds, review)
        result_stamp, audit_stamp = (gov.snapshot(paths["migrationDir"], f) for f in (result_path, audit))
        frozen = gov.local(paths["migrationDir"], "frozen/" + audit_stamp + ".json")
        gov.require(result_stamp == review["resultSha256"] and gov.same(gov.read(frozen), review),
                    "final evidence changed while reviewing")
        state["records"].extend([result_stamp, audit_stamp])
        affected = slice_evaluation.assess(paths["migrationDir"], state, model, document, passed=True)
        tracker.write_slice(paths["migrationDir"], state, True)
        if affected:
            _reopen(paths, state, contract, model, affected, "final_validation_evaluation")
            return
        state["workflowStatus"] = "complete"
        state["activeSliceId"] = None
        state["activeAcceptanceIds"] = []
        state["reopenQueue"] = []
        _persist_transition(
            paths,
            state,
            contract,
            model,
            action="final_validation_passed",
            result="COMPLETE",
        )
        return

    slice_evaluation.assess(paths["migrationDir"], state, model, document, passed=False)
    tracker.write_slice(paths["migrationDir"], state, False)
    state["finalBlockers"] = [
        {
            "acceptanceId": acceptance_id,
            "ownerSlice": model["ownerByAcceptance"][acceptance_id],
            "reason": "final validation requires unavailable external evidence",
        }
        for acceptance_id in blocked_ids
    ]
    if failed_ids:
        owner_slices = {
            model["ownerByAcceptance"][acceptance_id]
            for acceptance_id in failed_ids
        }
        invalidated = _dependents(model, owner_slices)
        for slice_id in invalidated:
            states[slice_id]["status"] = "not_started"
            states[slice_id]["externalBlockers"] = []
            _clear_failure(states[slice_id])
        state["activeSliceId"] = None
        state["activeAcceptanceIds"] = []
        state["reopenQueue"] = [
            {
                "acceptanceId": acceptance_id,
                "ownerSlice": model["ownerByAcceptance"][acceptance_id],
                "reason": "final validator rejected the acceptance",
            }
            for acceptance_id in failed_ids
        ]
        result_name, active_slice = _activate_next(state, model, failed_ids=failed_ids)
        if result_name not in {"WORK_READY", "NEEDS_REPLAN"} or active_slice is None:
            raise LoopError("failed final acceptances could not reopen a ready owner slice")
        _persist_transition(
            paths,
            state,
            contract,
            model,
            action="final_validation_reopened_slices",
            result=result_name,
            phase="remediation",
            extra={
                "failedAcceptanceIds": failed_ids,
                "invalidatedSliceIds": sorted(invalidated),
            },
        )
        return

    if blocked_ids:
        state["workflowStatus"] = "waiting_external"
        state["activeSliceId"] = None
        state["activeAcceptanceIds"] = []
        state["reopenQueue"] = []
        _persist_transition(
            paths,
            state,
            contract,
            model,
            action="final_validation_waiting_external",
            result="WAITING_EXTERNAL",
            extra={"blockedAcceptanceIds": blocked_ids},
        )
        return

    raise LoopError("non-PASS final result has no failed or blocked acceptance")


def command_retrospect(args):
    root = args.context.root
    delivery = args.command == "delivery-review"
    _emit("DELIVERY_REVIEW" if delivery else "RETROSPECTIVE",
          **gov.retrospect(root, args.context, delivery=delivery))


def command_status(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, _, _, model = _load_context(args)
    states = _state_map(state)
    counts: dict[str, int] = {}
    for item in states.values():
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    implemented_acceptances = sum(
        len(model["sliceById"][slice_id]["acceptanceIds"])
        for slice_id, item in states.items()
        if item["status"] == "implemented"
    )
    # Before first implementation, a valid frozen plan has no ledger yet.
    ledger = _read_json(paths["ledger"]) if paths["ledger"].exists() else {}
    mapping_counts: dict[str, dict[str, int]] = {}
    for collection in (
        "uiNodeMappings",
        "behaviorMappings",
        "layoutMappings",
        "platformImplementations",
    ):
        collection_counts = {
            status: 0
            for status in ("not_started", "partial", "blocked", "implemented")
        }
        mappings = ledger.get(collection, [])
        if isinstance(mappings, list):
            for mapping in mappings:
                if not isinstance(mapping, dict):
                    continue
                status = mapping.get("status")
                if isinstance(status, str):
                    collection_counts[status] = collection_counts.get(status, 0) + 1
        mapping_counts[collection] = collection_counts
    plan = model["plan"]
    _emit(
        "STATUS",
        **_result_payload(
            paths,
            state,
            "STATUS",
            extra={
                "sliceCounts": counts,
                "sliceTotal": len(states),
                "implementedAcceptanceCount": implemented_acceptances,
                "acceptanceTotal": len(model["acceptanceById"]),
                "ledgerPresent": paths["ledger"].is_file(),
                "mappingCounts": mapping_counts,
                "taskCount": len(plan["tasks"]),
                "pathCount": len(plan["paths"]),
                "replanCount": len(state["replanHistory"]),
                "attemptsBySlice": {k: v["attempts"] for k, v in states.items()},
                "recordCount": len(state["records"]),
                "reopenQueue": state["reopenQueue"],
                "pendingReplays": state["pendingReplays"],
                "coverageSha256": state["coverageSha256"],
            },
        ),
    )


def command_validate(args: argparse.Namespace) -> None:
    target = args.target
    paths, state, contract_path, contract, model = _load_context(args)
    document_path = Path(args.path).expanduser().resolve() if args.path else None
    if args.kind == "state":
        _validate_state(state, contract_path, contract, model)
    elif args.kind == "work-packet":
        document = _read_json(document_path or paths["workPacket"])
        _validate_work_packet(document, state, model)
    else:
        if document_path is None:
            raise LoopError("--path is required for slice-result validation")
        document = _read_json(document_path)
        _validate_slice_result(document, state, model, paths["migrationDir"])
    _emit(
        "VALID",
        kind=args.kind,
        path=str(
            document_path
            or (paths["workPacket"] if args.kind == "work-packet" else paths["state"])
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="X2X 分片迁移、独立验证及状态恢复控制器。"
    )
    parser.add_argument("--profile", required=True, type=Path, help="包含双端目录和技术栈的项目配置")
    parser.add_argument("--expected-revision", type=int, help="Reject a stale dispatch")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("plan", help="Draft test and task coverage").set_defaults(handler=command_plan)
    subparsers.add_parser("recover", help="Replay the latest committed control snapshot").set_defaults(handler=command_recover)
    follow = subparsers.add_parser("iterate", help="Reopen affected work from a current assessment")
    follow.add_argument("--assessment", type=Path, required=True)
    follow.set_defaults(handler=command_iterate)
    revise = subparsers.add_parser("revise", help="Apply a reviewed CR and reopen dependent slices")
    revise.add_argument("--change", type=Path, required=True)
    revise.set_defaults(handler=command_revise)
    findings = subparsers.add_parser("return-findings", help="Reopen audit findings")
    findings.add_argument("--report", type=Path, required=True)
    findings.set_defaults(handler=command_findings)

    init = subparsers.add_parser("init", help="Initialize durable execution state.")
    init.add_argument("--max-attempts", type=int, default=3)
    init.add_argument("--previous-profile", type=Path)
    init.add_argument("--from-assessment", type=Path)
    init.add_argument("--approve-scope")
    init.set_defaults(handler=command_init)

    resume = subparsers.add_parser("resume", help="Resume or select the next action.")
    resume.set_defaults(handler=command_resume)

    request = subparsers.add_parser(
        "request-validation",
        help="Move the active slice from implementation to independent validation.",
    )
    request.set_defaults(handler=command_request_validation)

    verify = subparsers.add_parser(
        "verify-current",
        help="Apply an independent slice validation result.",
    )
    verify.add_argument("--result", required=True)
    verify.set_defaults(handler=command_verify_current)

    replan = subparsers.add_parser(
        "replan",
        help="Record a materially different strategy after the attempt cap.",
    )
    replan.add_argument("--strategy", required=True)
    replan.add_argument("--diagnosis", type=Path, required=True)
    replan.set_defaults(handler=command_replan)

    resume_external = subparsers.add_parser(
        "resume-external",
        help=(
            "Reopen one externally blocked slice or retry final validation after "
            "an external prerequisite becomes available."
        ),
    )
    resume_external_target = resume_external.add_mutually_exclusive_group(required=True)
    resume_external_target.add_argument("--slice")
    resume_external_target.add_argument("--final", action="store_true")
    resume_external.add_argument("--acceptance-id", action="append", help="Repeat to share recovery proof.")
    resume_external.add_argument(
        "--evidence",
        action="append",
        required=True,
        help="Evidence that the external prerequisite changed; may be repeated.",
    )
    resume_external.set_defaults(handler=command_resume_external)

    yielded = subparsers.add_parser(
        "yield",
        help="Persist a non-terminal host interruption.",
    )
    yielded.add_argument("--reason", required=True)
    yielded.set_defaults(handler=command_yield)

    can_finalize = subparsers.add_parser(
        "can-finalize",
        help="Check whether full-project validation is allowed.",
    )
    can_finalize.set_defaults(handler=command_can_finalize)

    request_final = subparsers.add_parser(
        "request-final-validation",
        help="Persist the final_ready to final_validating transition.",
    )
    request_final.set_defaults(handler=command_request_final_validation)

    apply_final = subparsers.add_parser(
        "apply-final-result",
        help="Complete or reopen slices from final independent validation.",
    )
    apply_final.add_argument("--result", required=True)
    apply_final.set_defaults(handler=command_apply_final)

    subparsers.add_parser("delivery-review", help="Recheck the evidence behind the delivery").set_defaults(
        handler=command_retrospect)
    subparsers.add_parser("retrospect", help="Replay failure and change history").set_defaults(
        handler=command_retrospect)
    status = subparsers.add_parser("status", help="Print durable loop status.")
    status.set_defaults(handler=command_status)

    validate = subparsers.add_parser(
        "validate",
        help="Validate a control-plane artifact and its live revision.",
    )
    validate.add_argument(
        "--kind",
        choices=("state", "work-packet", "slice-result"),
        required=True,
    )
    validate.add_argument("--path")
    validate.set_defaults(handler=command_validate)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "max_attempts", 1) < 1:
        parser.error("--max-attempts must be at least 1")
    try:
        args.context = slice_context.Context(args.profile)
        args.target = args.context.target
        root = args.context.root
        gov.require(root.resolve() == root, "unsafe artifact root")
        if args.command in {"plan", "init"}:
            path = gov.local(root, "migration_contract.json")
            if "planning" in args.context.cfg:
                contract = gov.read(path) if path.exists() or args.command == "init" else {}
                slice_planning.prepare(args.context, contract)
            else:
                args.context.resolve(gov.read(path))
        with gov.reader(root) if args.command in {"retrospect", "delivery-review"} else gov.writer(root):
            if args.expected_revision is not None:
                _, last = gov.history(root)
                gov.require(args.expected_revision == (last["state"]["revision"] if last else 0),
                            "revision conflict")
            args.handler(args)
    except skill_paths.NeedsInstall as exc:
        print(json.dumps(exc.result, ensure_ascii=False))
        return 3
    except (LoopError, OSError, KeyError, TypeError, ValueError, AttributeError, ET.ParseError) as exc:
        print(f"migration-loop: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
