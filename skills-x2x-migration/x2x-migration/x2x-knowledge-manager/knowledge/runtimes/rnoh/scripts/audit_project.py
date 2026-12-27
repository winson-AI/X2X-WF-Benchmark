#!/usr/bin/env python3
"""RN 工程只读清单工具，仅使用标准库，不安装依赖、执行项目脚本、联网或改动项目。JSON 报告只写入 --output。静态导入仅供定位线索，无法替代依赖图、调用图或兼容性验证。"""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path


SKIP_DIRS = {
    ".git", ".hg", ".svn", ".homegraph", ".codegraph", "node_modules",
    "oh_modules", "build", "dist", "coverage", ".gradle", ".cxx", ".hvigor",
    "Pods", ".next", ".expo", ".yarn", ".pnpm-store", ".idea",
}
JS_EXTENSIONS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".ets"}
NATIVE_EXTENSIONS = {".java", ".kt", ".cpp", ".cc", ".c", ".h", ".hpp", ".so", ".aar"}
MAX_FILE_BYTES = 1024 * 1024
MAX_FILES = 10000
MAX_REFERENCES = 10000
MAX_NATIVE_FILES = 500
MAX_FINDINGS = 2000


def read_json(path, issues):
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")
        return value
    except (OSError, ValueError) as exc:
        issues.append({"path": str(path), "error": str(exc)})
        return None


def package_name(specifier):
    if not specifier or specifier.startswith((".", "/", "#")):
        return None
    if ":" in specifier and not specifier.startswith("@"):
        return None
    parts = specifier.split("/")
    return "/".join(parts[:2]) if specifier.startswith("@") else parts[0]


def declaration_target(name, declaration):
    if isinstance(declaration, str) and declaration.startswith("npm:"):
        target = declaration[4:]
        # Last @ separates the version from a scoped or unscoped package name.
        separator = target.rfind("@")
        return target[:separator] if separator > 0 else target
    return name


def js_tokens(source):
    """Small lexer that skips comments; templates/regexes are not fully parsed."""
    token = re.compile(
        r"(?P<space>\s+)|(?P<line>//[^\n]*)|(?P<block>/\*[\s\S]*?\*/)"
        r"|(?P<string>'(?:\\[\s\S]|[^'\\])*'|\"(?:\\[\s\S]|[^\"\\])*\")"
        r"|(?P<template>`(?:\\[\s\S]|[^`\\])*`)"
        r"|(?P<identifier>[A-Za-z_$][\w$]*)|(?P<punct>.)"
    )
    result = []
    line = 1
    for match in token.finditer(source):
        raw = match.group()
        kind = match.lastgroup
        if kind not in {"space", "line", "block", "template"}:
            value = raw[1:-1] if kind == "string" else raw
            result.append((kind, value, line))
        line += raw.count("\n")
    return result


