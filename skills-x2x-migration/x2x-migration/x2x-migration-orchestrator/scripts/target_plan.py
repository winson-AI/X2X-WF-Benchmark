"""只读盘点目标工作区，区分词法候选、显式能力决策与受保护实现。"""
from collections import defaultdict
import hashlib
from pathlib import Path
import re

import governance as gov
import entry_inventory
import target_regression
from governance import require, text
from scope_audit import GENERATED as _GENERATED


_LOCATION = {"file", "symbol", "line", "sha256"}


def _names(items, label):
    require(isinstance(items, list), f"{label} must be an array")
    names = [text(item, label) for item in items]
    require(len(names) == len(set(names)), f"duplicate {label}")
    return names


def inventory(root, target):
    require(root.is_dir() and not root.is_symlink(), "target root must be a real directory")
    if "files" in target:
        selected = _names(target["files"], "target file")
        if selected:
            return sorted(selected)
    pending, names, skipped = [root], [], False
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(root).as_posix()
            if gov.is_control_path(name) or path.name.casefold() == ".git":
                continue
            require(not path.is_symlink(), "symlink in target: " + name)
            if path.is_dir():
                if path.name in _GENERATED:
                    skipped = True
                else:
                    pending.append(path)
            else:
                names.append(name)
    # An omitted project or a dependency-only checkout cannot establish a blank workspace.
    require(names or not skipped, "cannot infer empty target from ignored directories")
    require(not names or "files" not in target, "empty target inventory omits existing files")
    return sorted(names)


def _scan(root, names, symbols, requested_lines):
    """Hash actual bytes and locate lexical hints in one pass. Never import project code."""
    files, hits = {}, defaultdict(dict)
    identifiers = {s for s in symbols if re.fullmatch(r"\w+", s)}
    literals = {s: re.compile(r"(?<!\w)" + re.escape(s) + r"(?!\w)") for s in symbols - identifiers}
    for name in names:
        file = gov.local(root, name)
        require(file.is_file() and not gov.is_control_path(name)
                and all(p.casefold() != ".git" for p in Path(name).parts),
                "invalid target file: " + name)
        digest = hashlib.sha256()
        matches = defaultdict(list)
        with file.open("rb") as stream:
            if not symbols or b"\0" in stream.peek():
                files[name] = gov.sha(file)
                continue
            for line, raw in enumerate(stream, 1):
                digest.update(raw)
                if b"\0" in raw:
                    # A binary file may start with a long text header.
                    matches.clear()
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                    break
                content = raw.decode("utf-8", errors="replace")
                found = identifiers.intersection(m.group() for m in re.finditer(r"\w+", content))
                found.update(s for s, pattern in literals.items() if pattern.search(content))
                for symbol in found:
                    # Keep one hint per file and the lines specifically claimed by the project.
                    lines = matches[symbol]
                    if not lines or line in requested_lines:
                        lines.append(line)
        for symbol, lines in matches.items():
            hits[symbol][name] = lines
        files[name] = digest.hexdigest()
    return files, hits


def _location(row, files, hits):
    name = text(row.get("file"), "target file")
    symbol = text(row.get("symbol"), "target symbol")
    lines = hits[symbol].get(name)
    require(lines, f"unresolved target symbol: {name} / {symbol}")
    line = row.get("line", lines[0])
    require(type(line) is int and line in lines, "wrong target symbol line")
    require(row.get("sha256", files[name]) == files[name], "stale target capability: " + name)
    return dict(file=name, symbol=symbol, line=line, sha256=files[name])


def _source_symbol(case):
    anchor = case.get("anchor")
    symbol = anchor.get("symbol") if isinstance(anchor, dict) else None
    return symbol if isinstance(symbol, str) and symbol.strip() else None


