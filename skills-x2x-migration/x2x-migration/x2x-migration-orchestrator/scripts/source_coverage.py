"""对照源码入口、场景与裁剪宿主。只产出静态线索，独立于验收结果。"""
from collections import Counter, defaultdict, deque
import hashlib
import importlib.util
from pathlib import Path

from governance import digest, has_symbol, is_control_path, local, require, strict_json, text


def _list(value, name):
    require(isinstance(value, list), f"{name} must be an array")
    return value


def _names(value, name):
    names = [text(item, name) for item in _list(value, name)]
    require(len(names) == len(set(names)), f"duplicate {name}")
    return names


def _read(path, pinned):
    require(path.is_file(), f"missing input: {path}")
    data = path.read_bytes()
    stamp = hashlib.sha256(data).hexdigest()
    require(pinned.setdefault(str(path), stamp) == stamp, f"input changed: {path}")
    return data.decode("utf-8"), stamp


def _document(base, ref, pinned):
    require(isinstance(ref, dict), "expected path and sha256")
    data, stamp = _read(local(base, ref.get("path")), pinned)
    require(ref.get("sha256") == stamp, "source coverage document digest mismatch")
    doc = strict_json(data)
    require(isinstance(doc, dict), "expected a source coverage object")
    return doc


def _extractor(name, root):
    if name == "none":
        return None
    require(name in ("web", "mobile"), "unsupported source extractor")
    path = Path(__file__).resolve().parents[1] / "adapters" / name / "source_facts.py"
    spec = importlib.util.spec_from_file_location("source_facts_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Scanner(root)


def _entries(config, root):
    """Expand explicitly selected source scopes without following project links."""
    names = _names(config.get("files", []), "sourceCoverage.files")
    for scope in _list(config.get("entries", []), "sourceCoverage.entries"):
        require(isinstance(scope, dict) and scope.keys() == {"directory", "extensions"},
                "specify an entry directory and extensions")
        folder = root if scope["directory"] == "." else local(root, scope["directory"])
        endings = tuple(_names(scope["extensions"], "entry extensions"))
        require(folder.is_dir() and endings and all(e.startswith(".") and len(e) > 1 and "/" not in e
                                                  for e in endings), "invalid source entry scope")
        pending, found = [folder], []
        while pending:
            for path in pending.pop().iterdir():
                name = path.relative_to(root).as_posix()
                if is_control_path(name) or path.name in {".git", "node_modules", ".venv", "__pycache__"}:
                    continue
                require(not path.is_symlink(), "symlink in source entry scope: " + name)
                if path.is_dir():
                    pending.append(path)
                elif path.is_file() and name.endswith(endings):
                    found.append(name)
        require(found, "no matching source entries: " + scope["directory"])
        names.extend(sorted(found))
    require(names, "missing source coverage roots")
    return list(dict.fromkeys(names))


def _scan(config, root, imported, pinned, host=False):
    scanner = _extractor(config.get("extractor", "none"), root)
    pending = deque(config["files"])
    required = set(_names(config.get("requiredKinds", []), "requiredKinds"))
    sources, facts, edges, gaps = {}, {}, [], []
    while pending:
        name = pending.popleft()
        if name in sources:
            continue
        path = local(root, name)
        if not path.is_file():
            gaps.append(dict(kind="missingFile", file=name))
            continue
        data, stamp = _read(path, pinned)
        sources[name] = stamp
        lines = data.splitlines()
        rows, links = scanner.scan(name, data) if scanner else ([], [])
        for item in imported.get(name, []):
            if host and item.get("sha256") != stamp:
                # Never copy the original analyzer's conclusions to a changed host.
                gaps.append(dict(kind="hostNeedsAnalysis", file=name))
                break
            require(item.get("sha256") == stamp, f"stale imported fact: {name}")
            line = item.get("line")
            require(type(line) is int and 1 <= line <= len(lines)
                    and has_symbol(lines[line - 1].encode(), text(item.get("symbol"), "fact symbol")),
                    f"invalid source anchor: {name}:{line}")
            if item.get("kind") == "dependency":
                links.append((line, text(item.get("path"), "dependency path"), [item["path"]]))
            else:
                rows.append(item)
        for line, symbol, paths in links:
            if not paths:
                gaps.append(dict(kind="unresolvedReference", file=name, line=line, symbol=symbol))
            for target in sorted(paths):
                edges.append(dict(file=name, line=line, symbol=symbol, target=target))
                pending.append(target)
        occurrences = Counter()
        for row in sorted(rows, key=lambda r: r["line"]):
            kind = text(row.get("kind"), "fact kind")
            symbol = text(row.get("symbol"), "fact symbol")
            receiver, action = row.get("receiver", ""), row.get("action", "")
            if kind == "interaction":
                text(receiver, "interaction receiver")
                text(action, "interaction action")
            require(isinstance(receiver, str) and isinstance(action, str)
                    and isinstance(row.get("required", False), bool), "invalid source fact")
            key = name, kind, symbol, receiver, action
            occurrences[key] += 1
            fid = text(row.get("id", "fact-" + digest([key, occurrences[key]])[:20]), "fact ID")
            require(fid not in facts, f"duplicate source fact: {fid}")
            facts[fid] = dict(id=fid, file=name, sha256=stamp, line=row["line"], kind=kind,
                              symbol=symbol, receiver=receiver, action=action,
                              required=kind == "interaction" or kind in required or row.get("required", False))
    if not host:
        require(imported.keys() <= sources.keys(), "imported facts outside selected closure")
    return dict(sources=sources, facts=list(facts.values()), edges=edges, gaps=gaps)


def _compare(original, host):
    def signature(f):
        return f["file"], f["kind"], f["symbol"], f["receiver"], f["action"]

    seen = Counter(signature(f) for f in host["facts"])
    missing = []
    for fact in original["facts"]:
        if fact["required"]:
            key = signature(fact)
            if seen[key]:
                seen[key] -= 1
            else:
                missing.append(fact["id"])
    changed = [n for n, stamp in original["sources"].items() if stamp != host["sources"].get(n)]
    return dict(status="REVIEW" if missing or host["gaps"] or changed else "NO_STATIC_DIFFERENCE",
                sources=host["sources"], changedFiles=changed, lostFacts=missing, gaps=host["gaps"])


def _decisions(config, facts, base, pinned):
    decisions = {}
    for row in _list(config.get("decisions", []), "decisions"):
        require(isinstance(row, dict), "invalid source decision")
        fid = text(row.get("factRef"), "decision factRef")
        require(fid in facts and fid not in decisions, f"unknown or duplicate decision: {fid}")
        require(row.get("sourceSha256") == facts[fid]["sha256"], f"stale source decision: {fid}")
        text(row.get("reason"), "decision reason")
        status = row.get("status")
        require(status in ("false_positive", "unreachable", "excluded"), "invalid source disposition")
        if status == "excluded":
            reply = _document(base, row.get("evidence"), pinned)
            subject = {k: v for k, v in row.items() if k != "evidence"}
            require(reply.get("status") == "approved" and reply.get("subjectSha256") == digest(subject),
                    f"unapproved exclusion: {fid}")
            for key in ("questionId", "humanReply", "replyEvidence"):
                text(reply.get(key), key)
        decisions[fid] = row
    return decisions


def _account(report, owners, decisions):
    facts = {f["id"]: f for f in report["facts"]}
    gaps = report["gaps"]
    mapped = defaultdict(list)
    ids = set()
    for owner in owners:
        require(isinstance(owner, dict), "invalid source coverage owner")
        oid = text(owner.get("id"), "case or task ID")
        require(oid not in ids, f"duplicate source coverage owner: {oid}")
        ids.add(oid)
        refs = _names(owner.get("factRefs", []), "factRefs")
        actions = _list(owner.get("actions", []), "actions")
        linked = set()
        for action in actions:
            if not isinstance(action, dict) or "factRef" not in action:
                continue
            fid = text(action["factRef"], "action factRef")
            fact = facts.get(fid)
            if (fid not in refs or not fact or fact["kind"] != "interaction"
                    or action.get("type") != fact["action"] or action.get("target") != fact["receiver"]):
                gaps.append(dict(kind="actionMismatch", owner=oid, factRef=fid))
            else:
                linked.add(fid)
        for fid in refs:
            if fid not in facts or fid in decisions:
                gaps.append(dict(kind="invalidReference", owner=oid, factRef=fid))
            elif facts[fid]["kind"] == "interaction" and fid not in linked:
                gaps.append(dict(kind="missingAction", owner=oid, factRef=fid))
            else:
                mapped[fid].append(oid)
    candidates = []
    for fid, f in facts.items():
        if not f["required"] or fid in mapped or fid in decisions:
            continue
        gaps.append(dict(kind="unassigned", factRef=fid))
        candidate = dict(factRefs=[fid], file=f["file"], line=f["line"],
                         requires=["preconditions", "expected", "evidence"])
        if f["kind"] == "interaction":
            candidate["actions"] = [dict(type=f["action"], target=f["receiver"], factRef=fid)]
            candidate["requires"].append("locator")
        candidates.append(candidate)
    report.update(status="GAPS" if gaps else "ACCOUNTED", mappings=dict(mapped),
                  decisions=list(decisions.values()), candidates=candidates,
                  summary=dict(files=len(report["sources"]), facts=len(facts),
                               required=sum(f["required"] for f in facts.values()),
                               mapped=len(mapped), decided=len(decisions), gaps=len(gaps)))


def analyze(config, base, source_root, owners=None, *, pinned=None):
    """Discover from selected source files before inspecting any case or plan task."""
    require(isinstance(config, dict) and set(config) <= {
        "files", "entries", "extractor", "inventories", "against", "requiredKinds", "decisions"
    }, "invalid sourceCoverage configuration")
    base, source = Path(base).resolve(), Path(source_root).resolve()
    require(source.is_dir(), "missing source root")
    config = dict(config, files=_entries(config, source))
    pinned = {} if pinned is None else pinned
    imported = defaultdict(list)
    for ref in _list(config.get("inventories", []), "inventories"):
        for item in _list(_document(base, ref, pinned).get("facts"), "facts"):
            require(isinstance(item, dict), "invalid imported fact")
            imported[text(item.get("file"), "source file")].append(item)
    require(imported or config.get("extractor", "none") != "none", "no source fact provider")
    report = _scan(config, source, imported, pinned)
    report.update(scope="static", hostComparison=None)
    if "against" in config:
        host = local(base, config["against"])
        require(host.is_dir() and host != source and host not in source.parents
                and source not in host.parents, "expected an independent host root")
        comparison = _compare(report, _scan(config, host, imported, pinned, host=True))
        report["hostComparison"] = comparison
        if comparison["gaps"] or comparison["lostFacts"]:
            report["gaps"].append(dict(kind="hostCoverage"))
    facts = {f["id"]: f for f in report["facts"]}
    decisions = _decisions(config, facts, base, pinned)
    _account(report, [] if owners is None else _list(owners, "owners"), decisions)
    return report


def assign(discovery, owners):
    """Bind new case owners to a discovery snapshot without rescanning the source."""
    report = dict(discovery, gaps=[g for g in discovery["gaps"] if g["kind"] != "unassigned"])
    decisions = {row["factRef"]: row for row in discovery["decisions"]}
    _account(report, owners, decisions)
    return report