def source_observations(source, relative):
    tokens = js_tokens(source)
    imports, platforms, hotspots = [], [], []
    hotspot_keys = set()

    def add_hotspot(line, category, token):
        key = (line, category, token)
        if key not in hotspot_keys:
            hotspot_keys.add(key)
            hotspots.append({"file": relative, "line": line, "category": category, "token": token})

    for index, (kind, value, line) in enumerate(tokens):
        if kind != "identifier":
            continue
        rest = tokens[index + 1:index + 100]
        found = None
        import_kind = None
        if value in {"import", "require"} and len(rest) >= 3:
            if rest[0][1] == "(" and rest[1][0] == "string" and rest[2][1] == ")":
                found = rest[1][1]
                import_kind = "literal_dynamic_import" if value == "import" else "require"
        if value == "import" and rest and rest[0][0] == "string":
            found, import_kind = rest[0][1], "side_effect_import"
        if value in {"import", "export"} and found is None:
            for offset, item in enumerate(rest[:-1]):
                if item[1] == ";" or item[2] > line + 30:
                    break
                if item[0] == "identifier" and item[1] == "from" and rest[offset + 1][0] == "string":
                    found = rest[offset + 1][1]
                    import_kind = "import" if value == "import" else "re_export"
                    break
                if item[0] == "identifier" and item[1] in {"import", "export"}:
                    break
        if found is not None:
            external = package_name(found)
            if external:
                imports.append({"file": relative, "line": line, "kind": import_kind,
                                "specifier": found, "package": external})
            if found == "react-native/Libraries" or found.startswith("react-native/Libraries/"):
                add_hotspot(line, "deep_rn_import", found)
        if value == "Platform" and len(rest) >= 2 and rest[0][1] == "." and rest[1][1] in {"OS", "select"}:
            platforms.append({"file": relative, "line": line, "expression": "Platform." + rest[1][1]})
        if value in {"NativeModules", "TurboModuleRegistry", "requireNativeComponent", "codegenNativeComponent"}:
            add_hotspot(line, "native_bridge", value)
        elif value in {"removeEventListener", "removeListener", "removeSubscription"}:
            add_hotspot(line, "subscription_cleanup", value)
        elif value == "setNativeProps":
            add_hotspot(line, "imperative_view", value)
        elif value in {"PlatformUtils", "RNBridge"}:
            add_hotspot(line, "custom_wrapper", value)
        elif value == "UIManager" and len(rest) >= 2 and rest[0][1] == "." and rest[1][1] in {"measure", "measureLayout", "dispatchViewManagerCommand"}:
            add_hotspot(line, "ui_manager", "UIManager." + rest[1][1])
        elif value == "Date" and len(rest) >= 2 and rest[0][1] == "." and rest[1][1] == "parse":
            add_hotspot(line, "date_parsing", "Date.parse")
        elif value == "new" and rest and rest[0][0] == "identifier" and rest[0][1] == "Date":
            add_hotspot(line, "date_parsing", "new Date")
    return imports, platforms, hotspots


def scan_project(project):
    imports, platforms, android_files, platform_files, skipped, hotspots = [], [], [], [], [], []
    visited = source_count = native_count = platform_count = import_count = branch_count = hotspot_count = 0
    file_limit_reached = False
    for directory, dirs, files in os.walk(project, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not Path(directory, d).is_symlink())
        for filename in sorted(files):
            path = Path(directory, filename)
            if path.is_symlink():
                continue
            visited += 1
            if visited > MAX_FILES:
                file_limit_reached = True
                break
            relative = path.relative_to(project).as_posix()
            if relative.startswith("android/") and path.suffix.lower() in NATIVE_EXTENSIONS:
                native_count += 1
                if len(android_files) < MAX_NATIVE_FILES:
                    android_files.append(relative)
            if re.search(r"\.(android|ios|native|harmony)\.(?:[cm]?js|jsx|ts|tsx)$", filename):
                platform_count += 1
                if len(platform_files) < MAX_FINDINGS:
                    platform_files.append(relative)
            if path.suffix.lower() not in JS_EXTENSIONS:
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    skipped.append({"file": relative, "reason": "larger_than_1_MiB"})
                    continue
                source = path.read_text(encoding="utf-8-sig")
                if "\0" in source:
                    skipped.append({"file": relative, "reason": "binary_content"})
                    continue
            except (OSError, UnicodeError) as exc:
                skipped.append({"file": relative, "reason": str(exc)})
                continue
            source_count += 1
            new_imports, new_platforms, new_hotspots = source_observations(source, relative)
            import_count += len(new_imports)
            branch_count += len(new_platforms)
            hotspot_count += len(new_hotspots)
            imports.extend(new_imports[:max(0, MAX_REFERENCES - len(imports))])
            platforms.extend(new_platforms[:max(0, MAX_FINDINGS - len(platforms))])
            hotspots.extend(new_hotspots[:max(0, MAX_FINDINGS - len(hotspots))])
        if file_limit_reached:
            break
    return {
        "source_files_scanned": source_count,
        "imports": imports,
        "platform_branches": platforms,
        "platform_files": platform_files,
        "android_native_files": android_files,
        "upgrade_hotspots": hotspots,
        "skipped_source_files": skipped,
        "truncation": {
            "file_scan_limit_reached": file_limit_reached,
            "max_files": MAX_FILES,
            "imports_observed": import_count,
            "imports_recorded": len(imports),
            "platform_branches_observed": branch_count,
            "platform_branches_recorded": len(platforms),
            "platform_files_observed": platform_count,
            "platform_files_recorded": len(platform_files),
            "android_native_files_observed": native_count,
            "android_native_files_recorded": len(android_files),
            "upgrade_hotspots_observed": hotspot_count,
            "upgrade_hotspots_recorded": len(hotspots),
        },
    }


