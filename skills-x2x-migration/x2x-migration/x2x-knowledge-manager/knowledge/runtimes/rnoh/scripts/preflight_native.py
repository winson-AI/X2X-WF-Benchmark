#!/usr/bin/env python3
"""RNOH 的 HAR 与源码只读预检工具，仅使用标准库。"""
import argparse
import hashlib
import json
import posixpath
import re
import sys
import tarfile
from pathlib import Path, PurePosixPath

MAX_MEMBER = 2 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_MEMBERS = 20000
SOURCE_SUFFIXES = {'.ets', '.ts', '.cpp', '.cc', '.h', '.hpp', '.cmake', '.json', '.json5'}


def uncomment(text):
    # Preserve quoted strings and line numbers. This is not a TS/CMake parser.
    pattern = r'''("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|/\*[\s\S]*?\*/|//[^\n]*'''
    return re.sub(pattern, lambda m: m.group(1) or re.sub(r'[^\n]', ' ', m.group()), text)


def block(text, opening):
    """Balanced brace block, ignoring braces inside quoted strings/comments."""
    depth, quote, escaped = 0, None, False
    for i in range(opening, len(text)):
        c = text[i]
        if quote:
            if escaped:
                escaped = False
            elif c == '\\':
                escaped = True
            elif c == quote:
                quote = None
        elif c in '\"\'`':
            quote = c
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return text[opening + 1:i]
    return None


