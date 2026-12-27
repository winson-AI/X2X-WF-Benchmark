"""Review frozen assertions and reject contradictory execution receipts."""
from itertools import product

import behavior_evidence
import fidelity_checks
from governance import FACETS, digest, key as check_key, require, same, text


_KINDS = ("test", "source", "source-run", "computed", "decision", "inferred")


def sample(path):
    """Identify one frozen input consistently for audit and replay."""
    if "input" in path:
        return digest(path["input"])
    return digest([path["steps"], path["assets"]])


def output_refs(spec, single):
    """Use the same declared outputs for assertion review and data-flow tracing."""
    families = {"field": spec.get("fieldChecks", {}),
                "effect": behavior_evidence.request(spec.get("behaviorEvidence", {}))["channels"]}
    if single or "plannedCaseId" in spec:
        families["expected"] = spec.get("expected", {})
    refs = set()
    for family, values in families.items():
        for name in values:
            require(isinstance(name, str) and name.strip(), "empty assertion name")
            refs.add(family + ":" + name)
    return refs


_INCOMPLETE = {"blocked", "error", "failed", "not_run", "not_executed", "incomplete",
               "unavailable", "canceled", "cancelled"}
_FLAGS = {"ok", "executed", "skip", "skipped", "blocked", "comparable", "triggered"}
_VERDICTS = _INCOMPLETE | {"ok", "true", "false", "pass", "passed", "fail", "success", "skip", "skipped"}


def _status(value):
    return str(value).strip().casefold().replace("-", "_").replace(" ", "_")


def has_evidence(value, *, named=False, allow_boolean=False):
    """A receipt needs a description or a measurement beyond execution flags."""
    if isinstance(value, str):
        value = value.strip()
        return (bool(value) and _status(value) not in _VERDICTS
                and not value.casefold().startswith(("todo", "{{")))
    if isinstance(value, dict):
        return all(isinstance(k, str) and k.strip() for k in value) and any(
            has_evidence(v, named=True, allow_boolean=allow_boolean) for k, v in value.items()
            if k.strip().casefold() not in _FLAGS)
    if isinstance(value, list):
        return bool(value) and all(has_evidence(item, named=named, allow_boolean=allow_boolean) for item in value)
    # Named measurements (including sequences) may legitimately be zero.
    return named and (type(value) in (int, float) or (allow_boolean and type(value) is bool))


def evidence_text(value, field):
    """Session and re-audit receipts have a text-only contract."""
    require(isinstance(value, str) and has_evidence(value), "missing " + field)
    return value


def _skipped(row):
    return (bool(row.get("skip")) or bool(row.get("skipped"))
            or _status(row.get("status", "")) in ("skip", "skipped"))


def issues(spec, *, single):
    cid = spec["id"]
    if _skipped(spec):
        yield dict(caseId=cid, reason="skipped-case")
    declared = output_refs(spec, single)
    if "assertionBasis" not in spec:
        return
    if not single and "assertion" in spec:
        declared.add("assertion")
    declared.update({"behaviorEvidence", "interactionCoverage", "actionChecks", "layoutChecks",
                     "visualChecks", "runtimeSession", "executionChecks"}.intersection(spec))
    basis = spec["assertionBasis"]
    require(isinstance(basis, dict) and basis and basis.keys() <= declared,
            "assertionBasis must name declared assertions")
    for field, entry in basis.items():
        require(isinstance(entry, dict) and entry.keys() == {"kind", "ref"}
                and entry["kind"] in _KINDS, "invalid assertion basis")
        text(entry["ref"], "assertion reference")
        if entry["kind"] == "inferred":
            yield dict(caseId=cid, field=field, reason="unverified-assertion", route="REVIEW")


def _field_claims(checks):
    for check in checks.values():
        kind = check.get("kind", "value")
        selector = (check["source"], check["target"], kind,
                    check.get("attribute", "text") if kind in ("value", "list") else None)
        for stage in ("before", "expected"):
            if stage in check:
                yield selector, stage, check[stage]


def _path_claims(spec):
    """Only checks that consume a receipt count. Names, file copies and prose do not."""
    if "input" in spec:
        yield "input", spec["input"]
    if "runtimeSession" in spec:
        session = spec["runtimeSession"]
        yield "session", session["entry"], session["initialState"]
    if any(k in spec for k in ("plannedCaseId", "actionChecks", "runtimeSession")):
        for index, action in enumerate(spec.get("actions", [])):
            # The source link is traceability metadata. Adapter parameters remain opaque.
            if isinstance(action, dict):
                action = {k: v for k, v in action.items() if k != "factRef"}
            yield "action", index, action
    for test in spec.get("testIds", []):
        yield "junit", test
    for facet, values in spec.get("facets", {}).items():
        yield facet, {k: values[k] for k in FACETS[facet]}
    if "plannedCaseId" in spec:
        for key in spec["channels"]:
            yield "channel", key
            if key in spec["expected"]:
                yield "expected", key, spec["expected"][key]
    for field in _field_claims(spec.get("fieldChecks", {})):
        yield "field", field
    if "interactionCoverage" in spec:
        yield "interactionCoverage",
        for source, target in spec["interactionCoverage"].get("idMap", {}).items():
            if source != target:
                yield "mapping", source, target


