"""Project verified business values, action checkpoints and local App Content into typed evidence."""
import hashlib
import app_content
import timing_evidence
import field_checks
from observation_sources import MEDIA_FILES
import governance as gov
from interaction_coverage import visible_nodes
import workflow_contract as contract

SIDES = ("source", "target")


class Incomplete(ValueError):
    def __init__(self, side, cid, reason):
        super().__init__(reason)
        self.side, self.cid = side, cid


def path(value, keys):
    for key in keys:
        if isinstance(value, dict) and isinstance(key, str) and key in value:
            value = value[key]
        elif isinstance(value, list) and type(key) is int and 0 <= key < len(value):
            value = value[key]
        else:
            raise ValueError("missing business observation")
    gov.require(value is not None, "null business observation")
    return value


def _keys(keys):
    return isinstance(keys, list) and all((isinstance(k, str) and k) or type(k) is int and k >= 0 for k in keys)


def enabled(spec):
    return bool(spec.get("liveExecution") or spec.get("dynamicContent") or spec.get("localEffects") or spec.get("responseTiming"))


def validate(spec):
    timing_evidence.validate(spec)
    channels = set(spec.get("channels", []))
    checks = {step["id"]: step for step in spec.get("actionChecks", [])}
    steps = set(checks)
    for field in ("localEffects", "dynamicContent"):
        if field not in spec:
            continue
        rules = spec[field]
        gov.require(isinstance(rules, list) and rules, "empty " + field)
        ids = set()
        for rule in rules:
            gov.require(isinstance(rule, dict), "invalid " + field)
            key = gov.text(rule.get("id"), field)
            gov.require(key not in ids, "duplicate " + field)
            ids.add(key)
            prefix = "local:" if field == "localEffects" else "dynamic:"
            gov.require(prefix + key not in channels, "effect collides with observation channel")
            kind = rule.get("kind")
            if field == "dynamicContent":
                gov.text(rule.get("reason"), "dynamic content reason")
                channel = rule.get("channel")
                gov.require(rule.keys() <= {"id", "kind", "reason", "channel", "path", "fixtureSha256", "intervention"}
                            and channel in channels and _keys(rule.get("path", []))
                            and kind in {"deterministic", "replayable", "semantic-dynamic", "transient",
                                         "render-noise", "uncontrolled"}, "invalid dynamic content")
                gov.require(kind != "uncontrolled", "uncontrolled source content requires review: " + key)
                gov.require(("fixtureSha256" in rule) == (kind == "replayable"), "missing or unexpected fixture")
                if channel in MEDIA_FILES:
                    gov.require("path" not in rule, "media requires a verified selector")
                if kind == "replayable":
                    gov.require(rule["fixtureSha256"] == gov.digest(spec["input"]), "changed replay input")
                if kind == "transient":
                    gov.require(channel == "video" and spec.get("visualChecks", {}).get("frames"),
                                "transient content needs verified video checkpoints")
                if kind == "render-noise":
                    gov.require(channel in ("screenshot", "after") and spec.get("visualChecks", {}).get("sourceNoise"),
                                "render noise needs approved local bounds")
                if "intervention" in rule:
                    gov.text(rule["intervention"], "value control")
                    gov.require(kind == "semantic-dynamic" and channel == "logic", "expected a business value")
                if kind == "semantic-dynamic":
                    gov.require(rule.get("path") and channel not in MEDIA_FILES,
                                "semantic content requires a business selector")
                continue
            gov.require(rule.get("expect") in ("change", "unchanged"), "missing source effect expectation")
            common = {"id", "kind", "expect"}
            if kind == "value":
                gov.require(rule.keys() == common | {"channel", "before", "after"} and rule["channel"] in channels
                            and rule["channel"] not in MEDIA_FILES
                            and _keys(rule["before"]) and _keys(rule["after"]) and rule["before"] != rule["after"],
                            "invalid value effect")
            elif kind == "node":
                gov.require(rule.keys() == common | {"step", "source", "target", "attribute"}
                            and rule["step"] in steps, "unbound node effect")
                gov.text(rule["attribute"], "node attribute")
                gov.require(isinstance(rule["source"], dict) and isinstance(rule["target"], dict)
                            and rule["source"].get("itemKey") == rule["target"].get("itemKey"),
                            "different effect business identity")
                for side in SIDES:
                    selector = rule[side]
                    gov.require(isinstance(selector, dict) and selector.keys() <= {"id", "itemKey", "within"},
                                "invalid effect selector")
                    gov.text(selector.get("id"), "effect node")
                    for prop in ("itemKey", "within"):
                        if prop in selector:
                            gov.text(selector[prop], "effect selector")
                    receiver = checks[rule["step"]].get(side, {})
                    if receiver.get("id") == selector["id"] and "itemKey" in receiver:
                        gov.require(receiver["itemKey"] == selector.get("itemKey"), "effect on different action row")
                source_id = rule["source"]["id"]
                mapped = spec.get("interactionCoverage", {}).get("idMap", {})
                if source_id in mapped:
                    gov.require(mapped[source_id] == rule["target"]["id"], "conflicting effect mapping")
            else:
                gov.require(kind == "region" and rule.keys() == common | {"region", "step"}
                            and len(steps) == 1 and rule["step"] in steps and {"screenshot", "after"} <= channels
                            and any(r["id"] == rule["region"] for r in spec.get("visualChecks", {}).get("regions", [])),
                            "region effect requires one bound action and verified before/after frames")