def _decision(row, mode, ids, catalog, files, hits):
    strategy = row.get("strategy")
    require(strategy in ("BOOTSTRAP", "IMPLEMENT", "REUSE", "ADAPT", "BLOCKED")
            and (strategy != "BOOTSTRAP" or mode == "empty"), "invalid target strategy")
    regression = _names(row.get("regressionCaseIds", []), "regression case")
    require(ids.issuperset(regression), "unknown target regression case")
    decision = dict(strategy=strategy, reason=text(row.get("reason"), "target decision reason"),
                    regressionCaseIds=regression)
    allowed = {"strategy", "reason", "regressionCaseIds"}
    if strategy in ("REUSE", "ADAPT"):
        if "capabilityId" in row:
            allowed.add("capabilityId")
            ref = text(row["capabilityId"], "capability ID")
            require(ref in catalog, "unknown target capability: " + ref)
            decision.update(catalog[ref], capabilityId=ref)
        else:
            allowed.update(_LOCATION)
            decision.update(_location(row, files, hits))
    require(row.keys() <= allowed, "invalid target decision fields")
    return decision


def _identity(location):
    return tuple(location[k] for k in ("file", "symbol", "line"))


def inspect(cfg, base, cases):
    target = cfg["target"]
    root = base / text(target.get("root"), "target.root")
    options = cfg.get("planning", {}).get("target", {})
    require(isinstance(options, dict) and options.keys() <= {
        "mode", "bootstrap", "protected", "capabilities", "decisions", "regressions", "entryInventory"}, "invalid planning.target")
    names = inventory(root, target)
    mode = options.get("mode", "incremental" if names else "empty")
    require(mode in ("empty", "scaffold", "incremental") and (mode == "empty") == (not names),
            "target mode disagrees with inventory")
    protected = set(_names(options.get("protected", []), "protected file"))
    require(protected.issubset(names), "protected file outside target inventory")
    ids = set(_names([c["id"] for c in cases], "target case"))
    supplied = options.get("decisions", {})
    capabilities = options.get("capabilities", {})
    require(isinstance(supplied, dict) and supplied.keys() <= ids, "unknown target decision case")
    require(isinstance(capabilities, dict), "invalid target capabilities")
    symbols = {symbol for case in cases if (symbol := _source_symbol(case))}
    requested_lines = set()
    for item in (*capabilities.values(), *supplied.values()):
        require(isinstance(item, dict), "invalid target declaration")
        if "symbol" in item:
            symbols.add(text(item["symbol"], "target symbol"))
        if "line" in item:
            require(type(item["line"]) is int and item["line"] > 0, "invalid target symbol line")
            requested_lines.add(item["line"])
    files, hits = _scan(root, names, symbols, requested_lines)
    catalog, decisions, issues = {}, {}, []
    snapshot = dict(mode=mode, files=files, capabilities=catalog, decisions=decisions, issues=issues)
    declared = options.get("entryInventory", {})
    entries = entry_inventory.scan(root, files, declared)
    if entries:
        snapshot.update(entries=entries, entryInventory=declared)
    if "bootstrap" in options:
        require(mode == "empty", "bootstrap requires empty target")
        snapshot["bootstrap"] = text(options["bootstrap"], "bootstrap plan")
    elif mode == "empty":
        issues.append(dict(reason="missing-bootstrap"))
    linked, locations = {}, defaultdict(list)
    for key, item in capabilities.items():
        require(item.keys() <= _LOCATION | {"kind", "sourceCaseIds", "dependencies"}, "invalid target capability")
        catalog[text(key, "capability ID")] = dict(_location(item, files, hits),
                                                  kind=text(item.get("kind"), "capability kind"))
        if "dependencies" in item:
            dependencies = _names(item["dependencies"], "capability dependency")
            require(set(dependencies) <= files.keys() and catalog[key]["file"] not in dependencies,
                    "unknown or redundant capability dependency")
            catalog[key]["dependencies"] = sorted(dependencies)
        locations[_identity(catalog[key])].append(key)
        for cid in _names(item.get("sourceCaseIds", []), "source case"):
            require(cid in ids and cid not in linked, "unknown or ambiguous source case: " + cid)
            linked[cid] = key
    for case in cases:
        cid, symbol = case["id"], _source_symbol(case)
        candidates = [dict(file=name, symbol=symbol, line=lines[0])
                      for name, lines in hits.get(symbol, {}).items()]
        row = supplied.get(cid)
        if cid in linked:
            # Explicit identity outranks lexical candidates. Never override an explicit freeze.
            if cid in supplied:
                require(supplied[cid].get("capabilityId") == linked[cid]
                        and supplied[cid].get("strategy") in ("ADAPT", "REUSE"),
                        "conflicting source mapping: " + cid)
            else:
                row = dict(strategy="ADAPT", capabilityId=linked[cid],
                           reason="Align mapped behavior with the source case")
        if row is None:
            if candidates:
                issues.append(dict(caseId=cid, reason="target-candidate-review"))
                decisions[cid] = dict(strategy="BLOCKED", candidates=candidates)
            else:
                decisions[cid] = dict(strategy="BOOTSTRAP" if mode == "empty" else "IMPLEMENT")
            continue
        decision = _decision(row, mode, ids, catalog, files, hits)
        if decision["strategy"] == "REUSE":
            protected.add(decision["file"])
        elif decision["strategy"] == "BLOCKED":
            issues.append(dict(caseId=cid, reason="target-capability-blocked"))
        decisions[cid] = dict(decision, candidates=candidates)
    for cid, row in decisions.items():
        if row["strategy"] not in ("ADAPT", "REUSE"):
            continue
        ids_at_location = locations[_identity(row)]
        ref = row.get("capabilityId")
        if ref is None and ids_at_location:
            require(len(ids_at_location) == 1, "ambiguous target capability, specify capabilityId: " + cid)
            ref = ids_at_location[0]
        if ref is not None:
            catalog[ref].setdefault("sourceCaseIds", []).append(cid)
    for cap in catalog.values():
        if "sourceCaseIds" in cap:
            cap["sourceCaseIds"].sort()
    if checks := target_regression.configure(options, files, base, catalog):
        snapshot["regressions"] = checks
    snapshot["protected"] = sorted(protected)
    return snapshot


