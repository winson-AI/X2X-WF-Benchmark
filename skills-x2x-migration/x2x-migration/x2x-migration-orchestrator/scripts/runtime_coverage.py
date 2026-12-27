"""Correlate this assessment's frozen ownership, visible controls, triggers and arrivals."""
from collections import defaultdict
import json
from uuid import uuid4

import governance as gov
import behavior_evidence
import case_quality
import runtime_inventory
import dom_coverage
from interaction_coverage import ACTION_FLAGS, visible_nodes


SIDES = ("source", "target")


def action_facts(spec):
    """Project only the frozen locator and action fields used to bind a trace."""
    actions = spec.get("actions")
    if not isinstance(actions, list):
        return
    for action in actions:
        if not isinstance(action, dict):
            continue
        keys = ("factRef", "type", "target") + (("itemKey",) if "itemKey" in action else ())
        if all(isinstance(action.get(k), str) and action[k].strip() for k in keys):
            yield {k: action[k] for k in keys}


def write_report(path, data):
    """An optional report must never overwrite evidence or block a verdict."""
    try:
        if path.parent.is_symlink():
            return None
        # A frozen input may change before the first hook creates the attempt directory.
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            path = path.with_name(f"{path.stem}-{uuid4().hex}.json")
        payload = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
        with path.open("xb") as stream:
            stream.write(payload)
        return path
    except (OSError, ValueError):
        return None


def _arrival(expected, actual):
    if actual is None:
        return "missing"
    if expected is None:
        return "additional"
    for key in ("target", "params", "anchors"):
        if not gov.same(expected[key], actual[key]):
            return key + "-mismatch"
    return "matched"


def _nodes(tree, viewport):
    if tree is None:
        return {}
    try:
        nodes = defaultdict(list)
        for node in visible_nodes(tree, viewport):
            if node["id"]:
                nodes[node["id"]].append(node)
        return nodes
    except (ValueError, RecursionError, OverflowError, TypeError):
        return {}


def _visibility(nodes, identifier, item, action=None):
    hits = [node for node in nodes.get(identifier, ()) if item is None or node["item"] == item]
    if not hits:
        return "unobserved"
    if len(hits) != 1 or hits[0]["item"] != item or hits[0]["obscured"] or hits[0]["private"]:
        return "ambiguous"
    flags = ACTION_FLAGS.get(action, ())
    if action and (hits[0]["disabled"] or not any(hits[0]["flags"].get(k) for k in flags)):
        return "unconfirmed-action"
    return "visible"


def _trigger_frame(actions, trace, before, viewport):
    """Invalid optional frames cannot establish visibility or change the formal measurement."""
    if len(actions) != 1:
        before = None
    frame = trace.get("triggerTree", before)
    nodes = _nodes(frame, viewport)
    try:
        if nodes:
            stamp = gov.digest(frame)
            if before is None or frame is before or stamp == gov.digest(before):
                return nodes, stamp
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    return {}, None


def _trigger(entry, fact, identifier, item, record, before):
    # Each behavior observation covers exactly one trigger. Never credit all steps.
    if not record or not before or entry.get("triggered", True) is not True:
        return False
    try:
        case_quality.completed(entry)
    except ValueError:
        return False
    return (entry.get("treeSha256") == before
            and ("triggerAt" not in entry or (behavior_evidence.timestamp(entry["triggerAt"])
                                              and entry["triggerAt"] == record["triggerAt"]))
            and entry.get("factRef") == fact["id"] and entry.get("type") == fact["action"]
            and entry.get("target") == identifier and entry.get("itemKey") == item
            and all(entry[k] == record[k] for k in ("side", "caseId", "inputSha256", "buildSha256") if k in entry)
            and all(entry.get(k) == record[k] for k in ("runId", "triggerId", "verificationId")))


def _matches_step(spec, row, measured, entry, stamp):
    if "actionChecks" not in spec:
        return True
    if not measured or measured["status"] not in ("PASS", "FAIL"):
        return False
    for i, step in enumerate(spec["actionChecks"]):
        if step.get("trigger"):
            action = spec["actions"][i]
            frame = row["actionEvidence"]["frames"][i]
            return (isinstance(action, dict) and action.get("factRef") == entry.get("factRef")
                    and stamp == gov.digest(frame["tree"]))
    return False


