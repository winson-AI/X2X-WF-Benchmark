"""Compile a whole source transaction against one immutable base; no writes during selection."""
from pathlib import Path
import hashlib
import os
import re
import shutil
import tempfile

import governance as gov


def validate(policy, ids):
    links = policy.get("proposalLinks", [])
    gov.require(isinstance(links, list), "invalid proposal links")
    creates = policy.get("proposalCreates", {})
    gov.require(isinstance(creates, dict) and creates.keys() <= ids, "unmapped new-file owner")
    seen = set()
    for names in creates.values():
        gov.require(isinstance(names, list) and names and len(names) == len(set(names))
                    and not seen.intersection(names) and set(names) <= set(policy["proposalFiles"]),
                    "invalid new-file authorization")
        seen.update(names)
    seen = set()
    for link in links:
        gov.require(isinstance(link, dict) and set(link) == {"caseId", "file", "symbol"}
                    and link["caseId"] in ids and link["file"] in policy["proposalFiles"],
                    "unbound proposal link")
        gov.text(link["symbol"], "linked production symbol")
        key = link["caseId"], link["file"]
        gov.require(key not in seen, "duplicate proposal link")
        seen.add(key)


def authorize(options, tasks, policy, root, protected):
    for item in options.values():
        cid = item["caseId"]
        linked = {}
        for link in policy.get("proposalLinks", []):
            name = link["file"]
            if link["caseId"] != cid:
                continue
            stamp = tasks[cid]["targetFiles"].get(name)
            file = gov.local(root, name)
            gov.require(stamp and gov.sha(file) == stamp and re.search(
                r"(?<!\w)" + re.escape(link["symbol"]) + r"(?!\w)", file.read_text(encoding="utf8")),
                "unverified linked symbol")
            linked[name] = stamp
        for name in policy.get("proposalCreates", {}).get(cid, []):
            path = gov.local(root, name)
            if not path.exists():
                linked[name] = None
        item["files"] = {k:v for k,v in {**item["files"], **linked}.items()
                         if k in policy["proposalFiles"] and k not in protected}
    return {k:v for k,v in options.items() if v["files"]}


def edit(data, edits):
    gov.require(isinstance(edits, list) and edits, "empty patch")
    spans = []
    for e in edits:
        gov.require(isinstance(e, dict) and set(e) in ({"before","after"}, {"start","end","before","after"}),
                    "invalid edit")
        old = gov.text(e["before"], "repair context").encode()
        new = gov.text(e["after"], "replacement").encode()
        gov.require(old.strip() != new.strip(), "ineffective proposal")
        if "start" in e:
            a,b = e["start"],e["end"]
            gov.require(type(a) is int and type(b) is int and 0 <= a < b <= len(data)
                        and data[a:b] == old, "wrong UTF-8 byte span")
        else:
            gov.require(data.count(old) == 1, "ambiguous or ineffective proposal")
            a = data.index(old)
            b = a + len(old)
        spans.append((a,b,new))
    result = bytearray()
    last = 0
    for a,b,new in sorted(spans):
        gov.require(last <= a, "overlapping edits")
        result.extend(data[last:a])
        result.extend(new)
        last = b
    result.extend(data[last:])
    result.decode("utf8")
    gov.require(result != data, "empty change")
    return bytes(result)


def compile_patch(root, baseline, options, proposal):
    gov.require(isinstance(proposal, dict) and proposal.get("finding") in options, "unbound repair proposal")
    gov.text(proposal.get("reason"), "repair reason")
    if "strategy" in proposal:
        gov.text(proposal["strategy"], "repair strategy")
        proposal = {k:v for k,v in proposal.items() if k != "strategy"}
    option = options[proposal["finding"]]
    if set(proposal) == {"finding","file","sha256","before","after","reason"}:
        changes = [dict(file=proposal["file"], sha256=proposal["sha256"],
                        edits=[dict(before=proposal["before"], after=proposal["after"])])]
    else:
        gov.require(set(proposal) == {"finding","baseDigest","changes","reason"} and
                    proposal["baseDigest"] == gov.digest(baseline), "stale candidate base")
        changes = proposal["changes"]
    gov.require(isinstance(changes,list) and changes, "empty source transaction")
    result = {}
    for change in changes:
        gov.require(isinstance(change, dict) and set(change) in ({"file","sha256","edits"},
                    {"file","sha256","create"}), "invalid change")
        name = change["file"]
        gov.require(name not in result and name in option["files"] and not gov.is_control_path(name)
                    and baseline.get(name) == change["sha256"] == option["files"][name], "stale or unmapped proposal")
        path = gov.local(root, name)
        if "create" in change:
            gov.require(name not in baseline and not path.exists(), "cannot replace existing file")
            result[name] = gov.text(change["create"], "new production file").encode()
            continue
        gov.require(name in baseline, "missing production file")
        gov.require(path.stat().st_nlink == 1 and gov.sha(path) == baseline[name], "changed repair target")
        result[name] = edit(path.read_bytes(), change["edits"])
    candidate = {**baseline, **{name:hashlib.sha256(data).hexdigest() for name,data in result.items()}}
    return result, candidate


