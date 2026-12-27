"""Policy shared by OCR measurements, adjusted scores, dimensional votes and reports."""
import math

import metric_contract as MC


DEFAULT_COMPOSITE = dict(ssim=.3, dom=.25, layout=.25, interaction=.2)


def _weights(group, name, default):
    value = group.get(name, default)
    if not isinstance(value, dict) or any(MC.number(w) < 0 for w in value.values()):
        raise ValueError('invalid weights.' + name)
    if name == 'composite' and (value.keys() != DEFAULT_COMPOSITE.keys() or
            not math.isclose(math.fsum(value.values()), 1., abs_tol=1e-12, rel_tol=0.)):
        raise ValueError('invalid weights.composite')
    return value


def policy(cfg):
    group = cfg.get('weights', {})
    if not isinstance(group, dict):
        raise ValueError('invalid weights')
    result = dict(thresholds=MC.thresholds(cfg),
                  weightsComposite=_weights(group, 'composite', DEFAULT_COMPOSITE),
                  weightsByDimension=_weights(group, 'byDimension', {}))
    if cfg.get('handoffProtocol'):
        from handoff_evidence import binding_digest
        result['handoffSha256'] = binding_digest(cfg['comparabilityGate']['handoffSnapshot'])
    return result


def verify(cfg, data):
    """Legacy reports may lack policy fields. Never relabel a different recorded policy."""
    wanted = policy(cfg)
    if data:
        recorded = data.get('thresholds', data.get('thresholdsUsed'))
        if recorded is not None and MC.thresholds({'thresholds': recorded}) != wanted['thresholds']:
            raise ValueError('threshold mismatch: recompute metrics')
        for field in ('weightsComposite', 'weightsByDimension'):
            if field in data and data[field] != wanted[field]:
                raise ValueError('weight mismatch: recompute metrics')
        if data.get('handoffSha256') != wanted.get('handoffSha256'):
            raise ValueError('handoff mismatch: recompute metrics')
        if 'perState' in data:
            by_state(data['perState'])
    return wanted


def by_state(rows):
    result = {}
    for row in rows:
        name = row.get('state') if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip() or name in result:
            raise ValueError('missing or duplicate state: ' + str(name))
        result[name] = row
    return result


def composite(row, weights):
    """Strict layout, one state and all four measurements, including zero-weight fields."""
    _weights({'composite': weights}, 'composite', DEFAULT_COMPOSITE)
    values = {k: MC.checked_value(k, row[k]) for k in DEFAULT_COMPOSITE if row.get(k) is not None}
    if values.keys() != DEFAULT_COMPOSITE.keys():
        return None
    total = sum(map(MC.number, weights.values()))
    return float(sum(MC.number(weights[k]) * MC.number(v) for k, v in values.items()) / total)


def formula(weights):
    return ' + '.join(f'{weights[k]}·{k}' for k in DEFAULT_COMPOSITE)


def insufficient(coverage):
    """Missing evidence above 20% suppresses a verdict, not the observed measurements."""
    if not coverage or 'planned' not in coverage and 'n' not in coverage:
        return False
    planned = coverage.get('planned', coverage.get('n', 0) + coverage.get('na', 0))
    comparable = coverage.get('comparable', coverage.get('n', 0))
    return not planned or 5 * (planned - comparable) > planned


def vote_label(aggregate, key):
    coverage = aggregate.get('coverage', {}).get(key)
    ratio = aggregate.get('votes', {}).get(key)
    vote = 'N/A' if ratio is None else f'{ratio:.1%}'
    if coverage:
        vote += '（{passed}/{comparable}，计划 {planned}，缺测 {missing}）'.format(**coverage)
    return '证据不足 · ' + vote if insufficient(coverage) else vote