def _node(tree, selector, attribute, viewport=None, space=None):
    nodes = list(visible_nodes(tree, viewport, capture_space=space))
    exists = attribute == "$exists"
    if "itemKey" not in selector:
        gov.require(not any(n["id"] == selector["id"] and n["item"] is not None for n in nodes),
                    "missing effect business identity")
    try:
        value = field_checks.state_value(nodes, selector, "exists" if exists else "value", attribute)
    except ValueError as exc:
        raise ValueError("missing or ambiguous effect object: " + str(exc)) from exc
    gov.require(value is not None, "null effect observation")
    return value


def _channel(row, root, inline, channel):
    if channel == "tree" and not inline:
        return gov.strict_json(gov.artifact(root, row.get("afterTree") or row["tree"]).read_bytes())
    return row["observations"][channel]


def project(spec, side, row, root, *, inline=False, viewport=None):
    viewport = (viewport or spec.get("viewport") or spec.get("interactionCoverage", {}).get("viewport")
                or (row.get("viewport") if "visualChecks" in spec else None))
    space = app_content.geometry(spec, side, viewport)
    frames = {}
    media = {}

    def file(key):
        if inline:
            return gov.local(root, row["observations"][key])
        return gov.artifact(root, row[key])

    def image(name, bounds):
        if name not in frames:
            frames[name] = app_content.frame(file(name).read_bytes(), space)
        frame = frames[name]
        gov.require(0 <= bounds[0] < bounds[2] <= frame.width and 0 <= bounds[1] < bounds[3] <= frame.height,
                    "effect outside app content")
        return hashlib.sha256(frame.crop(bounds).tobytes()).hexdigest()

    effects = {}
    for rule in spec.get("localEffects", []):
        if rule["kind"] == "node":
            index = next(i for i, s in enumerate(spec["actionChecks"]) if s["id"] == rule["step"])
            steps = row["actionEvidence"]["frames"]
            pair = [_node(steps[i]["tree"], rule[side], rule["attribute"], viewport, space)
                    for i in (index, index+1)]
        elif rule["kind"] == "region":
            region = next(r for r in spec["visualChecks"]["regions"] if r["id"] == rule["region"])
            pair = [image(k, app_content.pixel_bounds(region)) for k in ("screenshot", "after")]
        else:
            value = _channel(row, root, inline, rule["channel"])
            pair = [path(value, rule[key]) for key in ("before", "after")]
        effects[rule["id"]] = list(map(gov.digest, pair))
    facts = {}
    for rule in spec.get("dynamicContent", []):
        key = rule["channel"]
        if key in MEDIA_FILES:
            # Bind the original. Equivalence belongs to the native media comparator,
            # including the frozen content space, frame contract and noise policy.
            if key not in media:
                raw = file(key)
                gov.require(raw.is_file() and raw.stat().st_size, "missing dynamic media")
                media[key] = gov.sha(raw)
        else:
            value = _channel(row, root, inline, key)
            facts[rule["id"]] = gov.digest(path(value, rule.get("path", [])))
    result = dict(effects=effects, facts=facts)
    if spec.get("liveExecution"):
        trace = gov.read(gov.artifact(root, row["executionReceipt"]))
        result["capture"] = timing_evidence.capture(trace["window"], trace["events"][-2]["atMs"])
    if spec.get("applicationProbe"):
        result["probe"] = row["applicationTrace"]
    if spec.get("responseTiming"):
        result["timing"] = row["timingEvidence"]["steps"]
    if media:
        result["media"] = media
    if side == "source":
        contract.effect_issues(obligations(spec), result, result)
    return result


