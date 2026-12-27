"""Source-owned planning and loss-aware projection from both native transports."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration" / "x2x-migration-orchestrator" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

try:
    from PIL import Image
except ImportError:
    Image = None

import app_content
import eval_handoff
import evaluation_feedback as feedback
import evaluation_projection as projection
import governance as gov
import metric_observations as observations
import metric_plan


SIDES = ("source", "target")


def action_spec():
    return dict(id="feed:open", actions=[dict(type="click", target="open")],
                actionChecks=[dict(id="expand", source=dict(id="open"), target=dict(id="details"))],
                channels=["screenshot", "after", "tree"], input={"item": 1})


class Plans(unittest.TestCase):
    def test_roi_step_and_required_obligations_follow_source(self):
        spec = action_spec()
        spec["visualChecks"] = dict(maxChangedPixelRatio=.1, deltaThreshold=7,
                                    regions=[dict(id="card", bounds=[2, 1, 7, 6], maxChangedPixelRatio=.01)])
        spec["acceptanceGoals"] = [dict(metric="checkpointDeltaMs", id="latency", step="expand", threshold=50)]
        external = [dict(metric="changedPixelRatio", frame="after", region="card", threshold=.005)]
        self.assertEqual(projection.step_ids(spec), ["expand"])
        rows = projection.plan_goals(spec, external)
        self.assertEqual(projection.resolve_goals(spec, external), rows[:1])
        self.assertEqual(rows[0], dict(state=spec["id"], metric="changedPixelRatio", frame="after",
                                       region=[2, 1, 5, 5], threshold=.005, deltaThreshold=7))
        self.assertEqual(sum(r["metric"] == "changedPixelRatio" for r in rows), 4)
        self.assertTrue(all(r["state"] == "feed:open" for r in rows))
        self.assertIn(dict(metric="checkpointDeltaMs", stepId="expand", state=spec["id"], threshold=50), rows)
        self.assertIn(dict(metric="stepEffect", stepId="expand", state=spec["id"]), rows)
        self.assertIn(dict(metric="boundsMatchRatio", state=spec["id"]), rows)
        self.assertIn(dict(metric="pixelmatch.ratio", state=spec["id"]), rows)
        self.assertEqual(external[0]["region"], "card")
        for invalid in (external * 2, [dict(external[0], region="missing")],
                        [dict(metric="stepEffect", step="ghost")],
                        [dict(metric="stepEffect", step="expand", stepId="expand")],
                        [dict(metric="pixelmatch.ratio", threshold=.1)],
                        [dict(metric="pixelmatch.ratio", state="other")]):
            with self.assertRaises(ValueError):
                projection.plan_goals(spec, invalid)

    def test_component_mapping_does_not_turn_groups_or_final_dom_into_initial_nodes(self):
        spec = dict(id="region/more", layoutChecks=dict(components=[
            dict(id="buy", source=[dict(id="purchase")], target=[dict(id="cta")])]))
        goal = dict(metric="maxSizeDelta", component="buy", threshold=2)
        row, = projection.resolve_goals(spec, [goal])
        self.assertEqual((row["component"], row["targetComponent"]), ("purchase", "cta"))
        self.assertTrue(row["state"].startswith("case-"))
        with self.assertRaises(ValueError):
            projection.resolve_goals(dict(spec, actions=["tap"]), [goal])
        spec["layoutChecks"]["components"][0]["target"].append(dict(id="extra"))
        with self.assertRaises(ValueError):
            projection.resolve_goals(spec, [goal])


@unittest.skipIf(Image is None, "Pillow unavailable")
class Projection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.spec = dict(id="feed", channels=["screenshot", "tree"], input={"item": 1})
        self.base = {s: self.root / s for s in SIDES}
        self.bindings = {s: dict(runId=s + "-run", verificationId=s + "-ticket",
                                 caseId="feed", buildSha256=gov.digest(s),
                                 inputSha256=gov.digest(self.spec["input"])) for s in SIDES}
        self.pair = {}
        for s in SIDES:
            self.base[s].mkdir()
            Image.new("RGB", (32, 64), color="red").save(self.base[s] / "screen.png")
            self.pair[s] = dict(self.bindings[s], side=s, stable=True, viewport=[32, 64],
                                observations=dict(screenshot="screen.png", tree=dict(id="root", bounds=[0, 0, 32, 64])),
                                consumedInput=self.spec["input"])

    def apply(self, *, goals=None, channels=None, folder="work", single=True):
        goals = goals or []
        self.work = self.root / folder
        state = projection.project(self.work, self.spec, self.pair, self.base, run_id="batch", goals=goals,
                                   bindings=self.bindings, channels=channels, single=single)
        plan = dict(goals=projection.plan_goals(self.spec, goals))
        doc = eval_handoff.build_handoff("batch", [state], metric_plan=plan, base_dir=self.work)
        self.rules = metric_plan.compile_plan(doc)["rules"]
        self.item = doc["states"][0]
        return self.item

    def read(self, side, key):
        name = self.item["artifacts"][side][key]
        return gov.read(self.work / "ends" / side / name)

    def test_clipped_private_and_repeated_nodes_keep_distinct_source_identities(self):
        self.spec["layoutChecks"] = dict(components=[
            dict(id="buy", source=[dict(id="go", itemKey="b")], target=[dict(id="open", itemKey="b")])])
        for side, name in zip(SIDES, ("go", "open")):
            children = [dict(id=name, role="button", bounds=[1, 2, 5, 6], itemKey=item)
                        for item in ("a", "b")]
            children += [dict(id="partial", bounds=[-2, 1, 7, 9]),
                         dict(id="hidden", bounds=[33, 0, 40, 1]),
                         dict(password=True, text="secret", bounds=[3, 3, 9, 19])]
            self.pair[side]["observations"]["tree"] = dict(children=children)
        original = deepcopy(self.pair)
        item = self.apply(goals=[dict(metric="maxPositionDelta", component="buy", threshold=0)])
        self.assertEqual(self.pair, original)
        self.assertEqual(item["executionBindings"], self.bindings)
        trees = {s: self.read(s, "dom") for s in SIDES}
        for side, doc in trees.items():
            self.assertNotIn("secret", str(doc))
            self.assertEqual(len(doc["nodes"]), 3)
            first, second, clipped = doc["nodes"]
            self.assertNotEqual(first["id"], second["id"])
            self.assertEqual(first["bounds"], [1/32, 2/64, 4/32, 4/64])
            self.assertEqual(clipped["bounds"], [0, 1/64, 7/32, 8/64])
            self.assertEqual(clipped["fullBoundsPx"], [-2, 1, 9, 8])
            self.assertNotIn("id", clipped)
        ratio = next(r for r in self.rules if r["metric"] == "maxPositionDelta")
        self.assertEqual(observations.component(ratio, trees)["value"], 0)

    def test_slice_media_are_reopened_and_never_replaced_by_inline_business_data(self):
        for side in SIDES:
            row = self.pair[side]
            root = self.base[side]
            (root / "tree.json").write_text(json.dumps(row["observations"]["tree"]))
            row["observations"] = {"result": "ok"}
            for key, name in (("screenshot", "screen.png"), ("tree", "tree.json")):
                row[key] = dict(path=name, sha256=gov.sha(root / name))
        self.spec["plannedCaseId"] = "source-feed"
        item = self.apply(single=False)
        self.assertIn("dom", item["artifacts"]["source"])
        self.assertEqual(item["digests"]["source"]["screenshot"], self.pair["source"]["screenshot"]["sha256"])
        self.pair["target"]["tree"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "raw evidence"):
            self.apply(folder="changed", single=False)

    def test_app_content_and_jpeg_retain_raw_provenance(self):
        self.spec["visualChecks"] = dict(statusBarPx=dict(source=4, target=9))
        self.spec["acceptanceGoals"] = [dict(metric="maxDelta", id="video-only", frame="intermediate", threshold=2)]
        for side, row in self.pair.items():
            space = app_content.geometry(self.spec, side, row["viewport"])
            path = self.base[side] / "screen.jpg"
            Image.new("RGB", tuple(space["rawViewport"]), color="red").save(path)
            row["observations"]["screenshot"] = path.name
            row["captureSpace"] = dict(space, source="runtime-window", stable=True,
                                       captures=dict(screenshot=gov.sha(path)))
        item = self.apply()
        self.assertEqual(item["evidence"]["source"]["nativeOnlyGoals"], ["video-only"])
        for side in SIDES:
            self.assertEqual(self.read(side, "dom")["coordinateSpace"], "app-content")
            self.assertEqual(item["captureSpace"][side]["contentViewport"], [32, 64])
            self.assertNotEqual(item["digests"][side]["screenshot"], gov.sha(self.base[side] / "screen.jpg"))
            self.assertEqual(item["evidence"][side]["nativeDigests"]["screenshot"],
                             gov.sha(self.base[side] / "screen.jpg"))
        self.pair["source"]["captureSpace"]["captures"]["screenshot"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "capture digest"):
            self.apply(folder="stale")

    def test_cross_end_file_reuse_and_mixed_runs_fail_before_delivery(self):
        self.pair["source"]["runId"] = "bad"
        with self.assertRaisesRegex(ValueError, "runId"):
            self.apply()
        self.pair["source"]["runId"] = self.bindings["source"]["runId"]
        self.base["target"] = self.base["source"]
        with self.assertRaisesRegex(ValueError, "reused"):
            self.apply()

    def _actions(self):
        self.spec = action_spec()
        self.spec["channels"].append("video")
        for s in SIDES:
            row = self.pair[s]
            row["caseId"] = self.bindings[s]["caseId"] = self.spec["id"]
            row["observations"].update(after="after.png", video="capture.mp4")
            Image.new("RGB", (32, 64), color="blue").save(self.base[s] / "after.png")
            (self.base[s] / "capture.mp4").write_bytes(b"opaque video: forwarding test only")
            before = dict(id=self.spec["actionChecks"][0][s]["id"], bounds=[1, 2, 3, 4])
            after = row["observations"]["tree"]
            step = dict(id="expand", triggerAt=25, executed=True, triggerId="event",
                        command=dict(action=self.spec["actions"][0], receiver=self.spec["actionChecks"][0][s]),
                        before=dict(id="initial", sha256=gov.digest(before)),
                        after=dict(id="opened", sha256=gov.digest(after)))
            frames = [dict(id="initial", tree=before, at=10),
                      dict(id="opened", tree=after, at=80 if s == "source" else 101)]
            row["actionEvidence"] = dict(self.bindings[s], steps=[step], frames=frames)

    def test_action_tree_is_planned_even_without_a_separate_tree_channel(self):
        self._actions()
        self.spec["channels"].remove("tree")
        planned = projection.plan_goals(self.spec, [])
        self.apply()
        self.assertIn("boundsMatchRatio", [r["metric"] for r in planned])
        self.assertCountEqual([g["metric"] for g in planned], [r["metric"] for r in self.rules])

    def test_app_content_identity_excludes_only_system_pixels(self):
        self.spec["visualChecks"] = dict(statusBarPx=dict(source=2, target=2))

        def baseline(folder, y):
            for end in SIDES:
                png = self.base[end] / "screen.png"
                image = Image.new("RGB", (32, 66), color="red")
                if end == "source" and y is not None:
                    image.putpixel((0, y), (0, 0, 255))
                image.save(png)
                space = app_content.geometry(self.spec, end, [32, 64])
                self.pair[end]["captureSpace"] = dict(space, source="runtime-window", stable=True,
                                                      captures=dict(screenshot=gov.sha(png)))
            item = self.apply(folder=folder)
            rule = next(r for r in self.rules if r["metric"] == "changedPixelRatio")
            return item["digests"]["source"]["screenshot"], feedback._basis(item, dict(rule, basis={}), "tool")

        raw, basis = baseline("base", None)
        system, same = baseline("bar", 1)
        self.assertNotEqual(raw, system)
        self.assertEqual(basis, same)
        self.assertNotEqual(basis, baseline("content", 2)[1])

    def test_foreground_action_and_native_clock_survive_without_a_video(self):
        self._actions()
        original = deepcopy(self.pair)
        item = self.apply(goals=[dict(metric="checkpointDeltaMs", step="expand", threshold=10)],
                          channels=["screenshot", "captureReceipt"])
        self.assertEqual(self.pair, original)
        self.assertEqual(item["actionTimeline"]["clockOrigin"], "relative")
        self.assertNotIn("atMs", item["actionTimeline"]["steps"][0])
        receipts = {s: self.read(s, "captureReceipt") for s in SIDES}
        for s in SIDES:
            self.assertNotIn("video", item["artifacts"][s])
            self.assertEqual(self.read(s, "dom")["nodes"][0]["id"], self.spec["actionChecks"][0][s]["id"])
            self.assertEqual(self.read(s, "afterDom")["stateId"], "feed:open#after")
            self.assertNotIn("tree", receipts[s]["actionEvidence"]["frames"][0])
            self.assertNotIn("evidence", receipts[s])
        self.assertIn("stepEffect", {r["metric"] for r in self.rules})
        latency = next(r for r in self.rules if r["metric"] == "checkpointDeltaMs")
        result = observations.checkpoint(latency, "batch", item["actionTimeline"]["steps"], receipts,
                                         item["executionBindings"])
        self.assertEqual(result["value"], 21)
        self.pair["source"]["actionEvidence"]["steps"][0]["runId"] = "wrong"
        with self.assertRaisesRegex(ValueError, "nested execution"):
            self.apply(folder="bad")

    def test_native_business_assertions_report_disagreement_without_exposing_values(self):
        self._actions()
        selector = dict(id="root")
        self.spec["actionChecks"][0]["after"] = {
            "field": dict(source=selector, target=selector, expected="authorized", kind="value", attribute="text")}
        for side, text in zip(SIDES, ("authorized", "different")):
            trace = self.pair[side]["actionEvidence"]
            trace["frames"][1]["tree"]["text"] = text
            trace["steps"][0]["after"]["sha256"] = gov.digest(trace["frames"][1]["tree"])
        item = self.apply()
        for side, expected in zip(SIDES, ("PASS", "FAIL")):
            observed = item["evidence"][side]["stepFields"]["expand"]
            self.assertEqual(observed["status"], expected)
            self.assertNotIn("authorized", str(observed))
            self.assertNotIn("different", str(observed))
            self.assertEqual(observed["afterSha256"], self.read(side, "captureReceipt")[
                "actionEvidence"]["frames"][1]["treeSha256"])

    def test_checkpoint_layout_is_minimal_and_requires_the_exact_frame(self):
        self._actions()
        for end in SIDES:
            row = self.pair[end]
            tree = row["observations"]["tree"]
            tree.update(text="sensitive", children=[dict(id="unrequested", bounds=[1, 1, 5, 6])])
            row["actionEvidence"]["steps"][0]["after"]["sha256"] = gov.digest(tree)
        goal = dict(metric="maxSizeDelta", component="root", stepId="expand", threshold=1)
        item = self.apply(goals=[goal])
        receipts = {s: self.read(s, "captureReceipt") for s in SIDES}
        rule = next(r for r in self.rules if r["metric"] == "maxSizeDelta")
        for rec in receipts.values():
            before, after = rec["actionEvidence"]["frames"]
            self.assertNotIn("componentLayout", before)
            self.assertNotIn("sensitive", str(after))
            self.assertNotIn("unrequested", str(after))
            self.assertEqual(after["componentLayout"]["nodes"], [dict(id="root", bounds=[0, 0, 1, 1])])

        def measure(data):
            return observations.step_component(rule, item["actionTimeline"]["steps"], data,
                                               item["executionBindings"])

        self.assertEqual(measure(receipts)["value"], 0)
        for end in SIDES:
            for field, value in (("stepId", "other"), ("treeSha256", "a"*64), ("unit", "px"),
                                 ("viewport", [31, 60]), ("nodes", []), ("rectFormat", "ltrb")):
                altered = deepcopy(receipts)
                altered[end]["actionEvidence"]["frames"][1]["componentLayout"][field] = value
                result = measure(altered)
                self.assertIn("reason", result)
                self.assertEqual(result["sourceValid"], end == "target")
        # A broken target must not conceal an absent source component.
        altered = deepcopy(receipts)
        altered["source"]["actionEvidence"]["frames"][1]["componentLayout"]["nodes"] = []
        altered["target"]["actionEvidence"]["steps"][0]["executed"] = False
        self.assertFalse(measure(altered)["sourceValid"])
        self.assertIn("source", measure(altered)["reason"])
        with self.assertRaises(ValueError):
            projection.resolve_goals(self.spec, [dict(goal, frame="after")])

    def test_final_and_step_components_do_not_share_ids_or_baselines(self):
        self._actions()
        component = dict(id="heading", source=[dict(id="root")], target=[dict(id="root")])
        self.spec.update(layoutChecks=dict(components=[component, dict(component, step="expand")]),
                         acceptanceGoals=[dict(id="height", metric="maxSizeDelta", component="heading",
                                               threshold=1)])
        self.apply(goals=[dict(metric="maxSizeDelta", component="heading", step="expand", threshold=1)])
        rules = [r for r in self.rules if r["metric"] == "maxSizeDelta"]
        self.assertEqual(len({r["id"] for r in rules}), 2)
        self.assertEqual({metric_plan.evidence_channel(r) for r in rules}, {"afterDom", "captureReceipt"})
        self.assertEqual(projection.obligations(self.spec, [])[2], [])
        self.spec["layoutChecks"]["components"][0]["target"].append(dict(id="another"))
        self.assertEqual(projection.obligations(self.spec, [])[2], ["height"])

    def test_source_window_and_checkpoint_changes_reset_only_their_measurements(self):
        self._actions()
        for row in self.pair.values():
            row["evidence"] = dict(videoTimeline=[
                dict(action="click", stepId="expand", index=0, startMs=50, endMs=80)])

        def basis(folder):
            item = self.apply(folder=folder, goals=[dict(metric="checkpointDeltaMs", step="expand", threshold=10)])
            return {r["metric"]: feedback._basis(item, dict(r, basis=dict(sourceMs=55)), "same evaluator")
                    for r in self.rules}

        original = basis("initial")
        self.pair["target"]["evidence"]["videoTimeline"][0]["endMs"] = 110
        self.assertEqual(basis("target"), original)
        self.pair["source"]["evidence"]["videoTimeline"][0]["endMs"] = 180
        window = basis("source")
        self.assertEqual([k for k in window if window[k] != original[k]], ["stepEffect"])
        trace = self.pair["source"]["actionEvidence"]
        tree = trace["frames"][0]["tree"]
        tree.update(bounds=[2, 2, 3, 4])
        trace["steps"][0]["before"]["sha256"] = gov.digest(tree)
        endpoint = basis("endpoint")
        self.assertNotEqual(endpoint["checkpointDeltaMs"], window["checkpointDeltaMs"])
        self.assertEqual(endpoint["stepEffect"], window["stepEffect"])

    def test_video_windows_have_independent_measured_clocks(self):
        self._actions()
        for index, side in enumerate(SIDES):
            self.pair[side]["evidence"] = dict(videoTimeline=[
                dict(action="click", stepId="expand", index=0, startMs=50, endMs=80 + index)])
        self.apply()
        for index, side in enumerate(SIDES):
            self.assertEqual(self.read(side, "captureReceipt")["evidence"]["videoTimeline"][0]["endMs"], 80 + index)
        self.pair["source"]["evidence"]["clockOrigin"] = "execution-start"
        with self.assertRaisesRegex(ValueError, "video timeline clock"):
            self.apply(folder="bad")
        for row in self.pair.values():
            del row["evidence"]
        self.apply(folder="unmeasured")
        for side in SIDES:
            self.assertNotIn("evidence", self.read(side, "captureReceipt"))

    def test_different_before_and_after_trees_follow_browser_and_native_capture_order(self):
        self._actions()
        for row in self.pair.values():
            row["snapshotBefore"] = True
            row["afterTree"] = row["observations"]["tree"]
            row["observations"]["tree"] = row["actionEvidence"]["frames"][0]["tree"]
        self.apply()
        self.assertEqual(self.read("source", "dom")["nodes"][0]["id"], "open")
        self.assertEqual(self.read("target", "afterDom")["nodes"][0]["id"], "root")
        self.pair["source"]["beforeTree"] = {"id": "stale"}
        with self.assertRaisesRegex(ValueError, "initial DOM"):
            self.apply(folder="changed")

    def test_native_receipt_needs_a_measured_video_origin_and_matching_files(self):
        self._actions()
        for side, row in self.pair.items():
            path = self.base[side] / "execution.json"
            digest = gov.sha(self.base[side] / "capture.mp4")
            events = [dict(kind="action", step="expand", atMs=25, startMs=30, endMs=80)]
            execution = dict(self.bindings[side], side=side, events=events, captures=dict(video=digest))
            if side == "source":
                execution["videoStartMs"] = 20
            path.write_text(json.dumps(execution))
            row.update(executionReceipt=dict(path=path.name, sha256=gov.sha(path)))
        self.apply()
        window, = self.read("source", "captureReceipt")["evidence"]["videoTimeline"]
        self.assertEqual((window["startMs"], window["endMs"]), (10, 60))
        self.assertNotIn("evidence", self.read("target", "captureReceipt"))
        self.pair["source"]["evidence"] = dict(videoTimeline=[dict(window, endMs=140)])
        with self.assertRaisesRegex(ValueError, "conflicting video timelines"):
            self.apply(folder="conflict")
        (self.base["source"] / "capture.mp4").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "execution capture mismatch"):
            self.apply(folder="stale")

    def test_failed_or_unbound_execution_cannot_attest_a_checkpoint(self):
        self._actions()
        self.pair["source"]["executed"] = False
        with self.assertRaisesRegex(ValueError, "execution"):
            self.apply()
        del self.pair["source"]["executed"]
        for side in SIDES:
            for data in (self.pair[side], self.bindings[side], self.pair[side]["actionEvidence"]):
                del data["runId"]
        self.apply(folder="unbound")
        self.assertNotIn("executionBindings", self.item)
        self.assertNotIn("actionEvidence", self.read("target", "captureReceipt"))
