"""金额示例的 Python 源端适配器。"""
import ast
import inspect
import json
from pathlib import Path
import runpy
import sys

req = json.load(sys.stdin)
path = Path(req["source"]) / "price.py"
tree = ast.parse(path.read_text())
stage = req["role"].split(".")[1]
out = {"ok": True}
if stage == "build":
    compile(tree, str(path), "exec")
    out["evidence"] = "Python compile() succeeded"
elif stage == "analyze":
    fn = next(t for t in tree.body if isinstance(t, ast.FunctionDef))
    out["anchors"] = {c["id"]: {"file":path.name,"symbol":fn.name} for c in req["cases"]}
    out["location"] = [fn.lineno,fn.end_lineno]
else:
    fn = runpy.run_path(str(path))["payable"]
    if stage == "run":
        out["evidence"] = {"startupValue":fn(0,0,0)}
    else:
        c = req["case"]
        args = inspect.signature(fn).bind(**c["input"]).arguments
        out.update(id=c["id"],consumedInput=args,actions=[fn.__name__],
                   observations={"logic":fn(**args),"api":list(args)})
print(json.dumps(out))
