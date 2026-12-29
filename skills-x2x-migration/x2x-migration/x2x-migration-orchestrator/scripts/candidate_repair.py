"""Controller-owned repair scope, single-site edits and reversible candidate decisions."""
import candidate_set
import shutil

import metric_policy
import stability

import governance as gov


_SELECTORS = ("kind", "component", "step", "stepId", "phase", "region", "frame",
              "findingId", "metricId", "factRef", "attribute", "goalId")
_STRUCTURED = {"visualChecks", "layoutChecks", "actionTiming", "actions", "fields",
               "interactionCoverage", "behavior"}


def _scoped(gaps):
    """Do not read arbitrary business output as a controller-owned selector."""
    for gap in gaps:
        details = gap.get("actual")
        if gap["channel"] in _STRUCTURED and "expected" not in gap and isinstance(details, list) and details:
            for issue in details:
                selector = {}
                if isinstance(issue, dict):
                    selector = {k: issue[k] for k in _SELECTORS if isinstance(issue.get(k), str)}
                    if isinstance(issue.get("goal"), dict):
                        selector["goalId"] = issue["goal"].get("id")
                yield dict(gap, **selector)
        else:
            yield gap


def _key(gap):
    return gov.digest([gap["id"], gap["channel"], {k:gap[k] for k in _SELECTORS if k in gap}])


def _regressed(previous, current):
    for cid, goals in previous.items():
        for key, old in goals.items():
            new = current.get(cid, {}).get(key)
            if not new or old.get("sourceBasis") != new.get("sourceBasis"):
                return True
            before, after = metric_policy.reading(old), metric_policy.reading(new)
            if before is not None and (after is None or metric_policy.progress(old, before, after) < 0):
                return True
            peaks = stability.state_peaks(new)
            for state, value in stability.state_peaks(old).items():
                if value is not None and (peaks.get(state) is None or metric_policy.progress(old, value, peaks[state]) < 0):
                    return True
    return False


def plan(gaps, tasks):
    result = {}
    for gap in _scoped(gaps):
        task = tasks.get(gap["id"])
        if not task or gap["route"] != "IMPLEMENTATION" or gap["channel"] in ("audit", "targetRegression"):
            continue
        channel = gap["channel"]
        kind = gap["remediation"]
        focus = {"REPAIR_VISUAL":"rendering-and-resources", "REPAIR_LAYOUT":"layout-and-identity",
                 "REPAIR_BEHAVIOR":"dispatch-and-state"}.get(kind)
        if not focus:
            continue
        for effect in task.get("effectRepairs", []):
            if effect["effect"] == channel:
                focus = effect["focus"]
        measured = gap.get("actual")
        if channel == "actionTiming" or (channel == "evaluation" and isinstance(measured, dict)
                                          and measured.get("metric") in ("checkpointDeltaMs", "motionDeltaMs")):
            # A late capture or long video window alone does not authorize a source edit.
            continue
        anchors = {task["target"]["file"]}
        for repair in task.get("repairTargets", []):
            anchors.update(a["target"].get("file") or a["target"].get("path")
                           for a in repair.get("anchors", []) if isinstance(a.get("target"), dict))
        files = {name:stamp for name,stamp in task["targetFiles"].items() if name in anchors}
        item = result.setdefault(_key(gap), dict(caseId=gap["id"], channel=channel, hypothesis=focus,
            source=task["source"], target=task["target"], files=files, selector={k:gap[k] for k in _SELECTORS if k in gap},
            evidence=task["observations"], replay=task["replayCaseIds"], samples=[],
            targets=task.get("repairTargets", []), effects=task.get("effectRepairs", [])))
        index = gap.get("sampleIndex", 1)
        if index not in item["samples"]:
            item["samples"].append(index)
            if task.get("targetSamples"):
                item.setdefault("previews", []).append(task["targetSamples"][index-1])
        if gap.get("metricId"):
            item.update(metricId=gap["metricId"], measurement=gap.get("actual"))
    return result


