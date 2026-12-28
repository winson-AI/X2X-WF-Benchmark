"""已安装技能的路径解析器。

Allow writes only during explicitly authorized local installation."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile


ENTRY = Path(__file__).absolute().parents[1]
REGISTRY = ENTRY / "references" / "registry.json"


class NeedsInstall(Exception):
    def __init__(self, requests, ends):
        super().__init__(", ".join(row["skill"] for row in requests))
        self.result = dict(status="NEEDS_INSTALL", ends=ends, missingSkills=requests,
                           message="请先向用户说明缺失技能、来源与安装位置，获授权后安装，再重新路由。")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_relative(rel):
    if not isinstance(rel, str) or not rel or "\\" in rel or Path(rel).is_absolute():
        raise ValueError("invalid skill asset path")
    if any(part in ("", ".", "..") for part in rel.split("/")):
        raise ValueError("invalid skill asset path: " + rel)


def asset(root, rel):
    """Only files within the selected skill, never a traversal or nested symlink."""
    check_relative(rel)
    path = root / rel
    if path.resolve() != path:
        raise ValueError("symlink in skill asset: " + rel)
    return path


def validate(root, name, index):
    marker = asset(root, "SKILL.md")
    if not marker.is_file():
        raise ValueError(f"{name}: missing SKILL.md in {root}")
    text = marker.read_text(encoding="utf-8").split("---", 2)
    if len(text) != 3 or not re.search(r"^name:\s*['\"]?" + re.escape(name) + r"['\"]?\s*$", text[1], re.M):
        raise ValueError(f"{name}: incorrect SKILL.md identity at {root}")
    file = asset(root, index)
    if not file.is_file() or not file.stat().st_size:
        raise ValueError(f"{name}: missing or empty index {file}")
    return file


def locate(spec, routing, base, pinned):
    name = spec["skill"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
        raise ValueError("invalid skill ID")
    roots = routing.get("skillRoots", [])
    if not isinstance(roots, list):
        raise ValueError("skillRoots must be an array")
    roots = [base / Path(p).expanduser() for p in roots]
    roots += [Path(p).expanduser() for p in os.environ.get("X2X_SKILL_ROOTS","").split(os.pathsep) if p]
    explicit = routing.get("skillPaths", {}).get(name)
    if name == "x2x-eval" and name in routing.get("skillPaths", {}):
        if not isinstance(explicit, str) or not explicit.strip():
            raise ValueError("invalid explicit x2x-eval skill path")
    if explicit:
        path = base / Path(explicit).expanduser()
        candidates = [path.parent if path.name == "SKILL.md" else path]
    else:
        candidates = [root / name for root in [*roots, ENTRY.parent]]
        if name == "x2x-eval" and ENTRY.parent.name == "x2x-migration":
            package = ENTRY.parent.parent
            candidates.append(package / "node_modules/@winson_ai/x2x-eval/x2x-eval")
            if package.parent.name == "@winson_ai":
                candidates.append(package.parent / "x2x-eval/x2x-eval")
            if package.name == "skills-x2x-migration":
                candidates.append(package.parent / "skills-x2x-eval/x2x-eval")
    index = spec["index"]
    for candidate in candidates:
        if not candidate.exists() and not candidate.is_symlink():
            continue
        root = candidate.resolve()
        file = validate(root, name, index)
        for path in (root / "SKILL.md", file):
            pinned[str(path)] = digest(path)
        if spec.get("sha256") and pinned[str(file)] != spec["sha256"]:
            raise ValueError("skill index checksum mismatch: " + name)
        return dict(skill=name, root=str(root), index=str(file), sha256=pinned[str(file)])
    return None


def discover(rules, library, routing, base, ends, pinned, warnings):
    """Resolve the matched set before reading any referenced articles."""
    requests, installed = {}, {}
    for rule, label, _, _ in rules:
        spec = rule if rule.get("kind") == "skill" else library
        if spec is library and not set(rule).intersection({"paths","search","table","catalog"}):
            continue
        name = spec["skill"]
        index = spec["index"]
        check_relative(index)
        ident = (name, index)
        if ident not in installed:
            installed[ident] = locate(spec, routing, base, pinned)
        if installed[ident]:
            if spec.get("sha256") and installed[ident]["sha256"] != spec["sha256"]:
                raise ValueError("skill index checksum mismatch: " + name)
            continue
        if not spec.get("required", True):
            warnings.append(f"optional skill unavailable: {name} ({index})")
            continue
        req = requests.setdefault(name,dict(skill=name, package=spec.get("package"),
            destination=str(ENTRY.parent / name), indexes=[], checksums={}, matches=[],
            explicitPath=bool(routing.get("skillPaths", {}).get(name))))
        if spec.get("sha256"):
            req["checksums"][index] = spec["sha256"]
        if index not in req["indexes"]:
            req["indexes"].append(index)
        req["matches"].append(dict(rule=rule["id"],side=label))
    if requests:
        raise NeedsInstall(list(requests.values()), ends)
    return {k:v for k,v in installed.items() if v}


class Library:
    def __init__(self, info, spec):
        index = Path(info["index"])
        data = json.loads(index.read_bytes())
        if (data.get("skill") != spec["skill"] or data.get("schema") != spec["schema"]
                or not isinstance(data.get("files"), dict) or not data["files"]):
            raise ValueError("incompatible knowledge index: " + str(index))
        self.root = index.parent
        self.files = data["files"]

    def article(self, rel, pinned):
        file = asset(self.root, rel)
        if rel not in self.files or not file.is_file():
            raise ValueError("incomplete knowledge skill: " + rel)
        if str(file) not in pinned:
            pinned[str(file)] = digest(file)
        if self.files[rel] != pinned[str(file)]:
            raise ValueError("knowledge checksum mismatch: " + rel)
        return file


def install(request, source, approved):
    """Install a single named skill from a trusted, unpacked directory, never from a profile."""
    name = request["skill"]
    target = ENTRY.parent / name
    source = source.expanduser().resolve()
    if request["explicitPath"]:
        raise ValueError("fix the configured skillPaths entry before installing " + name)
    if target.exists() or target.is_symlink() or source == target or source in target.parents:
        raise ValueError("refusing to replace an existing skill or copy recursively")
    if approved is None:
        if not sys.stdin.isatty():
            return False
        print(f"需要 {name}。从 {source} 复制到 {target}，不执行安装脚本。允许安装吗？[y/N]",
              file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().lower() not in ("y","yes","是"):
            return False
    elif approved != name:
        raise ValueError("approval does not match requested skill")
    if not source.is_dir():
        raise ValueError("a trusted unpacked skill directory is required")
    for file in source.rglob("*"):
        if file.is_symlink() or not (file.is_dir() or file.is_file()):
            raise ValueError("unsafe entry in installation source")
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".x2x-") as folder:
        staging = Path(folder).resolve() / name
        shutil.copytree(source, staging, symlinks=True)
        spec = json.loads(REGISTRY.read_bytes())["library"]
        for index in request["indexes"]:
            file = validate(staging, name, index)
            checksum = request["checksums"].get(index)
            if checksum and digest(file) != checksum:
                raise ValueError("skill index checksum mismatch: " + name)
            if name == spec["skill"] and index == spec["index"]:
                library = Library({"index":str(file)}, spec)
                for rel in library.files:
                    library.article(rel, {})
        if target.exists() or target.is_symlink():
            raise ValueError("skill destination already exists")
        staging.rename(target)
    return True
