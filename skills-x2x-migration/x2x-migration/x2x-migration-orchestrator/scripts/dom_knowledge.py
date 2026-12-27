"""Bind endpoint-specific acquisition guidance to existing observation adapters."""
from pathlib import Path

import governance as gov
import capability_plan
import adapter_knowledge
import case_quality
from observation_sources import media_channels
from interaction_coverage import ACTIONS, STATES, visible_nodes

CAPABILITIES = {"hierarchy", "bounds", "stableIdentity", "interaction", "state", "text", "dynamicFrames"}


def _capabilities(values):
    gov.require(isinstance(values, list) and values and all(isinstance(v, str) and v in CAPABILITIES for v in values)
                and len(set(values)) == len(values), "invalid DOM capabilities")
    return sorted(values)


def _stamp(side, end, binding):
    docs = binding["documents"]
    identity = [side, end, binding["adapter"], [(d["ref"], d["sha256"]) for d in docs]]
    if binding.get("capabilities"):
        identity.append(binding["capabilities"])
    if any("scope" in d for d in docs):
        identity.append([d.get("scope") for d in docs])
    stamp = gov.digest(identity)
    return gov.digest([stamp, binding["scope"]]) if "scope" in binding else stamp


def resolve(config, documents, ends):
    gov.require(isinstance(config, dict) and config.keys() <= {"source", "target"}, "invalid DOM knowledge sides")
    bindings = {}
    documents = list(documents)
    for side, rule in config.items():
        if isinstance(rule, list):
            gov.require(rule and all(isinstance(r, dict) for r in rule), "invalid DOM routes")
            choices = []
            for entry in rule:
                scoped = entry.copy()
                limits = capability_plan.scope(scoped.pop("scope", {}))
                binding = resolve({side: scoped}, documents, ends)[side]
                binding["scope"] = limits
                choices.append(dict(binding, sha256=_stamp(side, ends[side], binding)))
            gov.require(sum(not c["scope"] for c in choices) <= 1, "duplicate DOM fallback")
            bindings[side] = choices
            continue
        gov.require(isinstance(rule, dict) and {"adapter", "refs"} <= rule.keys() <= {"adapter", "refs", "capabilities"}, "invalid DOM knowledge")
        binding = adapter_knowledge.bind(side, rule, documents, "DOM")
        if "capabilities" in rule:
            binding["capabilities"] = _capabilities(rule["capabilities"])
        stamp = _stamp(side, ends[side], binding)
        bindings[side] = dict(binding, sha256=stamp)
    return bindings


def _materialized(binding, documents):
    resolved = []
    for doc in binding["documents"]:
        if "path" not in doc:
            matches = [d for d in documents if d["side"] + ":" + d["id"] == doc["ref"]
                       and d.get("sha256") == doc["sha256"] and d.get("path")]
            gov.require(len(matches) == 1, "missing DOM knowledge snapshot: " + doc["ref"])
            doc = dict(doc, path=matches[0]["path"])
        resolved.append(doc)
    return dict(binding, documents=resolved)


def select(route, spec, *, preview=False, source_only=False):
    if not (spec.get("ui") or {"tree", "components"}.intersection(spec.get("channels", []))
            or spec.get("kind") in {"ui-structure", "window-insets"} or spec.get("behaviorEvidence", {}).get("capture")
            or {"layoutChecks", "actionChecks", "fieldChecks", "interactionCoverage"} & spec.keys()):
        return {}
    bindings = {}
    for side, value in route.get("domKnowledge", {}).items():
        if source_only and side != "source":
            continue
        if isinstance(value, list):
            matches = [r for r in value if r["scope"] and capability_plan.applies(r, spec)]
            matches = matches or [r for r in value if not r["scope"]]
            gov.require(len(matches) == 1, "unresolved or ambiguous DOM route: " + side)
            value = matches[0]
        bindings[side] = value if preview else _materialized(value, route.get("snapshotDocuments", route.get("documents", [])))
    for binding in bindings.values():
        if not preview:
            _check_documents(binding)
        gov.require(all(capability_plan.applies(doc, spec) for doc in binding["documents"]),
                    "DOM knowledge outside provider scope")
        if binding.get("capabilities"):
            gov.require("tree" in spec.get("channels", []) or "tree" in media_channels(spec) or spec.get("actionChecks"),
                        "DOM capabilities require tree evidence")
            gov.require("dynamicFrames" not in binding["capabilities"] or spec.get("actionChecks"),
                        "dynamic DOM requires action checkpoints")
    return bindings


