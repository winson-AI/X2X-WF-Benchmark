#!/usr/bin/env python3
"""RN 与 RNOH 显式依赖计划的只读检查工具。读取本地 JSON，探测指定的 Node 程序，按配置查询公开仓库元数据，不求解依赖、不安装包或读取 npm 凭证。"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


STAGES = ("install", "bundle", "hvigor")
PACKAGE = re.compile(r"^(?:@[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9][A-Za-z0-9._-]*$")
EXACT = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$")
MAX_METADATA_BYTES = 8 * 1024 * 1024


def exact_version(value):
    match = EXACT.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return False
    for suffix in (match.group(4), match.group(5)):
        if suffix is not None and any(not part for part in suffix.split(".")):
            return False
    return not match.group(4) or all(not p.isdigit() or p == "0" or not p.startswith("0") for p in match.group(4).split("."))


def read_json(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def clean_env():
    env = os.environ.copy()
    # Do not let ambient preload options change the probe or print credentials.
    for name in ("NODE_OPTIONS", "NODE_PATH"):
        env.pop(name, None)
    return env


def probe_node(value):
    if not isinstance(value, str) or not Path(value).is_absolute():
        return {"status": "needs_review", "reason": "absolute_node_path_required"}
    path = Path(value)
    result = {"invoked_path": str(path), "resolved_path": str(path.resolve())}
    try:
        proc = subprocess.run([str(path), "-e", "process.stdout.write(JSON.stringify({version:process.versions.node,execPath:process.execPath}))"],
                              capture_output=True, text=True, timeout=10, env=clean_env())
        data = json.loads(proc.stdout) if proc.returncode == 0 else {}
        if not exact_version(data.get("version")) or not isinstance(data.get("execPath"), str):
            raise ValueError("Invalid probe output")
        result.update(status="probed", version=data["version"], process_exec_path=data["execPath"])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        result.update(status="needs_review", reason="node_probe_failed")
    return result


class RangeChecker:
    """Use installed semver if available, otherwise a deliberately small subset."""
    def __init__(self, project, nodes):
        self.cache = {}
        self.module = project / "node_modules" / "semver"
        self.node = next((n["invoked_path"] for n in nodes.values() if n.get("status") == "probed"), None)
        self.info = {"implementation": "conservative_numeric_subset"}
        try:
            meta = read_json(self.module / "package.json")
            if meta.get("name") == "semver" and exact_version(meta.get("version")) and self.node:
                self.info = {"implementation": "project_semver", "module_path": str(self.module.resolve()),
                             "module_version": meta["version"], "node_path": self.node}
        except (OSError, ValueError):
            pass

    def check(self, version, constraint):
        if not exact_version(version) or not isinstance(constraint, str):
            return {"result": "unknown", "reason": "invalid_version_or_range"}
        key = (version, constraint)
        if key in self.cache:
            return self.cache[key]
        if self.info["implementation"] == "project_semver":
            program = "const s=require(process.argv[1]);const v=process.argv[2],r=process.argv[3];process.stdout.write(JSON.stringify({result:s.valid(v)&&s.validRange(r)!==null?(s.satisfies(v,r)?'satisfied':'conflict'):'unknown'}));"
            try:
                proc = subprocess.run([self.node, "-e", program, str(self.module.resolve()), version, constraint],
                                      capture_output=True, text=True, timeout=10, env=clean_env())
                data = json.loads(proc.stdout) if proc.returncode == 0 else {}
                if data.get("result") not in {"satisfied", "conflict", "unknown"}:
                    raise ValueError("Invalid semver result")
                result = {"result": data["result"], "evaluator": "project_semver"}
            except (OSError, ValueError, subprocess.TimeoutExpired):
                result = {"result": "unknown", "reason": "installed_semver_execution_failed"}
        else:
            result = self.numeric_subset(version, constraint)
        self.cache[key] = result
        return result

    @staticmethod
    def numeric_subset(version, constraint):
        # No rough approximation of ^/~, OR, prereleases, wildcards, or hyphens.
        if not re.fullmatch(r"\d+\.\d+\.\d+", version):
            return {"result": "unknown", "reason": "prerelease_or_build_requires_semver"}
        actual = tuple(map(int, version.split(".")))
        expression = constraint.strip()
        if expression == "*":
            return {"result": "satisfied", "evaluator": "conservative_numeric_subset"}
        if not expression:
            return {"result": "unknown", "reason": "empty_range_requires_semver"}
        matches = list(re.finditer(r"(>=|<=|>|<|=)?\s*(\d+(?:\.\d+){0,2})", expression))
        if any(not expression[a.end():b.start()].isspace() for a, b in zip(matches, matches[1:])):
            return {"result": "unknown", "reason": "range_syntax_requires_semver"}
        pieces = [(match.group(1) or "", match.group(2)) for match in matches]
        reconstructed = " ".join((op or "") + number for op, number in pieces)
        if re.sub(r"\s+", "", reconstructed) != re.sub(r"\s+", "", expression):
            return {"result": "unknown", "reason": "range_syntax_requires_semver"}
        checks = []
        for operator, number in pieces:
            components = number.split(".")
            if any(len(n) > 1 and n.startswith("0") for n in components):
                return {"result": "unknown", "reason": "invalid_numeric_range"}
            if len(components) != 3 and operator not in {">=", "<"}:
                return {"result": "unknown", "reason": "partial_range_requires_semver"}
            wanted = tuple(map(int, components + ["0"] * (3 - len(components))))
            checks.append({">=": actual >= wanted, "<": actual < wanted, ">": actual > wanted,
                           "<=": actual <= wanted, "=": actual == wanted, "": actual == wanted}[operator])
        return {"result": "satisfied" if checks and all(checks) else "conflict", "evaluator": "conservative_numeric_subset"}


class Metadata:
    def __init__(self, snapshot_path, registry):
        self.snapshot = read_json(snapshot_path) if snapshot_path else {}
        self.registry = registry.rstrip("/") if registry else None
        self.cache = {}
        self.provenance = {"snapshot_sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest() if snapshot_path else None}
        if registry:
            parts = urlsplit(registry)
            if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError("Registry must be HTTPS without embedded credentials, query, or fragment")
            self.provenance["registry_origin"] = parts.scheme + "://" + parts.netloc

    def get(self, package, version):
        key = (package, version)
        if key in self.cache:
            return self.cache[key]
        record = self.snapshot.get("packages", {}).get(package, {})
        versions = record.get("versions", {}) if isinstance(record, dict) else {}
        if version in versions:
            result = self.validate(versions[version], package, version, "snapshot")
        elif isinstance(record, dict) and record.get("complete") is True:
            result = {"status": "not_found", "source": "complete_snapshot"}
        elif not self.registry:
            result = {"status": "needs_review", "reason": "metadata_missing_or_snapshot_incomplete"}
        else:
            result = self.fetch(package, version)
        self.cache[key] = result
        return result

    @staticmethod
    def validate(data, package, version, source):
        if not isinstance(data, dict) or data.get("name") != package or data.get("version") != version:
            return {"status": "needs_review", "source": source, "reason": "metadata_identity_mismatch"}
        return {"status": "found", "source": source, "metadata": data}

    def fetch(self, package, version):
        url = self.registry + "/" + quote(package, safe="") + "/" + quote(version, safe="")
        try:
            request = Request(url, headers={"Accept": "application/json", "User-Agent": "rnoh-version-preflight/1"})
            with urlopen(request, timeout=15) as response:
                payload = response.read(MAX_METADATA_BYTES + 1)
            if len(payload) > MAX_METADATA_BYTES:
                return {"status": "needs_review", "reason": "metadata_response_too_large"}
            return self.validate(json.loads(payload), package, version, "registry_get")
        except HTTPError as exc:
            return {"status": "not_found", "source": "registry_404"} if exc.code == 404 else {
                "status": "needs_review", "reason": "registry_http_error", "http_status": exc.code}
        except (OSError, URLError, ValueError):
            return {"status": "needs_review", "reason": "registry_unavailable_or_invalid_json"}


def normalize_entry(entry, kind, index):
    result = {"kind": kind, "index": index, "status": "needs_review"}
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not PACKAGE.fullmatch(entry["name"]):
        return dict(result, reason="invalid_package_name")
    name, target, version = entry["name"], entry.get("target", entry["name"]), entry.get("version")
    result["name"] = name
    if isinstance(version, str) and version.startswith("npm:"):
        body = version[4:]
        split = body.rfind("@")
        if split <= 0:
            return dict(result, reason="alias_requires_explicit_target_and_exact_version")
        alias_target, version = body[:split], body[split + 1:]
        if "target" in entry and target != alias_target:
            return dict(result, reason="alias_target_disagrees_with_target_field")
        target = alias_target
    if not isinstance(target, str) or not PACKAGE.fullmatch(target):
        return dict(result, reason="invalid_target_package_name")
    result["target"] = target
    if not exact_version(version):
        # Do not echo arbitrary git/URL specs, which can contain credentials.
        return dict(result, status="conflict", reason="requested_version_is_not_exact")
    stages = entry.get("stages", ["install", "bundle"])
    if not isinstance(stages, list) or not stages or any(s not in STAGES for s in stages):
        return dict(result, reason="stages_must_be_nonempty_subset_of_install_bundle_hvigor")
    result.update(version=version, stages=list(dict.fromkeys(stages)), status="planned")
    return result


def existing_peer(project, name, manifest):
    declared = any(name in manifest.get(section, {}) for section in ("dependencies", "devDependencies", "optionalDependencies"))
    try:
        installed = read_json(project / "node_modules" / name / "package.json")
        version = installed.get("version")
        if exact_version(version):
            return {"declared_in_project": declared, "installed_version": version}
    except (OSError, ValueError):
        pass
    return {"declared_in_project": declared}


def run_preflight(project, spec, metadata):
    manifest = read_json(project / "package.json")
    node_spec = spec.get("nodes", {})
    if not isinstance(node_spec, dict):
        raise ValueError("nodes must be an object")
    nodes = {stage: probe_node(node_spec.get(stage)) for stage in STAGES}
    checker = RangeChecker(project, nodes)
    packages = []
    for key in ("packages", "critical_transitives"):
        entries = spec.get(key, [])
        if not isinstance(entries, list):
            raise ValueError("packages and critical_transitives must be arrays")
        packages.extend(normalize_entry(entry, key, i) for i, entry in enumerate(entries))
    if not spec.get("packages"):
        raise ValueError("packages must contain at least one explicit target")
    providers = {}
    for entry in packages:
        if entry["kind"] == "packages" and entry["status"] == "planned":
            providers.setdefault(entry["name"], []).append(entry)
    findings, engines, peers = [], [], []
    for stage, node in nodes.items():
        if node["status"] != "probed":
            findings.append({"severity": "needs_review", "code": "node_not_probed", "stage": stage})
    for name, entries in providers.items():
        if len(entries) > 1:
            findings.append({"severity": "needs_review", "code": "duplicate_planned_install_name", "package": name})

    def engine_check(owner, requirement, stages):
        for stage in stages:
            node = nodes[stage]
            result = checker.check(node.get("version"), requirement) if node["status"] == "probed" else {"result": "unknown", "reason": "node_not_probed"}
            evidence = "/engine_checks/" + str(len(engines))
            engines.append({"package": owner, "engine": "node", "stage": stage,
                            "required": requirement, "actual": node.get("version"), **result})
            if result["result"] != "satisfied":
                findings.append({"severity": "conflict" if result["result"] == "conflict" else "needs_review",
                                 "code": "node_engine_requirement", "package": owner, "stage": stage, "evidence": evidence})

    project_engines = manifest.get("engines", {})
    if isinstance(project_engines, dict) and "node" in project_engines:
        engine_check("<project>", project_engines["node"], ["install", "bundle"])
    for package_index, entry in enumerate(packages):
        if entry["status"] != "planned":
            findings.append({"severity": entry["status"], "code": entry["reason"], "entry_kind": entry["kind"], "entry_index": entry["index"],
                             "evidence": "/packages/" + str(package_index)})
            continue
        found = metadata.get(entry["target"], entry["version"])
        entry["publication"] = {key: value for key, value in found.items() if key != "metadata"}
        entry["status"] = "checked" if found["status"] == "found" else "conflict" if found["status"] == "not_found" else "needs_review"
        if found["status"] != "found":
            findings.append({"severity": entry["status"], "code": "exact_release_not_found" if found["status"] == "not_found" else "release_metadata_unverified",
                             "package": entry["name"], "target": entry["target"], "version": entry["version"],
                             "evidence": "/packages/" + str(package_index) + "/publication"})
            continue
        data = found["metadata"]
        constraints = data.get("engines", {})
        if not isinstance(constraints, dict):
            findings.append({"severity": "needs_review", "code": "invalid_engines_metadata", "package": entry["name"]})
            constraints = {}
        if "node" in constraints:
            engine_check(entry["name"], constraints["node"], entry["stages"])
        for engine, requirement in constraints.items():
            if engine != "node":
                findings.append({"severity": "needs_review", "code": "unprobed_engine_requirement", "package": entry["name"], "engine": engine, "required": requirement})
        requirements = data.get("peerDependencies", {})
        optional_meta = data.get("peerDependenciesMeta", {})
        if not isinstance(requirements, dict) or not isinstance(optional_meta, dict):
            findings.append({"severity": "needs_review", "code": "invalid_peer_metadata", "package": entry["name"]})
            continue
        for name, requirement in sorted(requirements.items()):
            if not PACKAGE.fullmatch(name):
                findings.append({"severity": "needs_review", "code": "invalid_peer_name", "package": entry["name"]})
                continue
            peer_meta = optional_meta.get(name, {})
            optional = isinstance(peer_meta, dict) and peer_meta.get("optional") is True
            row = {"package": entry["name"], "peer": name, "required": requirement, "optional": optional}
            candidates = providers.get(name, [])
            if len(candidates) == 1:
                peer = candidates[0]
                result = checker.check(peer["version"], requirement)
                row.update(provider="explicit_plan", provider_target=peer["target"], provider_version=peer["version"], **result)
            else:
                observed = existing_peer(project, name, manifest)
                row.update(provider="not_uniquely_planned", observed_current=observed)
                if optional and not candidates and not observed.get("declared_in_project") and not observed.get("installed_version"):
                    row["result"] = "optional_absent"
                else:
                    row["result"] = "unknown"
                    if observed.get("installed_version"):
                        row["observed_current_check"] = checker.check(observed["installed_version"], requirement)
            evidence = "/peer_checks/" + str(len(peers))
            peers.append(row)
            if row["result"] not in {"satisfied", "optional_absent"}:
                findings.append({"severity": "conflict" if row["result"] == "conflict" else "needs_review",
                                 "code": "peer_requirement", "package": entry["name"], "peer": name, "evidence": evidence})
    overall = "conflict" if any(f["severity"] == "conflict" for f in findings) else "needs_review" if findings else "pass_checked_subset"
    status = {"conflict": "failed", "needs_review": "needs_review", "pass_checked_subset": "passed"}[overall]
    for finding in findings:
        finding["classification"] = finding["severity"]
        finding["severity"] = "error" if finding["severity"] == "conflict" else "review"
    return {"artifact_kind": "dependency_preflight", "project": str(project), "status": status, "overall": overall, "nodes": nodes,
            "semver_evaluator": checker.info, "metadata_provenance": metadata.provenance,
            "packages": packages, "engine_checks": engines, "peer_checks": peers, "findings": findings,
            "limitations": [
                "Checks only the explicit package plan and supplied critical transitives; not a lockfile generator or complete dependency/peer solver.",
                "Peer checks assume explicitly planned packages are available at the top level. Nested peer contexts, overrides, patches, platform conditions and optional install resolution are not solved.",
                "An npm alias is checked against its actual target release; satisfying a version range does not establish API equivalence with the original package.",
                "Node entries probe specified binaries. Build/install commands must actually use these executables; this is not a trace of a build already run.",
                "Package Node engines apply only to entry.stages (default install/bundle). Supply Hvigor/plugin engine requirements with stages:[hvigor]; an absent engines field is not a compatibility guarantee.",
                "Publication existence is metadata evidence, not a tarball fetch, integrity check, native ABI check, API verification or successful build.",
                "No npmrc, authentication token, registry credential, package script, or install command is read/executed. Private registries needing authentication require a sanitized offline snapshot.",
            ]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--metadata", type=Path, help="Offline snapshot JSON; partial snapshots do not prove absence")
    parser.add_argument("--registry", help="Explicit HTTPS public registry; no implicit network access")
    args = parser.parse_args()
    try:
        project = args.project.expanduser().resolve(strict=True)
        output = args.output.expanduser().resolve()
        if output.exists() or output.suffix.lower() != ".json":
            raise ValueError("Output must be a new .json report")
        if output.name in {"package.json", "package-lock.json", "app.json", "tsconfig.json"}:
            raise ValueError("Output must not use an application configuration filename")
        spec = read_json(args.spec.expanduser().resolve(strict=True))
        metadata = Metadata(args.metadata.expanduser().resolve(strict=True) if args.metadata else None, args.registry)
        report = run_preflight(project, spec, metadata)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        print(json.dumps({"report": str(output), "status": report["status"], "overall": report["overall"], "findings": len(report["findings"])}, ensure_ascii=False))
        return {"passed": 0, "failed": 1, "needs_review": 2}[report["status"]]
    except (OSError, ValueError, TypeError, AttributeError):
        # Never print raw exceptions/inputs: registry URLs and malformed specs can carry credentials.
        print("preflight_versions: invalid/unreadable input or output; use a new JSON output, valid spec, and credential-free HTTPS registry", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
