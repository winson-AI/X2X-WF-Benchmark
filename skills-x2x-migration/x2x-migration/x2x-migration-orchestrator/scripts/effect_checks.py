"""Plan source-side state observations without assuming a target storage or UI technology."""
import hashlib
import re

import case_quality
import governance as gov
import source_flow


def plan(root, sources, cases, facts, declarations):
    """Bind source hints and reviewed adapter evidence to an entry or an independently traced call."""
    gov.require(isinstance(declarations, list), "sourceEffects must be a list")
    cache, stores, checks, anchors = {}, {}, {}, {}

    def inspect(name):
        if name not in cache:
            raw = gov.local(root, name).read_bytes()
            gov.require(hashlib.sha256(raw).hexdigest() == sources[name], "changed effect source")
            cache[name] = source_flow.functions(name, raw), len(raw.splitlines())
        return cache[name]

    def add(cid, file, line, key, fid=None, **extra):
        item = dict(file=file, line=line, sha256=sources[file], key=key, **extra)
        if fid:
            item.update(factRef=fid, channel="fact:" + fid)
        else:
            item.update(channel="effect:" + key)
        rows = checks.setdefault(cid, [])
        if item not in rows:
            rows.append(item)

    for case in cases:
        cid = case["id"]
        anchor = anchors[cid] = case.get("anchor") or {}
        entries = [(None, anchor)] + [(fid, row) for fid, row in facts.get(cid, {}).items() if row["kind"] == "trace"]
        for fid, entry in entries:
            name = entry.get("file")
            if name not in sources:
                continue
            symbol = entry.get("symbol")
            if (name, symbol) not in stores:
                functions, _ = inspect(name)
                fn = functions.get(symbol)
                stores[name, symbol] = sorted(source_flow.writes(fn)) if fn else []
            for line, key in stores[name, symbol]:
                add(cid, name, line, key, fid, kind="state")

    for row in declarations:
        required = {"caseId", "file", "sha256", "line", "key", "kind", "evidence"}
        gov.require(isinstance(row, dict) and required <= row.keys() <= required | {"factRef"}
                    and isinstance(row["caseId"], str) and row["caseId"] in anchors, "invalid source effect")
        cid, name, line = row["caseId"], row["file"], row["line"]
        fid = row.get("factRef")
        site = anchors[cid]
        if "factRef" in row:
            site = facts.get(cid, {}).get(gov.text(fid, "effect fact"), {})
            gov.require(site.get("kind") == "trace", "effect requires traced fact")
        gov.require(isinstance(name, str) and name in sources and site.get("file") == name
                    and row["sha256"] == sources[name] and type(line) is int and 0 < line <= inspect(name)[1],
                    "unbound source effect")
        for field in ("key", "kind"):
            gov.require(re.fullmatch(r"[\w.-]+", gov.text(row[field], field)), "invalid effect field")
        case_quality.evidence_text(row["evidence"], "effect evidence")
        add(cid, name, line, row["key"], fid, kind=row["kind"], evidence=row["evidence"])
    return checks


def coverage(project, paths, specs, behavior, current, effects=None):
    channels = {s["id"]: s.get("channels", []) for s in specs}
    verified = {(r["pathId"], r["factRef"]): r["status"] for r in behavior}
    result = []
    for path in paths:
        pid, cid = path["id"], path["caseId"]
        for check in project.get("effectChecks", {}).get(cid, []):
            status, calls = "UNVERIFIED", []
            if current and path["status"] == "PASS":
                if "factRef" in check:
                    fid = check["factRef"]
                    status = verified.get((pid, fid), "MISSING")
                    calls = (effects or {}).get(pid, {}).get(fid, {}).get(check["key"], [])
                    if calls:
                        status = next((s for s in ("DIFFERENCE", "MISSING") if s in calls), "VERIFIED")
                else:
                    status = "VERIFIED" if check["channel"] in channels[pid] else "MISSING"
            result.append(dict(pathId=pid, caseId=cid, key=check["key"], kind=check["kind"],
                               channel=check["channel"], status=status, calls=calls))
    return result
