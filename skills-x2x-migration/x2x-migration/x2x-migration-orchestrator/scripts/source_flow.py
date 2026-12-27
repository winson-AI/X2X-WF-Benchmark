"""Read-only Python hints for the language-neutral branch and effect contracts."""
import ast
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Guard:
    test: ast.expr
    parents: tuple
    callers: dict

    def sites(self, outcome):
        return [*self.parents, (self.test, outcome)]


def functions(name, raw, *, issues=None):
    if Path(name).suffix.lower() != ".py":
        return {}
    try:
        tree = ast.parse(raw)
    except (ValueError, SyntaxError, RecursionError):
        if issues is not None:
            issues.append("analysis-parse")
        return {}
    return {fn.name: fn for fn in tree.body if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _params(fn):
    return [p.arg for p in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs]


class _Rename(ast.NodeTransformer):
    def __init__(self, names):
        self.names = names

    def visit_Name(self, node):
        if node.id in self.names:
            node.id = self.names[node.id]
        return node


def _scope(fn):
    pending = list(fn.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield node
        pending.extend(ast.iter_child_nodes(node))


def routes(functions, entry):
    """Propagate prerequisites through nested choices, exits and simple local calls."""
    fn = functions[entry]
    params = set(_params(fn))
    shadowed = params | {n.id for n in _scope(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    result = []
    calls = set()
    callers = {}

    def decision(test, parents, invocation):
        if invocation is not None:
            call, bindings = invocation
            test = _Rename(bindings).visit(deepcopy(test))
            callers[test] = dict(line=call.lineno, column=call.col_offset)
        # Integer thresholds already have a separate boundary sampler.
        scalar = isinstance(test, (ast.Name, ast.UnaryOp)) or (
            isinstance(test, ast.Compare) and any(
                isinstance(n, (ast.In, ast.NotIn, ast.Is, ast.IsNot)) or
                isinstance(n, ast.Constant) and (n.value is None or type(n.value) in (str, bool))
                for n in ast.walk(test)))
        if scalar or parents or invocation is not None or any(isinstance(n, (ast.BoolOp, ast.Call)) for n in ast.walk(test)):
            result.append((Guard(test, parents, callers), params))
        return test

    def expression(node, parents, invocation):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, ast.BoolOp) and invocation is None:
            # A later operand only runs if every earlier operand permits it.
            for operand in node.values:
                expression(operand, parents, invocation)
                parents = parents + ((operand, isinstance(node.op, ast.And)),)
            return
        if isinstance(node, ast.IfExp):
            expression(node.test, parents, invocation)
            test = decision(node.test, parents, invocation)
            expression(node.body, parents + ((test, True),), invocation)
            expression(node.orelse, parents + ((test, False),), invocation)
            return
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            callee = functions.get(node.func.id)
            if (callee and callee is not fn and invocation is None and node.func.id not in shadowed
                    and not node.keywords and not callee.decorator_list
                    and not callee.args.kwonlyargs and len(node.args) == len(_params(callee))
                    and all(isinstance(a, ast.Name) and a.id in params for a in node.args)
                    and len(calls) < 32 and node not in calls):
                calls.add(node)
                bindings = dict(zip(_params(callee), (a.id for a in node.args)))
                block(callee.body, parents, (node, bindings))
        if isinstance(node, (ast.While, ast.Assert)):
            decision(node.test, parents, invocation)
        for child in ast.iter_child_nodes(node):
            expression(child, parents, invocation)

    def block(statements, parents, invocation):
        for stmt in statements:
            if isinstance(stmt, ast.If):
                expression(stmt.test, parents, invocation)
                test = decision(stmt.test, parents, invocation)
                left = block(stmt.body, parents + ((test, True),), invocation)
                right = block(stmt.orelse, parents + ((test, False),), invocation)
                if left is None and right is None:
                    return None
                if left is None or right is None:
                    parents = right if left is None else left
                # When both arms continue, their common enclosing conditions still hold.
            else:
                expression(stmt, parents, invocation)
                if isinstance(stmt, (ast.Return, ast.Raise)):
                    return None
        return parents

    try:
        block(fn.body, (), None)
    except RecursionError:
        return []
    # Also sample the arm that bypasses the inner decision altogether.
    included = {guard.test for guard, _ in result}
    for guard, _ in list(result):
        for i, (test, _) in enumerate(guard.parents):
            if test not in included:
                included.add(test)
                result.append((Guard(test, guard.parents[:i], callers), params))
    return result


def writes(fn):
    """Only propose writes to externally visible state. Local temporaries are not effects."""
    nodes = list(_scope(fn))
    external = {name for node in nodes if isinstance(node, (ast.Global, ast.Nonlocal)) for name in node.names}
    inputs = external | set(_params(fn)) | {fn.name}
    locations = defaultdict(lambda: defaultdict(set))
    mutators = {"update", "setdefault", "append", "extend", "insert", "pop", "popitem",
                "clear", "remove", "discard", "add", "sort", "reverse", "difference_update"}
    def inspect(node, aliases):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in mutators:
            node = node.func.value
        elif not isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del)):
            return
        root, parts = node, []
        while isinstance(root, (ast.Subscript, ast.Attribute)):
            if isinstance(root, ast.Attribute):
                parts.append(root.attr)
            elif isinstance(root.slice, ast.Constant) and isinstance(root.slice.value, str) and root.slice.value.isidentifier():
                parts.append(root.slice.value)
            else:
                parts.clear()  # Normalize dynamic indices to the enclosing state.
            root = root.value
        if not isinstance(root, ast.Name) or (isinstance(node, ast.Name)
                and not isinstance(node.ctx, ast.Load) and node.id not in external):
            return
        for name in aliases.get(root.id, ()):
            path = ".".join([name, *reversed(parts)])
            locations[parts[0] if parts else name.rsplit(".", 1)[-1]][path].add(node.lineno)

    def origins(expr, aliases):
        if isinstance(expr, ast.Name):
            return aliases.get(expr.id, set())
        if isinstance(expr, ast.Attribute):
            return {f"{base}.{expr.attr}" for base in origins(expr.value, aliases)}
        if isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Constant):
            key = expr.slice.value
            if isinstance(key, str) and key.isidentifier():
                return {f"{base}.{key}" for base in origins(expr.value, aliases)}
        if isinstance(expr, ast.IfExp):
            return origins(expr.body, aliases) | origins(expr.orelse, aliases)
        return set()

    def visit(node, aliases):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        inspect(node, aliases)
        for child in ast.iter_child_nodes(node):
            visit(child, aliases)

    def merge(live):
        return {k: set().union(*(arm.get(k, ()) for arm in live))
                for k in set().union(*live)}

    def block(statements, aliases, loop=None):
        for stmt in statements:
            if isinstance(stmt, ast.If):
                visit(stmt.test, aliases)
                arms = [block(body, aliases.copy(), loop) for body in (stmt.body, stmt.orelse)]
                live = [arm for arm in arms if arm is not None]
                if not live:
                    return None
                aliases = merge(live)
                continue
            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                visit(stmt.test if isinstance(stmt, ast.While) else stmt.iter, aliases)
                # Join zero and one traversal. Re-entry remains an explicit analysis gap.
                exits, repeats = [], [aliases]
                body = block(stmt.body, aliases.copy(), (exits, repeats))
                if body is not None:
                    repeats.append(body)
                after = block(stmt.orelse, merge(repeats), loop)
                if after is not None:
                    exits.append(after)
                if not exits:
                    return None
                aliases = merge(exits)
                continue
            if loop is not None and isinstance(stmt, (ast.Break, ast.Continue)):
                exits, repeats = loop
                (exits if isinstance(stmt, ast.Break) else repeats).append(aliases)
                return None
            visit(stmt, aliases)
            if isinstance(stmt, (ast.Return, ast.Raise)):
                return None
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                source = origins(stmt.value, aliases)
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in external:
                        aliases[target.id] = source
        return aliases

    block(fn.body, {name: {name} for name in inputs})
    for key, paths in locations.items():
        for path, lines in paths.items():
            for line in sorted(lines):
                yield line, path if len(paths) > 1 else key


def gaps(entries):
    """A bounded static scan cannot certify all paths through these constructs."""
    result = {}
    for symbol, fn in entries.items():
        result[symbol] = sorted((n.lineno, n.col_offset, type(n).__name__)
                                for n in _scope(fn) if type(n).__name__ in {
                                    "For", "AsyncFor", "While", "Try", "TryStar", "Match"})
    return result
