"""Project clock-local durations. Capture overhead is diagnostic, never a business timestamp."""
import governance as gov
import application_probe
import workflow_contract as contract


def validate(spec):
    if "applicationProbe" in spec:
        contract.validate_probe(spec["applicationProbe"], spec.get("responseTiming", {}))
        gov.require("logic" in spec.get("channels", []), "probe needs a business outcome")
    if "responseTiming" not in spec:
        return
    rules = spec["responseTiming"]
    gov.require(isinstance(rules, dict) and rules and "input" in spec, "invalid response timing")
    steps = {s["id"] for s in spec.get("actionChecks", [])} or {"operation"}
    gov.require(rules.keys() <= steps, "unbound timing step")
    contract.validate_timing(rules)
    gov.require(not {"timing:" + k for k in rules}.intersection(spec.get("channels", [])), "timing key collision")


def verify(spec, side, row, ctx, run):
    rules = spec.get("responseTiming")
    if not rules:
        return
    trace = row.get("timingEvidence")
    gov.require(isinstance(trace, dict) and ctx and run
                and all(gov.same(trace.get(k), v) for k,v in dict(ctx, runId=run).items())
                and trace.get("unit") == "ms" and trace.get("clock") == "monotonic"
                and trace.get("steps", {}).keys() == rules.keys(), "incomplete or stale timing evidence")
    raw = row.get("actionEvidence", {}).get("steps", []) if "actionChecks" in spec else []
    steps = {s["id"]: s for s in raw}
    if "actionChecks" in spec:
        gov.require([s["id"] for s in raw] == [s["id"] for s in spec["actionChecks"]]
                    and len(raw) == len(steps), "different timing steps")
    gov.require(side == ctx["side"] and all(row.get(k, v) == v for k,v in ctx.items()),
                "mixed timing observation")
    order = [s["id"] for s in raw if s["id"] in rules] if "actionChecks" in spec else ["operation"]
    last = -1
    for name in order:
        event = trace["steps"][name]
        gov.require(isinstance(event, dict) and event.get("triggerId") ==
                    (steps[name]["triggerId"] if "actionChecks" in spec else run), "unbound timing trigger")
        contract.durations(event, rules[name])
        dispatch = event.get("dispatchAt", event["receivedAt"])
        gov.require(dispatch >= last, "out-of-order timing steps")
        last = event["receivedAt"]
    application_probe.verify(spec,side,row,ctx,run)


def capture(window, start):
    """Disjoint wall intervals, including gaps. They may overlap application work."""
    gov.require(type(start) is int and start >= 0 and window, "invalid capture origin")
    frames = []
    last = start
    for sample in window:
        a, b = sorted((sample["atMs"], sample["treeAtMs"]))
        gov.require(type(a) is int and type(b) is int and a > last, "invalid capture trace")
        frames.append(dict(intervalBeforeMs=a-last, captureSkewMs=b-a))
        last = b
    return dict(windowMs=last-start, frames=frames, skewSumMs=sum(f["captureSkewMs"] for f in frames))
