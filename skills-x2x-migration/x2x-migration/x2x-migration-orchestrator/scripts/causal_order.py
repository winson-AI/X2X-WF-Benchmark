"""Compare relative occurrence order within explicitly related logical calls."""
import case_quality
import governance as gov


def plan(project, cases, declarations):
    gov.require(isinstance(declarations, dict), "invalid causal groups")
    result = {}
    inventory = {c["id"]: c for c in cases}
    for cid, groups in declarations.items():
        facts = project.get("factChecks", {}).get(cid, {})
        channels = inventory.get(cid, {}).get("channels", [])
        gov.require(isinstance(groups, list) and groups, "missing causal groups")
        result[cid] = []
        for group in groups:
            gov.require(isinstance(group, list) and len(group) >= 2 and all(
                isinstance(fid, str) and facts.get(fid, {}).get("kind") == "trace"
                and "fact:" + fid in channels and fid in project.get("targetBindings", {})
                for fid in group) and len(set(group)) == len(group), "unbound causal group")
            members = sorted(group)
            gov.require(members not in result[cid], "duplicate causal group")
            result[cid].append(members)
    return result


def _ordinals(hit):
    stamps = hit.get("ordinals")
    if stamps is not None:
        count = hit.get("count")
        gov.require(type(count) is int and count > 0 and isinstance(stamps, list) and len(stamps) == count
                    and all(type(i) is int and i >= 0 for i in stamps)
                    and stamps == sorted(set(stamps)), "invalid causal ordinals")
    return stamps


def _sequence(stamps):
    events = [(i, fid) for fid, positions in stamps.items() for i in positions or ()]
    gov.require(len({i for i, _ in events}) == len(events), "ambiguous causal order")
    if all(stamps.values()):
        return [fid for _, fid in sorted(events)]
    return None


def sequence(group, hits):
    return _sequence({fid: _ordinals(hits.get(fid, {})) for fid in group})


def capture(groups, hits, semantic):
    for group in groups:
        order = sequence(group, hits)
        if order is not None:
            semantic.setdefault("orders", {})[gov.digest(group)] = order


def compare(groups, hits, semantic, verified, differences):
    pending = set()
    invalid = None
    for group in groups:
        expected = semantic.get("orders", {}).get(gov.digest(group))
        stamps = {}
        try:
            for fid in group:
                positions = [_ordinals(row) for row in hits.get(fid, [])]
                stamps[fid] = positions[0] if positions and all(p == positions[0] for p in positions) else None
            actual = _sequence(stamps)
        except ValueError as error:
            # Finish unrelated groups before rejecting the malformed receipt.
            invalid = error
            pending.update(group)
            continue
        if not expected or not actual or actual != expected:
            pending.update(group)
            if expected and actual and differences is not None:
                differences.update(group)
    for fid in pending:
        verified.pop(fid, None)
    if invalid is not None:
        raise invalid


def links(project, declarations):
    """Bind producer and consumer fields to the same ordered execution."""
    gov.require(isinstance(declarations, dict), "invalid data links")
    for cid, rules in declarations.items():
        groups = project.get("causalGroups", {}).get(cid, [])
        gov.require(isinstance(rules, list) and rules, "missing data links")
        seen = set()
        for rule in rules:
            gov.require(isinstance(rule, dict) and rule.keys() == {"producer", "consumer"}
                        and gov.digest(rule) not in seen, "invalid data link")
            seen.add(gov.digest(rule))
            for role, fields in (("producer", ("result", "effects")), ("consumer", ("arguments",))):
                path = rule[role]
                gov.require(isinstance(path, list) and 3 <= len(path) <= 32 and isinstance(path[0], str)
                            and type(path[1]) is int and path[1] >= 0 and path[2] in fields
                            and all((isinstance(k, str) and k) or (type(k) is int and k >= 0)
                                    for k in path[3:]), "invalid data path")
            pair = {rule["producer"][0], rule["consumer"][0]}
            gov.require(len(pair) == 2 and any(pair <= set(group) for group in groups), "unbound data link")
    return declarations


def _endpoint(hit, path):
    _, index, *fields = path
    try:
        stamp = hit["ordinals"][index]
        value = hit["calls"][index]
        for key in fields:
            if not isinstance(value, dict if isinstance(key, str) else list):
                return None
            value = value[key]
    except (IndexError, KeyError, TypeError):
        return None
    if type(stamp) is not int or stamp < 0 or case_quality.measurement_strength(value, named=True) != "behavior":
        return None
    return stamp, gov.digest(value)


def relation(rule, hits):
    producer, consumer = rule["producer"], rule["consumer"]
    left = _endpoint(hits.get(producer[0], {}), producer)
    right = _endpoint(hits.get(consumer[0], {}), consumer)
    if left is None or right is None:
        return None
    return left[0] < right[0] and left[1] == right[1]


def capture_links(rules, hits, semantic):
    for rule in rules:
        measured = relation(rule, hits)
        if measured is not None:
            semantic.setdefault("links", {})[gov.digest(rule)] = measured


def compare_links(rules, hits, semantic, verified, differences):
    for rule in rules:
        pair = [rule[role][0] for role in ("producer", "consumer")]
        confirmed = semantic.get("links", {}).get(gov.digest(rule))
        # All bound locations must demonstrate the same logical transfer.
        rows = [hits.get(fid, []) for fid in pair]
        if confirmed is True and all(rows):
            endpoints = [[_endpoint(hit, rule[role]) for hit in sites]
                         for role, sites in zip(("producer", "consumer"), rows)]
            if all(all(values) for values in endpoints):
                if all(len(set(values)) == 1 for values in endpoints) and relation(
                        rule, dict(zip(pair, (sites[0] for sites in rows)))):
                    continue
                if differences is not None:
                    differences.update(pair)
        for fid in pair:
            verified.pop(fid, None)