def _step_claims(spec, steps):
    from action_evidence import dispatch_requirements
    for index, step in enumerate(spec.get("actionChecks", [])):
        for side in ("source", "target"):
            guard = dispatch_requirements(step, side)
            yield "dispatch", index, side, guard["receiver"]
            for key in ("required", "forbidden"):
                for node in guard[key]:
                    # A receiver without an item key already has to be unique by ID.
                    if guard["receiver"] != {"id": node}:
                        yield key, index, side, node
        for link in step.get("effectLinks", []):
            yield "receiver-effect", index, link
        if "event" in step:
            yield "event-time", index, step["event"]
        for field in _field_claims(step["after"]):
            yield "checkpoint", index, field
    if "behaviorEvidence" in spec:
        rule = spec["behaviorEvidence"]
        for window in rule.get("windows", [rule]):
            position = steps[window["stepId"]] if "stepId" in window else next(
                (i for i, step in enumerate(spec.get("actionChecks", [])) if step.get("trigger")), None)
            for index, effect in enumerate(window["effects"]):
                yield "effect", position, index, effect
            for channel, count in window["channels"].items():
                yield "count", position, channel, count
            if "navigation" in window:
                yield "navigation", position, window["navigation"]
        if rule.get("capture"):
            yield "capture",


def _member_fields(item):
    """Count a host-to-host alias exactly like the corresponding ordinary check."""
    for field in item.get("semanticFields", {}).values():
        if (all(field[s]["member"] == item[s][0]["id"] for s in ("source", "target"))
                and field["source"]["attribute"] == field["target"]["attribute"]):
            yield field["source"]["attribute"], None
        else:
            yield None, field
    for attr in item.get("attributes", []):
        yield attr, None


def _fidelity_claims(spec, steps, include_implicit):
    if "visualChecks" in spec:
        # Each area is measured independently on every still and timed frame.
        samples = list(fidelity_checks.still_channels(spec))
        for frame in spec["visualChecks"].get("frames", []):
            offset = frame["offsetMs"]
            samples.append((steps[frame["step"]], int(offset) if offset == int(offset) else offset))
        for sample in samples:
            yield "screen", sample
        regions = fidelity_checks.distinct_regions(spec, include_implicit=include_implicit)
        for sample, region in product(samples, regions):
            yield "region", sample, region
    layout = spec.get("layoutChecks", {})
    for rule in layout.get("collections", []):
        yield ("collection", rule["source"].lower(), rule["target"].lower(), sorted(rule["fields"]),
               bool(rule.get("timeline")), rule.get("containers"))
    if layout.get("identityLinks"):
        components = {c["id"]: c for c in layout["transitions"]}
        for link in layout["identityLinks"]:
            points = (link["from"], link["to"])
            members = [components[p["component"]] for p in points]
            endpoints = [(steps.get(p.get("step")), m["source"][0].get("itemKey"))
                         for p, m in zip(points, members)]
            # Keep each composite key's correspondence, independent of aliases and field order.
            pairs = sorted(digest([m["semanticFields"][k] for m in members])
                           for k in members[0]["identityFields"])
            yield "identity-link", endpoints, pairs
    for item in layout.get("transitions", []):
        pair = [[dict(node, role=node["role"].lower()) for node in item[side]] for side in ("source", "target")]
        yield "transition", [[group[0], *sorted(group[1:], key=digest)] for group in pair]
        for attr, field in _member_fields(item):
            if field:
                yield "transition-field", pair[0][0].get("itemKey"), field
            else:
                yield "transition-attribute", pair[0][0], pair[1][0], attr
    previous = {}
    for item in spec.get("layoutChecks", {}).get("components", []):
        step = steps.get(item.get("step"))
        members = {"source": [], "target": []}
        for side in ("source", "target"):
            for selector in item[side]:
                node = step, side, dict(selector, role=selector["role"].lower())
                members[side].append(digest(node))
        for attr, field in _member_fields(item):
            if field:
                yield "member-field", step, item["source"][0].get("itemKey"), field
            else:
                yield "attribute", members["source"][0], members["target"][0], attr
        # Keep each cross-side binding independent of group order or omissions.
        mappings = list(product(members["source"], members["target"]))
        for mapping in mappings:
            yield "layout", mapping
        # Relations are measured only between components on the same frame.
        peers = previous.setdefault(step, [])
        for left, right in product(peers, mappings):
            yield "relation", sorted((left, right))
        peers.extend(mappings)


def _retains_item(key, item, row):
    if key not in ("components", "transitions"):
        return same(item, row)
    original, updated = item.copy(), row.copy()
    if key == "transitions" and "identityFields" not in original:
        updated.pop("identityFields", None)
    fields = original.pop("semanticFields", {})
    current = updated.pop("semanticFields", {})
    return same(original, updated) and all(same(v, current.get(k)) for k, v in fields.items())