class Scan:
    def __init__(self):
        self.findings = []
        self.archives = []
        self.incomplete_hars = set()
        self.checks = {'builder_routes': 0, 'cmake_literal_paths': 0, 'cpp_metadata': 0}

    def add(self, code, severity, message, evidence, **details):
        self.findings.append(dict(code=code, severity=severity, message=message,
                                  evidence=evidence, **details))

    def ev(self, har, member, source='', needle=''):
        result = {'path': str(har), 'member': member}
        if needle and needle in source:
            result['line'] = source[:source.index(needle)].count('\n') + 1
        return result

    def read_har(self, path):
        files, dirs, total, archive_bytes = {}, set(), 0, 0
        skipped = []
        digest = hashlib.sha256()
        try:
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            with tarfile.open(path, 'r:*') as archive:
                for count, member in enumerate(archive, 1):
                    if count > MAX_MEMBERS:
                        raise ValueError('archive member limit exceeded')
                    archive_bytes += member.size
                    if archive_bytes > MAX_ARCHIVE_BYTES:
                        raise ValueError('archive declared-size limit exceeded')
                    name = PurePosixPath(member.name)
                    if name.is_absolute() or '..' in name.parts or '\\' in member.name:
                        raise ValueError('unsafe archive path: ' + member.name)
                    if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                        self.add('HAR_UNSUPPORTED_MEMBER', 'review', 'Link or special member is not followed',
                                 [self.ev(path, member.name)])
                        continue
                    normalized = str(name)
                    for parent in name.parents:
                        dirs.add(str(parent))
                    if member.isdir():
                        dirs.add(normalized)
                        continue
                    if normalized in files:
                        raise ValueError('duplicate archive source member: ' + normalized)
                    if name.suffix not in SOURCE_SUFFIXES and name.name != 'CMakeLists.txt':
                        continue
                    if member.size > MAX_MEMBER or total + member.size > MAX_TOTAL:
                        skipped.append(normalized)
                        self.incomplete_hars.add(str(path))
                        continue
                    data = archive.extractfile(member).read(MAX_MEMBER + 1)
                    total += len(data)
                    files[normalized] = data.decode('utf-8-sig', errors='replace')
            if skipped:
                self.add('HAR_SCAN_LIMIT', 'review', 'Source coverage is incomplete; skipped entries are aggregated',
                         [self.ev(path, n) for n in skipped[:10]], skipped_source_count=len(skipped))
            self.archives.append({'path': str(path), 'sha256': digest.hexdigest(),
                                  'source_files': len(files)})
        except (OSError, tarfile.TarError, ValueError) as exc:
            self.add('HAR_READ_FAILED', 'error', str(exc), [{'path': str(path)}])
            return {}, set()
        return files, dirs

    def cmake(self, har, files, dirs, raw_dirs):
        cmakes = {n: re.sub(r'#[^\n]*', '', s) for n, s in files.items()
                  if n.endswith('CMakeLists.txt') or n.endswith('.cmake')}
        roots = {n for n in cmakes if n.endswith('/src/main/cpp/CMakeLists.txt')}
        if not roots and 'package/CMakeLists.txt' in cmakes:
            roots = {'package/CMakeLists.txt'}

        def calls(clean):
            for m in re.finditer(r'\badd_subdirectory\s*\(\s*("[^"]+"|[^\s)]+)', clean, re.I):
                arg = m.group(1).strip('"')
                prefix = clean[:m.start()]
                opens = len(re.findall(r'(?im)^\s*(?:if|foreach|while|function|macro)\s*\(', prefix))
                closes = len(re.findall(r'(?im)^\s*end(?:if|foreach|while|function|macro)\s*\(', prefix))
                conditional = opens != closes
                literal = not ('${' in arg or '$<' in arg or arg.startswith('/') or '..' in PurePosixPath(arg).parts)
                yield m, arg, conditional, literal

        # Only follow simple unconditional add_subdirectory edges from a known
        # HAR library root. Vendored, unconsumed CMake files cannot cause errors.
        reachable, pending = set(), list(roots)
        while pending:
            name = pending.pop()
            if name in reachable:
                continue
            reachable.add(name)
            for _, arg, conditional, literal in calls(cmakes[name]):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), arg, 'CMakeLists.txt'))
                if literal and not conditional and target in cmakes and target not in reachable:
                    pending.append(target)
        for name, clean in cmakes.items():
            for m, arg, conditional, literal in calls(clean):
                ev = self.ev(har, name, clean, m.group())
                if not literal:
                    self.add('CMAKE_PATH_UNRESOLVED', 'review', 'Dynamic or external CMake path requires build-system resolution', [ev], argument=arg)
                    continue
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), arg))
                if target in dirs:
                    if name in reachable and not conditional:
                        self.checks['cmake_literal_paths'] += 1
                    continue
                generated = re.search(r'\b(?:execute_process|add_custom_command|FetchContent|ExternalProject|include\s*\(|file\s*\(\s*(?:MAKE_DIRECTORY|COPY|GENERATE))', clean, re.I)
                if name not in reachable or conditional or generated:
                    self.add('CMAKE_PATH_REQUIRES_REVIEW', 'review', 'Missing directory is not on a proven unconditional local-root path, or may be generated', [ev], argument=arg, entry_reachable=name in reachable)
                    continue
                raw_matches = []
                for raw in raw_dirs:
                    suffix = name.split('/src/', 1)[-1] if '/src/' in name else ''
                    candidate = raw / 'src' / Path(suffix).parent / arg
                    if suffix and candidate.is_dir():
                        raw_matches.append(str(candidate))
                self.add('CMAKE_LOCAL_DIRECTORY_MISSING', 'error', 'Unconditional literal add_subdirectory target reachable from a HAR library root is absent from HAR', [ev], argument=arg, resolved_member=target, corresponding_raw_directories=raw_matches)

    def cpp_metadata(self, har, files, package_json):
        if not package_json or not package_json.is_file():
            self.add('CPP_METADATA_UNKNOWN', 'review', 'No corresponding npm package.json was found', [{'path': str(har)}])
            return
        try:
            data = json.loads(package_json.read_text())
        except (OSError, ValueError) as exc:
            self.add('CPP_METADATA_UNKNOWN', 'review', str(exc), [{'path': str(package_json)}])
            return
        harmony = data.get('harmony') if isinstance(data, dict) else None
        config = harmony.get('autolinking') if isinstance(harmony, dict) else None
        if not isinstance(config, dict) or not config.get('cppPackageClassName'):
            self.add('CPP_CLASS_INFERRED_OR_MANUAL', 'review', 'No explicit C++ package class; verify inferred name or manual registration', [{'path': str(package_json)}])
            return
        value = config['cppPackageClassName']
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*', value):
            self.add('CPP_METADATA_UNKNOWN', 'review', 'C++ class metadata is not a literal identifier', [{'path': str(package_json)}])
            return
        cls = value.split('::')[-1]
        headers = [(n, s) for n, s in files.items() if PurePosixPath(n).name in {cls + '.h', cls + '.hpp'}]
        if not headers:
            self.add('CPP_PACKAGE_HEADER_MISSING', 'review' if str(har) in self.incomplete_hars else 'error', 'Explicit autolinking C++ class header is absent from HAR', [{'path': str(package_json)}, {'path': str(har)}], cppPackageClassName=value)
        elif not any(re.search(r'\b(?:class|struct)\s+' + re.escape(cls) + r'\b', uncomment(s)) for _, s in headers):
            self.add('CPP_PACKAGE_CLASS_UNKNOWN', 'review', 'Header exists but class declaration may be aliased, generated or external', [self.ev(har, n) for n, _ in headers], cppPackageClassName=value)
        else:
            self.checks['cpp_metadata'] += 1

    def builders(self, har, files):
        clean = {n: uncomment(s) for n, s in files.items()}
        method_name = 'createWrappedCustomRNComponentBuilderByComponentNameMap'
        found_candidates = set()
        for name, src in clean.items():
            if not name.endswith('.ets'):
                continue
            method = re.search(r'\b' + method_name + r'\s*\([^)]*\)\s*:[^{]+\{', src)
            branches = list(re.finditer(r'\b(\w+)\.componentName\s*={2,3}\s*(\w+)\.NAME\s*\)', src))
            if not branches:
                continue
            body = block(src, method.end() - 1) if method else None
            # Only a direct return of a static Map chain is understood.
            entry = r'\.set\(\s*(\w+)\.NAME\s*,\s*wrapBuilder\(\s*(\w+)\s*\)\s*\)'
            entries = re.findall(entry, body or '')
            residue = re.sub(entry, '', body or '')
            static_map = bool(body and re.fullmatch(r'\s*return\s+new\s+Map(?:\s*<[^;{}]+>)?\s*\(\s*\)\s*;?\s*', residue))
            direct_base = len(re.findall(r"\bclass\s+\w+\s+extends\s+", src)) == 1 and len(re.findall(r"\b" + method_name + r"\s*\(", src)) == 1 and bool(re.search(r'\bclass\s+\w+\s+extends\s+RNOHPackage\b', src))
            for branch in branches:
                component = branch.group(2)
                # Same-file builder function must actually instantiate this component.
                functions, builder_bodies = [], []
                for fm in re.finditer(r'\bfunction\s+(\w+)\s*\([^)]*\)\s*\{', src):
                    fb = block(src, fm.end() - 1)
                    if fb and branch.group() in fb and re.search(r'\b' + component + r'\s*\(\s*\{', fb):
                        functions.append(fm.group(1))
                        builder_bodies.append(fb)
                imports = re.findall(r'import\s*\{\s*' + re.escape(component) + r'\s*\}\s*from\s*[\'\"]([^\'\"]+)[\'\"]', src)
                resolved = []
                for imp in imports:
                    if imp.startswith('.'):
                        stem = posixpath.normpath(posixpath.join(posixpath.dirname(name), imp))
                        resolved += [n for n in (stem, stem + '.ets', stem + '.ts') if n in clean]
                candidates = [n for n in resolved if re.search(r'@Component\b[\s\S]*?\bstruct\s+' + component + r'\b', clean[n]) and re.search(r'ContentSlot\(\s*this\.ctx\.getContentForTag\(\s*this\.tag\s*\)\s*\)', clean[n])]
                if not candidates:
                    continue
                found_candidates.update(candidates)
                evidence = [self.ev(har, name, src, branch.group()), self.ev(har, candidates[0], clean[candidates[0]], 'ContentSlot')]
                mapped = any(c == component and f in functions for c, f in entries)
                manual = [n for n, s in clean.items() if n.endswith('.ets') and n != name and n not in candidates and re.search(r'\b' + component + r'\s*\(\s*\{', s)]
                remaining = src
                for builder_body in builder_bodies:
                    remaining = remaining.replace(builder_body, '')
                if re.search(r'\b' + component + r'\s*\(\s*\{', remaining):
                    manual.append(name)
                cpp = [n for n, s in clean.items() if n.endswith(('.cpp', '.cc', '.h', '.hpp')) and component in s and re.search(r'createComponentInstance|ComponentInstanceFactory|FabricComponent|createNode', s)]
                name_declared = all(re.search(r'\bstatic\s+(?:readonly\s+)?NAME\s*=\s*(?:RNC\.' + re.escape(component) + r'\.NAME|[\'\"][^\'\"]+[\'\"])', clean[n]) for n in candidates)
                if mapped and static_map and direct_base and functions and name_declared:
                    self.checks['builder_routes'] += 1
                    continue
                if not static_map or not direct_base or not functions or not name_declared or manual or cpp or any(c == component for c, _ in entries) or str(har) in self.incomplete_hars:
                    self.add('BUILDER_ROUTE_REQUIRES_REVIEW', 'review', 'Cannot prove omission: dynamic/inherited map, manual composition or alternative native path', evidence, component=component, manual_composition=manual, alternative_native_sources=cpp)
                else:
                    self.add('ARKTS_CONTENT_BUILDER_MISSING', 'error', 'Same-path ContentSlot component has a builder branch but is absent from the static package builder map', evidence + [self.ev(har, name, src, method_name)], component=component)
        for name, src in clean.items():
            if name.endswith(('.ets', '.ts')) and re.search(r'\bextends\s+RNPackage\b', src):
                self.add('LEGACY_RNPACKAGE_INTERFACE', 'review', 'Legacy RNPackage base: compare target RNOHPackage interface; native factories must be preserved', [self.ev(har, name, src, 'RNPackage')])
            if name.endswith('.ets') and 'ContentSlot' in src and name not in found_candidates:
                self.add('CONTENT_SLOT_ROUTE_UNKNOWN', 'review', 'ContentSlot source has no fully resolved same-file registry route in supported syntax', [self.ev(har, name, src, 'ContentSlot')])