def semantic_reference(signals):
    # Media stability is checked independently on decoded App Content, never on file bytes.
    ref = {key: signals.get(key, {}) for key in ("effects", "facts")}
    if "timing" in signals:
        ref["timing"] = {k:{metric: event[b]-event[a] for metric,(a,b) in contract.INTERVALS.items()
                            if a in event and b in event} for k,event in signals["timing"].items()}
    return ref


def obligations(spec):
    content = {r["id"]: dict(kind=r["kind"], channel=r["channel"],
                              binding=gov.digest([r, spec.get("input"), spec.get("actions"), spec.get("stateId")]))
               for r in spec.get("dynamicContent", [])}
    effects = {}
    for rule in spec.get("localEffects", []):
        entry = {k: rule[k] for k in ("kind", "expect", "step", "region", "channel") if k in rule}
        evidence = dict(rule=rule, input=spec.get("input"), state=spec.get("stateId"), actions=spec.get("actions"))
        if "step" in rule:
            evidence["step"] = next(s for s in spec["actionChecks"] if s["id"] == rule["step"])
        if rule["kind"] == "region":
            evidence["region"] = next(r for r in spec["visualChecks"]["regions"] if r["id"] == rule["region"])
            evidence["offsets"] = app_content.policy(spec)
        entry["binding"] = gov.digest(evidence)
        effects[rule["id"]] = entry
    capture = {"window": gov.digest(spec["liveExecution"])} if spec.get("liveExecution") else {}
    return dict(content=content, effects=effects, probe=spec.get("applicationProbe", {}), capture=capture, timing=spec.get("responseTiming", {}),
                facts={key: r["kind"] for key, r in content.items() if r["channel"] not in MEDIA_FILES})


def detail(rules, key, phase):
    if key.startswith("timing:"):
        return dict(channel=key, category="PATH", step=key[7:], kind="response-latency", phase=phase)
    effect = rules["effects"].get(key[6:], {}) if key.startswith("local:") else {}
    category = {"region": "UI", "node": "DOM"}.get(effect.get("kind"), "PATH")
    return dict(channel=key, category=category, kind="effect-mismatch", phase=phase,
                **{k: effect[k] for k in ("step", "region") if k in effect})


def compare(spec, signals):
    return contract.effect_issues(obligations(spec), signals["source"], signals["target"])


REVIEW = frozenset({"REGRESSED", "RECHECK_EXECUTION", "RECHECK_SOURCE"})


def source_basis(rules, source):
    basis = [rules, semantic_reference(source)]
    if "sampling" in rules.get("probe", {}):
        trace = source["probe"]
        basis.append([trace["controlBuild"],trace["probeBuild"],trace["inputSha256"],
                      contract.probe_series(rules["probe"], "source", trace, source["timing"])])
    return gov.digest(basis)