def retains_fidelity(key, before, after):
    """Keep old checks in order. Earlier checkpoints can be inserted into a timeline."""
    groups = ("components", "transitions", "identityLinks", "collections") if key == "layoutChecks" else ("frames", "regions")
    left, right = before.copy(), after.copy()
    for key in groups:
        candidates = iter(right.pop(key, []))
        if any(not any(_retains_item(key, item, row) for row in candidates) for item in left.pop(key, [])):
            return False
    if "frames" not in before and after.get("frames"):
        right.pop("timeToleranceMs", None)
    return same(left, right)


def measurement_claims(spec, *, include_implicit=False):
    """Share the same semantic measurements across run and slice supplements."""
    steps = {step["id"]: i for i, step in enumerate(spec.get("actionChecks", []))}
    for claims in (_path_claims(spec), _step_claims(spec, steps), _fidelity_claims(spec, steps, include_implicit)):
        yield from claims


def coverage_claims(spec, *, include_implicit=False):
    """Project a frozen slice path onto independently verifiable obligations."""
    scope = check_key(spec)
    for assertion in measurement_claims(spec, include_implicit=include_implicit):
        yield scope, digest(assertion)


def warnings(specs):
    """Report equivalent cases without merging evidence or changing test counts."""
    exact, branches = {}, {}
    for spec in specs:
        cid = spec["id"]
        # Project adapters own the action format. Keep private payloads opaque.
        actions = spec.get("actions")
        if isinstance(actions, list):
            for index, action in enumerate(actions):
                if (action is None or isinstance(action, str) and not action.strip()
                        or isinstance(action, (dict, list)) and not action):
                    yield dict(caseId=cid, field=f"actions[{index}]", reason="empty-action")
        content = {k: v for k, v in spec.items() if k != "id"}
        first = exact.setdefault(digest(content), cid)
        if first != cid:
            yield dict(caseId=cid, relatedCaseId=first, reason="duplicate-case")
            continue
        if "when" not in spec:
            continue
        # Preserve the full assertion, state, action and execution context. The
        # individual sample file is case-bound and naturally varies by input.
        sample = digest(content.pop("input"))
        content.pop("when")
        if "inputBinding" in content:
            content["inputBinding"] = {k: v for k, v in content["inputBinding"].items()
                                       if k not in ("path", "sha256")}
        first, prior = branches.setdefault(digest(content), (cid, sample))
        if prior != sample:
            yield dict(caseId=cid, relatedCaseId=first, reason="same-assertions")


def completed(row, *, verdict=False):
    """Interpret only the envelope. Business payloads may contain status fields."""
    require(not _skipped(row), "execution marked skipped")
    status = _status(row.get("status", ""))
    require(row.get("executed", True) is True and row.get("ok", True) is True
            and not row.get("blocked") and status not in _INCOMPLETE
            and (verdict or status != "fail"),
            "execution did not complete")


def approval(document):
    """Check successful execution at each level of an approval, independent of adapter."""
    completed(document)
    for row in document["acceptanceResults"]:
        completed(row)
    for check in document.get("checks", []):
        if check["executed"] and check["exitCode"] == 0:
            completed(check)
            require(type(check["exitCode"]) is int, "invalid command exit code")


def observation(spec, row):
    completed(row)
    if "triggerEvidence" in row:
        require(has_evidence(row["triggerEvidence"]), "empty trigger evidence")
    if "triggered" in row:
        require(row["triggered"] is True and ("triggerEvidence" in row or "behaviorEvidence" in spec),
                "unverified trigger")
    if "inputSha256" in row:
        require(row["inputSha256"] == digest(spec["input"]), "incomparable input digest")


_PRESENCE = {"exists", "present", "type", "typeof", "callable", "available", "signature"}
_INVOCATION = {"invoked", "called", "executed", "callcount", "invocationcount"}
_METADATA = {"ok", "status", "name", "id", "input", "args", "duration", "durationms", "elapsedms",
             "timestamp", "timestampms", "runid", "verificationid", "evidence", "message", "note",
             "timing", "timingms", "elapsed", "sha256", "observedsha256", "verified", "success",
             "pass", "passed", "verdict"} | _FLAGS
_TYPES = {"function", "object", "undefined", "string", "boolean", "number", "symbol", "bigint"}


def _measurement_key(name):
    return "".join(c for c in name.casefold() if c.isalnum())


def measurement_strength(value, *, named=False):
    """Preserve named boolean outcomes. A bare flag cannot identify what was checked."""
    if isinstance(value, dict):
        keys = [_measurement_key(k) for k in value]
        levels = [measurement_strength(v, named=True) for k, v in zip(keys, value.values())
                  if k not in _PRESENCE | _INVOCATION | _METADATA]
        if "behavior" in levels:
            return "behavior"
        return "invocation" if set(keys) & _INVOCATION or "invocation" in levels else "presence"
    if isinstance(value, list):
        return "behavior" if any(measurement_strength(v, named=named) == "behavior" for v in value) else "presence"
    if isinstance(value, str) and _measurement_key(value) in _PRESENCE | _INVOCATION | _TYPES | {"verified"}:
        return "presence"
    if not has_evidence(value, named=True, allow_boolean=named):
        return "presence"
    return "behavior"
