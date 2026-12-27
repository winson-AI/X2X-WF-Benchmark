"""Read-only declaration hints. Only a fully recognized module can waive a file probe."""
import ast
import io
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
import re


@dataclass
class Analysis:
    symbols: dict = field(default_factory=dict)
    complete: bool = False
    dynamic: bool = False
    calls: dict = field(default_factory=dict)


def _python(raw, source):
    try:
        body = ast.parse(raw).body
    except (SyntaxError, ValueError, RecursionError):
        return Analysis()
    entries, complete = {}, True
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = node.name
            if node.decorator_list or isinstance(node, ast.ClassDef):
                complete = False
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Lambda):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if len(targets) != 1 or not isinstance(targets[0], ast.Name):
                complete = False
                continue
            name = targets[0].id
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        else:
            complete = False
            continue
        if name in entries or name == "__getattr__":
            complete = False
        if not name.startswith("_"):
            entries[name] = node.lineno
    # An importable target module can have consumers outside its public definitions.
    return Analysis(entries, source and complete and bool(entries), calls=_direct_calls(body) if source else {})


def _direct_calls(body):
    """Only unconditional calls in a simple return can be inferred from entering a function."""
    result = {}
    for fn in body:
        if (not isinstance(fn, ast.FunctionDef) or fn.decorator_list or len(fn.body) != 1
                or not isinstance(fn.body[0], ast.Return)):
            continue
        pending = [fn.body[0].value]
        while pending:
            node = pending.pop()
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                result.setdefault((fn.name, fn.lineno), set()).add((node.func.id, node.func.lineno))
            elif isinstance(node, (ast.BinOp, ast.UnaryOp)):
                pending.extend(ast.iter_child_nodes(node))
    return result


# Preserve offsets for line anchors. Ignore examples inside comments and literals.
_SKIP = re.compile(r"""//[^\n]*|/\*.*?(?:\*/|\Z)|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|\x60(?:\\.|[^\x60\\])*\x60""", re.S)
_IDENT = r"(?:[^\W\d]|\$)[\w$]*"
_EXPORT = re.compile(rf"(?:module\s*\.\s*)?exports\s*(?:\.\s*({_IDENT})|\[\s*['\"]({_IDENT})['\"]\s*\])\s*=(?!=)")
_DECL = re.compile(rf"export\s+(?:async\s+)?(?:function|class|const|let|var)\s+({_IDENT})")
_SIMPLE = re.compile(rf"(?:module\.)?exports\.{_IDENT}\s*=\s*(?:\([\w,\s]*\)|\w+)\s*=>\s*[\w\s,.()+*/%-]+;")


_OBJECT = re.compile(r"(?:Object\s*\.\s*assign\s*\(\s*(?:module\s*\.\s*)?exports\s*,|module\s*\.\s*exports\s*=)\s*\{")
_DELIMITER = re.compile(r"[(){}\[\],]")
_KEY = re.compile(rf"\s*({_IDENT})\s*(?=:|,|\(|$)")


_QUOTED_KEY = re.compile(r"""(['"])([^'"\\\n]+)\1\s*:""")


def _object_entries(masked, raw):
    """Read outer literal keys only. Computed spreads and expressions remain partial."""
    for match in _OBJECT.finditer(masked):
        start, depth = match.end(), 0
        for token in _DELIMITER.finditer(masked, start):
            end, char = token.start(), token[0]
            if not depth and char in ",}":
                key = _KEY.match(masked, start, end)
                if key:
                    yield key[1], masked.count("\n", 0, key.start(1)) + 1
                else:
                    # A masked key must be a literal at the field boundary, not a value or comment.
                    pos = start
                    while pos < end and raw[pos].isspace():
                        pos += 1
                    literal = _QUOTED_KEY.match(raw, pos, end)
                    if literal:
                        yield literal[2], masked.count("\n", 0, pos) + 1
                if char == "}":
                    break
                start = end + 1
            elif char != ",":
                depth += 1 if char in "([{" else -1


def _script_text(raw):
    data = raw.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n")
    return data, _SKIP.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), data)