def nearest_package(har, project):
    for parent in har.parents:
        if (parent / 'package.json').is_file():
            return parent / 'package.json'
        if parent == project or parent.parent == parent:
            break
    return None


def discover(project):
    manifest = json.loads((project / 'package.json').read_text())
    names = set(manifest.get('dependencies', {})) | set(manifest.get('devDependencies', {}))
    hars = set()
    for name in names:
        root = project / 'node_modules' / name
        if not root.is_dir():
            continue
        try:
            data = json.loads((root / 'package.json').read_text())
        except (OSError, ValueError):
            continue
        if data.get('harmony') is not None or 'react-native-harmony' in name:
            hars.update(p.resolve() for p in root.glob('harmony/**/*.har'))
            hars.update(p.resolve() for p in root.glob('*.har'))
    return sorted(hars)


def duplicates(scan, project):
    # Inspect physical installed manifests, not dependency declarations/ranges.
    roots = [project / 'harmony/oh_modules', project / 'oh_modules']
    found = {}
    count = 0
    for root in roots:
        if not root.is_dir():
            continue
        for p in root.rglob('oh-package.json5'):
            count += 1
            if count > MAX_MEMBERS:
                scan.add('INSTALL_SCAN_LIMIT', 'review', 'Installed manifest scan limit exceeded', [{'path': str(root)}])
                break
            try:
                text = uncomment(p.read_text())
            except OSError:
                continue
            if re.search(r'''["']?name["']?\s*:\s*["']@rnoh/react-native-openharmony["']''', text):
                version = re.search(r'''["']?version["']?\s*:\s*["']([^"']+)["']''', text)
                found[str(p.resolve())] = version.group(1) if version else 'unknown'
    if len(found) > 1:
        scan.add('MULTIPLE_INSTALLED_RNOH', 'review', 'Multiple physical RNOH manifests: verify deduplication, override and actual linkage', [{'path': p, 'version': v} for p, v in sorted(found.items())])


