"""按源码事实派生待补用例，按业务单元和依赖生成分片建议。"""
from collections import defaultdict

from evidence import required_channels
from governance import digest, require, text


def dependencies(project):
    """Map both group edges and explicit case dependencies to direct upstream cases."""
    groups = {s["id"]: s for s in project["slices"]}
    upstream = {}
    for group in groups.values():
        parents = {cid for parent in group["dependsOn"] for cid in groups[parent]["caseIds"]}
        upstream.update(dict.fromkeys(group["caseIds"], parents))
    return {cid: upstream.get(cid, set()).union(case.get("dependsOn", []))
            for cid, case in project["cases"].items()}


def candidates(report, policy=None):
    """Only unassigned facts become drafts. Neither input nor oracle can be inferred here."""
    if not report:
        return []
    facts = {f["id"]: f for f in report["facts"]}
    drafts = []
    for item in report["candidates"]:
        fid, = item["factRefs"]
        fact = facts[fid]
        actions = [dict(a) for a in item.get("actions", [])]
        label = (fact["receiver"] + " " + fact["action"] if actions
                 else fact["kind"] + " " + fact["symbol"])
        draft = dict(id="case-" + digest(fid)[:20], feature=fact["file"] + " · " + label,
                     requirement="核对 " + label + " 的触发条件和实际结果",
                     anchor=dict(file=fact["file"], symbol=fact["symbol"]),
                     factRefs=[fid], actions=actions, ui=bool(actions), expected={})
        draft["channels"] = sorted(required_channels(draft, policy or {}))
        drafts.append(draft)
    return drafts


def _components(dependencies):
    """Iterative Kosaraju traversal, returning dependency groups before their consumers."""
    consumers = {key: set() for key in dependencies}
    for key, providers in dependencies.items():
        for provider in providers:
            consumers[provider].add(key)
    seen, order = set(), []
    for root in sorted(dependencies):
        stack = [(root, False)]
        while stack:
            node, done = stack.pop()
            if done:
                order.append(node)
            elif node not in seen:
                seen.add(node)
                stack.append((node, True))
                stack.extend((dep, False) for dep in sorted(dependencies[node]))
    groups = []
    for root in reversed(order):
        if root not in seen:
            continue
        group, stack = set(), [root]
        while stack:
            node = stack.pop()
            if node in seen:
                seen.remove(node)
                group.add(node)
                stack.extend(consumers[node])
        groups.append(group)
    return reversed(groups)


def _link_files(report, files, refs, dependencies):
    facts = {f["id"]: f["file"] for f in (report or {}).get("facts", [])}
    links = defaultdict(set)
    for edge in (report or {}).get("edges", []):
        links[edge["file"]].add(edge["target"])

    # Prefer actual entry anchors. Consuming another feature's fact does not claim its unit.
    anchors, supporting = defaultdict(set), defaultdict(set)
    for feature, paths in files.items():
        for path in paths:
            anchors[path].add(feature)
    # Evidence may refer to another feature's entry. Its transitive support files
    # belong to that feature and should not introduce new direct dependencies.
    roots = {feature: set(paths) for feature, paths in files.items()}
    for feature, paths in files.items():
        for name in {facts[f] for f in refs[feature] if f in facts} - paths:
            paths.add(name)
            if name in anchors:
                dependencies[feature].update(anchors[name])
            else:
                supporting[name].add(feature)
                roots[feature].add(name)
    owners = anchors | supporting
    for feature, paths in files.items():
        # Follow support files up to the next owned unit. Sharing a file alone is not an edge.
        pending = list(roots[feature])
        while pending:
            for target in links[pending.pop()]:
                if target in paths:
                    continue
                if target in owners:
                    dependencies[feature].update(owners[target])
                else:
                    paths.add(target)
                    pending.append(target)


def graph(report, cases):
    """Keep every case, co-locate feature variants and fold actual dependency cycles."""
    by_id = {}
    members, refs, files = defaultdict(set), defaultdict(set), defaultdict(set)
    for case in cases:
        cid = text(case["id"], "case id")
        feature = text(case["feature"], "case feature")
        require(cid not in by_id, f"duplicate case id: {cid}")
        by_id[cid] = feature
        members[feature].add(cid)
        files[feature].add(text(case["anchor"]["file"], "anchor file"))
        refs[feature].update(case.get("factRefs", []))
    dependencies = {feature: set() for feature in members}
    for case in cases:
        deps = case.get("dependsOn", [])
        require(isinstance(deps, list) and all(isinstance(d, str) and d in by_id for d in deps)
                and case["id"] not in deps and len(deps) == len(set(deps)),
                f"invalid case dependencies: {case['id']}")
        dependencies[case["feature"]].update(by_id[d] for d in deps)
    _link_files(report, files, refs, dependencies)

    slices, assigned = [], {}
    for group in _components(dependencies):
        ids = sorted(cid for f in group for cid in members[f])
        sid = "slice-" + digest(ids)[:20]
        required = {assigned[d] for f in group for d in dependencies[f] if d not in group}
        slices.append(dict(id=sid, dependsOn=sorted(required), caseIds=ids,
                           files=sorted({p for f in group for p in files[f]}),
                           factRefs=sorted({r for f in group for r in refs[f]})))
        assigned.update(dict.fromkeys(group, sid))
    return slices