def _check_documents(binding):
    for doc in binding["documents"]:
        gov.require(gov.sha(Path(doc["path"])) == doc["sha256"], "changed DOM knowledge")


def verify(binding, row):
    if binding:
        gov.require(isinstance(row, dict) and row.get("domKnowledgeSha256") == binding["sha256"], "wrong DOM knowledge receipt")
        _check_documents(binding)


def verify_capture(binding, spec, row, tree, viewport, *, before=None):
    """Check the receipt against decoded evidence, including all declared action boundaries."""
    if not binding or not binding.get("capabilities"):
        return
    receipt = row.get("domCapture")
    required = set(binding["capabilities"])
    gov.require(isinstance(receipt, dict) and receipt.get("adapter") == binding["adapter"]
                and receipt.get("coverage") == "complete" and receipt.get("limitations") == []
                and receipt.get("unavailable") == [], "incomplete DOM capture")
    case_quality.completed(receipt)
    observed = set(_capabilities(receipt.get("observed")))
    gov.require(required <= observed, "incomplete DOM capture")
    trees = [tree] if before is None else [before] if tree is None else [before, tree]
    witnessed = set()
    if spec.get("actionChecks"):
        trace = row.get("actionEvidence")
        frames = trace.get("frames") if isinstance(trace, dict) else None
        gov.require(isinstance(frames, list) and len(frames) == len(spec["actionChecks"]) + 1
                    and all(isinstance(frame, dict) and isinstance(frame.get("tree"), dict) for frame in frames),
                    "missing DOM frames")
        trees = [frame["tree"] for frame in frames]
        gov.require(before is None or gov.same(before, trees[0]), "conflicting initial DOM")
        gov.require(tree is None or gov.same(tree, trees[-1]), "conflicting final DOM")
        witnessed.add("dynamicFrames")
    gov.require(receipt.get("treeDigests") == [gov.digest(t) for t in trees], "wrong DOM tree receipts")
    for current in trees:
        opaque = []
        nodes = list(visible_nodes(current, viewport, public_only=True, opaque_paths=opaque))
        gov.require(not opaque and any(n["id"] or n["role"] or n["box"] for n in nodes),
                    "incomplete DOM surface")
        keys = set()
        for node in nodes:
            attrs = node["attrs"]
            if "stableIdentity" in observed:
                key = node["id"], node["item"]
                gov.require(node["id"] and key not in keys, "missing or ambiguous DOM identity")
                keys.add(key)
            if "bounds" in observed:
                gov.require(node["box"], "missing DOM bounds")
            if any(node["flags"][k] is not None for k in STATES):
                witnessed.add("state")
            if any(node["flags"][k] for k in ACTIONS):
                witnessed.add("interaction")
            if any(isinstance(attrs.get(k), str) and attrs[k].strip()
                   for k in ("text", "label", "value", "contentDescription")):
                witnessed.add("text")
    gov.require(observed <= witnessed | {"hierarchy", "bounds", "stableIdentity"}, "unobserved DOM capabilities")


def supplement(previous, current, route, specs, approval):
    """Permit only explicitly pinned, additive knowledge without changing the old oracle."""
    if gov.same(previous, current):
        return None
    gov.require(previous and previous.keys() == current.keys() and isinstance(approval, dict)
                and approval.get("before") == gov.digest(previous) and approval.get("after") == gov.digest(current),
                "changed DOM knowledge requires an exact supplement approval")
    reason = gov.text(approval.get("reason"), "knowledge supplement reason")
    for side, old in previous.items():
        new = current[side]
        left = old if isinstance(old, list) else [old]
        right = new if isinstance(new, list) else [new]
        gov.require(type(new) is type(old) and len(left) == len(right), "changed DOM routing")
        for a, b in zip(left, right):
            docs = a["documents"]
            gov.require(all(r["sha256"] == _stamp(side, route["ends"][side], r) for r in (a, b))
                        and a["adapter"] == b["adapter"]
                        and gov.same(a.get("scope"), b.get("scope"))
                        and gov.same(docs, b["documents"][:len(docs)])
                        and set(a.get("capabilities", [])) <= set(b.get("capabilities", [])),
                        "changed DOM baseline, replan")
    impact = {}
    for spec in specs:
        prior = select({"domKnowledge": previous}, spec, preview=True)
        updated = select({"domKnowledge": current}, spec, preview=True)
        changed = [s for s in prior if prior[s]["sha256"] != updated[s]["sha256"]]
        if changed:
            impact[spec["id"]] = sorted(changed)
    gov.require(impact, "no affected knowledge paths")
    return dict(before=gov.digest(previous), after=gov.digest(current), reason=reason, affected=impact)