def _checkpoints(spec, row, record, actions, behavior):
    """Only pair a measured, time-bound action with its own business observation."""
    if not record or not actions or actions["status"] not in ("PASS", "FAIL"):
        return {}
    frames, steps = row["actionEvidence"]["frames"], row["actionEvidence"]["steps"]
    failed = {issue.get("step") for result in (actions, behavior) for issue in result["issues"]}
    checkpoints = {}
    windows = iter(record["windows"])
    for i, check in enumerate(spec["actionChecks"]):
        if check.get("trigger"):
            window = next(windows)
            checkpoints[check["id"]] = dict(
                status="FAIL" if check["id"] in failed else "PASS",
                beforeAt=frames[i]["at"], triggerAt=window["triggerAt"], afterAt=frames[i+1]["at"],
                beforeSha256=steps[i]["before"]["sha256"], afterSha256=steps[i]["after"]["sha256"],
                eventCount=len(window["events"]), evidenceSha256=gov.digest(window))
    return checkpoints


def _window_controls(spec, row, record, controls, mapping, viewport):
    """An optional trace can credit only its own fact and adjacent action frames."""
    traces = defaultdict(list)
    entries = row.get("actionTrace")
    for entry in (entries if isinstance(entries, list) else []):
        if isinstance(entry, dict) and isinstance(entry.get("stepId"), str):
            traces[entry["stepId"]].append(entry)
    indexed = {fact["id"]: fact for fact, _, _ in controls}
    frames = row["actionEvidence"]["frames"]
    windows = iter(record["windows"])
    result = {}
    for i, (check, action) in enumerate(zip(spec["actionChecks"], spec["actions"])):
        if not check.get("trigger"):
            continue
        window = next(windows)
        fid = action.get("factRef") if isinstance(action, dict) else None
        if not isinstance(fid, str) or fid not in indexed:
            continue
        candidates = traces[check["id"]]
        entry = candidates[0] if len(candidates) == 1 else {}
        start, stamp = _trigger_frame([action], entry, frames[i]["tree"], viewport)
        end = _nodes(frames[i+1]["tree"], viewport)
        fact, item = indexed[fid], action.get("itemKey")
        identifier = mapping.get(fact["receiver"], fact["receiver"])
        binding = dict(record, triggerId=window["triggerId"], triggerAt=window["triggerAt"])
        result[fid] = dict(stepId=check["id"], triggerFrame=f"step-{i}" if i else "before",
                           visibility=_visibility(start, identifier, item, fact["action"]),
                           triggered=_trigger(entry, fact, identifier, item, binding, stamp),
                           after=_visibility(end, identifier, item))
    return result


def _routes(record):
    return {w.get("stepId"): w["navigation"] for w in record.get("windows", [record])
            if "navigation" in w}


def _edges(rule, pair, meta, complete):
    """Align arrivals inside each window so missing edges cannot shift later steps."""
    origin, seq = meta["state"], 0
    for window in rule.get("windows", [rule]):
        step, expected = window.get("stepId"), window.get("navigation", [])
        routes = {side: r.get("navigation", {}).get(step) for side, r in pair.items()}
        for i in range(max(len(expected), *(len(lst or []) for lst in routes.values()))):
            dest = expected[i] if i < len(expected) else None
            sides = {}
            for side, items in routes.items():
                actual = items[i] if items and i < len(items) else None
                sides[side + "Observation"] = ("unobserved" if items is None else
                       "absent" if not dest and not actual else _arrival(dest, actual))
            seq += 1
            edge = dict(meta, origin=origin, seq=seq, target=dest["target"] if dest else None,
                        verified=complete and bool(dest) and set(sides.values()) == {"matched"}, **sides)
            if step:
                edge.update(stepId=step, windowSeq=i + 1)
            yield edge
            if dest:
                origin = dest["target"]


