"""按项目适配器核对分片契约、实现台账与全量结果。"""
import argparse
from pathlib import Path
import sys

import case_quality
import governance as gov
import implementation_trace
from governance import require, text
from run_validation_check import CHECK_KINDS
from slice_context import Context


def index(items, key="id"):
    require(isinstance(items, list) and items, "nonempty list required: " + key)
    rows = {text(item[key], key): item for item in items}
    require(len(rows) == len(items), "duplicate " + key)
    return rows


def check_file(root, ref):
    file = gov.local(root, ref["path"])
    require(file.is_file() and file.stat().st_size and gov.sha(file) == ref["sha256"],
            "missing or changed evidence: " + ref["path"])
    return file


def contract_model(ctx, contract):
    from migration_loop import _contract_model, LoopError
    require(contract.get("artifactKind") == "migration_contract", "expected generic contract")
    try:
        model = _contract_model(contract, ctx.knowledge(contract))
    except LoopError as exc:
        raise ValueError(str(exc)) from exc
    for item in contract["slices"]:
        for gate in item["gates"]:
            text(gate["command"], "gate command")
    evidence = index(contract["sourceEvidence"])
    for item in evidence.values():
        check_file(ctx.source, item)
    for item in model["acceptanceById"].values():
        refs = item["sourceEvidenceIds"]
        require(isinstance(refs, list) and refs and set(refs) <= evidence.keys(), "missing source evidence")
        text(item["kind"], "acceptance kind")
        for spec in index(item["validation"]).values():
            require(spec["kind"] in CHECK_KINDS, "unsupported check kind")
            text(spec["command"], "command")
            text(spec["oracle"]["type"], "oracle")
            require("expected" in spec["oracle"], "missing expected result")
            targets = spec["requiredTargets"]
            require(isinstance(targets, list) and targets and len(targets) == len(set(targets)),
                    "invalid check targets")
            for target in targets:
                text(target, "target")
    return model


def ledger_entries(ctx, model, ledger):
    require(ledger.get("artifactKind") == "implementation_ledger", "expected generic ledger")
    rows = index(ledger["entries"], "acceptanceId")
    for aid, item in rows.items():
        require(item["sliceId"] == model["ownerByAcceptance"][aid], "wrong ledger owner")
        require(item["status"] in ("implemented", "blocked", "partial", "not_started"), "invalid ledger status")
        if item["status"] == "implemented":
            require(isinstance(item.get("targets"), list) and item["targets"], "missing production mapping")
            ids = set()
            for target in item["targets"]:
                text(target["symbol"], "target symbol")
                file = check_file(ctx.target, target)
                require(ctx.root not in file.parents and ".git" not in file.parts
                        and not gov.is_control_path(target["path"]), "invalid production mapping")
                if "traceId" in target:
                    ref = text(target["traceId"], "trace ID")
                    require(ref not in ids, "duplicate trace target: " + ref)
                    ids.add(ref)
                    implementation_trace.location(ctx.target, target)
    return rows


def verify_checks(root, state, model, result):
    checks = index(result["checks"])
    for check in checks.values():
        gov.command_receipt(root, state, check)
    for row in result["acceptanceResults"]:
        aid = row["acceptanceId"]
        specs = model["acceptanceById"][aid]["validation"]
        for spec in specs:
            for target in spec["requiredTargets"]:
                require(any(c["command"] == spec["command"] and c["kind"] == spec["kind"]
                            and c["target"] == target and c["executed"] is True and c["exitCode"] == 0
                            and aid in c["acceptanceIds"] and spec["id"] in c["acceptanceCheckIds"]
                            for c in (checks[i] for i in row["checkIds"])),
                        "missing successful contracted command: " + spec["id"])


def mobile_validator():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapters/mobile"))
    try:
        import validate_mobile
        return validate_mobile
    finally:
        sys.path.pop(0)


def validate(ctx, kind, file):
    require(file.parent == ctx.root and not file.is_symlink(), "artifact outside selected direction")
    doc = gov.read(file)
    contract = doc if kind == "contract" else gov.read(ctx.root / "migration_contract.json")
    ledger = gov.read(ctx.root / "implementation_ledger.json") if kind == "result" else None
    if ctx.adapter == "mobile":
        errors = mobile_validator().validate_artifact(
            kind, doc, contract=None if kind == "contract" else contract, ledger=ledger,
            artifact_root=ctx.root, source_root=ctx.source, target_root=ctx.target)
        require(not errors, "\n".join(errors))
        return
    model = contract_model(ctx, contract)
    if kind == "contract":
        return
    entries = ledger_entries(ctx, model, doc if kind == "ledger" else ledger)
    if kind == "ledger":
        return
    require(doc.get("artifactKind") == "validation_result", "expected generic result")
    state = gov.read(ctx.root / "execution_state.json")
    gov.bound(doc, state)
    require(isinstance(doc["checks"], list), "checks must be an array")
    rows = index(doc["acceptanceResults"], "acceptanceId")
    require(rows.keys() == model["ownerByAcceptance"].keys(), "incomplete final coverage")
    for aid, row in rows.items():
        require(isinstance(row["checkIds"], list), "checkIds must be an array")
        require(row["ownerSlice"] == model["ownerByAcceptance"][aid], "wrong result owner")
        require(row["status"] in {"PASS", "FAIL", "BLOCKED"}, "invalid acceptance result")
    statuses = {r["status"] for r in rows.values()}
    expected = "FAIL" if "FAIL" in statuses else "BLOCKED" if "BLOCKED" in statuses else "PASS"
    require(doc["finalStatus"] == expected, "inconsistent final verdict")
    if expected == "PASS":
        case_quality.approval(doc)
        require(all(entries[aid]["status"] == "implemented" for aid in rows), "incomplete ledger")
        verify_checks(ctx.root, state, model, doc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--kind", required=True, choices=["contract", "ledger", "result"])
    parser.add_argument("artifact", type=Path)
    args = parser.parse_args()
    try:
        validate(Context(args.profile), args.kind, args.artifact.parent.resolve() / args.artifact.name)
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 2
    print("PASS", args.kind)
    return 0


if __name__ == "__main__":
    sys.exit(main())
