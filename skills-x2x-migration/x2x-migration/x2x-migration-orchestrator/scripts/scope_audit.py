"""Reconcile the requested migration boundary with both original workspaces."""

import case_quality
import governance as gov


GENERATED = {".venv", "__pycache__", "build", "dist", "node_modules", "vendor"}


def _inventory(root, selected, mode, directories):
    gov.require(root.is_dir() and not root.is_symlink(), "invalid project root")
    if mode == "module":
        gov.require(isinstance(directories, list) and directories, "missing module directories")
        for name in directories:
            folder = root if name == "." else gov.local(root, name)
            gov.require(folder.is_dir(), "unknown module directory")
    else:
        gov.require(directories is None, "directories require module scope")
    pending, ignored, outside, missing = [root], [], [], []
    while pending:
        for item in pending.pop().iterdir():
            name = item.relative_to(root).as_posix()
            if gov.is_control_path(name) or item.name.casefold() == ".git":
                continue
            if name in selected:
                continue
            if mode == "module" and not any(
                    d == "." or name == d or name.startswith(d + "/") or d.startswith(name + "/")
                    for d in directories):
                outside.append(name)
            elif item.is_symlink():
                # Report unresolved links without accessing the destination.
                (outside if mode == "capability" else missing).append(name)
            elif item.is_dir():
                if item.name in GENERATED and not any(k.startswith(name + "/") for k in selected) and not (
                        directories and any(d == name or d.startswith(name + "/") for d in directories)):
                    ignored.append(name)
                else:
                    pending.append(item)
            else:
                (outside if mode == "capability" else missing).append(name)
    return dict(unselected=sorted(missing), outside=sorted(outside), generated=sorted(ignored))


def reconcile(cfg, base, sources, targets, pinned):
    policy = cfg["planning"].get("scopeAudit", {})
    gov.require(isinstance(policy, dict) and policy.keys() <= {"mode", "directories", "exclusions"},
                "invalid scope audit")
    mode = policy.get("mode", "project")
    gov.require(mode in ("project", "module", "capability"), "invalid scope audit mode")
    folders = policy.get("directories", {})
    gov.require(isinstance(folders, dict) and (folders.keys() == {"source", "target"}
                if mode == "module" else not folders), "declare both module boundaries")
    result = dict(mode=mode, directories=folders, exclusions=[])
    for side, names in (("source", sources), ("target", targets)):
        root = base / cfg[side]["root"]
        result[side] = _inventory(root, names, mode, folders.get(side))
    exclusions = policy.get("exclusions", [])
    gov.require(isinstance(exclusions, list), "invalid scope exclusions")
    for row in exclusions:
        gov.require(isinstance(row, dict) and row.keys() == {"side", "file", "sha256", "evidence", "approved"}
                    and row["approved"] is True and row["side"] in ("source", "target"),
                    "unapproved scope exclusion")
        case_quality.evidence_text(row["evidence"], "scope exclusion evidence")
        side, name = row["side"], row["file"]
        pending = result[side]["unselected"]
        gov.require(name in pending, "unknown, selected or duplicate scope exclusion")
        path = gov.local(base / cfg[side]["root"], name)
        gov.require(path.is_file() and gov.sha(path) == row["sha256"], "stale scope exclusion")
        gov.require(pinned.setdefault(str(path), row["sha256"]) == row["sha256"], "scope exclusion changed")
        pending.remove(name)
        result["exclusions"].append(row)
    return result


def boundary(audit):
    """Only in-scope files and approvals are frozen, not generated or unrelated names."""
    if not audit:
        return {}
    return dict(mode=audit["mode"], directories=audit["directories"], exclusions=audit["exclusions"],
                **{side: audit[side]["unselected"] for side in ("source", "target")})


def verify(cfg, base, project, *, writes=()):
    frozen = project.get("scopeAudit")
    if not frozen:
        return
    # Slices write into the original target. Only approved new outputs are additions.
    current = reconcile(cfg, base, project["sources"], project["target"]["files"], {})
    permitted = set(writes) - set(frozen["target"]["unselected"])
    current["target"]["unselected"] = sorted(set(current["target"]["unselected"]) - permitted)
    gov.require(gov.same(boundary(current), boundary(frozen)), "project inventory changed, replan")


def delta(cfg, base, project, proof, *, writes=()):
    """Compare live originals to the frozen boundary. Never follow a newly added link."""
    audit = project.get("scopeAudit")
    if not audit or not proof:
        return {}
    changes = {}
    for side, selected in (("source", project["sources"]), ("target", project["target"]["files"])):
        root = base / cfg[side]["root"]
        ignored = set(writes) if side == "target" else set()
        pending = set(audit[side]["unselected"])
        excluded = {r["file"] for r in audit["exclusions"] if r["side"] == side}
        current = _inventory(root, selected, audit["mode"], audit["directories"].get(side))
        extra = set(current["unselected"]) - excluded - ignored
        added, modified, removed = {}, {}, []
        for name in sorted((set(selected) - ignored) | pending | extra):
            path = gov.local(root, name)
            if not path.is_file():
                removed.append(name)
                continue
            stamp = gov.sha(path)
            if name not in selected:
                added[name] = stamp
            elif selected[name] != stamp:
                modified[name] = stamp
        changes[side] = dict(added=added, modified=modified, removed=removed)
    if not any(any(row.values()) for row in changes.values()):
        return {}
    slices = project["slices"]
    source = changes["source"]
    touched = set(source["modified"]) | set(source["removed"])
    impacted = {s["id"] for s in slices if touched.intersection(s["files"])}
    mapped = {name for group in slices for name in group["files"]}
    if source["added"] or touched - mapped or any(changes["target"].values()) or not impacted:
        impacted = {s["id"] for s in slices}
    for group in slices:  # dependency order from source_plan.graph
        if impacted.intersection(group["dependsOn"]):
            impacted.add(group["id"])
    return dict(changes, approvalSha256=gov.digest([proof, changes]), sliceIds=sorted(impacted),
                caseIds=sorted(c for s in slices if s["id"] in impacted for c in s["caseIds"]),
                actions=["REANALYZE", "REPLAN", "RETEST", "REAUDIT"])


def changed_since_freeze(scope):
    """Pending files already known at freeze are reviewed separately from live drift."""
    delta = scope.get("scopeDelta")
    if not delta:
        return False
    for side in ("source", "target"):
        changes = delta[side]
        pending = scope["scopeAudit"][side]["unselected"]
        if changes["removed"] or changes["modified"] or changes["added"].keys() - set(pending):
            return True
    return False


def approve(report, approval, prior, project):
    delta = report["scope"].get("scopeDelta", {})
    gov.require(approval and approval == delta.get("approvalSha256"), "missing or stale scope approval")
    for side, original, proposed in (("source", prior["sources"], project["sources"]),
                                     ("target", prior["target"]["files"], project["target"]["files"])):
        expected = original.copy()
        for name in delta[side]["removed"]:
            expected.pop(name, None)
        expected.update(delta[side]["added"])
        expected.update(delta[side]["modified"])
        gov.require(gov.same(expected, proposed) and not project["scopeAudit"][side]["unselected"],
                    "incomplete or changed approved scope: " + side)
    before, after = boundary(prior["scopeAudit"]), boundary(project["scopeAudit"])
    gov.require(all(gov.same(before[k], after[k]) for k in ("mode", "directories", "exclusions")),
                "scope policy changed")
    return delta