def select(root, baseline, options, reply, seen, search=None):
    choices = reply.get("candidates", [reply.get("patch")])
    gov.require(not ("candidates" in reply and "patch" in reply)
                and isinstance(choices,list) and 1 <= len(choices) <= 16, "invalid candidate pool")
    ranked = {}
    for proposal in choices:
        try:
            changes, candidate = compile_patch(root, baseline, options, proposal)
        except (ValueError, KeyError, TypeError, OSError):
            if len(choices) == 1:
                raise
            continue
        identity = gov.digest(candidate)
        if identity in seen or (len(changes) == 1 and any(gov.digest([name,candidate[name]]) in seen for name in changes)):
            continue
        item = options[proposal["finding"]]
        # Deterministic ordering, not a score that can override acceptance.
        preference = 0
        if search:
            names = search["available"][proposal["finding"]]
            if proposal.get("strategy") not in names:
                continue
            preference = names.index(proposal["strategy"])
        rank = (preference, len(item.get("replay", [])), len(changes), sum(len(v) for v in changes.values()), identity)
        ranked.setdefault(rank, proposal)
    return [ranked[key] for key in sorted(ranked)]


def publish(root, expected, files, final):
    """Swap the entire private candidate directory before any build hook can run."""
    gov.require(gov.manifest(root) == expected, "changed workspace before swap")
    with tempfile.TemporaryDirectory(dir=root.parent) as temp:
        stage, old = Path(temp)/"stage", Path(temp)/"original"
        shutil.copytree(root, stage, symlinks=True)
        for name, data in files.items():
            dest = gov.local(stage, name)
            if data is None:
                gov.require(name in expected and name not in final, "unexpected rollback deletion")
                dest.unlink()
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
        gov.require(gov.manifest(stage) == final and gov.manifest(root) == expected, "incomplete candidate")
        os.replace(root,old)
        try:
            os.replace(stage,root)
            gov.require(gov.manifest(root) == final, "unexpected repair writes")
        except BaseException:
            if root.exists():
                os.replace(root,stage)
            os.replace(old,root)
            raise


class Exhausted(ValueError):
    pass


class Budget:
    """Optional additional ceilings, shared by candidates and rollback replays."""
    fields = {"candidates", "builds", "deployments", "sourceSamples", "targetSamples", "wallSeconds"}

    def __init__(self, policy, inherited=None):
        from time import monotonic
        self.clock = monotonic
        self.started = self.clock()
        self.limits = policy.get("searchBudget", {})
        gov.require(isinstance(self.limits, dict) and self.limits.keys() <= self.fields
                    and all(type(v) is int and v > 0 for v in self.limits.values()), "invalid search budget")
        self.used = dict(inherited or {})

    def report(self):
        return dict(self.used, wallSeconds=self.used.get("wallSeconds", 0) + self.clock() - self.started)

    def check(self, key=None, count=1):
        if "wallSeconds" in self.limits and self.report()["wallSeconds"] >= self.limits["wallSeconds"]:
            raise Exhausted("wallSeconds")
        if key:
            value = self.used.get(key, 0) + count
            if key in self.limits and value > self.limits[key]:
                raise Exhausted(key)
            self.used[key] = value


def strategy_order(names, history, base, finding):
    """Exclude repeated experiments on this parent. Prior outcomes guide order only."""
    relevant = [r for r in history if r["finding"] == finding]
    used = {r["strategy"] for r in relevant if r["prior"] == base}
    def rank(name):
        results = [r["decision"] for r in relevant if r["strategy"] == name]
        return (results.count("RESTORED_REPLAY_REQUIRED"), -results.count("RETAIN"), names.index(name))
    return sorted((n for n in names if n not in used), key=rank)


def search_context(names, history, base, options):
    return dict(history=history, available={k:strategy_order(names, history, base, k) for k in options})
