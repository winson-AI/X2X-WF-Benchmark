"""在同一次验证中，分端核对同一交付组的实测构建与审计产物。"""
from collections import defaultdict
import os
from pathlib import Path
import shutil
import tempfile

import governance as gov


def archive_build(root, product):
    """Store build bytes once per artifact root. Never link the writable input."""
    product = Path(product)
    gov.require(product.is_file() and not product.is_symlink() and product.stat().st_size,
                "expected non-empty regular build file")
    stamp = gov.sha(product)
    ref = dict(path="build-artifacts/" + stamp, sha256=stamp)
    dest = gov.local(root, ref["path"])
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            copied = Path(tmp) / "copy"
            shutil.copyfile(product, copied)
            gov.require(gov.sha(copied) == stamp, "build changed during copy")
            try:
                os.link(copied, dest)  # Atomic publish without overwriting another writer.
            except FileExistsError:
                pass
    gov.artifact(root, ref)
    return ref


class BuildArtifacts:
    """Deduplicate reads of a shared build within ONE verification command.

    Resolve every reference, including repeated ones. Never cache observations,
    negative results or a digest across commands. Rehash shared inputs on exit.
    """
    def __init__(self, root):
        self.root = root
        self._checked = {}
        self._shared = set()

    @staticmethod
    def _identity(path):
        st = path.stat()
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    def check(self, ref):
        gov.require(isinstance(ref, dict), "missing artifact reference")
        path = gov.local(self.root, ref.get("path"))
        gov.require(path.is_file(), "invalid raw evidence: " + ref["path"])
        stamp = self._identity(path)
        if path not in self._checked:
            gov.artifact(self.root, ref)
            gov.require(stamp == self._identity(path), "build changed during verification")
            self._checked[path] = (stamp, ref["sha256"])
        else:
            self._shared.add(path)
            gov.require(self._checked[path] == (stamp, ref.get("sha256")),
                        "invalid raw evidence: " + ref["path"])

    def finish(self):
        for path in sorted(self._shared):
            stamp, digest = self._checked[path]
            gov.artifact(self.root, dict(path=path.relative_to(self.root.resolve()).as_posix(), sha256=digest))
            gov.require(stamp == self._identity(path), "build changed during verification")


def validate(spec):
    if "buildGroups" not in spec:
        return
    groups = spec["buildGroups"]
    gov.require(isinstance(groups, dict) and groups and groups.keys() <= {"source", "target"},
                "buildGroups must name source or target")
    for value in groups.values():
        gov.require(gov.text(value, "build group").strip() == value, "invalid build group")
    gov.require("input" in spec, "build groups require frozen input")


def manifest(root, refs, groups):
    """Read the files listed by a build hook or independent auditor."""
    gov.require(isinstance(refs, dict) and set(refs) == set(groups),
                "expected build groups: " + ", ".join(sorted(groups)))
    return {group: dict(path=str(gov.artifact(root, ref)), sha256=ref["sha256"])
            for group, ref in refs.items()}


def confirm(response, expected, stage):
    if "builds" in response:
        gov.require(gov.same(response["builds"], expected), stage + " builds differ from measured builds")


def verify_binding(spec, row, context, run_id, *, inline=False):
    stamp = context["buildSha256"]
    gov.require(row.get("buildSha256", stamp) == stamp, "conflicting observed build: " + spec["id"])
    # Field and behavior receipts already carry the execution binding.
    if "buildContext" in row or (inline and "behaviorEvidence" not in spec and "fieldChecks" not in spec):
        gov.require(gov.same(row.get("buildContext"), dict(context, runId=run_id)),
                    "stale observed build: " + spec["id"])
    return dict(group=spec["buildGroups"][context["side"]], sha256=stamp)


def reconcile(report):
    """Preserve per-path measurements, even for a group that needs recollection."""
    grouped = defaultdict(dict)
    for pid, entry in report.items():
        for side, ref in entry.get("builds", {}).items():
            grouped[side, ref["group"]][pid] = ref["sha256"]
    stamps, conflicts = {}, []
    for (side, group), paths in grouped.items():
        hashes = set(paths.values())
        if len(hashes) == 1:
            stamps.setdefault(side, {})[group] = hashes.pop()
            continue
        conflict = dict(side=side, group=group)
        conflicts.append(dict(conflict, paths=sorted(paths)))
        for pid in paths:
            entry = report[pid]
            entry["route"] = "TEST"
            entry.setdefault("buildConflicts", []).append(conflict)
    return stamps, conflicts


def check_audit(root, measured, audit):
    if not measured:
        return
    refs = audit.get("builds")
    gov.require(isinstance(refs, dict) and refs.keys() == measured.keys(),
                "missing audited builds for measured endpoints")
    for side, expected in measured.items():
        actual = manifest(root, refs[side], expected)
        for group, stamp in expected.items():
            gov.require(actual[group]["sha256"] == stamp, f"audited build differs: {side}/{group}")