def decisions(receipts, history, files, builds):
    """Recheck a batch once per sample. Keep per-case history and target ownership separate."""
    if not receipts:
        return {}
    first = receipts[0]["request"]
    context = first["context"]
    failed, timings = {}, {}
    for index, item in enumerate(receipts, 1):
        request = item["request"]
        gov.require(gov.same(request["context"], dict(context, sample=index))
                    and gov.same(first["cases"], request["cases"])
                    and gov.same(item["reply"], contract.respond(request)), "inconsistent effect series")
        for cid, pair in request["pairs"].items():
            if "signals" not in pair:
                continue
            gov.require(gov.same(pair["signals"]["source"], first["pairs"][cid]["signals"]["source"]),
                        "changed source effect during sampling")
            row = item["reply"]["result"]["rows"][cid]
            for step, reading in row.get("timing", {}).items():
                key = "timing:" + step
                current = timings.setdefault(cid, {})
                if key not in current or reading["value"] > current[key]["value"]:
                    current[key] = dict(reading, sample=index)
            for name, phase in row["local"].items():
                entry = failed.setdefault(cid, {}).setdefault(name, dict(phase=phase, sample=index, samples=[]))
                if phase == "source-review":
                    entry["phase"] = phase
                entry["samples"].append(dict(index=index, phase=phase, proof=item["reply"]["requestSha256"]))
    result = {}
    for case in first["cases"]:
        cid = case["id"]
        signals = first["pairs"][cid].get("signals")
        if not signals or not any(semantic_reference(signals["source"]).values()):
            continue
        result[cid] = _decision(signals["source"], case["signals"], context, len(receipts),
                                failed.get(cid, {}), history.get(cid), files.get(cid), builds.get(cid),
                                timings.get(cid, {}))
    return result


def decision(receipts, cid, previous=None, *, files=None, build=None):
    """Single-path view used by the slice controller."""
    return decisions(receipts, {cid: previous}, {cid: files}, {cid: build}).get(cid)


def _decision(source, rules, context, count, failed, previous, files, build, timings):
    """Incomplete runs can add a failure but cannot retire one or reset a trusted baseline."""
    basis = source_basis(rules, source)
    candidate = gov.digest(files) if files else context["candidate"]
    complete = count == context["count"]
    prior = previous or {}
    history = {key: dict(candidates=set(row["candidates"]), builds=set(row["builds"]))
               for key, row in prior.get("history", {}).items()}
    protected = set(prior.get("protected", []))
    outstanding = set(prior.get("outstanding", []))
    if "history" not in prior:
        for key in prior.get("failed", {}):
            outstanding.add(key)
            history[key] = dict(candidates={prior["candidate"]}, builds={prior["build"]} if prior.get("build") else set())

    best = dict(prior.get("bestTiming", {}))
    gains, losses, improvements = [], [], []
    stale = []
    if (prior and basis != prior["basis"]) or any(item.get("phase") == "source-review" for item in failed.values()):
        status = "RECHECK_SOURCE"
    else:
        losses = sorted(protected.intersection(failed))
        for key, reading in timings.items():
            if key in failed:
                failed[key].update(measurement=reading, sample=reading["sample"])
            if complete and key in best and key in failed:
                if reading["value"] > best[key] and key not in losses:
                    losses.append(key)
                if reading["value"] < best[key] and prior.get("candidate") != candidate and (
                        not prior.get("build") or build and prior["build"] != build):
                    improvements.append(key)
        for key in failed:
            row = history.setdefault(key, dict(candidates=set(), builds=set()))
            row["candidates"].add(candidate)
            if build:
                row["builds"].add(build)
        if complete:
            # Reintroducing a previously failing build is never a new repair.
            for key in history.keys() - failed.keys():
                seen = history[key]
                if candidate in seen["candidates"] or (seen["builds"] and (not build or build in seen["builds"])):
                    stale.append(key)
        if losses:
            status = "REGRESSED"
        elif not complete:
            status = "RECOLLECT"
        elif stale:
            status = "RECHECK_EXECUTION"
        else:
            gains = sorted(outstanding - failed.keys())
            for key, reading in timings.items():
                best[key] = min(reading["value"], best.get(key, reading["value"]))
            protected.update("timing:" + k for k in source.get("timing", {}) if "timing:" + k not in failed)
            protected.update("local:" + k for k in source.get("effects", {}) if "local:" + k not in failed)
            protected.update("dynamic:" + k for k in source.get("facts", {}) if "dynamic:" + k not in failed)
            status = ("MET" if not failed else "IMPROVED" if gains or improvements else
                      "SWITCH_STRATEGY" if outstanding else "REPAIR")
            outstanding.clear()
        outstanding.update(failed)
    return dict(decision=status, failed=failed, restored=gains, regressed=sorted(losses), complete=complete,
                timingWorst=timings, bestTiming=best, timingImproved=sorted(improvements) if status=="IMPROVED" else [],
                basis=prior.get("basis", basis), observedBasis=basis, candidate=candidate, build=build,
                requiredSamples=context["count"], observedSamples=count, stale=sorted(stale),
                protected=sorted(protected), outstanding=sorted(outstanding),
                history={k: {key: sorted(values) for key, values in row.items()} for k, row in history.items()})