def validate_changes(snapshot, mapping, changed):
    """Check all declared decisions and the actual changed paths, including deletions."""
    require(not snapshot["issues"], "unresolved target planning issues")
    require(mapping.keys() == snapshot["decisions"].keys(), "incomplete target decision mapping")
    require(set(changed).isdisjoint(snapshot["protected"]), "protected target file changed")
    for cid, decision in snapshot["decisions"].items():
        if decision["strategy"] in ("REUSE", "ADAPT"):
            require(isinstance(mapping[cid], list) and decision["file"] in mapping[cid],
                    "target decision file missing from mapping: " + cid)


def matches_reuse(decision, anchor):
    """The two transports share the same location and optional metadata checks."""
    return (isinstance(anchor, dict)
            and all(anchor.get(key) == decision[key] for key in ("file", "symbol"))
            and all(gov.same(anchor[key], decision[key]) for key in ("line", "sha256") if key in anchor))


def matches_implementation(decision, anchor, root):
    """ADAPT permits changed bytes and moved lines, never an unrelated entry point."""
    if decision["strategy"] == "REUSE":
        return matches_reuse(decision, anchor)
    if not isinstance(anchor, dict) or any(anchor.get(k) != decision[k] for k in ("file", "symbol")):
        return False
    path = gov.local(root, anchor["file"])
    if not path.is_file() or ("sha256" in anchor and anchor["sha256"] != gov.sha(path)):
        return False
    content = path.read_bytes()
    if "line" in anchor:
        line = anchor["line"]
        lines = content.splitlines()
        if type(line) is not int or not 1 <= line <= len(lines):
            return False
        content = lines[line - 1]
    return gov.has_symbol(content, anchor["symbol"])


def validate_reuse(snapshot, anchors):
    """A file in the implementation mapping alone does not establish reuse."""
    for cid, decision in snapshot["decisions"].items():
        if decision["strategy"] == "REUSE":
            require(matches_reuse(decision, anchors.get(cid)),
                    "target reuse anchor mismatch: " + cid)


def verify_protected(snapshot, root):
    for name in snapshot["protected"]:
        file = gov.local(root, name)
        require(file.is_file() and gov.sha(file) == snapshot["files"][name],
                "protected target baseline changed: " + name)