def markdown_cells(line):
    # Pipes escaped with \ or inside inline code are not column delimiters.
    text = line.strip().strip("|")
    cells, cell, in_code, index = [], [], 0, 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            cell.extend(text[index:index + 2])
            index += 2
            continue
        if char == "`":
            end = index
            while end < len(text) and text[end] == "`":
                end += 1
            width = end - index
            if not in_code:
                in_code = width
            elif in_code == width:
                in_code = 0
            cell.extend(text[index:end])
            index = end
            continue
        if char == "|" and not in_code:
            cells.append("".join(cell).strip())
            cell = []
        else:
            cell.append(char)
        index += 1
    cells.append("".join(cell).strip())
    return cells


def markdown_value(cell):
    match = re.search(r"\[([^\]]+)\]\(<?([^\s)>]+)>?(?:\s+[^)]*)?\)", cell)
    if match:
        return match.group(1).strip(" `*"), match.group(2)
    return cell.strip(" `*"), None


def exact_local_docs(root, *packages):
    """Only attach existing zh-cn/<exact-package-name>.md; no fuzzy aliases."""
    documents = []
    for package in dict.fromkeys(packages):
        if not isinstance(package, str) or not re.fullmatch(r"(?:@[A-Za-z0-9][\w.-]*/)?[A-Za-z0-9][\w.-]*", package):
            continue
        path = root / "zh-cn" / (package + ".md")
        if path.is_file() and root.resolve() in path.resolve().parents:
            documents.append({"package": package, "path": str(path.resolve()), "matched_by": "exact_package_filename"})
    return documents


