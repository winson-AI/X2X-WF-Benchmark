"""金额示例的算术语法树转换器。

Reject unsupported expressions."""
import ast
import json
from pathlib import Path
import sys

req = json.load(sys.stdin)
fn = ast.parse((Path(req["source"])/"price.py").read_text()).body[0]
args = [a.arg for a in fn.args.args]
rules = json.loads(Path(next(d["path"] for d in req["documents"] if d["kind"]=="mapping")).read_text())


def emit(n):
    if isinstance(n, ast.Constant) and type(n.value) is int:
        return str(n.value)
    if isinstance(n, ast.Name) and n.id in args:
        return n.id
    if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
        op = "+" if isinstance(n.op, ast.Add) else "-"
        return f"({emit(n.left)} {op} {emit(n.right)})"
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
        mapped = rules[n.func.id]
        if mapped in ("Math.max", "Math.min"):
            return mapped + "(" + ", ".join(map(emit,n.args)) + ")"
    raise ValueError("unsupported AST: " + ast.dump(n))


target = Path(req["target"])/"price.js"
reuse = req["policy"]["reuseExisting"] and not req["gaps"] and target.exists()
if not reuse:
    if len(fn.body)!=1 or not isinstance(fn.body[0], ast.Return):
        raise ValueError("only one return expression supported")
    target.write_text("exports.payable = ("+", ".join(args)+") => "+emit(fn.body[0].value)+";\n")
print(json.dumps({"ok":True,"strategy":"reuse" if reuse else "port-ast",
                  "mapping":{k:[target.name] for k in req["analysis"]["anchors"]}}))
