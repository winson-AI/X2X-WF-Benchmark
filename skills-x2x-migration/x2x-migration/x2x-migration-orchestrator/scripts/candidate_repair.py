"""Controller-owned repair scope, single-site edits and reversible candidate decisions."""
import hashlib
import shutil
import tempfile
from pathlib import Path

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


def _apply(original, proposal):
    before = gov.text(proposal["before"], "repair context").encode()
    after = gov.text(proposal["after"], "replacement").encode()
    gov.require(original.count(before) == 1 and before.strip() != after.strip(), "ambiguous or ineffective proposal")
    new = original.replace(before, after, 1)
    new.decode("utf8")
    return new


def _replace(path, contents):
    """Atomic replacement inside the isolated generated tree, including rollback."""
    gov.require(path.stat().st_nlink == 1, "linked repair target")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / "source"
        staged.write_bytes(contents)
        shutil.copymode(path, staged)
        staged.replace(path)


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

    def apply(self, folder, options, proposal, baseline, gaps, reports=None):
        gov.require(self.pending is None and gov.manifest(self.root) == baseline, "candidate changed by provider")
        gov.require(isinstance(proposal, dict) and set(proposal) == {"finding", "file", "sha256", "before",
                    "after", "reason"} and proposal["finding"] in options, "unbound repair proposal")
        option = options[proposal["finding"]]
        name = proposal["file"]
        gov.text(proposal["reason"], "repair reason")
        gov.require(name in option["files"] and not gov.is_control_path(name)
                    and baseline[name] == proposal["sha256"] == option["files"][name], "stale or unmapped proposal")
        path = gov.local(self.root, name)
        original = path.read_bytes()
        new = _apply(original, proposal)
        candidate = {**baseline, name:hashlib.sha256(new).hexdigest()}
        self.seen.update([gov.digest(baseline), gov.digest([name, baseline[name]])])
        identity = gov.digest(candidate)
        file_identity = gov.digest([name, candidate[name]])
        gov.require(identity not in self.seen and file_identity not in self.seen, "repeated repair candidate")
        self.seen.update([identity, file_identity])
        snapshot = folder / "prior-source"
        shutil.copytree(self.root, snapshot, symlinks=True)
        gov.require(gov.manifest(snapshot) == baseline, "changed candidate snapshot")
        self.pending = dict(file=name, snapshot=snapshot, baseline=baseline, proposal=proposal,
                            case=option["caseId"], build=option["evidence"]["target"].get("buildSha256"),
                            candidate=candidate, folder=folder, prior={_key(g) for g in _scoped(gaps)},
                            reports=reports or {})
        _replace(path, new)
        gov.require(gov.manifest(self.root) == candidate, "unexpected repair writes")
        return candidate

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
        if _regressed(p["reports"], reports or {}):
            return False
        built = (builds or {}).get((p["case"], "target"))
        repeated = p["build"] and (not built or built == p["build"])
        if repeated or remaining - p["prior"] or proposed in remaining - improved:
            return False
        gov.require(gov.manifest(self.root) == p["candidate"], "changed candidate before retention")
        self.events.append(dict(decision="RETAIN", attempt=p["folder"].name, prior=gov.digest(p["baseline"]), candidate=gov.digest(p["candidate"]),
                                finding=p["proposal"]["finding"]))
        self.pending = None
        return True

    def restore(self):
        p = self.pending
        if not p:
            return
        name = p["file"]
        gov.require(gov.manifest(p["snapshot"]) == p["baseline"]
                    and gov.manifest(self.root) == p["candidate"], "cannot restore changed candidate")
        file = gov.local(self.root, name)
        gov.require(file.stat().st_nlink == 1, "linked repair target")
        with (p["folder"] / "rejected-source").open("xb") as output:
            output.write(file.read_bytes())
        _replace(file, gov.local(p["snapshot"], name).read_bytes())
        gov.require(gov.manifest(self.root) == p["baseline"], "candidate restoration failed")
        self.events.append(dict(decision="RESTORED_REPLAY_REQUIRED", attempt=p["folder"].name, candidate=gov.digest(p["candidate"]),
                                restored=gov.digest(p["baseline"]), finding=p["proposal"]["finding"]))
        self.pending = None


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
    attempts = [n for n in range(2, result["attempts"]+1)
                if f"attempt-{n:02d}/proposal/response.json" in seals]
    gov.require(len(events) == len(attempts), "incomplete repair chain")
    for number, event in zip(attempts, events):
        folder = f"attempt-{number:02d}"
        previous = f"attempt-{number-1:02d}"
        gov.require(event["decision"] == "RETAIN" and event["attempt"] == folder, "wrong repair order")
        options = read(previous + "/repair-plan.json")
        request = read(folder + "/proposal/request.json")
        patch = read(folder + "/proposal/response.json")["patch"]
        generated = read(folder + "/generate/request.json")
        gov.require(gov.same(options, request["findings"]) and gov.same(patch, generated["proposal"])
                    and event["finding"] == patch["finding"], "changed proposal")
        issue = options[event["finding"]]
        name = patch["file"]
        prior = gov.local(root, folder + "/prior-source")
        baseline = gov.manifest(prior)
        gov.require((last is None or last == baseline) and gov.digest(baseline) == event["prior"]
                    and name in policy["proposalFiles"] and name in record["mapping"][issue["caseId"]]
                    and baseline[name] == issue["files"][name] == patch["sha256"], "inconsistent repair baseline")
        for file, stamp in baseline.items():
            gov.require(seals[folder + "/prior-source/" + file] == stamp, "unsealed prior candidate")
        updated = _apply(gov.local(prior, name).read_bytes(), patch)
        last = {**baseline, name: hashlib.sha256(updated).hexdigest()}
        gov.require(gov.digest(last) == event["candidate"] and event["candidate"] in review["seen"],
                    "unverified repair result")
    gov.require(last is None or candidate == last, "delivery differs from repaired candidate")