def run(project, hars):
    scan = Scan()
    for har in hars:
        files, dirs = scan.read_har(har)
        if not files:
            if not any(f['code'] == 'HAR_READ_FAILED' and f['evidence'][0]['path'] == str(har) for f in scan.findings):
                scan.add('HAR_NO_SUPPORTED_SOURCES', 'review', 'HAR has no readable supported source; no native route can be confirmed', [{'path': str(har)}])
            continue
        package = nearest_package(har, project)
        raw_dirs = [p for p in har.parent.iterdir() if p.is_dir()] if har.parent.is_dir() else []
        scan.cmake(har, files, dirs, raw_dirs)
        scan.cpp_metadata(har, files, package)
        scan.builders(har, files)
    duplicates(scan, project)
    if not hars:
        scan.add('NO_HARS_FOUND', 'review', 'No HARs selected; install dependencies or pass --har', [{'path': str(project)}])
    severities = {f['severity'] for f in scan.findings}
    status = 'failed' if 'error' in severities else 'needs_review' if 'review' in severities else 'passed'
    return {'artifact_kind': 'native_preflight', 'status': status, 'project': str(project), 'read_only': True,
            'scope': 'Selected HAR contents and corresponding npm metadata; installed RNOH manifest clues. No build-system evaluation or runtime verification.',
            'archives': scan.archives, 'checks': scan.checks, 'findings': scan.findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--har', type=Path, action='append', default=[], help='Explicit HAR; repeatable. Relative paths resolve from current directory.')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('--output must be a new path; existing reports are not overwritten')
    project = args.project.resolve()
    try:
        hars = [p.resolve() for p in args.har] if args.har else discover(project)
        report = run(project, hars)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({'report': str(args.output.resolve()), 'status': report['status'], 'findings': len(report['findings'])}))
    return 1 if report['status'] == 'failed' else 2 if report['status'] == 'needs_review' else 0


if __name__ == '__main__':
    sys.exit(main())