def read_catalog(root, issues):
    if root is None:
        return {"status": "not_provided", "entries": []}
    path = root / "README.md"
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        issues.append({"path": str(path), "error": str(exc)})
        return {"status": "unreadable", "path": str(path), "entries": []}
    headers, original_index, harmony_index, entries = None, None, None, []
    section, table_kind = "", None
    for number, line in enumerate(raw.splitlines(), 1):
        heading = re.match(r"^#{1,6}\s+(.+)", line)
        if heading:
            section = heading.group(1).strip()
            headers = None
            continue
        if "|" not in line:
            headers = None
            continue
        cells = markdown_cells(line)
        plain = [markdown_value(cell)[0] for cell in cells]
        if "原库名" in plain:
            harmony_index = next((plain.index(name) for name in ("鸿蒙化库名", "鸿蒙库名") if name in plain), None)
            if harmony_index is not None:
                table_kind = "harmony_package_mapping"
            elif re.match(r"RNJS\s*三方库", section, re.I):
                table_kind = "rnjs_reuse_listing"
            elif re.match(r"JS\s*三方库", section, re.I):
                table_kind = "js_reuse_listing"
            else:
                headers = None
                continue
            headers, original_index = plain, plain.index("原库名")
            continue
        if not headers or len(cells) < len(headers) or all(re.fullmatch(r":?-+:?", c.replace(" ", "")) for c in cells):
            continue
        original, original_url = markdown_value(cells[original_index])
        harmony, harmony_url = markdown_value(cells[harmony_index]) if harmony_index is not None else (None, None)
        if not original or original in {"-", "—"}:
            continue
        support = {header: markdown_value(cells[i])[0] for i, header in enumerate(headers)
                   if re.fullmatch(r"(?:RN\s*)?0\.\d+(?:\.x)?", header, re.I)}
        entries.append({"candidate_kind": table_kind, "original_package": original, "harmony_package": harmony,
                        "original_url": original_url, "harmony_url": harmony_url,
                        "support_columns": support, "source_file": str(path), "source_line": number,
                        "source_section": section, "raw_cells": dict(zip(headers, cells)),
                        "extra_cells": cells[len(headers):], "local_docs": exact_local_docs(root, original, harmony),
                        "compatibility": "unknown_requires_verification"})
    counts = {kind: sum(entry["candidate_kind"] == kind for entry in entries)
              for kind in ("harmony_package_mapping", "rnjs_reuse_listing", "js_reuse_listing")}
    return {"status": "parsed" if entries else "no_catalog_table_recognized", "path": str(path),
            "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            "rows_by_kind": counts, "entries": entries}


def selected_catalog(docs, issues):
    if docs is None:
        root = Path(__file__).resolve().parents[1] / "third-party-docs"
        source_kind = "bundled" if (root / "README.md").is_file() else "unavailable"
    else:
        root = docs.expanduser().resolve()
        source_kind = "explicit"
    catalog = read_catalog(root, issues)
    catalog.update(source_kind=source_kind, root_path=str(root))
    metadata_path = root / "SOURCE.json"
    if metadata_path.is_file():
        metadata = read_json(metadata_path, issues)
        if metadata is not None:
            fields = ("source_url", "commit", "branch", "snapshot_date", "license", "scope")
            catalog["source_metadata"] = {key: metadata[key] for key in fields
                                          if isinstance(metadata.get(key), (str, int, float, bool))}
            catalog["source_metadata_path"] = str(metadata_path)
    return catalog


def inventory(project, docs):
    issues = []
    manifest = read_json(project / "package.json", issues)
    if manifest is None:
        raise ValueError("Cannot read a package.json object at --project: " + str(project))
    lock = read_json(project / "package-lock.json", issues)
    lock_version = lock.get("lockfileVersion") if lock else None
    lock_status = "parsed" if lock_version in (1, 2, 3) else "unsupported_version" if lock else "absent_or_unreadable"
    locks = [{"path": "package-lock.json", "status": lock_status, "lockfile_version": lock_version}]
    for filename in ("pnpm-lock.yaml", "yarn.lock", "npm-shrinkwrap.json", "bun.lock", "bun.lockb"):
        if (project / filename).is_file():
            locks.append({"path": filename, "status": "present_not_parsed"})
    scan = scan_project(project)
    catalog = selected_catalog(docs, issues)
    dependencies = []
    production = manifest.get("dependencies", {})
    optional = manifest.get("optionalDependencies", {})
    if not isinstance(production, dict) or not isinstance(optional, dict):
        raise ValueError("dependencies/optionalDependencies must be JSON objects")
    for name in sorted(set(production) | set(optional)):
        declaration = optional.get(name, production.get(name))
        target = declaration_target(name, declaration)
        installed_path = project / "node_modules" / name
        installed = read_json(installed_path / "package.json", issues)
        locked = None
        root_declaration = None
        if lock and lock_version in (2, 3):
            packages = lock.get("packages", {})
            locked = packages.get("node_modules/" + name, {})
            root_record = packages.get("", {})
            root_declaration = root_record.get("optionalDependencies", {}).get(name, root_record.get("dependencies", {}).get(name))
        elif lock and lock_version == 1:
            locked = lock.get("dependencies", {}).get(name, {})
        installed_version = installed.get("version") if installed else None
        locked_version = locked.get("version") if locked else None
        mismatches = []
        if installed_version and locked_version and installed_version != locked_version:
            mismatches.append("installed_version_differs_from_package_lock")
        if root_declaration is not None and root_declaration != declaration:
            mismatches.append("declared_spec_differs_from_package_lock_root")
        references = [item for item in scan["imports"] if item["package"] == name]
        native_dirs = [part for part in ("android", "ios", "harmony", "cpp", "windows", "macos") if (installed_path / part).is_dir()]
        candidates = [entry for entry in catalog["entries"] if name in {entry["original_package"], entry["harmony_package"]}
                      or target in {entry["original_package"], entry["harmony_package"]}]
        dependencies.append({
            "package": name, "declared_spec": declaration, "declaration_target": target,
            "dependency_kind": "optional" if name in optional else "production",
            "installed_version": installed_version, "package_lock_version": locked_version,
            "package_lock_root_spec": root_declaration, "version_mismatches": mismatches,
            "version_range_satisfaction": "not_evaluated",
            "installed_metadata_path": str(installed_path / "package.json") if installed else None,
            "native_evidence": {"directories": native_dirs, "codegen_config_present": "codegenConfig" in installed if installed else None,
                                "codegen_config": installed.get("codegenConfig") if installed else None,
                                "classification": "unknown_requires_transitive_and_source_review"},
            "source_references": references,
            "usage_status": "references_observed" if references else "unknown_no_reference_observed",
            "catalog_status": "candidate_found" if candidates else "unknown_not_matched" if catalog["status"] == "parsed" else "unknown_catalog_unavailable",
            "catalog_candidates": candidates, "migration_decision": "unknown",
        })
    return {
        "artifact_kind": "project_audit", "project": str(project), "package_name": manifest.get("name"),
        "framework_declarations": {name: production.get(name) for name in ("react", "react-native", "@react-native-oh/react-native-harmony")},
        "harmony_project": {"present": (project / "harmony").is_dir(),
                            "files": [p for p in ("harmony/oh-package.json5", "harmony/build-profile.json5", "harmony/entry/src/main/module.json5") if (project / p).is_file()]},
        "lockfiles": locks,
        "catalog": {**{key: value for key, value in catalog.items() if key != "entries"},
                    "parsed_rows": len(catalog["entries"]),
                    "mapping_rows": sum(entry["candidate_kind"] == "harmony_package_mapping" for entry in catalog["entries"])},
        "dependencies": dependencies,
        "upgrade_hotspots": scan.pop("upgrade_hotspots"),
        "upgrade_hotspots_note": "Review candidates only. A token match does not establish deprecation, incompatibility, or a required replacement in any target RN/RNOH version. Verify symbol ownership, used API, target-version documentation, and behavior before deciding.",
        "source_scan": scan, "read_issues": issues,
        "limitations": [
            "Inventory only; no package or API is declared compatible, unsupported, or unused by this script.",
            "Direct production/optional dependencies only; this is not a complete transitive dependency or call graph.",
            "Static import/require and Platform matching is heuristic: aliases, computed imports, regex literals, template interpolation, comments inside unusual syntax, and runtime paths may be missed or misclassified.",
            "References include tests, tooling, and declarations; an observed import is not evidence a business flow executes it.",
            "Upgrade hotspots match lexical names, not resolved symbols or calls. Aliases/computed properties/optional chaining may be missed; shadowed names and declarations can be candidates. new Date is flagged without judging arguments or correctness. Custom wrapper names do not prove a project-specific implementation.",
            "Absence of native directories/codegenConfig does not prove a package is pure JS; native transitive dependencies and platform requirements still need review.",
            "Package-lock v1/v2/v3 root records are inspected; other lock formats, workspace resolution, and semver satisfaction are not evaluated.",
            "Catalog support cells are reported verbatim, not validated against a chosen RN/RNOH/library version or used API.",
            "Catalog parser reads mapping tables and RNJS/JS reuse lists in root README.md; package renames, indirect Markdown reference links, API coverage, and transitive native requirements need manual review.",
            "The default catalog is bundled third-party-docs. An explicit --usage-docs path takes precedence even if unreadable; no alternate catalog or network fetch is attempted.",
            "The bundled compact catalog covers the official Harmony package-mapping table only, not the separate RNJS/JS reuse lists. Unlisted packages remain unknown, not unsupported. An explicit local catalog may include all three tables.",
            "Candidate local_docs only names existing zh-cn/<exact-package-name>.md files. Other filenames/renames require manual use of the bundled index; a local document match is not compatibility evidence.",
            "Source traversal excludes generated/vendor/cache folders and symlinks; truncation fields and skipped files must be checked.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--usage-docs", type=Path, help="Override the bundled third-party-docs with this local catalog; never downloads or falls back on failure")
    args = parser.parse_args()
    try:
        project = args.project.expanduser().resolve(strict=True)
        output = args.output.expanduser().resolve()
        if output.suffix.lower() != ".json":
            raise ValueError("--output must be a .json report path")
        if output.exists():
            raise ValueError("--output already exists; choose a new report path (no files are overwritten)")
        # Prevent accidentally replacing an app configuration with the report.
        if output == project or output.name in {"package.json", "package-lock.json", "tsconfig.json", "app.json"}:
            raise ValueError("--output must not be a project configuration filename")
        report = inventory(project, args.usage_docs.expanduser().resolve() if args.usage_docs else None)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        print(json.dumps({"report": str(output), "dependencies": len(report["dependencies"]),
                          "catalog_status": report["catalog"]["status"], "read_issues": len(report["read_issues"])}, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print("audit_project: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
