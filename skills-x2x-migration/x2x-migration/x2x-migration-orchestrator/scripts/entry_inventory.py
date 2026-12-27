"""Reconcile project analyzer inventories with independently visible public entries."""
import hashlib

import case_quality
import entry_scanners
import governance as gov


def scan(root, files, declared):
    return _scan(root, files, declared, source=False)[0]


def _scan(root, files, declared, *, source):
    """Other stacks supply a digest-bound entry map. It cannot hide a discovered entry."""
    gov.require(isinstance(declared, dict) and declared.keys() <= files.keys(), "entry inventory outside scope")
    result, calls = {}, {}
    for name, stamp in files.items():
        if name not in declared and not entry_scanners.supports(name):
            continue
        path = gov.local(root, name)
        raw = path.read_bytes()
        gov.require(hashlib.sha256(raw).hexdigest() == stamp, "entry inventory changed: " + name)
        analysis = entry_scanners.analyze(path, raw, source=source)
        entries, complete = analysis.symbols, analysis.complete
        if analysis.calls:
            calls[name] = analysis.calls
        detected = sorted(entries)
        if name in declared:
            item = declared[name]
            gov.require(isinstance(item, dict) and item.get("sha256") == stamp and
                        isinstance(item.get("symbols"), dict) and item["symbols"], "invalid entry inventory")
            case_quality.evidence_text(item.get("evidence"), "entry inventory evidence")
            lines = raw.splitlines()
            for symbol, line in item["symbols"].items():
                gov.require(type(line) is int and 1 <= line <= len(lines) and
                            gov.has_symbol(lines[line - 1], gov.text(symbol, "entry symbol")) and
                            entries.get(symbol, line) == line, "invalid entry location: " + name)
            gov.require(entries.keys() <= item["symbols"].keys(),
                        "entry inventory omits detected declarations: " + name)
            complete = True
            entries.update(item["symbols"])
        dynamic = name not in declared and analysis.dynamic
        if entries or source or dynamic:
            lines = raw.splitlines()
            result[name] = dict(symbols=entries, complete=complete, detected=detected, dynamic=dynamic,
                                declarations={key: hashlib.sha256(lines[line - 1].strip()).hexdigest()
                                              for key, line in entries.items()})
    return result, calls


def source_gaps(entries, cases, coverage):
    def location(row):
        return row.get("file"), row.get("symbol"), row.get("line")

    assigned = {location(a) for c in cases if (a := c.get("anchor"))}
    excluded = {d["factRef"] for d in coverage["decisions"] if d["status"] == "excluded"}
    assigned.update(location(f) for f in coverage["facts"]
                    if f["id"] in coverage["mappings"] or f["id"] in excluded)
    return [dict(file=name, symbol=symbol, line=line) for name, row in entries.items()
            for symbol, line in row["symbols"].items() if (name, symbol, line) not in assigned
            and (name, symbol, None) not in assigned]


def scope_plan(root, files, declared, cases, coverage):
    entries, calls = _scan(root, files, declared, source=True)
    gaps = source_gaps(entries, cases, coverage)
    incomplete = sorted(name for name in files if not entries.get(name, {}).get("complete"))
    candidates = []
    for anchor in gaps:
        related = [c["id"] for c in cases if (c.get("anchor") or {}).get("file") == anchor["file"]]
        candidates.append(dict(id="entry-" + gov.digest(anchor)[:20], anchor=anchor,
                               requirement="核对 " + anchor["symbol"] + " 的触发条件、结果和副作用",
                               relatedCaseIds=related, requires=["input", "expected", "sourceEvidence"]))
    scope = dict(sourceEntries=entries, unmappedEntries=gaps, incompleteInventories=incomplete,
                 entryCandidates=candidates, scopeStatus="REVIEW" if gaps or incomplete else "ACCOUNTED")
    return scope, calls


def impact(target, root, changed):
    """Compute public changes from the actual production tree, never from the generator's claims."""
    report = {}
    for name, old in target.get("entries", {}).items():
        if name not in changed:
            continue
        before = set(old["symbols"])
        path = gov.local(root, name)
        raw = path.read_bytes() if path.is_file() else b""
        after, _ = entry_scanners.discover(path, raw)
        if name in target.get("entryInventory", {}):
            # Only lexical survival can be checked for a project-provided symbol.
            after.update({k: None for k in before.difference(old["detected"])
                          if k not in after and gov.has_symbol(raw, k)})
        retained = sorted(before.intersection(after))
        lines = raw.splitlines()
        changed_lines = [key for key in retained if after[key] is None or
                         hashlib.sha256(lines[after[key] - 1].strip()).hexdigest() != old["declarations"][key]]
        report[name] = dict(removed=sorted(before - after.keys()), added=sorted(after.keys() - before),
                            retained=retained, changedDeclarations=changed_lines)
    return report
