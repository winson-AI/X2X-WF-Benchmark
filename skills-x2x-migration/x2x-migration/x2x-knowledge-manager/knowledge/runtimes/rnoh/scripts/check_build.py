#!/usr/bin/env python3
"""RN 与 RNOH 构建证据的只读检查工具，不执行构建或解包 HAP。"""

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath

EXACT_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$")
SDK_VERSION = re.compile(r"^\d+(?:\.\d+){1,3}$")
ELF_MACHINES = {"arm64-v8a": 183, "armeabi-v7a": 40, "x86_64": 62, "x86": 3}
CHUNK = 1024 * 1024


def exact_package_version(value):
    match = EXACT_VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return False
    for suffix in (match.group(4), match.group(5)):
        if suffix is not None and any(not part for part in suffix.split(".")):
            return False
    return not match.group(4) or all(not p.isdigit() or p == "0" or not p.startswith("0")
                                   for p in match.group(4).split("."))
MAX_ZIP_BYTES = 2 * 1024 * 1024 * 1024
MAX_ZIP_ENTRIES = 10000


def sha_stream(stream):
    digest = hashlib.sha256()
    while True:
        data = stream.read(CHUNK)
        if not data:
            return digest.hexdigest()
        digest.update(data)


def sha_file(path):
    with path.open("rb") as stream:
        return sha_stream(stream)


