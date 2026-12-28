"""双端知识与环境路由器，解析技能内资料、显式知识源和已审核的端侧适配器。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import skill_paths
import dom_knowledge
import capability_plan
import case_quality
import governance as gov

SIDES = ("source", "target")
STAGES = ("analysis", "generation", "verification", "diagnosis")
FIELDS = ("platform", "language", "framework", "runtime", "buildSystem", "variant")


def values(value):
    return value if isinstance(value, list) else [value] if value else []


def key(value):
    return re.sub(r"[\s_.:/-]", "", str(value).casefold())


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def describe(end, registry):
    aliases = registry["aliases"]
    def canonical(name):
        return aliases.get(key(name), key(name))

    result = {k: {canonical(v) for v in values(end.get(k)) + values(end.get(k+"s"))}
              for k in FIELDS}
    files = end.get("files", [])
    for field, patterns in registry["infer"].items():
        if not result[field]:
            result[field].update(val for suffix, val in patterns.items()
                                 if any((suffix in "/" + f.lower() if "/" in suffix else f.lower().endswith(suffix)) for f in files))
    for _ in range(len(registry["implies"])):
        before = {k: set(v) for k, v in result.items()}
        for name, additions in registry["implies"].items():
            if name in result["framework"] | result["runtime"]:
                for field, val in additions.items():
                    if field == "framework" or not result[field]:
                        result[field].add(val)
        if result == before:
            break
    sdk = end.get("sdk")
    if sdk is not None and str(sdk).isdecimal():
        sdk = int(sdk)
    return {field: sorted(v) for field, v in result.items()} | {"sdk": sdk}


def artifact_id(config, end, registry):
    """Use explicit IDs for ambiguous stacks and preserve the direction of the pair."""
    if "artifactId" in config:
        value = config["artifactId"]
        if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", value):
            raise ValueError("invalid artifactId: use a lowercase ASCII slug")
        return value
    for rule in registry["artifactIds"]:
        for tag, short in rule["names"].items():
            if tag in end[rule["field"]]:
                return short
    for field in ("framework", "language", "runtime", "platform"):
        if end[field]:
            value = "-".join(end[field])
            if re.fullmatch(r"[a-z][a-z0-9-]{0,39}", value):
                return value
            return "id-" + hashlib.sha256(value.encode()).hexdigest()[:12]
    raise ValueError("missing endpoint identity: supply artifactId")


def matches(end, match, aliases):
    for field, expected in match.items():
        if field not in FIELDS:
            raise ValueError("unknown route selector: " + field)
        if not any(aliases.get(key(v), key(v)) in end[field] for v in values(expected)):
            return False
    return True


def environment(cfg, side, end, registry, strict):
    routing = cfg.get("routing", {})
    options = []
    for item in routing.get("environments", []):
        if item["side"] not in (*SIDES, "both"):
            raise ValueError("invalid environment side")
        selector = item.get("match", {})
        if item["side"] in (side, "both") and matches(end, selector, registry["aliases"]):
            options.append((len(selector), item))
    options.sort(key=lambda entry: -entry[0])
    if len(options) > 1 and options[0][0] == options[1][0]:
        raise ValueError("ambiguous environment: " + side)
    chosen = options[0][1] if options else {}
    plugins = cfg.setdefault("plugins", {})
    for role, argv in chosen.get("hooks", {}).items():
        if role not in ("analyze","prepare","build","run","observe"):
            raise ValueError("invalid environment hook: " + role)
        plugins.setdefault(side + "." + role, argv)
    tools = {name for row in registry["tools"] if matches(end, row["match"], registry["aliases"])
             for name in row["tools"]}
    required = set(chosen.get("tools", []))
    found = {name: shutil.which(sys.executable if name == "{python}" else name)
             for name in sorted(tools | required)}
    missing = sorted(name for name in required if not found[name])
    if strict and missing:
        raise ValueError(side + " missing environment tools: " + ", ".join(missing))
    return dict(id=chosen.get("id", "profile"), tools=found, missing=missing,
                device=cfg[side].get("device", chosen.get("device")),
                hooks=sorted(r for r in plugins if r.startswith(side + ".")),
                capabilities=cfg[side].get("capabilities", []))


def search(rule, tokens, library):
    """Match small standalone articles by basename or explicit subject."""
    hits = []
    for rel in library.files:
        if not rel.startswith(rule["search"] + "/") or not rel.endswith(".md"):
            continue
        stem = Path(rel).stem
        names = {key(stem), key(re.split(r"[（ (：装]", stem)[0])}
        names.update(key(n) for n in re.findall(r"@[A-Za-z0-9]+", stem))
        if names & tokens:
            hits.append(rel)
    return hits


def catalog(file, tokens, sdk, warnings):
    data = json.loads(file.read_bytes())
    hits = []
    sdk = sdk if type(sdk) is int else None
    for record in data["entries"]:
        name = key(record["name"])
        names = {name, key(record.get("gav","")), key(record.get("title",""))}
        members = record.get("versions", {})
        wanted = {k:v for k,v in members.items() if name + key(k) in tokens or
                  (key(k) in tokens and "." in k)}
        detail = {k:v for k,v in record.get("details", {}).items() if key(k) in tokens}
        symbols = [s for s in record.get("symbols", []) if name + key(s) in tokens or
                   ("." in s and key(s) in tokens)]
        if not (tokens & names or wanted or detail or symbols):
            continue
        if record.get("conflict"):
            warnings.append("conflicting snapshots: " + record["name"] + " " + record["url"])
            continue
        row = {k:v for k,v in record.items() if k not in ("details","versions","symbols")}
        row["snapshot"] = data["snapshot"]
        required = max([record.get("minSdk", 0), *wanted.values()])
        if sdk is not None and required > int(sdk):
            warnings.append(f"requires SDK {required}: " + record["name"])
            continue
        if symbols:
            row["symbols"] = symbols
        if detail:
            row["details"] = detail
        if wanted:
            row["versions"] = wanted
        elif members:
            row["versions"] = {k:v for k,v in members.items() if sdk is None or v <= int(sdk)}
        hits.append(row)
    return hits


def table(file, tokens):
    direct, related = [], []
    title, header = "", ""
    for line in file.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            title = line.lstrip("# ")
        if not line.startswith("|"):
            header = ""
        elif not header:
            header = line
        elif not re.fullmatch(r"[-: |]+",line):
            cols = line.split("|")
            names = {key(s.strip(" " + chr(96))) for s in cols[1:3]}
            row = dict(section=title, header=header, row=line)
            if names & tokens:
                direct.append(row)
            elif any(key(t) in tokens for t in re.findall(r"[\w@./:-]+", title) if len(t)>2):
                related.append(row)
    return direct + related


def endpoints(cfg, registry):
    ends = {s: describe(cfg[s], registry) for s in SIDES}
    pair = {side: artifact_id(cfg[side], ends[side], registry) for side in SIDES}
    pair["directory"] = "." + pair["source"] + "2" + pair["target"]
    return ends, pair


def resolve(cfg, cases, base, pinned, strict=False, query="", *, detected_files=None):
    index = skill_paths.REGISTRY
    pinned[str(index)] = fingerprint(index)
    registry = json.loads(index.read_bytes())
    ends, pair = endpoints(cfg, registry)
    # Discovery refines knowledge and tool matching. The declared pair keeps
    # control directories stable when generation adds files to an empty target.
    for side, files in (detected_files or {}).items():
        if "files" not in cfg[side]:
            ends[side] = describe(dict(cfg[side], files=files), registry)
    routing = cfg.get("routing", {})
    topics = values(routing.get("topics")) + values(query)
    signals = [cfg.get("scope"), cfg.get("design"), *topics]
    for c in cases:
        signals.extend([c.get("feature"), c.get("requirement"), c.get("channels"), c.get("actions")])
        if c.get("ui"):
            signals.append("ui")
    text = json.dumps(signals, ensure_ascii=False).casefold()
    terms = {}
    for label in (*SIDES, "pair", "shared"):
        deps = cfg[label].get("dependencies", []) if label in SIDES else []
        if not isinstance(deps, (dict,list)):
            raise ValueError("dependencies must be a list or object")
        signals_text = text + " " + json.dumps(deps, ensure_ascii=False).casefold()
        tokens = {key(t) for t in re.findall(r"[\w@./:-]+", signals_text)}
        tokens.update(key(t) for t in topics + list(deps))
        tokens.update(key(t) for t in re.findall(r"[A-Za-z@][A-Za-z0-9@_.:/-]*", signals_text))
        tokens.discard("")
        terms[label] = signals_text, tokens
    warnings, selected, pending = [], {}, []
    registrations = {}

    # One document may be registered for different stages or case scopes.
    # Keep reviewed experience exclusive even when a provider uses another ID.
    def select_file(doc):
        key = (doc["side"], doc["path"])
        if key in registrations and "reviewed" in (registrations[key], doc["kind"]):
            raise ValueError("duplicated experience document")
        registrations[key] = doc["kind"]
        selected[(*key, doc["id"])] = doc

    matched = []
    providers = routing.get("providers", [])
    ids = [p["id"] for p in providers]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate provider id")
    for provider in providers:
        if provider.get("kind") == "skill" and set(provider) & {"command", "path"}:
            raise ValueError("skill providers only support a relative index")
        if provider.get("match") and provider.get("side") in ("shared", "pair"):
            raise ValueError("match requires an endpoint or both")
        if set(provider) & {"paths","catalog","search","table"}:
            raise ValueError("use path or command for providers")
    for rule in registry["rules"] + providers:
        side = rule.get("side", "both" if rule.get("match") else "shared")
        if side not in (*SIDES, "pair", "both", "shared"):
            raise ValueError("invalid knowledge side")
        if side == "pair" and not all(matches(ends[s], rule[s], registry["aliases"]) for s in SIDES):
            continue
        for label in SIDES if side == "both" else [side]:
            end = ends.get(label, {})
            if rule.get("match") and (not end or not matches(end, rule["match"], registry["aliases"])):
                continue
            signals_text, tokens = terms[label]
            if rule.get("topics") and not any(
                key(t) in tokens or (not t.isascii() and t in signals_text) for t in rule["topics"]
            ):
                continue
            matched.append((rule, label, end, tokens))

    spec = registry["library"]
    installed = skill_paths.discover(matched, spec, routing, base, ends, pinned, warnings)
    info = installed.get((spec["skill"], spec["index"]))
    library = skill_paths.Library(info, spec) if info else None
    env = {s: environment(cfg, s, ends[s], registry, strict) for s in SIDES}
    for rule, label, end, tokens in matched:
        stages = rule.get("stages", list(STAGES))
        if not isinstance(stages, list) or not stages or not all(s in STAGES for s in stages):
            raise ValueError("invalid knowledge stages")
        item = dict(id=rule["id"], side=label, stages=stages, kind=rule.get("kind","reference"),
                    evidence="E1", priority=rule.get("priority", 50))
        if "scope" in rule:
            item["scope"] = capability_plan.scope(rule["scope"])
            item["applicableCaseIds"] = sorted({case["id"] for case in cases
                                                if case.get("id") and capability_plan.applies(item, case)})
        if "version" in rule:
            item["version"] = rule["version"]
        if item["kind"] == "skill":
            hit = installed.get((rule["skill"], rule["index"]))
            if hit:
                select_file(dict(item, skill=hit["skill"], path=hit["index"], sha256=hit["sha256"]))
            continue
        if set(rule) & {"paths", "search", "table", "catalog"}:
            item["skill"] = spec["skill"]
        if "table" in rule or "catalog" in rule:
            rel = rule.get("table") or rule["catalog"]
            if not tokens:
                continue
            file = library.article(rel, pinned)
            hits = (table(file, tokens) if "table" in rule else
                    catalog(file, tokens, end.get("sdk"), warnings))
            if hits:
                if len(hits) > 16:
                    warnings.append("showing first 16 matches: " + rel)
                selected[label, rel] = dict(item, origin=rel, sourceSha256=pinned[str(file)],
                                            entries=hits[:16])
            continue
        if "paths" in rule or "search" in rule:
            paths = list(rule.get("paths", []))
            if "search" in rule:
                paths += search(rule, tokens, library)
            for rel in paths:
                file = library.article(rel, pinned)
                selected[label, rel] = dict(item, path=str(file), sha256=pinned[str(file)])
            continue
        if item["kind"] == "reviewed":
            from reviewed_knowledge import review
            if label != "pair" or "command" in rule or not rule.get("sha256"):
                raise ValueError("reviewed experience requires a pinned pair document")
            file = (base / rule["path"]).resolve()
            if fingerprint(file) != rule["sha256"]:
                raise ValueError("invalid or duplicated experience document")
            target = cfg["target"].get("root")
            active = (base / target / pair["directory"]).resolve() if target else None
            proof = review(rule, file, base, ends, values(routing.get("topics")), active=active)
            if fingerprint(file) != rule["sha256"]:
                raise ValueError("experience review changed")
            pinned[str(file)] = rule["sha256"]
            select_file(dict(item, path=str(file), sha256=rule["sha256"], **proof))
            continue
        if item["kind"] not in ("wiki","third-party","web","mcp","local","sdk"):
            raise ValueError("unsupported provider kind")
        item.update(citation=rule.get("citation"), version=rule.get("version"))
        if ("path" in rule) == ("command" in rule):
            raise ValueError("choose exactly one provider path or command")
        if "path" in rule:
            file = (base / rule["path"]).resolve()
            if file.is_file() and file.stat().st_size:
                pinned[str(file)] = fingerprint(file)
                if rule.get("sha256", pinned[str(file)]) != pinned[str(file)]:
                    raise ValueError("provider checksum mismatch: " + rule["id"])
                select_file(dict(item, path=str(file), sha256=pinned[str(file)]))
                continue
        elif rule.get("command") and routing.get("allowNetwork") is True:
            cmd = rule["command"]
            if not isinstance(cmd, list) or not all(isinstance(a,str) and a for a in cmd):
                raise ValueError("expected provider argv")
            for arg in cmd:
                if arg.startswith("{base}/"):
                    file = (base / arg[7:]).resolve()
                    if file.is_file():
                        pinned[str(file)] = fingerprint(file)
                    elif strict and rule.get("required"):
                        raise ValueError("missing provider adapter: " + rule["id"])
            if "sha256" in rule:
                gov.require(isinstance(rule["sha256"], str) and re.fullmatch("[a-f0-9]{64}", rule["sha256"]),
                            "invalid provider digest")
                item["sha256"] = rule["sha256"]
            pending.append(dict(item, required=rule.get("required",False)))
            continue
        message = "provider unavailable or disabled: " + rule["id"]
        if strict and rule.get("required"):
            raise ValueError(message)
        warnings.append(message)
    # A deferred document may be referenced only by a predeclared content digest.
    snapshots = [dict(item, deferred=True) for item in pending if item.get("sha256")]
    bindings = dom_knowledge.resolve(routing.get("domKnowledge", {}), [*selected.values(), *snapshots], ends)
    return dict(ends=ends, artifactPair=pair, environments=env, skills=list(installed.values()),
                **({"domKnowledge": bindings} if bindings else {}),
                documents=sorted(selected.values(), key=lambda r:r["priority"]),
                pending=pending, warnings=warnings, topics=topics,
                browser=cfg.get("policy",{}).get("browserVerification",{}).get("mode","cli"))


def materialize(plan, cfg, base, out, pinned, *, source_only=False):
    """Only run explicitly enabled argv. Reuse the same snapshots on browser fallback."""
    for i, doc in enumerate(plan["documents"]):
        if "entries" in doc:
            file = out / f"selection-{i}.json"
            file.write_text(json.dumps(doc.pop("entries"), ensure_ascii=False, indent=2), encoding="utf-8")
            pinned[str(file)] = fingerprint(file)
            doc.update(path=str(file), sha256=pinned[str(file)])
    providers = {p["id"]:p for p in cfg.get("routing",{}).get("providers", [])}
    for i, item in enumerate(plan["pending"]):
        if source_only and item["side"] == "target":
            continue
        rule = providers[item["id"]]
        ref = item["side"] + ":" + item["id"]
        if any(isinstance(check, dict) and ref in check.get("refs", [])
               and (not source_only or check.get("side") == "source")
               for check in cfg.get("routing", {}).get("executionChecks", [])):
            gov.require(item.get("sha256"), "pin execution knowledge before collection: " + ref)
        args = [a.replace("{base}", str(base)).replace("{python}", sys.executable) for a in rule["command"]]
        request = dict(ends=plan["ends"], topics=plan["topics"], side=item["side"])
        try:
            proc = subprocess.run(args, cwd=out, input=json.dumps(request).encode(),
                                  capture_output=True, timeout=min(cfg["timeoutSeconds"], 60), check=True)
            reply = gov.strict_json(proc.stdout)
            if not isinstance(reply, dict) or not all(isinstance(reply.get(k),str) and reply[k].strip()
                                                      for k in ("text","citation")) or len(proc.stdout)>1048576:
                raise ValueError("invalid provider reply")
            case_quality.completed(reply)
            if item["version"] and reply.get("version") != item["version"]:
                raise ValueError("provider version mismatch")
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            message = "failed provider: " + item["id"]
            if item["required"]:
                raise ValueError(message) from exc
            plan["warnings"].append(message)
            continue
        file = out / f"reference-{i}.md"
        file.write_text(reply["text"], encoding="utf-8")
        pinned[str(file)] = fingerprint(file)
        if rule.get("sha256", pinned[str(file)]) != pinned[str(file)]:
            raise ValueError("provider checksum mismatch: " + rule["id"])
        plan["documents"].append(dict(item, path=str(file), citation=reply["citation"],
                                      version=reply.get("version"), sha256=pinned[str(file)]))
    plan["pending"] = []
    plan["documents"].sort(key=lambda r:r["priority"])


def assignment(documents, case, stage, side=None):
    allowed = {"source","shared"} if side == "source" else {"target","pair","shared"} if side == "target" else None
    return [d for d in documents if stage in d["stages"] and (not allowed or d["side"] in allowed)
            and (capability_plan.applies(d, case) if case is not None else not d.get("scope"))]


def for_hook(context, plan, role, case=None, *, cases=()):
    side, _, action = role.partition(".")
    stage = {"analyze":"analysis", "generate":"generation", "propose":"generation", "diagnose":"diagnosis"}.get(
        action or role, "verification")
    if side in SIDES and action in ("build", "run"):
        adapters = {c["id"]: binding for c in cases if (binding := capability_plan.select(plan, c, side))}
        if adapters:
            context = dict(context, executionByCase=adapters)
    docs = assignment(plan["documents"], case, stage, side)
    if case is None and cases:
        scoped = [d for d in plan["documents"] if d.get("scope")]
        tasks = {c["id"]: assignment(scoped, c, stage, side) for c in cases}
        if any(tasks.values()):
            context = dict(context, knowledgeByCase=tasks)
    documents = list(context["documents"])
    seen = {d["path"] for d in documents}
    for doc in docs:
        if doc["path"] not in seen:
            documents.append(doc)
            seen.add(doc["path"])
    return dict(context, knowledge=docs, documents=documents,
                environments=plan["environments"], routeWarnings=plan["warnings"])
