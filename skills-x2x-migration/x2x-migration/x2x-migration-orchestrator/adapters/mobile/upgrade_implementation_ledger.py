#!/usr/bin/env python3
"""将报告式实现台账规范化为移动端台账。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
from typing import Any


ENTRY_STATUSES = {"not_started", "implemented", "partial", "blocked"}


def _slice_by_acceptance(contract: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}

    def assign(aid, owner):
        if result.setdefault(aid, owner) != owner:
            raise ValueError(f"conflicting slice owners for {aid}")

    for item in contract.get("acceptanceItems", []):
        if isinstance(item, dict) and item.get("id") and item.get("slice"):
            assign(str(item["id"]), str(item["slice"]))
    for item in contract.get("slices", []):
        if not isinstance(item, dict) or not item.get("id"):
            continue
        for acceptance_id in item.get("acceptanceIds", []):
            assign(str(acceptance_id), str(item["id"]))
    return result


def _field(entry, name, alias, default=None):
    if name in entry and alias in entry and entry[name] != entry[alias]:
        raise ValueError(f"conflicting {name} and {alias}")
    return entry.get(name, entry.get(alias, default))


def _targets(entry: dict[str, Any]) -> list[dict[str, str]]:
    if "targets" in entry:
        if {"targetFiles", "targetSymbols", "sourceSet"} & entry.keys():
            raise ValueError("ambiguous target declarations")
        targets = entry["targets"]
        if not isinstance(targets, list) or not all(isinstance(row, dict) for row in targets):
            raise ValueError("targets must be an array of objects")
        return targets
    files = entry.get("targetFiles", [])
    symbols = entry.get("targetSymbols", [])
    if not isinstance(files, list) or not isinstance(symbols, list):
        raise ValueError("targetFiles and targetSymbols must be arrays")
    if symbols and len(files) != len(symbols):
        raise ValueError("targetFiles and targetSymbols must pair one to one")
    if not all(isinstance(item, str) and item.strip() for item in files + symbols):
        raise ValueError("expected a nonempty target file or symbol")
    return [
        {
            "file": path,
            "symbol": symbols[index] if symbols else "unknown",
            "sourceSet": entry.get("sourceSet") or "unknown",
        }
        for index, path in enumerate(files)
    ]


def _behavior_placeholders(contract: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "behaviorId": str(behavior["id"]),
            "status": "not_started",
            "targets": [],
            "triggerTarget": "",
            "executionTarget": "",
            "inputMappings": [],
            "callEdgeMappings": [],
            "dataFlowMappings": [],
            "outcomeMappings": [],
            "effectMappings": [],
            "testRefs": [],
            "gateEvidence": [],
            "coveredAcceptanceIds": [],
            "blockerRefs": [],
        }
        for behavior in contract.get("behaviorContracts", [])
        if isinstance(behavior, dict) and behavior.get("id")
    ]


def _mapping_acceptance_ids(
    contract: dict[str, Any],
) -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {
        "uiNodeMappings": {},
        "behaviorMappings": {},
        "layoutMappings": {},
        "platformImplementations": {},
    }
    for behavior in contract.get("behaviorContracts", []):
        if isinstance(behavior, dict) and behavior.get("id"):
            result["behaviorMappings"][str(behavior["id"])] = {
                str(item)
                for item in behavior.get("acceptanceIds", [])
                if item
            }
    ui_contract = contract.get("uiContract", {})
    if isinstance(ui_contract, dict):
        for layout in ui_contract.get("criticalLayoutContracts", []):
            if isinstance(layout, dict) and layout.get("id"):
                result["layoutMappings"][str(layout["id"])] = {
                    str(item)
                    for item in layout.get("acceptanceIds", [])
                    if item
                }
        for screen in ui_contract.get("screens", []):
            if not isinstance(screen, dict):
                continue
            acceptance_ids = {
                str(item)
                for item in screen.get("acceptanceIds", [])
                if item
            }
            stack: list[dict[str, Any]] = []
            if isinstance(screen.get("root"), dict):
                stack.append(screen["root"])
            for attachment in screen.get("attachments", []):
                if isinstance(attachment, dict) and isinstance(attachment.get("root"), dict):
                    stack.append(attachment["root"])
            while stack:
                node = stack.pop()
                if node.get("id"):
                    result["uiNodeMappings"].setdefault(str(node["id"]), set()).update(acceptance_ids)
                stack.extend(
                    child
                    for child in node.get("children", [])
                    if isinstance(child, dict)
                )
    for decision in contract.get("platformCapabilityDecisions", []):
        if isinstance(decision, dict) and decision.get("id"):
            result["platformImplementations"][str(decision["id"])] = {
                str(item)
                for item in decision.get("acceptanceIds", [])
                if item
            }
    return result


def _blocked_decision_refs(
    contract: dict[str, Any],
) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for decision in contract.get("dependencyDecisions", []):
        if (
            isinstance(decision, dict)
            and decision.get("id")
            and decision.get("decision") == "blocked"
        ):
            for acceptance_id in decision.get("acceptanceIds", []):
                result.setdefault(str(acceptance_id), set()).add(
                    f"decision:{decision['id']}"
                )
    for decision in contract.get("platformCapabilityDecisions", []):
        if (
            isinstance(decision, dict)
            and decision.get("id")
            and decision.get("selectedRoute") == "blocked"
        ):
            for acceptance_id in decision.get("acceptanceIds", []):
                result.setdefault(str(acceptance_id), set()).add(
                    f"decision:{decision['id']}"
                )
    return result


def _normalize_mapping_states(
    ledger: dict[str, Any],
    contract: dict[str, Any],
) -> None:
    acceptance_ids_by_mapping = _mapping_acceptance_ids(contract)
    blocker_refs_by_acceptance = _blocked_decision_refs(contract)
    id_fields = {
        "uiNodeMappings": "nodeId",
        "behaviorMappings": "behaviorId",
        "layoutMappings": "layoutContractId",
        "platformImplementations": "capabilityDecisionId",
    }
    for collection, id_field in id_fields.items():
        if not isinstance(ledger[collection], list):
            raise ValueError(f"{collection} must be an array")
        for mapping in ledger[collection]:
            if not isinstance(mapping, dict) or not mapping.get(id_field):
                raise ValueError(f"missing {collection}.{id_field}")
            key = mapping[id_field]
            applicable = acceptance_ids_by_mapping[collection].get(key)
            status = mapping.setdefault("status", "not_started")
            if status not in ENTRY_STATUSES:
                raise ValueError(f"unknown mapping status: {key}")
            # A contract describes applicable work. Only the ledger records actual coverage.
            covered = mapping.setdefault("coveredAcceptanceIds", [])
            if not isinstance(covered, list) or not all(isinstance(x, str) and x for x in covered):
                raise ValueError(f"invalid coveredAcceptanceIds: {key}")
            if (len(set(covered)) != len(covered)
                    or (applicable is not None and not set(covered) <= applicable)
                    or bool(covered) != (status in {"implemented", "partial"})
                    or (status == "implemented" and applicable is not None and set(covered) != applicable)):
                raise ValueError(f"provide exact coveredAcceptanceIds for {key} ({status})")
            if status == "blocked" and "blockerRefs" not in mapping:
                refs = {ref for aid in applicable or () for ref in blocker_refs_by_acceptance.get(aid, ())}
                if len(refs) == 1:
                    mapping["blockerRefs"] = sorted(refs)
            blockers = mapping.setdefault("blockerRefs", [])
            if (not isinstance(blockers, list) or (status == "blocked" and not blockers)
                    or (status in {"not_started", "implemented"} and blockers)):
                raise ValueError(f"invalid blockerRefs for {key} ({status})")


def _entry(raw, owners, report):
    if not isinstance(raw, dict):
        raise ValueError("expected a ledger entry")
    acceptance = _field(raw, "acceptanceId", "id")
    if not isinstance(acceptance, str) or not acceptance.strip():
        raise ValueError("missing acceptanceId")
    owner = _field(raw, "sliceId", "slice", owners.get(acceptance))
    if not isinstance(owner, str) or not owner.strip() or owner != owners.get(acceptance, owner):
        raise ValueError(f"missing or conflicting slice owner for {acceptance}")
    targets = _targets(raw)
    tests = _field(raw, "testRefs", "tests", [])
    gates = _field(raw, "gateEvidence", "gateLogs", [])
    wiring = raw.get("productionWiring", {})
    if not isinstance(tests, list) or not isinstance(gates, list) or not isinstance(wiring, dict):
        raise ValueError(f"invalid evidence or wiring for {acceptance}")
    for field in ("implementationKind", "binding"):
        if not isinstance(wiring.get(field, ""), str):
            raise ValueError(f"invalid productionWiring.{field} for {acceptance}")
        if not wiring.get(field, "").strip():
            wiring[field] = "unverified"
    status = str(raw.get("status", "not_started")).lower()
    if status not in ENTRY_STATUSES:
        status = "partial"
    aliases = {"id", "slice", "targetFiles", "targetSymbols", "sourceSet", "tests", "gateLogs"}
    if status == "implemented":
        kinds = {"production"}
        if not report and not aliases.intersection(raw):
            # Authorization of these bindings is checked against the actual contract by the validator.
            kinds.update({"accepted_fixture", "source_derived_fallback"})
        if (wiring["implementationKind"] not in kinds or wiring["binding"].strip().lower() == "unverified"
                or not targets or not tests or not gates):
            status = "partial"
    item = dict(acceptanceId=acceptance, sliceId=owner, status=status, targets=targets,
                productionWiring=wiring, testRefs=tests, gateEvidence=gates)
    if "productionReadiness" in raw:
        item["productionReadiness"] = raw["productionReadiness"]
    unknown = raw.keys() - item.keys() - aliases
    if unknown or wiring.keys() - {"implementationKind", "dependencyDecisionId", "binding"}:
        raise ValueError(f"unsupported entry or wiring fields for {acceptance}")
    return item


def upgrade_ledger_document(ledger: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Normalize report aliases per entry, preserving explicit mappings and evidence."""
    if not isinstance(ledger, dict) or not isinstance(contract, dict):
        raise ValueError("expected ledger and contract objects")
    if ("entries" in ledger) == ("acceptanceItems" in ledger):
        raise ValueError("provide exactly one of entries and acceptanceItems")
    report = "acceptanceItems" in ledger
    rows = ledger["acceptanceItems" if report else "entries"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected nonempty ledger entries")
    owners = _slice_by_acceptance(contract)
    entries = [_entry(row, owners, report) for row in deepcopy(rows)]
    if len({row["acceptanceId"] for row in entries}) != len(entries):
        raise ValueError("duplicate acceptanceId")
    result = {
        "artifactKind": "mobile.implementation_ledger",
        "contractKind": "mobile.migration_contract",
        "contractRef": ledger.get("contractRef", "migration_contract.json"),
        "uiNodeMappings": deepcopy(ledger.get("uiNodeMappings", [])),
        "behaviorMappings": deepcopy(ledger.get("behaviorMappings", _behavior_placeholders(contract))),
        "layoutMappings": deepcopy(ledger.get("layoutMappings", [])),
        "platformImplementations": deepcopy(ledger.get("platformImplementations", [])),
        "entries": entries,
    }
    for name in ("artifactKind", "contractKind"):
        if name in ledger and ledger[name] != result[name]:
            raise ValueError(f"unexpected ledger {name}")
    if contract.get("artifactKind", result["contractKind"]) != result["contractKind"]:
        raise ValueError("unexpected contract kind")
    if not isinstance(result["contractRef"], str) or not result["contractRef"].strip():
        raise ValueError("invalid contractRef")
    _normalize_mapping_states(result, contract)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("contract", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.ledger
    try:
        ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
        contract = json.loads(args.contract.read_text(encoding="utf-8"))
        upgraded = upgrade_ledger_document(ledger, contract)
        extras = ledger.keys() - upgraded.keys() - {"acceptanceItems"}
        if extras and output.resolve() == args.ledger.resolve():
            raise ValueError("use --output to preserve additional report metadata")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(upgraded, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