def _script(raw, source):
    data, masked = _script_text(raw)
    entries = dict(_object_entries(masked, data))
    complete = not entries
    for number, (raw_line, line) in enumerate(zip(data.split("\n"), masked.split("\n")), 1):
        row = raw_line.strip()
        if not row or row.startswith("//"):
            continue
        if not _SIMPLE.fullmatch(row):
            complete = False
        # Only accept real statement starts. Quoted export keys are read from the original.
        for start in re.finditer(r"(?:^|;)\s*(?=\S)", line):
            pos = start.end()
            match = _EXPORT.match(raw_line, pos) or _DECL.match(line, pos)
            if match:
                symbol = match[match.lastindex]
                if symbol in entries:
                    complete = False
                entries[symbol] = number
    dynamic = False
    if not source:
        # Only a literal, named assignment resolves a subscript export.
        dynamic = bool(re.search(r"\bObject\s*\.\s*(?:assign|definePropert(?:y|ies))\s*\(\s*(?:module\s*\.\s*)?exports\b"
                                 r"|\bmodule\s*\.\s*exports\s*=\s*\{", masked))
        dynamic |= any(not _EXPORT.match(data, m.start()) for m in re.finditer(r"\bexports\s*\[", masked))
    return Analysis(entries, complete and bool(entries), dynamic)


_SCANNERS = {".py": _python, **dict.fromkeys((".js", ".cjs", ".mjs", ".ts"), _script)}


def supports(name):
    return Path(name).suffix.lower() in _SCANNERS


def analyze(path, raw, *, source=False):
    scanner = _SCANNERS.get(path.suffix.lower())
    return scanner(raw, source) if scanner else Analysis()


def discover(path, raw):
    analysis = analyze(path, raw)
    return analysis.symbols, analysis.complete


def executable_site(path, raw, line, symbol):
    """Prefer a known declaration. Otherwise discard comments and literal-only matches."""
    from governance import has_symbol
    if type(line) is not int or line < 1:
        return False
    scanner = _SCANNERS.get(path.suffix.lower())
    if scanner:
        declared = scanner(raw, False).symbols.get(symbol)
        if declared:
            return declared == line
    if scanner is _script:
        lines = _script_text(raw)[1].encode().splitlines()
    elif scanner is _python:
        try:
            tokens = tokenize.tokenize(io.BytesIO(raw).readline)
            code = " ".join(t.string for t in tokens if t.start[0] == line
                            and t.type in (tokenize.NAME, tokenize.OP))
        except (SyntaxError, tokenize.TokenError, UnicodeError):
            return False
        return has_symbol(code.encode(), symbol)
    else:
        lines = raw.splitlines()
    return line <= len(lines) and has_symbol(lines[line-1], symbol)


def conditions(file, raw):
    """Extract simple integer guards without executing project code or guessing expressions."""
    if Path(file).suffix.lower() != ".py":
        return {}
    try:
        tree = ast.parse(raw)
    except (ValueError, SyntaxError, RecursionError):
        return {}
    found = {}
    for fn in tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        params = {p.arg for p in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
        pending = [(stmt, fn) for stmt in fn.body]
        while pending:
            node, parent = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            pending.extend((child, node) for child in ast.iter_child_nodes(node))
            if (isinstance(node, ast.Compare) and len(node.ops) == 1
                    and isinstance(node.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq))):
                args = [node.left, *node.comparators]
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id in ("min", "max") and node.func.id not in params and not node.keywords):
                args = node.args
            else:
                continue
            fields = [a.id for a in args if isinstance(a, ast.Name) and a.id in params]
            limits = []
            for arg in args:
                if isinstance(arg, ast.UnaryOp) and isinstance(arg.op, (ast.USub, ast.UAdd)):
                    sign, value = (-1 if isinstance(arg.op, ast.USub) else 1), arg.operand
                else:
                    sign, value = 1, arg
                if isinstance(value, ast.Constant) and type(value.value) is int:
                    limits.append(sign * value.value)
            if fields and len(fields) + 1 == len(args) and len(limits) == 1:
                guards = found.setdefault(fn.name, [])
                guards.append((node.lineno, fields, limits[0]))
                # A surrounding comparison or difference may mask a saturated operand.
                if isinstance(node, ast.Call) and (isinstance(parent, ast.Compare) or
                        isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Sub)):
                    peers = [v.id for v in ast.iter_child_nodes(parent)
                             if isinstance(v, ast.Name) and v.id in params and v.id not in fields]
                    if peers:
                        guards.append((node.lineno, fields + peers, limits[0]))
    return found
