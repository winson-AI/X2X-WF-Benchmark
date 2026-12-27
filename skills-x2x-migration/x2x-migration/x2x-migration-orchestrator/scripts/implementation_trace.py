"""Resolve reviewed source facts to production spans, test paths and data flows."""
from collections import defaultdict
import hashlib
import re

import governance as gov
from case_quality import output_refs
from governance import require, text
from runtime_coverage import write_report
from scenario_inputs import has_input


def _flow(spec, link, single):
    if "inputPath" not in link and "outputRef" not in link:
        return
    require(has_input(spec, link.get("inputPath")), "unknown trace input field")
    output = text(link.get("outputRef"), "trace output")
    require(output in output_refs(spec, single), "unknown trace output: " + output)


def task_writes(tasks):
    return {name for task in tasks for name in task["writeFiles"]}


def test_files(root, target, plan):
    """Include both the frozen originals and their destinations, across all slices."""
    files = set()
    for path in plan["paths"]:
        for asset in path.get("assets", []):
            files.add((root.relative_to(target) / asset["path"]).as_posix())
            if "target" in asset:
                files.add(asset["target"])
    return files


def _file_id(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino


def file_ids(root, names):
    """Detect aliases on the actual filesystem without conflating case-sensitive paths."""
    result = set()
    for name in names:
        try:
            result.add(_file_id(gov.local(root, name)))
        except FileNotFoundError:
            pass  # A later slice may not have created its files yet.
    return result


def _production_file(root, name):
    path = gov.local(root, name)
    require(path.is_file() and not gov.is_control_path(name)
            and all(part.casefold() != ".git" for part in path.parts), "invalid production path: " + name)
    return path


def declarations(specs, coverage, tasks=None):
    """Join by owner as well as fact. A shared acceptance alone proves no association."""
    links = []
    if not any("implementationTrace" in s for s in specs):
        return links
    owners = {row["id"]: row for row in (tasks if tasks is not None else specs)}
    writes = task_writes(tasks) if tasks is not None else set()
    facts = {f["id"]: f for f in (coverage or {}).get("facts", [])}
    for spec in specs:
        if "implementationTrace" not in spec:
            continue
        rows = spec["implementationTrace"]
        require(isinstance(rows, list) and rows, "empty implementationTrace")
        stamp = gov.digest(spec)
        seen = set()
        for link in rows:
            keys = {"factRef", "targetRef", "inputPath", "outputRef"}
            if tasks is not None:
                keys.update({"taskId", "reuse"})
            require(isinstance(link, dict) and link.keys() <= keys, "invalid implementationTrace")
            fid = text(link.get("factRef"), "trace factRef")
            text(link.get("targetRef"), "trace targetRef")
            owner = spec["id"] if tasks is None else text(link.get("taskId"), "trace taskId")
            require(fid in facts and owner in coverage["mappings"].get(fid, [])
                    and owner in owners, "unassigned trace fact: " + fid)
            _flow(spec, link, tasks is None)
            fact = facts[fid]
            edge = dict(link, pathId=spec["id"], pathSha256=stamp,
                        source=dict(path=fact["file"], line=fact["line"],
                                    sha256=coverage["sources"][fact["file"]]))
            if tasks is not None:
                task = owners[owner]
                require(task["acceptanceId"] == spec["acceptanceId"], "trace belongs to another acceptance")
                edge.update(acceptanceId=spec["acceptanceId"], checkId=spec["acceptanceCheckId"],
                            testTarget=spec["target"])
                if "reuse" in link:
                    ref = link["reuse"]
                    text(task.get("reuseEvidence"), "trace reuse evidence")
                    require(isinstance(ref, dict) and ref.keys() == {"path", "sha256"}
                            and text(ref["path"], "reuse path")
                            and re.fullmatch("[0-9a-f]{64}", text(ref["sha256"], "reuse digest"))
                            and ref["path"] not in writes,
                            "invalid read-only trace reference")
            marker = gov.digest(edge)
            require(marker not in seen, "duplicate implementation trace")
            seen.add(marker)
            links.append(edge)
    return links


def validate_plan(ctx, plan, coverage):
    """Every reference in an acceptance must have at least one possible shared file."""
    links = declarations(plan["paths"], coverage, plan["tasks"])
    if not links:
        return
    require(ctx.adapter == "generic", "use behaviorMappings for mobile trace")
    tests = test_files(ctx.root, ctx.target, plan)
    writable = {t["id"]: set(t["writeFiles"]) - tests for t in plan["tasks"]}
    forbidden, digests, candidates = None, {}, {}
    for link in links:
        choices = writable[link["taskId"]]
        if "reuse" in link:
            ref = link["reuse"]
            name = ref["path"]
            if name not in digests:
                if forbidden is None:
                    forbidden = file_ids(ctx.target, tests | task_writes(plan["tasks"]))
                file = _production_file(ctx.target, name)
                require(ctx.root not in file.parents and _file_id(file) not in forbidden,
                        "invalid read-only trace reference: " + name)
                digests[name] = gov.sha(file)
            require(digests[name] == ref["sha256"], "invalid reuse file: " + name)
            choices = {name}
        key = link["acceptanceId"], link["targetRef"]
        if key in candidates and choices is not candidates[key]:
            choices = candidates[key] & choices
        require(choices, "no common production file for trace: " + link["targetRef"])
        candidates[key] = choices


def location(root, ref):
    """The span digest covers original bytes including line terminators."""
    name = text(ref.get("path"), "target path")
    path = _production_file(root, name)
    data = path.read_bytes()
    require(data and hashlib.sha256(data).hexdigest() == ref.get("sha256"),
            "changed implementation file: " + name)
    lines = data.splitlines(keepends=True)
    start, end = ref.get("lineStart"), ref.get("lineEnd")
    require(type(start) is type(end) is int and 1 <= start <= end <= len(lines),
            "invalid implementation lines: " + name)
    span = b"".join(lines[start-1:end])
    require(hashlib.sha256(span).hexdigest() == ref.get("snippetSha256"),
            "changed implementation snippet: " + name)
    symbol = text(ref.get("symbol"), "target symbol")
    require(symbol.strip() == symbol and len(symbol.splitlines()) == 1
            and re.search(r"(?<!\w)" + re.escape(symbol) + r"(?!\w)", span.decode("utf-8")),
            "unresolved implementation symbol: " + symbol)
    return {key: ref[key] for key in ("path", "symbol", "lineStart", "lineEnd", "sha256", "snippetSha256")}


def report(root, links, coverage, targets, allowed, *, test_files=(), write_files=None):
    """Produce an impact index, never a business verdict or test selection."""
    rows, linked = [], set()
    impact, resolved = defaultdict(set), {}
    tests = file_ids(root, test_files) if links else set()
    writes = set()
    if any("reuse" in edge for edge in links):
        if write_files is None:
            write_files = {name for names in allowed.values() for name in names}
        writes = file_ids(root, write_files)
    refs = {}
    for aid in {edge.get("acceptanceId") for edge in links}:
        require(isinstance(targets.get(aid), list), "missing implementation targets")
        for ref in targets[aid]:
            if "traceId" in ref:
                key = aid, text(ref["traceId"], "trace ID")
                require(key not in refs, "ambiguous trace target: " + key[1])
                refs[key] = ref
    for edge in links:
        aid, pid, ref = edge.get("acceptanceId"), edge["pathId"], edge["targetRef"]
        owner = edge.get("taskId", pid)
        identity = aid, ref
        require(identity in refs, "missing trace target: " + ref)
        target = refs[identity]
        name = target["path"]
        require(name not in test_files, "test asset is not a production target")
        if "reuse" in edge:
            require(edge["reuse"] == dict(path=name, sha256=target["sha256"]), "changed reused implementation")
        else:
            require(name in allowed[owner], "trace outside declared production files: " + name)
        if identity not in resolved:
            resolved[identity] = location(root, target)
            file_id = _file_id(gov.local(root, name))
            require(file_id not in tests, "test asset is not a production target")
            require("reuse" not in edge or file_id not in writes, "invalid read-only trace reference")
        linked.add((edge["factRef"], owner))
        impact[name].add(pid)
        rows.append(dict(edge, implementation=resolved[identity]))
    gaps = [dict(factRef=fid, owner=owner)
            for fid, ids in (coverage or {}).get("mappings", {}).items()
            for owner in ids if owner in allowed and (fid, owner) not in linked]
    return dict(links=rows, unlinked=gaps,
                pathsByFile={file: sorted(ids) for file, ids in impact.items()})


def single(cases, coverage, mapping, analysis, target, *, manifest=None):
    links = declarations(cases, coverage)
    data = report(target, links, coverage, {None: analysis.get("targets", [])}, mapping)
    if manifest is not None:
        for edge in data["links"]:
            ref = edge["implementation"]
            require(manifest.get(ref["path"]) == ref["sha256"],
                    "trace differs from generated implementation: " + ref["path"])
    return data


def _slice_report(root, target, plan, state, aids, mobile):
    paths = [spec for spec in plan["paths"] if spec["acceptanceId"] in aids]
    tasks = [t for t in plan["tasks"] if t["acceptanceId"] in aids]
    coverage = None
    if state["coverageSha256"]:
        source = gov.local(root, "frozen/" + state["coverageSha256"] + ".json")
        require(gov.sha(source) == state["coverageSha256"], "source coverage changed")
        coverage = gov.read(source)
    ledger = gov.read(gov.local(root, "implementation_ledger.json"))
    entries = {} if mobile else {item["acceptanceId"]: item for item in ledger["entries"]}
    available = {aid: item["targets"] for aid, item in entries.items()
                 if aid in aids and item["status"] == "implemented"}
    links = declarations(paths, coverage, plan["tasks"])
    # Blocked or partial work can request validation to report why it cannot pass.
    ready = [link for link in links if link["acceptanceId"] in available]
    allowed = {t["id"]: t["writeFiles"] for t in tasks}
    tests = test_files(root, target, plan) if ready else set()
    data = report(target, ready, coverage, available, allowed, test_files=tests,
                  write_files=task_writes(plan["tasks"]) if ready else set())
    data.update(planSha256=state["planSha256"], contractSha256=state["contractSha256"],
                acceptanceIds=sorted(aids))
    if mobile:
        data["behaviorFlows"] = []
        scope = set(aids)
        for item in ledger["behaviorMappings"]:
            covered = sorted(scope.intersection(item["coveredAcceptanceIds"]))
            if not covered:
                continue
            for flow in item["dataFlowMappings"]:
                row = dict(behaviorId=item["behaviorId"], dataFlowId=flow["dataFlowId"],
                           acceptanceIds=covered)
                # A single data flow may span several different pairs of target symbols.
                for field in ("fromTarget", "toTarget"):
                    if isinstance(flow.get(field), str):
                        row[field] = flow[field]
                data["behaviorFlows"].append(row)
    return data


def checkpoint(root, target, plan, state, aids, *, verify=False, mobile=False):
    """Bind opt-in trace data before the commands run. Keep other projections advisory."""
    strict = any("implementationTrace" in p and p["acceptanceId"] in aids for p in plan["paths"])
    if not verify:
        state.pop("implementationTraceSha256", None)
    if not strict and (verify or (not state["coverageSha256"] and not mobile)):
        return
    try:
        data = _slice_report(root, target, plan, state, aids, mobile)
        if verify:
            stamp = state.get("implementationTraceSha256")
            require(stamp, "missing trace snapshot")
            frozen = gov.local(root, "frozen/" + stamp + ".json")
            require(gov.sha(frozen) == stamp and gov.same(data, gov.read(frozen)),
                    "implementation trace changed during validation")
            return
        path = write_report(root / f"implementation-trace-r{state['revision']+1}.json", data)
        if strict:
            require(path, "could not save implementation trace")
            state["implementationTraceSha256"] = gov.snapshot(root, path)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        if strict:
            raise