class Checker:
    def __init__(self, spec, spec_path):
        self.spec = spec
        self.base = spec_path.parent
        self.findings = []
        self.inputs = {spec_path.resolve()}
        self.result = {
            "artifact_kind": "build_result", "status": "needs_review", "findings": self.findings,
            "runtime_validation": "not_run", "commands": [], "artifact": {}, "content_checks": [],
            "evidence_limit": "Checks supplied records and bytes, not command authenticity, business correctness or signing authenticity.",
        }

    def issue(self, code, severity, **evidence):
        self.findings.append({"code": code, "severity": severity, "evidence": evidence})

    def path(self, value, field):
        if not isinstance(value, str) or not value.strip():
            self.issue("missing_path", "review", field=field)
            return None
        p = Path(value).expanduser()
        p = (p if p.is_absolute() else self.base / p).resolve()
        self.inputs.add(p)
        return p

    def timestamp(self, value, field):
        try:
            timestamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                raise ValueError("Timezone required")
            return timestamp.timestamp()
        except (AttributeError, TypeError, ValueError):
            self.issue("invalid_timestamp", "review", field=field, value=value)
            return None

    def file(self, value, field, missing_severity="failed"):
        p = self.path(value, field)
        if p and (not p.is_file() or p.stat().st_size == 0):
            self.issue("missing_or_empty_file", missing_severity, field=field, path=str(p))
            return None
        return p

    def obj(self, value, field):
        if not isinstance(value, dict):
            self.issue("missing_object", "review", field=field)
            return {}
        return value

    def array(self, value, field, nonempty=False):
        if not isinstance(value, list) or (nonempty and not value):
            self.issue("missing_array", "review", field=field)
            return []
        return value

    def run(self):
        s = self.spec
        if s.get("artifact_kind") != "build_spec":
            self.issue("unsupported_schema", "review", value=s.get("artifact_kind"))
        for field in ("versions", "sdk", "abi", "changes", "unresolved_gaps", "app", "source_snapshot"):
            self.result[field] = s.get(field)
        versions = self.obj(s.get("versions"), "versions")
        for name in ("react", "react_native", "rnoh", "harmony_cli", "har", "hvigor_plugin"):
            value = versions.get(name)
            if not exact_package_version(value):
                self.issue("version_not_exact", "review", field="versions." + name, value=value)
        sdk = self.obj(s.get("sdk"), "sdk")
        if not isinstance(sdk.get("version"), str) or not SDK_VERSION.fullmatch(sdk["version"]):
            self.issue("sdk_evidence_missing", "review", field="sdk.version")
        if type(sdk.get("api_level")) is not int or sdk["api_level"] < 1:
            self.issue("sdk_evidence_missing", "review", field="sdk.api_level")
        for field in ("changes", "unresolved_gaps"):
            self.array(s.get(field), field)
        abis = self.array(s.get("abi"), "abi", True)
        if any(not isinstance(a, str) or not a for a in abis):
            self.issue("invalid_abi", "review", value=abis)
            abis = [a for a in abis if isinstance(a, str) and a]
        project = self.path(s.get("project"), "project")
        if project and not project.is_dir():
            self.issue("project_missing", "failed", path=str(project))
        self.result["project"] = str(project) if project else None
        app = self.obj(s.get("app"), "app")
        if not isinstance(app.get("app_key"), str) or not app.get("app_key"):
            self.issue("app_key_missing", "review")
        business = self.file(app.get("business_entry"), "app.business_entry")
        window = self.obj(s.get("build_window"), "build_window")
        start = self.timestamp(window.get("started_at"), "build_window.started_at")
        end = self.timestamp(window.get("finished_at"), "build_window.finished_at")
        self.result["build_window"] = window
        if start is not None and end is not None and start > end:
            self.issue("invalid_build_window", "failed", start=start, end=end)
        snapshot = self.obj(s.get("source_snapshot"), "source_snapshot")
        captured = self.timestamp(snapshot.get("captured_at"), "source_snapshot.captured_at")
        if captured is not None and start is not None and captured > start:
            self.issue("snapshot_after_build_start", "review", captured=captured, started=start)
        tracked = set()
        for index, item in enumerate(self.array(snapshot.get("files"), "source_snapshot.files", True)):
            item = self.obj(item, f"source_snapshot.files[{index}]")
            path = self.file(item.get("path"), f"source_snapshot.files[{index}].path")
            expected = item.get("sha256")
            if not isinstance(expected, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
                self.issue("snapshot_hash_missing", "review", path=item.get("path"))
            elif path:
                actual = sha_file(path)
                if actual != expected.lower():
                    self.issue("source_changed", "failed", path=str(path), expected=expected, actual=actual)
            if path:
                tracked.add(path)
        if business and business not in tracked:
            self.issue("business_entry_not_in_snapshot", "review", path=str(business))
        stages = set()
        for index, item in enumerate(self.array(s.get("commands"), "commands", True)):
            item = self.obj(item, f"commands[{index}]")
            stage = item.get("stage")
            if stage in ("bundle", "hap"):
                stages.add(stage)
            else:
                self.issue("unknown_command_stage", "review", value=stage)
            if not isinstance(item.get("command"), str) or not item.get("command"):
                self.issue("command_text_missing", "review", stage=stage)
            if item.get("completion_scope") != "full_command":
                self.issue("full_command_completion_unconfirmed", "review", stage=stage)
            code = item.get("exit_code")
            if type(code) is not int:
                self.issue("exit_code_missing", "review", stage=stage)
            elif code != 0:
                self.issue("command_failed", "failed", stage=stage, exit_code=code)
            cwd = self.path(item.get("cwd"), f"commands[{index}].cwd")
            if cwd and not cwd.is_dir():
                self.issue("command_cwd_missing", "failed", stage=stage, path=str(cwd))
            log = self.file(item.get("log"), f"commands[{index}].log", "review")
            recorded = dict(item)
            if log:
                recorded.update(log=str(log), log_sha256=sha_file(log))
            command_start = self.timestamp(item.get("started_at"), f"commands[{index}].started_at")
            command_end = self.timestamp(item.get("finished_at"), f"commands[{index}].finished_at")
            if command_start is not None and command_end is not None:
                if command_end < command_start or (start is not None and command_start < start) or (end is not None and command_end > end):
                    self.issue("command_outside_window", "failed", stage=stage)
            self.result["commands"].append(recorded)
        for missing in {"bundle", "hap"} - stages:
            self.issue("build_stage_missing", "review", stage=missing)
        artifact = self.obj(s.get("artifact"), "artifact")
        hap = self.file(artifact.get("path"), "artifact.path")
        signing = artifact.get("signing", "unknown")
        if signing not in ("signed", "unsigned"):
            self.issue("signing_unspecified", "review", value=signing)
        self.result["artifact"] = {"path": str(hap) if hap else artifact.get("path"),
                                   "signing": signing, "signing_verified": False}
        if hap:
            stat = hap.stat()
            self.result["artifact"].update(sha256=sha_file(hap), size=stat.st_size, mtime=stat.st_mtime)
            if start is not None and end is not None and not start <= stat.st_mtime <= end:
                self.issue("artifact_outside_build_window", "failed", mtime=stat.st_mtime, start=start, end=end)
            try:
                with zipfile.ZipFile(hap) as z:
                    self.check_archive(z, s, abis, start, end)
            except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as exc:
                self.issue("invalid_or_unreadable_hap", "failed", error=str(exc))
        return self.finish()

    def check_archive(self, z, spec, abis, start, end):
        infos = z.infolist()
        if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
            self.issue("zip_inspection_limit", "review", entries=len(infos),
                       uncompressed_bytes=sum(i.file_size for i in infos), limit_bytes=MAX_ZIP_BYTES)
            return
        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            self.issue("duplicate_zip_entries", "failed")
        for name in names:
            p = PurePosixPath(name)
            if p.is_absolute() or ".." in p.parts or "\\" in name:
                self.issue("unsafe_zip_entry", "failed", entry=name)
        # Stream only; do not extract even an archive containing traversal entries.
        try:
            bad = z.testzip()
            if bad:
                self.issue("zip_crc_failed", "failed", entry=bad)
        except (RuntimeError, zipfile.BadZipFile) as exc:
            self.issue("zip_crc_failed", "failed", error=str(exc))
        bundle = self.obj(spec.get("bundle"), "bundle")
        self.check_member(z, bundle, "bundle", start, end)
        for index, item in enumerate(self.array(spec.get("resources"), "resources")):
            self.check_member(z, self.obj(item, f"resources[{index}]"), f"resources[{index}]")
        covered = set()
        for index, item in enumerate(self.array(spec.get("native_libraries"), "native_libraries", True)):
            item = self.obj(item, f"native_libraries[{index}]")
            abi, entry = item.get("abi"), item.get("entry")
            if not isinstance(abi, str) or abi not in abis:
                self.issue("native_abi_not_declared", "review", abi=abi, entry=entry)
                continue
            covered.add(abi)
            if not isinstance(entry, str) or not entry:
                self.issue("native_entry_missing", "review", abi=abi)
                continue
            try:
                with z.open(entry) as stream:
                    header = stream.read(20)
                if len(header) < 20 or header[:4] != b"\x7fELF" or header[5] not in (1, 2):
                    self.issue("not_elf", "failed", entry=entry)
                else:
                    machine = int.from_bytes(header[18:20], "little" if header[5] == 1 else "big")
                    self.result["content_checks"].append({"kind": "native_library", "entry": entry,
                                                          "abi": abi, "elf_machine": machine, "elf_class": header[4]})
                    expected = ELF_MACHINES.get(abi)
                    if expected is None:
                        self.issue("elf_abi_not_supported_by_checker", "review", abi=abi)
                    elif machine != expected or header[4] != (2 if abi in ("arm64-v8a", "x86_64") else 1):
                        self.issue("elf_abi_mismatch", "failed", entry=entry, abi=abi, machine=machine)
            except KeyError:
                self.issue("native_library_missing", "failed", abi=abi, entry=entry)
        for abi in set(abis) - covered:
            self.issue("native_requirements_missing", "review", abi=abi)

    def check_member(self, z, item, field, start=None, end=None):
        source = self.file(item.get("source"), field + ".source", "review")
        entry = item.get("entry")
        if not isinstance(entry, str) or not entry:
            self.issue("archive_entry_unspecified", "review", field=field)
            return
        try:
            with z.open(entry) as stream:
                actual = sha_stream(stream)
            checked = {"kind": field, "entry": entry, "archive_sha256": actual,
                       "source": str(source) if source else item.get("source")}
            self.result["content_checks"].append(checked)
            if source:
                expected = sha_file(source)
                checked["source_sha256"] = expected
                if actual != expected:
                    self.issue("archive_content_mismatch", "failed", field=field, entry=entry,
                               source=str(source), expected=expected, actual=actual)
                if start is not None and end is not None and not start <= source.stat().st_mtime <= end:
                    self.issue("bundle_reuse_needs_provenance", "review", source=str(source),
                               mtime=source.stat().st_mtime, start=start, end=end)
        except KeyError:
            self.issue("archive_entry_missing", "failed", field=field, entry=entry)

    def finish(self):
        severities = {f["severity"] for f in self.findings}
        status = "failed" if "failed" in severities else "needs_review" if "review" in severities else "passed"
        self.result["status"] = status
        return self.result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New JSON file; never overwrite inputs or reports")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new file")
    try:
        spec = json.loads(args.spec.read_text(encoding="utf-8"))
        if not isinstance(spec, dict):
            raise ValueError("Spec must be an object")
        checker = Checker(spec, args.spec.resolve())
        try:
            result = checker.run()
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            checker.issue("evidence_unreadable", "review", error=str(exc))
            result = checker.finish()
        if args.output.resolve() in checker.inputs:
            parser.error("--output may not be an evidence input")
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except (OSError, ValueError) as exc:
        print(f"Cannot check evidence: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": result["status"], "findings": len(result["findings"]), "output": str(args.output)}, ensure_ascii=False))
    return {"passed": 0, "failed": 1, "needs_review": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