def review_candidates(report):
    """Group control observations without leaking raw labels or counting frames as cases."""
    groups = {}

    def add(row, reason, **identity):
        item = dict(pathId=row["caseId"], reason=reason, **identity)
        key = gov.digest(item)
        candidate = groups.setdefault(key, dict(item, id=key, observations=[]))
        if "side" in row:
            candidate["observations"].append(dict(side=row["side"], frame=row["frame"], path=row.get("path")))

    for row in report["inventory"]["entries"]:
        if row["status"] not in {"verified", "matched", "triggered"}:
            # Equal labels cannot merge distinct ambiguous hosts in a single frame.
            locator = row["locatorSha256"] or row["path"]
            extra = {"treePath": row["path"]} if row["status"] == "ambiguous" else {}
            add(row, row["status"], state=row["state"], capability=row["capability"],
                locator=locator, item=row["itemSha256"], factRefs=row["factRefs"], **extra)
    for row in report["inventory"]["invalidFrames"]:
        add(row, "invalid-frame", state=row["state"])
    for row in report["unbound"]:
        add(row, "unbound", factRefs=[row["factRef"]])
    for row in report["actions"]:
        if not row["verified"]:
            add(row, "unverified-action", factRefs=[row["factRef"]])
    for row in report["navigation"]:
        if not row["verified"]:
            add(row, "unverified-navigation", sequence=row["seq"])
    return list(groups.values()) + report.get("domReview", [])


