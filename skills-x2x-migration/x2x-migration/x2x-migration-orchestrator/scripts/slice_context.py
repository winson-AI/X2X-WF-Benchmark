"""分片迁移的双端身份、知识路径和运行快照。"""
import json
from pathlib import Path
import tempfile

import governance as gov
import knowledge_router as router
import skill_paths
import stability


def active_baselines(route):
    """Each extension has remeasured all previously frozen channels for this path."""
    latest = route["sourceBaselines"].copy()
    for item in route.get("sourceExtensions", []):
        latest[item["pathId"]] = item["receipt"]
    return latest


def baseline_constraints(root, route, paths):
    """Use the last accepted source sample, including any approved extensions."""
    from observation_sources import MEDIA_FILES
    result = {}
    for pid, receipt in active_baselines(route).items():
        keys = set(paths[pid]["channels"]) - MEDIA_FILES
        result[pid] = dict(root=root, receipt=receipt, values=(keys, receipt["observedSha256"]))
    return result


def frozen_route(root, state):
    """Read the original route and any approved, append-only source observations."""
    path = gov.local(root, "slice-route.json")
    gov.require(gov.sha(path) == state["routeSha256"], "slice route changed")
    route = gov.read(path)
    if stamp := state.get("sourceSupplementSha256"):
        file = gov.local(root, "frozen/" + stamp + ".json")
        gov.require(gov.sha(file) == stamp, "source supplement changed")
        supplement = gov.read(file)
        route["sourceExtensions"] = supplement.get("sourceExtensions", [])
        for key in ("sourceBaselines", "pinnedFiles"):
            for name, value in supplement[key].items():
                gov.require(gov.same(route[key].setdefault(name, value), value), "source baseline replaced")
    return route


class Context:
    def __init__(self, profile):
        self.profile = profile.resolve()
        self.digest = gov.sha(self.profile)
        self.base = self.profile.parent
        self.cfg = gov.read(self.profile)
        self.adapter = self.cfg.get("sliceAdapter", "generic")
        gov.require(self.adapter in {"generic", "mobile"}, "unsupported sliceAdapter")
        self.registry = gov.read(skill_paths.REGISTRY)
        self.ends, self.pair = router.endpoints(self.cfg, self.registry)
        if self.adapter != "generic":
            match = self.registry["sliceAdapters"][self.adapter]
            gov.require(all(router.matches(self.ends[side], selectors, self.registry["aliases"])
                            for side, selectors in match.items()), "incompatible sliceAdapter")
        self.target = (self.base / gov.text(self.cfg["target"]["root"], "target.root")).resolve()
        self.source = (self.base / gov.text(self.cfg["source"]["root"], "source.root")).resolve()
        gov.require(self.target.is_dir() and self.source.is_dir(), "both project roots must exist")
        gov.require(self.source != self.target and self.source not in self.target.parents
                    and self.target not in self.source.parents, "project roots overlap")
        self.root = gov.local(self.target, self.pair["directory"])
        self.route = None
        self.project = None
        self.pinned = {}

    @staticmethod
    def knowledge_tags(contract):
        return sorted({tag for field in ("slices", "behaviorContracts")
                       for item in contract.get(field, []) for tag in item.get("knowledgeTags", [])})

    def resolve(self, contract):
        if self.route is None:
            cases = self.cfg.get("scenarios", [])
            for item in self.cfg.get("inputs", []):
                file = gov.local(self.base, item["path"])
                self.pinned[str(file)] = gov.sha(file)
                gov.require(item.get("sha256", self.pinned[str(file)]) == self.pinned[str(file)],
                            "input digest mismatch")
                if item["kind"] == "cases":
                    cases = json.loads(file.read_bytes())
            self.route = router.resolve(self.cfg, cases, self.base, self.pinned,
                                        strict=True, query=self.knowledge_tags(contract))
        return self.route

    def knowledge(self, contract):
        docs = self.resolve(contract)["documents"]
        by_tag = {}
        for doc in docs:
            if "path" in doc:
                for tag in (doc["id"], doc["side"] + ":" + doc["id"]):
                    by_tag.setdefault(tag, set()).add(doc["path"])
        selected = {key: next(iter(paths)) for key, paths in by_tag.items() if len(paths) == 1}
        for tag, key in self.registry.get("sliceAliases", {}).items():
            if key in selected:
                selected[tag] = selected[key]
        return selected

    def materialize(self, contract):
        route = self.resolve(contract)
        if route["pending"] or any("entries" in d for d in route["documents"]):
            folder = Path(tempfile.mkdtemp(prefix="knowledge-", dir=self.root))
            router.materialize(route, {"timeoutSeconds":60, **self.cfg}, self.base, folder, self.pinned)
        return route

    def freeze(self, contract, write):
        route = self.materialize(contract)
        gov.require("planning" in self.cfg or not self.cfg.get("metricPolicy"),
                    "metricPolicy requires planned slices; use explicit acceptanceGoals for manual paths")
        sampling = stability.policy(self.cfg)
        if sampling["finalSamples"] > 1:
            route["targetSampling"] = sampling
        for item in contract.get("sourceEvidence", []):
            if item.get("path") and item.get("sha256"):
                source = gov.local(self.source, item["path"])
                gov.require(gov.sha(source) == item["sha256"], "changed source evidence")
                self.pinned[str(source)] = item["sha256"]
        route.update(profileSha256=self.digest, pinnedFiles=self.pinned, sliceAdapter=self.adapter)
        snapshot = gov.local(self.root, "slice-route.json")
        write(snapshot, route)
        return gov.sha(snapshot)

    def verify(self, state):
        gov.require(state["profileSha256"] == self.digest and self.pair == state["artifactPair"],
                    "profile or migration direction changed")
        self.route = frozen_route(self.root, state)
        if stamp := state.get("iterationSha256"):
            gov.require(gov.sha(gov.local(self.root, "frozen/" + stamp + ".json")) == stamp,
                        "iteration assessment changed")
        plan = gov.plan_for(self.root, state) if "planning" in self.cfg else None
        # Re-discover missing skill indexes before reading pinned files on resume.
        for skill in self.route["skills"]:
            if not Path(skill["index"]).is_file():
                project = plan["planning"] if plan else {}
                files = (dict(source=list(project["sources"]), target=list(project["target"]["files"]))
                         if project else None)
                router.resolve(self.cfg, list(project.get("cases", {}).values()), self.base, {},
                               detected_files=files, query=self.route["topics"])
                raise ValueError("restore the frozen skill index at " + skill["index"])
        for name, digest in self.route["pinnedFiles"].items():
            path = Path(name)
            gov.require(path.resolve() == path and gov.sha(path) == digest, "frozen input changed: " + name)
        if plan:
            from slice_planning import verify_inputs
            import scope_audit
            from implementation_trace import task_writes
            verify_inputs(plan, self.target)
            scope_audit.verify(self.cfg, self.base, plan["planning"], writes=task_writes(plan["tasks"]))
