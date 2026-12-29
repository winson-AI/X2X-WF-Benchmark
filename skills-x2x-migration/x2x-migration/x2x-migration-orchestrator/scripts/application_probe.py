"""Bind adapter instrumentation to immutable production locations and the current execution."""
from pathlib import Path
import re

import governance as gov
import workflow_contract as contract


def check_site(root, site):
    path = gov.local(root, site["file"])
    lines = path.read_text(encoding="utf8").splitlines()
    gov.require(site["symbol"].strip() == site["symbol"] and "\n" not in site["symbol"], "invalid source symbol")
    i = site["line"]
    gov.require(type(i) is int and 1 <= i <= len(lines) and gov.sha(path) == site["sha256"]
                and re.search(r"(?<!\w)" + re.escape(site["symbol"]) + r"(?!\w)", lines[i-1]),
                "unresolved application probe location")


def preflight(spec, cfg, base, *, source_only=False):
    for info in spec.get("motionBindings", {}).values():
        if "site" in info:
            check_site((Path(base)/cfg["source"]["root"]).resolve(), info["site"])
            gov.require(info["site"]["file"] in cfg["source"]["files"], "motion site outside source inventory")
    if "applicationProbe" not in spec:
        return
    for side in ("source",) if source_only else ("source","target"):
        root = (Path(base)/cfg[side]["root"]).resolve()
        for chain in spec["applicationProbe"][side].values():
            for site in chain:
                check_site(root, site)
                if cfg[side].get("files"):
                    gov.require(site["file"] in cfg[side]["files"], "probe outside declared source inventory")


def verify(spec, side, row, ctx, run):
    plan = spec.get("applicationProbe")
    trace = row.get("applicationTrace")
    if not plan:
        gov.require(trace is None, "undeclared application trace")
        return
    gov.require(isinstance(trace,dict) and ctx and run and all(
        gov.same(trace.get(k), v) for k,v in dict(ctx,runId=run).items()), "stale application trace")
    gov.require(trace["probeBuild"] == ctx["buildSha256"] and "logic" in row["observations"]
                and trace["probeOutcome"] == gov.digest(row["observations"]["logic"]), "unbound business result")
    contract.verify_probe(plan, side, trace, row["timingEvidence"]["steps"])
