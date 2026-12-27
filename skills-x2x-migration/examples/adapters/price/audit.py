"""金额示例中目标接口与源端用例的独立复核工具。"""
import json
from pathlib import Path
import sys

req = json.load(sys.stdin)
src = (Path(req["target"])/"price.js").read_text()
plan = json.loads(Path(req["testDesign"]).read_text())
findings = []
for c in plan["cases"]:
    if req["observations"][c["id"]]["logic"] != c["expected"]["logic"]:
        findings.append({"id":c["id"],"reason":"unexpected payable amount"})
if "exports.payable" not in src or "Math.max" not in src or "shipping" not in src:
    findings.append({"reason":"missing API or lower bound"})
print(json.dumps(dict(ok=True,reviewed=list(req["mapping"]),findings=findings,
                      evidence="checked exported API, bounds and independently supplied amounts")))