def guidance(spec, report):
    """Route only frozen selectors; source and target file ownership stays with the controller."""
    definitions = {"local:" + item["id"]: item for item in spec.get("localEffects", [])}
    definitions.update({"dynamic:" + item["id"]: item for item in spec.get("dynamicContent", [])})
    definitions.update({"timing:" + k: dict(v, kind="timing", step=k)
                        for k,v in spec.get("responseTiming", {}).items()})
    result = []
    for name, failure in report["failed"].items():
        rule = definitions[name]
        focus = ("initial-state" if failure["phase"] == "initial" else
                 {"region": "rendering", "node": "state-transition", "timing": "business-timing"}.get(rule["kind"], "business-effect"))
        selector = {k: rule[k] for k in ("step", "region", "channel", "attribute", "source", "target",
                                          "before", "after", "path", "expect", "metric", "limitMs", "mode") if k in rule}
        if rule["kind"] == "region":
            region = next(r for r in spec["visualChecks"]["regions"] if r["id"] == rule["region"])
            x, y, right, bottom = app_content.pixel_bounds(region)
            selector.update(bounds=[x, y, right-x, bottom-y], rectFormat="xywh", unit="px",
                            coordinateSpace="app-content")
        result.append(dict(effect=name, focus=focus, selector=selector, **failure))
    return result


def control_tasks(spec):
    return {rule["id"]:dict(intervention=rule["intervention"],channel=rule["channel"],path=rule["path"],
                            phases=["on","off","on"],side="source")
            for rule in spec.get("dynamicContent", []) if "intervention" in rule}


def verify_controls(spec, side, row, ctx, run):
    """Replay a value experiment without substituting its output for the original observation."""
    from copy import deepcopy
    tasks = control_tasks(spec) if side == "source" else {}
    controls = row.get("valueControls", {})
    gov.require(isinstance(controls,dict) and controls.keys() == tasks.keys(), "missing or unexpected controls")
    seen = {run}
    for name, task in tasks.items():
        gov.require(ctx and run and ctx["side"] == side, "unbound value control")
        task = dict(task, context=ctx, baseRun=run, id=name)
        doc = controls[name]
        gov.require(doc["restored"] is True and [r["phase"] for r in doc["runs"]] == task["phases"],
                    "incomplete intervention")
        keys = task["path"]
        def remainder(value):
            other = deepcopy(value)
            path(other, keys[:-1])[keys[-1]] = None
            return gov.digest(other)
        base = row["observations"][task["channel"]]
        siblings = remainder(base)
        offsets = None
        for trial in doc["runs"]:
            rid = gov.text(trial["runId"], "trial")
            gov.require(rid not in seen and trial["binding"] == gov.digest(task), "unbound value trial")
            seen.add(rid)
            frames = trial["frames"]
            times = [f["atMs"] for f in frames]
            gov.require(3 <= len(times) <= 128 and all(type(t) is int and t>=0 for t in times)
                        and all(a < b for a,b in zip(times,times[1:])), "invalid value schedule")
            relative = [t-times[0] for t in times]
            offsets = offsets or relative
            gov.require(relative == offsets and all(remainder(f["value"]) == siblings for f in frames),
                        "uncontrolled change")
            observed = {gov.digest(path(f["value"], keys)) for f in frames}
            gov.require((len(observed)>1) == (trial["phase"]=="on"), "value control failed")
