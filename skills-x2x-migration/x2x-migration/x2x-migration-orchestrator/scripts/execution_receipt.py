"""Host-independent build, device, action and capture binding for a live preview."""
import live_capture
import governance as gov
from behavior_evidence import timestamp


def validate(spec):
    if "liveExecution" in spec:
        live_capture.validate(spec)
    if "executionChecks" not in spec:
        return
    devices = spec["executionChecks"]
    gov.require(isinstance(devices, dict) and devices.keys() == {"source", "target"}
                and "visualChecks" in spec and "layoutChecks" in spec, "invalid execution checks")
    for value in devices.values():
        gov.text(value, "execution device")
    gov.require(not spec.get("actions") or len(spec["actions"]) == len(spec.get("actionChecks", [])),
                "live actions require checkpoints")


def verify(root, spec, side, row, ctx, run, inline, claim):
    if "executionChecks" not in spec:
        return
    file = gov.artifact(root, row.get("executionReceipt"))
    claim(file)
    receipt = gov.strict_json(file.read_bytes())
    gov.text(run, "live run ID")
    expected = dict(ctx, runId=run, device=spec["executionChecks"][side])
    gov.require(isinstance(receipt, dict) and all(gov.same(receipt.get(k), v) for k, v in expected.items())
                and receipt.get("installedSha256") == ctx["buildSha256"], "wrong execution binding")
    values = row["observations"] if inline else row
    media = {}
    for name in ("screenshot", "after", "video", "tree"):
        if name in values:
            if inline:
                media[name] = gov.digest(values[name]) if name == "tree" else gov.sha(gov.local(root, values[name]))
            else:
                media[name] = gov.sha(gov.artifact(root, values[name]))
    gov.require("screenshot" in media and "tree" in media and gov.same(receipt.get("captures"), media),
                "execution capture mismatch")
    steps = spec.get("actionChecks", [])
    events = receipt.get("events")
    gov.require(isinstance(events, list) and len(events) == len(steps)+2, "incomplete execution events")
    gov.require(isinstance(events[-1], dict) and type(events[-1].get("atMs")) is int,
                "invalid execution order")
    last = -1
    if steps:
        trace = row.get("actionEvidence", {})
        gov.require(isinstance(trace, dict) and isinstance(trace.get("frames"), list)
                    and len(trace["frames"]) == len(steps)+1 and isinstance(trace.get("steps"), list)
                    and len(trace["steps"]) == len(steps), "missing live action trace")
    for index, kind in enumerate(["launch"] + ["action"]*len(steps) + ["capture"]):
        event = events[index]
        gov.require(isinstance(event, dict) and event.get("kind") == kind and
                    type(event.get("atMs")) is int and event["atMs"] > last, "invalid execution order")
        last = event["atMs"]
        if kind == "action":
            frame = trace["frames"][index]
            step = trace["steps"][index-1]
            gov.require(isinstance(frame, dict) and "tree" in frame and isinstance(step, dict)
                        and step.get("id") == steps[index-1]["id"]
                        and ("triggerAt" not in step or timestamp(step["triggerAt"]) and step["triggerAt"] == last), "wrong live action time")
            before = trace["frames"][index-1]
            gov.require(isinstance(before, dict), "invalid live action frame")
            start, end = before.get("at", events[0]["atMs"]), frame.get("at", events[-1]["atMs"])
            gov.require(timestamp(start) and timestamp(end) and
                        events[0]["atMs"] <= start <= last < end <= events[-1]["atMs"],
                        "live action outside capture window")
            gov.require(event.get("step") == steps[index-1]["id"] and
                        event.get("actionSha256") == gov.digest(spec["actions"][index-1]) and
                        event.get("treeSha256") == gov.digest(frame["tree"]), "wrong execution checkpoint")
    if "liveExecution" in spec:
        live_capture.verify(root, spec, side, receipt, row, media, inline, claim)
