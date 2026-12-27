"""Bounded input proposals for compound guards. Only a runtime hit proves reachability."""
import ast
from itertools import product
import operator

import case_quality
import governance as gov
import source_flow


_OPERATORS = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
              ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne}


def guards(name, raw, *, issues=None, partial=None):
    functions = source_flow.functions(name, raw, issues=issues)
    if partial is not None:
        partial.update(source_flow.gaps(functions))
    return {entry: source_flow.routes(functions, entry) for entry in functions}


def _predicate(node, params, domains, reached=None):
    if isinstance(node, ast.BoolOp):
        combine = all if isinstance(node.op, ast.And) else any
        terms = [_predicate(n, params, domains, reached) for n in node.values]
        return lambda row: combine(test(row) for test in terms)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        test = _predicate(node.operand, params, domains, reached)
        return lambda row: not test(row)
    if isinstance(node, ast.Name) and node.id in params:
        domains.setdefault(node.id, []).extend([True, False])
        return lambda row: row[node.id]
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        raise ValueError
    kind = type(node.ops[0])
    op = _OPERATORS.get(kind)
    field, literal = node.left, node.comparators[0]
    reverse = isinstance(literal, ast.Name)
    if reverse:
        field, literal = literal, field
    if not isinstance(field, ast.Name) or field.id not in params:
        raise ValueError
    value = ast.literal_eval(literal)
    if kind in (ast.In, ast.NotIn):
        if reverse or not isinstance(value, (tuple, list, set)) or not value or len(value) > 64:
            raise ValueError
        if type(next(iter(value))) not in (str, int, bool) or len({type(v) for v in value}) != 1:
            raise ValueError
        domains.setdefault(field.id, []).extend(sorted(value))

        def membership(row):
            member = row[field.id] in value
            if member and reached is not None:
                reached.append(("member", node.lineno, node.col_offset, field.id, row[field.id]))
            return member == (kind is ast.In)
        return membership
    if kind in (ast.Is, ast.IsNot) and (value is None or type(value) is bool):
        op = operator.is_ if kind is ast.Is else operator.is_not
    if not op:
        raise ValueError
    if value is None and kind in (ast.Is, ast.IsNot, ast.Eq, ast.NotEq):
        values = [None]
    elif type(value) is int:
        values = [value, value + 1, value - 1]
    elif type(value) is bool:
        values = [value, not value]
    elif type(value) is str:
        values = [value]
    else:
        raise ValueError
    domains.setdefault(field.id, []).extend(values)
    return lambda row: op(value, row[field.id]) if reverse else op(row[field.id], value)


def _witnesses(domains, predicate, prerequisites, reached, has_members):
    """Keep both decisions and pairs where changing just one field changes the decision."""
    outcomes = set()
    neighbors = [{} for _ in domains]
    covered = set()
    for combo in product(*domains.values()):
        reached.clear()
        row = dict(zip(domains, combo))
        try:
            if any(check(row) is not expected for check, expected in prerequisites):
                continue
            outcome = predicate(row)
        except TypeError:
            continue
        for obligation in reached:
            yield obligation, combo, outcome
        if outcome not in outcomes:
            outcomes.add(outcome)
            yield ("outcome", outcome), combo, outcome
        for index, table in enumerate(neighbors):
            if index in covered:
                continue
            # Match observations on every operand except the one under test.
            key = combo[:index] + combo[index+1:]
            other, prior = table.setdefault(key, (combo, outcome))
            if outcome != prior:
                covered.add(index)
                table.clear()
                yield (index, prior), other, prior
                yield (index, outcome), combo, outcome
        if not has_members and len(covered) == len(domains):
            return


def samples(guard, params, values, *, seen=None, issues=None):
    def unresolved(reason):
        if issues is not None:
            issues.append(reason)

    domains = {}
    try:
        if sum(1 for node, _ in guard.sites(True) for _ in ast.walk(node)) > 96:
            return unresolved("syntax-limit")
        prerequisites = [(_predicate(node, params, domains), expected) for node, expected in guard.parents]
        reached = []
        predicate = _predicate(guard.test, params, domains, reached)
    except (ValueError, TypeError, RecursionError):
        return unresolved("unsupported-condition")
    size = 1
    for key, options in domains.items():
        types = {type(v) for v in [values.get(key), *options] if v is not None}
        # Numeric boundaries must belong to a concrete numeric seed and its context.
        if (key not in values or len(types) > 1 or not types <= {str, int, bool, float}
                or (values[key] is None and types and types != {str})):
            return unresolved("input-type")
        candidates = [values[key], *options]
        # Reuse the signed boundary samples for nullable numeric comparisons.
        if None in options and any(type(v) is int for v in options):
            candidates = [*sorted(v for v in options if type(v) is int), *candidates]
        domains[key] = list(dict.fromkeys(candidates))
        size *= len(domains[key])
        if size > 4096:
            return unresolved("search-limit")
    if seen is None:
        seen = set()
    has_members = any(isinstance(node, (ast.In, ast.NotIn)) for node in ast.walk(guard.test))
    if not has_members and len(seen) == 2 + 2 * len(domains):
        return
    emitted = set()
    for obligation, combo, outcome in _witnesses(domains, predicate, prerequisites, reached, has_members):
        if obligation in seen:
            continue
        seen.add(obligation)
        if combo not in emitted:
            emitted.add(combo)
            yield dict(values, **dict(zip(domains, combo))), outcome
    if not seen:
        unresolved("no-witness")


def obligation(name, stamp, line, column, outcome, *, caller=None):
    gov.require(type(column) is int and column >= 0 and type(outcome) is bool, "invalid branch position or outcome")
    site = dict(file=name, sha256=stamp, line=line, column=column)
    location = [name, line, column]
    if caller is not None:
        site["caller"] = caller
        location.append(caller)
    return {gov.digest(location): dict(site, outcome=outcome)}


def obligations(name, stamp, guard, outcome):
    """Identify the entire path, including the invoking location of a shared helper."""
    branches = {}
    for node, value in guard.sites(outcome):
        branches.update(obligation(name, stamp, node.lineno, node.col_offset, value,
                                   caller=guard.callers.get(node)))
    return branches


def participants(row):
    cases = set(row["matchingCaseIds"])
    if "correction" in row:
        cases.add(row["correction"]["replacementCaseId"])
        cases.update(r["replacementCaseId"] for r in row.get("correctionHistory", []))
    return cases


def checks(project, cid):
    return {key: site for row in project.get("riskScenarios", [])
            if cid in participants(row)
            for key, site in row.get("branches", {}).items()}


def collect(request, response):
    trace = response.get("branchTrace")
    if trace is None:
        return {}
    binding = request.get("branchTrace")
    gov.require(binding and isinstance(trace, dict) and isinstance(trace.get("hits"), dict)
                and all(gov.same(trace.get(k), v) for k, v in binding.items() if k != "sites"),
                "stale or mismatched branch trace")
    result = {}
    for key, hit in trace["hits"].items():
        site = binding["sites"].get(key)
        gov.require(site and isinstance(hit, dict) and type(hit.get("outcome")) is bool
                    and type(hit.get("count")) is int and hit["count"] > 0
                    and all(gov.same(hit.get(k), v) for k, v in site.items()), "unbound branch hit")
        case_quality.completed(hit)
        result[key] = hit["outcome"]
    return result
