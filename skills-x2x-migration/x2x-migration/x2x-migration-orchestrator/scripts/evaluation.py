"""One optional, offline comparison per native verification. Never delegate acceptance."""
import json
from pathlib import Path
import subprocess
import tempfile

import eval_handoff
import evaluation_policy as policy
from evaluation_policy import preflight
import evaluation_projection as projection
from evaluation_feedback import reconcile, summarize
import governance as gov
from governance import require
import metric_review


def _write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)


def _review(plan, folder, handoff, cid, context):
    obligation = plan["obligations"][cid]
    state, = handoff["states"]
    require(gov.same(handoff["metricPlan"], dict(goals=obligation["goals"], thresholds=plan["thresholds"])),
            "evaluation goals changed")
    require(gov.same(state.get("pageChecks"), obligation.get("pageChecks")), "evaluation anchors changed")
    checked = metric_review.check(handoff, gov.read(gov.local(folder, "result.json")), folder)
    require(set(obligation["planned"]) == {r["id"] for r in checked["rows"]},
            "unplanned or missing measurements")
    return reconcile(plan, cid, state, checked, context, handoff["runId"])


def verify(plan, folder, record):
    """Reopen a sealed comparison without executing code from the external skill."""
    folder = Path(folder)
    files = gov.manifest(folder)
    require(files.pop("record.json", None) and gov.same(files, record.get("proof"))
            and gov.same(record, gov.read(folder / "record.json")), "changed evaluation artifacts")
    require(record["planSha256"] == gov.digest(plan), "changed evaluation plan")
    handoff = gov.read(folder / "handoff.json")
    expected = _review(plan, folder, handoff, record["caseId"], record["context"])
    require(gov.same(dict(expected, proof=files), record), "changed evaluation record")


def _project(plan, folder, spec, pair, base_dirs, request, bindings):
    cid = spec["id"]
    obligation = plan["obligations"][cid]
    require(gov.digest(spec) == obligation["specSha256"], "changed evaluation specification")
    state = projection.project(folder, spec, pair, base_dirs, run_id=request, goals=plan["cases"][cid],
                               bindings=bindings, channels=plan["capabilities"]["channels"], single=plan["single"],
                               capabilities=plan["capabilities"].get("metricSelectors", {}),
                               page_checks=obligation.get("pageChecks"))
    if plan["mode"] == "optimize":
        for side in ("source", "target"):
            native = state.get("executionBindings", {}).get(side, {})
            require(native.get("buildSha256") and native.get("verificationId"), "unbound " + side + " execution")
    metrics = dict(thresholds=plan["thresholds"], goals=obligation["goals"])
    return eval_handoff.build_handoff(request, [state], metric_plan=metrics, base_dir=folder)


def evaluate(plan, folder, spec, pair, base_dirs, *, bindings=None, context=None):
    cid = spec["id"]
    if not plan or cid not in plan["cases"]:
        return None
    folder = Path(folder).absolute()
    context, bindings = context or {}, bindings or {}
    request = gov.digest([plan, spec, pair, bindings, context])
    route = "ENVIRONMENT"
    try:
        require(not plan.get("error"), str(plan.get("error")))
        require(cid in plan["obligations"], plan["unavailable"].get(cid, "unresolved obligations"))
        route = "REVIEW"
        if folder.exists() or folder.is_symlink():
            cached = gov.read(gov.local(folder, "record.json"))
            require(cached["request"] == request, "stale evaluation request")
            verify(plan, folder, cached)
            with tempfile.TemporaryDirectory() as tmp:
                original = _project(plan, Path(tmp), spec, pair, base_dirs, request, bindings)
                require(gov.same(original, gov.read(folder / "handoff.json")), "changed native evidence")
            return cached
        folder.mkdir(parents=True)
        route = "TEST"
        original = _project(plan, folder, spec, pair, base_dirs, request, bindings)
        handoff = folder / "handoff.json"
        _write(handoff, original)
        frozen = gov.manifest(folder)
        route = "ENVIRONMENT"
        policy.invoke(plan, folder, "--handoff", handoff, "--base-dir", folder,
                      "--output-root", folder / "output", "--out", folder / "result.json")
        route = "REVIEW"
        files = gov.manifest(folder)
        require(frozen.items() <= files.items(), "evaluator changed input evidence")
        record = _review(plan, folder, original, cid, context)
        record["proof"] = files
        _write(folder / "record.json", record)
        return record
    except (ValueError, TypeError, OSError, KeyError, IndexError, AttributeError,
            subprocess.TimeoutExpired, ImportError, ArithmeticError, RuntimeError) as exc:
        issue = dict(caseId=cid, action="review" if route == "REVIEW" else "supplement",
                     reason=str(exc), route=route, status="BLOCKED")
        return dict(mode=plan["mode"], caseId=cid, request=request, context=context, rows=[],
                    route=route if plan["mode"] == "optimize" else None, status="BLOCKED", issues=[issue])


def verify_final(root, record, current):
    """Reconcile the last native verification with each separately recorded sample."""
    import stability
    plan = gov.read(gov.local(root, "evaluation-plan.json"))
    summary = gov.read(gov.local(root, current + "/evaluation-summary.json"))
    count = stability.policy(gov.read(gov.local(root, "acceptance-policy.json")))["finalSamples"]
    expected = {(cid, i) for cid in plan["cases"] for i in range(1, count + 1)}
    require(expected and plan["mode"] == "optimize" and summary["status"] == "PASS"
            and not summary["route"], "missing required evaluation")
    for item in summary["records"]:
        cid, ctx = item["caseId"], item["context"]
        index = ctx["sampleIndex"]
        code = gov.digest({f: record["files"]["target/" + f] for f in record["mapping"][cid]})
        require((cid, index) in expected and ctx["requiredSamples"] == count and ctx["final"] is True
                and ctx["targetCode"] == code and f'attempt-{ctx["attempt"]:02d}' == current
                and item["status"] == "PASS", "unverified evaluation sample")
        expected.remove((cid, index))
        folder = current if index == 1 else current + f"/sample-{index:02d}"
        verify(plan, gov.local(root, folder + "/evaluation/" + cid), item)
    require(not expected, "missing final evaluation sample")
