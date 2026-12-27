"""Check multi-trigger observation in a full single run with an instrumented adapter."""
import unittest

import test_run_evidence as single
from test_path_windows import path, PROBE
from test_detached import get, put


ADAPTER = PROBE + single.PROBE.split("    if mode.startswith")[0] + '''
    context = request["evidenceContext"]
    requirements = request["collection"]
    assert "behaviorEvidence" not in request["case"] and '"private"' not in json.dumps(request)
    assert [w["stepId"] for w in requirements["windows"]] == ["open", "close"]
    run = side + context["verificationId"]
    response.update(observed(context, run, requirements["actionChecks"], states("" if source else "-btn")))
    response["actions"] = [step["command"]["action"] for step in response["actionEvidence"]["steps"]]
    if original:
        response["behaviorEvidence"]["windows"][0]["events"][0]["payload"]["operation"] = "wrong"
print(json.dumps(response))
'''


class SingleWindows(unittest.TestCase):
    def test_intermediate_business_difference_survives_equal_endpoints_and_repair(self):
        flow = single.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        (flow.profile.parent / "probe.py").write_text(ADAPTER)
        cfg, case, spec = get(flow.profile), get(flow.cases)[0], path()
        case.update({k: spec[k] for k in ("actions", "actionChecks", "behaviorEvidence")})
        for side in ("source", "target"):
            for stage in ("build", "observe"):
                key = side + "." + stage
                cfg["plugins"][key] = ["{python}", "{base}/probe.py", "windows", *cfg["plugins"][key]]
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual((result["status"], result.get("attempts")), ("PASS", 2), result)
        gap, = get(flow.out / "attempt-01/gaps.json")
        self.assertEqual((gap["route"], gap["actual"][0]["step"]), ("IMPLEMENTATION", "open"))
        report = get(flow.out / result["runtimeCoverage"])
        self.assertEqual([w["stepId"] for w in report["pathWindows"] if w["verified"]], ["open", "close"])