class Coverage:
    """A diagnostic projection. It cannot modify workflow status, samples or evidence."""

    @classmethod
    def for_slice(cls, root, state, plan, aids):
        stamp = state.get("coverageSha256")
        coverage = None
        if stamp:
            path = gov.local(root, "frozen/" + stamp + ".json")
            gov.require(gov.sha(path) == stamp, "source coverage changed")
            coverage = gov.read(path)
        return cls([p for p in plan["paths"] if p["acceptanceId"] in aids], coverage, plan["tasks"])

    def write_slice(self, root, state, accepted):
        if self.enabled:
            passed = {p["id"] for p in self.specs} if accepted else set()
            report = self.report(passed)
            current = {p["id"] for p in self.specs}
            state.setdefault("domInventory", {}).update(report["domInventory"])
            prior = state.get("runtimeReview", [])
            state["runtimeReview"] = ([r for r in prior if r["pathId"] not in current]
                                      + review_candidates(report))
            report.update(revision=state["revision"], planSha256=state["planSha256"])
            write_report(root / f"runtime-coverage-r{state['revision']}.json", report)

    def __init__(self, specs, coverage=None, tasks=None):
        coverage = coverage or {}
        self.fact_index = runtime_inventory.fact_index(coverage)
        self.specs = specs
        self.observed = {}
        self.issues = {}
        self.controls = defaultdict(list)
        self.unbound = []
        owners = defaultdict(list)
        for task in tasks or []:
            owners[task["acceptanceId"]].append(task["id"])
        by_owner, by_action = defaultdict(list), defaultdict(list)
        for spec in specs:
            cid = spec["id"]
            for owner in (owners[spec["acceptanceId"]] if tasks is not None else [cid]):
                by_owner[owner].append(cid)
            for action in action_facts(spec):
                by_action[cid, action["factRef"]].append(action)
        for fact in coverage.get("facts", []):
            if fact["kind"] != "interaction":
                continue
            fid = fact["id"]
            assigned = defaultdict(list)
            for owner in coverage["mappings"].get(fid, []):
                for cid in by_owner.get(owner, ()):
                    assigned[cid].append(owner)
            for cid, links in assigned.items():
                actions = by_action.get((cid, fid), ())
                if (len(actions) != 1 or actions[0]["type"] != fact["action"]
                        or actions[0]["target"] != fact["receiver"]):
                    self.unbound.append(dict(caseId=cid, factRef=fid, owners=sorted(links)))
                    continue
                self.controls[cid].append((fact, actions[0], sorted(links)))
        self.enabled = bool(self.controls or self.unbound or any(
            "navigation" in p.get("behaviorEvidence", {}) or "interactionCoverage" in p
            or "layoutChecks" in p or "actionChecks" in p or "fieldChecks" in p or "tree" in p.get("channels", [])
            or p.get("behaviorEvidence", {}).get("capture") for p in specs))

    def next_attempt(self):
        self.observed = {k: v for k, v in self.observed.items() if k[1] == "source"}
        self.issues.clear()

    def observe(self, spec, side, row, tree, behavior, before=None, *, actions=None, viewport=None):
        measured = behavior and behavior["status"] != "BLOCKED"
        if not self.enabled and not measured:
            return
        cid = spec["id"]
        record = row["behaviorEvidence"] if measured else None
        controls = {}
        options = spec.get("interactionCoverage", {})
        viewport = viewport or spec.get("viewport") or options.get("viewport") or row.get("viewport")
        mapping = options.get("idMap", {}) if side == "target" else {}
        trigger = None
        checkpoints = {}
        sequence = "windows" in spec.get("behaviorEvidence", {})
        if sequence:
            checkpoints = _checkpoints(spec, row, record, actions, behavior)
            if checkpoints and self.controls.get(cid):
                controls = _window_controls(spec, row, record, self.controls[cid], mapping, viewport)
        elif self.controls.get(cid):
            trace = row.get("actionTrace")
            entry = trace[0] if isinstance(trace, list) and len(trace) == 1 and isinstance(trace[0], dict) else {}
            start, stamp = _trigger_frame(spec["actions"], entry, before, viewport)
            if not _matches_step(spec, row, actions, entry, stamp):
                start, stamp = {}, None
            end = _nodes(tree, viewport)
            for fact, action, _ in self.controls[cid]:
                identifier = mapping.get(fact["receiver"], fact["receiver"])
                item = action.get("itemKey")
                visible = _visibility(start, identifier, item, fact["action"])
                triggered = _trigger(entry, fact, identifier, item, record, stamp)
                controls[fact["id"]] = dict(visibility=visible, triggered=triggered,
                                            after=_visibility(end, identifier, item))
            if any(control["triggered"] for control in controls.values()):
                trigger = entry
        frames = list(runtime_inventory.frames(spec, row, actions, before, tree, trigger))
        inventory = runtime_inventory.observe(self.fact_index, self.controls.get(cid, ()), mapping,
                                              viewport, frames, controls)
        arrival = _routes(record) if record else {}
        self.enabled = self.enabled or any(arrival.values())
        self.observed[cid, side] = dict(controls=controls, navigation=arrival, inventory=inventory,
                                        dom=dom_coverage.inventory(spec, frames, viewport) if side == "source" else [],
                                        evidenceSha256=gov.digest(record) if record else None,
                                        checkpoints=checkpoints,
                                        passed=bool(measured and behavior["status"] == "PASS"
                                                    and (not sequence or checkpoints and actions["status"] == "PASS")))

    def report(self, passed):
        """Only complete, accepted paths can contribute verified edges or actions."""
        rows, edges, gaps, checkpoints = [], [], [], []
        groups = defaultdict(list)
        for spec in self.specs:
            cid = spec["id"]
            pair = {s: self.observed.get((cid, s), {}) for s in SIDES}
            complete = cid in passed and all(r.get("passed") for r in pair.values())
            origin = spec.get("stateId", cid)
            meta = dict(caseId=cid, state=origin, acceptanceId=spec.get("acceptanceId"),
                        evidenceSha256={s: r.get("evidenceSha256") for s, r in pair.items()},
                        inputSha256=gov.digest(spec["input"]) if "input" in spec else None)
            for fact, _, owners in self.controls.get(cid, []):
                fid = fact["id"]
                sides = {s: r.get("controls", {}).get(fid, dict(visibility="unobserved", triggered=False))
                         for s, r in pair.items()}
                verified = complete and all(v["visibility"] == "visible" and v["triggered"]
                                            for v in sides.values())
                rows.append(dict(meta, owners=owners, factRef=fid, verified=verified, **sides))
                if not verified:
                    groups[fid].append(cid)
            for issue in self.issues.get(cid, []):
                gaps.append(dict(caseId=cid, kind=issue["kind"], status=issue["status"],
                                 attribute=issue.get("attribute")))
            rule = spec.get("behaviorEvidence", {})
            edges.extend(_edges(rule, pair, meta, complete))
            for window in rule.get("windows", []):
                step = window["stepId"]
                observations = {side: r.get("checkpoints", {}).get(step) for side, r in pair.items()}
                checkpoints.append(dict(meta, stepId=step, verified=complete, **observations))
        dom = {s["id"]: self.observed.get((s["id"], "source"), {}).get("dom", []) for s in self.specs}
        review = [r for s in self.specs for r in dom_coverage.review(s, dom[s["id"]])]
        return dict(scope="diagnostic", domInventory=dom, domReview=review, actions=rows, unbound=self.unbound, navigation=edges,
                    **({"pathWindows": checkpoints} if checkpoints else {}),
                    inventory=runtime_inventory.report(self.specs, self.observed, SIDES, rows),
                    interactionGaps=gaps, reviewGroups=dict(groups),
                    summary=dict(declaredActions=len(rows), verifiedActions=sum(r["verified"] for r in rows),
                                 declaredEdges=sum(r["target"] is not None for r in edges),
                                 verifiedEdges=sum(r["verified"] for r in edges)))