class Candidates:
    """Only the generated workspace is writable. Stored snapshots never confer a pass."""
    def __init__(self, root, previous=()):
        self.root = root
        self.seen = set(previous)
        self.pending = None
        self.events = []
        self.replay = None
        self.alternatives = []
        self.origin = None

    def apply(self, folder, options, proposal, baseline, gaps, reports=None):
        gov.require(self.pending is None and gov.manifest(self.root) == baseline, "candidate changed by provider")
        changed, candidate = candidate_set.compile_patch(self.root, baseline, options, proposal)
        option = options[proposal["finding"]]
        identity = gov.digest(candidate)
        gov.require(identity not in self.seen, "repeated repair candidate")
        self.seen.update([gov.digest(baseline), identity])
        for name in changed:
            self.seen.update([gov.digest([name, baseline.get(name)]), gov.digest([name, candidate[name]])])
        snapshot = folder / "prior-source"
        shutil.copytree(self.root, snapshot, symlinks=True)
        gov.require(gov.manifest(snapshot) == baseline, "changed candidate snapshot")
        candidate_set.publish(self.root, baseline, changed, candidate)
        self.pending = dict(files=sorted(changed), snapshot=snapshot, baseline=baseline, proposal=proposal,
                            case=option["caseId"], build=option["evidence"]["target"].get("buildSha256"),
                            candidate=candidate, folder=folder, prior={_key(g) for g in _scoped(gaps)},
                            reports=reports or {})
        return candidate

    def _decision(self, p, status):
        event = dict(decision=status, files=p["files"], attempt=p["folder"].name,
                     prior=gov.digest(p["baseline"]), candidate=gov.digest(p["candidate"]),
                     finding=p["proposal"]["finding"])
        if "strategy" in p["proposal"]:
            event.update(strategy=p["proposal"]["strategy"], outcome=p.get("outcome", "unverified"))
        if status != "RETAIN":
            event["restored"] = event["prior"]
        self.events.append(event)
        self.pending = None

    def consider(self, gaps, evaluation=None, builds=None, reports=None, effects=None):
        if not self.pending:
            return True
        p = self.pending
        gaps = list(_scoped(gaps))
        remaining = {_key(g) for g in gaps}
        proposed = p["proposal"]["finding"]
        improved = {_key(g) for g in gaps if any(
            r["caseId"] == g["id"] and r["id"] == g.get("metricId") and r["change"] == "IMPROVED"
            for r in (evaluation or {}).get("trend", []))}
        for gap in gaps:
            cid = gap["id"]
            if gap["channel"] in (effects or {}).get(cid, {}).get("timingImproved", []):
                improved.add(_key(gap))
            gid = gap.get("goalId")
            old = p["reports"].get(cid, {}).get(gid)
            new = (reports or {}).get(cid, {}).get(gid)
            if old and new:
                a,b = metric_policy.reading(old),metric_policy.reading(new)
                if a is not None and b is not None and metric_policy.sufficient_gain(old, metric_policy.progress(old,a,b)):
                    improved.add(_key(gap))
        p["outcome"] = "regression"
        if _regressed(p["reports"], reports or {}):
            return False
        built = (builds or {}).get((p["case"], "target"))
        repeated = p["build"] and (not built or built == p["build"])
        if repeated:
            p["outcome"] = "unverified"
            return False
        if remaining - p["prior"]:
            return False
        if proposed in remaining - improved:
            p["outcome"] = "stalled"
            return False
        gov.require(gov.manifest(self.root) == p["candidate"], "changed candidate before retention")
        p["outcome"] = "improved" if proposed in remaining else "resolved"
        self._decision(p, "RETAIN")
        return True

    def restore(self):
        p = self.pending
        if not p:
            return
        gov.require(gov.manifest(p["snapshot"]) == p["baseline"]
                    and gov.manifest(self.root) == p["candidate"], "cannot restore changed candidate")
        for name in p["files"]:
            dest = gov.local(p["folder"], "rejected-files/" + name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as output:
                output.write(gov.local(self.root, name).read_bytes())
        originals = {n:gov.local(p["snapshot"],n).read_bytes() if n in p["baseline"] else None for n in p["files"]}
        candidate_set.publish(self.root, p["candidate"], originals, p["baseline"])
        self._decision(p, "RESTORED_REPLAY_REQUIRED")


def verify_delivery(root, record, result, policy, candidate):
    """Replay each accepted edit over its sealed prior files without running the provider."""
    review = result.get("candidateReview")
    if review is None:
        return
    files = record["files"]
    history = gov.read(gov.local(root, "verification-history.json"))
    seals = {**history["previous"], **files}

    def read(name):
        file = gov.local(root, name)
        gov.require(gov.sha(file) == seals[name], "changed repair evidence: " + name)
        return gov.read(file)

    last = None
    events = review["events"]
    prior_search = []
    if policy.get("strategySearch"):
        if "iteration.json" in seals:
            prior_search = read("iteration.json").get("strategyHistory", [])
        gov.require(gov.same(review["strategyHistory"], prior_search + events), "incomplete strategy history")
    attempts = [n for n in range(2, result["attempts"]+1)
                if f"attempt-{n:02d}/proposal/response.json" in seals]
    gov.require(len(events) == len(attempts), "incomplete repair chain")
    for number, event in zip(attempts, events):
        folder = f"attempt-{number:02d}"
        previous = f"attempt-{number-1:02d}"
        gov.require(event["attempt"] == folder, "wrong repair order")
        options = read(previous + "/repair-plan.json")
        request = read(folder + "/proposal/request.json")
        reply = read(folder + "/proposal/response.json")
        generated = read(folder + "/generate/request.json")
        if request.get("provider") == "retained-pool":
            origin = request["origin"]
            gov.require(origin in {e["attempt"] for e in events if e["attempt"] < folder
                                    and e["decision"] == "RESTORED_REPLAY_REQUIRED"}, "unbound candidate pool")
            original = read(origin + "/proposal/response.json")["candidates"]
            gov.require(all(any(gov.same(c,o) for o in original) for c in reply["candidates"]),
                        "changed retained candidates")
        patch = generated["proposal"]
        if policy.get("strategySearch"):
            search = request["strategySearch"]
            gov.require(gov.same(search, candidate_set.search_context(policy["strategySearch"],
                        prior_search, request["baseDigest"], options)), "changed search context")
            prior_search = prior_search + [event]
            names = candidate_set.strategy_order(policy["strategySearch"], search["history"],
                                                  request["baseDigest"], patch["finding"])
            gov.require(event["strategy"] == patch["strategy"] and patch["strategy"] in names
                        and names == search["available"][patch["finding"]], "inconsistent strategy selection")
        gov.require(any(gov.same(patch, c) for c in reply.get("candidates", [reply.get("patch")])),
                    "candidate missing from proposal pool")
        gov.require(gov.same(options, request["findings"]) and gov.same(patch, generated["proposal"])
                    and event["finding"] == patch["finding"], "changed proposal")
        issue = options[event["finding"]]
        prior = gov.local(root, folder + "/prior-source")
        baseline = gov.manifest(prior)
        gov.require((last is None or last == baseline) and gov.digest(baseline) == event["prior"]
                    and request["baseDigest"] == event["prior"], "inconsistent repair baseline")
        for file, stamp in baseline.items():
            gov.require(seals[folder + "/prior-source/" + file] == stamp, "unsealed prior candidate")
        changed, updated = candidate_set.compile_patch(prior, baseline, options, patch)
        gov.require(sorted(changed) == event["files"] and set(changed) <= set(policy["proposalFiles"])
                    and set(changed) <= set(record["mapping"][issue["caseId"]]) | set(
                        policy.get("proposalCreates", {}).get(issue["caseId"], []))
                    and changed.keys() - baseline.keys() <= set(policy.get("proposalCreates", {}).get(issue["caseId"], []))
                    and gov.digest(updated) == event["candidate"] and event["candidate"] in review["seen"],
                    "unverified repair result")
        if event["decision"] == "RETAIN":
            last = updated
        else:
            replay = f"attempt-{number+1:02d}"
            proof = read(replay + "/restore-replay.json")
            gov.require(event["decision"] == "RESTORED_REPLAY_REQUIRED" and event["restored"] == event["prior"]
                        and proof["candidate"] == event["prior"] and proof["from"] == folder,
                        "missing recovery replay")
            gov.require(read(replay + "/workflow-feedback.json")["request"]["context"]["candidate"]
                        == event["prior"], "restored source not remeasured")
            last = baseline
    gov.require(last is None or candidate == last, "delivery differs from repaired candidate")


def review_replay(summary, gaps, sample_count, expected, remaining):
    """Replay only a complete measured rejection, never an unsafe or incomplete run."""
    if not summary or summary["route"] != "REVIEW" or remaining < 1 or sample_count != expected:
        return None
    if any(g.get("channel") in ("audit","targetRegression","effectReview") for g in gaps):
        return None
    if any(i.get("status") == "BLOCKED" and i.get("reason") != "REGRESSED"
           for i in summary["issues"]):
        return None
    changes = {r["change"] for r in summary["trend"]}
    if changes.intersection({"INCOMPARABLE","UNVERIFIED_REPAIR"}):
        return None
    if "REGRESSED" in changes:
        return "regression"
    if "STALLED" in changes:
        return "stalled"
    return None
