#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""功能身份契约（feature identity · 内容寻址 featureKey + feature-contract + 跨轮身份校验）。

问题：`FP-{module}-{seq}` 这类 ID 是位置标签，不是功能身份。跨轮复用同一 ID 时，指向的
可能已经是另一条功能；只锁 ID 集无法发现「同 ID 换了内容」。本脚本把身份从「ID 对齐」改为
「内容寻址」：

  featureKey = sha256(version | kind | module | symbolId | anchorPaths |
                      triggerType | observableType | normalizedAcceptance)

  - anchorPaths 只保留文件路径，不含行号（行号漂移不改变身份）；
  - triggerType / observableType 使用受控词表，可从既有字段或标题/说明推断；
  - acceptance 优先取显式字段，否则取标题/名称的规范化文本；
  - ID 不进入 featureKey：同内容换 ID 仍是同一功能；同 ID 换内容必须得到不同 featureKey。

产出 `feature-contract.jsonl`（每行一条冻结身份），供 P1 分母契约、锁、枚举收敛门与
crosswalk 使用。本脚本只做机械身份计算，不参与语义判定。

用法：
  feature_identity.py build --kind fp --input fp.jsonl --out feature-contract.jsonl
  feature_identity.py verify --contract feature-contract.jsonl --fp fp.jsonl [--tc tc.jsonl]
  feature_identity.py diff --a old.jsonl --b new.jsonl --out identity-diff.json
  feature_identity.py --self-test

设计纪律见 references/feature-identity.md 与 references/measurement-contract.md。
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict

from evidence_locations import ANCHOR_RE

try:
    import measurement_lock as ML
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    ML = None

FEATURE_KEY_VERSION = 'fk-1'

TRIGGER_TYPES = ('mount', 'click', 'route', 'state', 'network', 'timer', 'lifecycle', 'other')
OBSERVABLE_TYPES = ('ui', 'state', 'request', 'tracking', 'navigation', 'storage', 'other')

TRIGGER_HINTS = (
    ('mount', ('进入', '进场', '加载', '首屏', '初始化', '挂载', 'mount', 'onload',
               'onlaunch', 'onshow', 'created')),
    ('click', ('点击', '轻触', 'tap', 'click', '长按', '双击')),
    ('route', ('跳转', '导航', '路由', 'navigate', 'redirect', 'router', 'url', 'scheme')),
    ('state', ('状态', '切换', '刷新', 'setdata', 'state', 'store', '选中', '展开', '收起')),
    ('network', ('请求', '接口', 'api', 'request', 'fetch', 'ajax', '响应')),
    ('timer', ('定时', '轮询', '延时', 'timer', 'interval', 'timeout')),
    ('lifecycle', ('生命周期', '卸载', '销毁', 'unload', 'destroy', 'hide', 'show')),
)
OBSERVABLE_HINTS = (
    ('tracking', ('埋点', 'eventid', 'spm', '曝光', '上报', 'track', 'report')),
    ('navigation', ('跳转', 'url', 'scheme', '路由', 'navigate', '路径')),
    ('request', ('请求', '接口', 'api', 'request', '参数', '响应')),
    ('storage', ('缓存', '存储', 'storage', 'localstorage', '持久化')),
    ('state', ('状态', 'state', 'store', '数据', '字段', '值')),
    ('ui', ('界面', '页面', '展示', '渲染', 'ui', '组件', '布局')),
)
TEXT_FIELDS = {
    'fp': ('sourceEvidence', 'targetEvidence', 'note', 'acceptance'),
    'tc': ('note', 'acceptance', 'title'),
    'trk': ('source', 'target', 'note', 'acceptance'),
}


def die(msg):
    print(f'[feature-identity] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[feature-identity] {msg}', file=sys.stderr)


def _sha(obj):
    if ML is not None:
        return ML.sha256_obj(obj)
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def norm_text(value):
    """身份文本规范化：小写、去标点/空白，保留字母数字与 CJK。"""
    t = (value or '').lower()
    t = re.sub(r'[\s/|()（）\[\]{}<>「」『』：:，,、·—\-_=+*#]+', '', t)
    t = re.sub(r'[^\w\u4e00-\u9fff]+', '', t)
    return t


def _module(row):
    return (row.get('module') or row.get('group') or '').strip()


def _symbol(row):
    return (row.get('symbolId') or row.get('symbol') or row.get('qualified') or '').strip()


def _text(row, kind):
    fields = TEXT_FIELDS.get(kind, TEXT_FIELDS['fp'])
    return ' '.join(str(row.get(f) or '') for f in fields)


def _infer(hints, explicit, text, default='other'):
    allowed = {name for name, _ in hints} | {default}
    if explicit and str(explicit).strip().lower() in allowed:
        return str(explicit).strip().lower()
    hay = f'{explicit or ""} {text or ""}'.lower()
    for name, keys in hints:
        if any(k.lower() in hay for k in keys):
            return name
    return default


def trigger_type(row):
    return _infer(TRIGGER_HINTS, row.get('triggerType') or row.get('trigger'),
                  _text(row, row.get('_kind', 'fp')), 'other')


def observable_type(row):
    return _infer(OBSERVABLE_HINTS, row.get('observableType') or row.get('observable'),
                  _text(row, row.get('_kind', 'fp')), 'ui')


def acceptance_text(row):
    return row.get('acceptance') or row.get('title') or row.get('name') or ''


def anchors(row, kind='fp'):
    """只保留证据中的文件路径（排序去重）；行号漂移不改变身份。"""
    text = _text(row, kind) + ' ' + str(row.get('anchors') or '')
    return sorted({m.group(1) for m in ANCHOR_RE.finditer(text)})


def feature_key(row, kind='fp'):
    """内容寻址身份。id 不参与：同内容换 ID 仍同键，同 ID 换内容必换键。"""
    probe = dict(row)
    probe['_kind'] = kind
    payload = {
        'v': FEATURE_KEY_VERSION,
        'kind': kind,
        'module': _module(row),
        'symbol': _symbol(row),
        'anchors': anchors(row, kind),
        'trigger': trigger_type(probe),
        'observable': observable_type(probe),
        'acceptance': norm_text(acceptance_text(row)),
    }
    return _sha(payload)


def soft_key(row, kind='fp'):
    """不含 module 的弱身份：用于枚举收敛里的拆分/合并与模块归属分歧探测。"""
    payload = {
        'v': FEATURE_KEY_VERSION,
        'kind': kind,
        'symbol': _symbol(row),
        'anchors': anchors(row, kind),
        'acceptance': norm_text(acceptance_text(row)),
    }
    return _sha(payload)


def _sub_capabilities(row):
    """子能力清单（可选的加权完成度输入）；只做确定性规范化，不进入 featureKey。"""
    raw = row.get('subCapabilities')
    if not isinstance(raw, list):
        return []
    out = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            out.append({'id': item, 'weight': None})
        elif isinstance(item, dict):
            out.append({'id': str(item.get('id') or item.get('name') or f'cap-{i}'),
                        'weight': item.get('weight')})
    return sorted(out, key=lambda x: x['id'])


def build_contract(rows, kind='fp'):
    """把输入行转成冻结身份契约（按 id 排序，确定性输出）。"""
    out = []
    for row in sorted(rows, key=lambda x: str(x.get('id'))):
        if not row.get('id'):
            die(f'{kind.upper()} 存在无 id 行，无法建立身份契约')
        probe = dict(row)
        probe['_kind'] = kind
        out.append({
            'id': row['id'],
            'kind': kind,
            'featureKey': feature_key(row, kind),
            'featureKeyVersion': FEATURE_KEY_VERSION,
            'softKey': soft_key(row, kind),
            'module': _module(row),
            'symbolId': _symbol(row),
            'anchors': anchors(row, kind),
            'trigger': trigger_type(probe),
            'triggerDetail': str(row.get('trigger') or ''),
            'observable': observable_type(probe),
            'observableDetail': str(row.get('observable') or ''),
            'acceptance': norm_text(acceptance_text(row)),
            'subCapabilities': _sub_capabilities(row),
        })
    return out


def _id_map_sha(rows):
    return _sha({r['id']: r.get('featureKey') for r in rows})


def summarize_contract(rows, kind=None):
    fks = [r['featureKey'] for r in rows if r.get('featureKey')]
    missing = [r.get('id') for r in rows if not r.get('featureKey')]
    dup = sorted(k for k, n in Counter(fks).items() if n > 1)
    kinds = sorted({r.get('kind') for r in rows if r.get('kind')})
    return {
        'featureKeyVersion': FEATURE_KEY_VERSION,
        'kind': kind or (kinds[0] if len(kinds) == 1 else None),
        'kinds': kinds,
        'count': len(rows),
        'withFeatureKey': len(fks),
        'coverage': round(len(fks) / len(rows), 5) if rows else None,
        'featureKeySetSha256': _sha(sorted(set(fks))) if fks else None,
        'idToFeatureKeySha256': _id_map_sha(rows),
        'idSetSha256': _sha(sorted(r['id'] for r in rows)),
        'duplicateFeatureKeys': dup,
        'missingFeatureKey': missing,
    }


def summarize_rows(kind, rows):
    """从原始输入行计算身份摘要；行内已有 featureKey 时直接采用。"""
    if all(r.get('featureKey') for r in rows):
        return summarize_contract(rows, kind)
    return summarize_contract(build_contract(rows, kind), kind)


def summarize_inputs(inputs):
    """inputs: {kind: rows}；返回跨类身份摘要。"""
    return {
        'featureKeyVersion': FEATURE_KEY_VERSION,
        'kinds': {kind: summarize_rows(kind, rows) for kind, rows in inputs.items()},
    }


def verify_contract(contract_rows, inputs):
    """校验 feature-contract 与当前输入身份一致；返回 {ok, drifts, summary}。"""
    drifts = []
    # 行内声称的 featureKey 必须与内容复算一致：防止陈旧/伪造键绕过身份校验
    for kind, rows in inputs.items():
        for r in rows:
            recorded = r.get('featureKey')
            if not recorded:
                continue
            recomputed = feature_key(r, kind)
            if recomputed != recorded:
                drifts.append({'check': 'FEATUREKEY_MISMATCH', 'kind': kind,
                               'id': r.get('id'), 'recorded': recorded,
                               'recomputed': recomputed,
                               'detail': '行内 featureKey 与内容不符：条目内容已变或键被改写'})
    contract_by_kind = defaultdict(list)
    for row in contract_rows:
        if not row.get('featureKey'):
            drifts.append({'check': 'CONTRACT_MISSING_FEATUREKEY', 'id': row.get('id')})
            continue
        contract_by_kind[row.get('kind') or 'fp'].append(row)

    summary = {}
    for kind, rows in inputs.items():
        ids = [r.get('id') for r in rows]
        if len(ids) != len(set(ids)):
            drifts.append({'check': 'DUPLICATE_ID', 'kind': kind,
                           'ids': sorted({i for i in ids if ids.count(i) > 1})[:10]})
        current = summarize_rows(kind, rows)
        summary[kind] = current
        expected_rows = contract_by_kind.get(kind) or []
        expected = summarize_contract(expected_rows, kind) if expected_rows else None
        if expected is None:
            drifts.append({'check': 'CONTRACT_MISSING_KIND', 'kind': kind})
            continue
        if expected['count'] != current['count']:
            drifts.append({'check': 'CONTRACT_COUNT_DRIFT', 'kind': kind,
                           'expected': expected['count'], 'actual': current['count']})
        if expected['featureKeySetSha256'] != current['featureKeySetSha256']:
            drifts.append({'check': 'IDENTITY_SET_DRIFT', 'kind': kind,
                           'expected': expected['featureKeySetSha256'],
                           'actual': current['featureKeySetSha256']})
        if expected['idToFeatureKeySha256'] != current['idToFeatureKeySha256']:
            exp_map = {r['id']: r.get('featureKey') for r in expected_rows}
            cur_map = {r['id']: r.get('featureKey') for r in
                       (rows if all(x.get('featureKey') for x in rows)
                        else build_contract(rows, kind))}
            reassigned = sorted(i for i in exp_map.keys() & cur_map.keys()
                                if exp_map[i] != cur_map[i])
            if reassigned:
                drifts.append({'check': 'ID_REASSIGNED', 'kind': kind,
                               'ids': reassigned[:10], 'count': len(reassigned),
                               'detail': '同 ID 在不同轮映射到不同 featureKey，该 ID 不得用于跨轮对齐'})
        if current.get('duplicateFeatureKeys'):
            drifts.append({'check': 'DUPLICATE_FEATUREKEY', 'kind': kind,
                           'keys': current['duplicateFeatureKeys'][:10],
                           'detail': '同轮多条共用 featureKey：分母粒度未拆开'})
        if current.get('coverage') != 1.0:
            drifts.append({'check': 'FEATUREKEY_COVERAGE', 'kind': kind,
                           'actual': current.get('coverage')})
    return {'ok': not drifts, 'drifts': drifts, 'summary': summary}


def diff_contracts(a_rows, b_rows, kind=None):
    """跨轮身份差异：集合 Jaccard、同 ID 换内容、同内容换 ID。"""
    a = summarize_contract(a_rows, kind)
    b = summarize_contract(b_rows, kind)
    a_keys = {r['featureKey'] for r in a_rows if r.get('featureKey')}
    b_keys = {r['featureKey'] for r in b_rows if r.get('featureKey')}
    inter = a_keys & b_keys
    union = a_keys | b_keys
    a_map = {r['id']: r.get('featureKey') for r in a_rows}
    b_map = {r['id']: r.get('featureKey') for r in b_rows}
    shared_ids = sorted(a_map.keys() & b_map.keys())
    id_reassigned = sorted(i for i in shared_ids if a_map[i] != b_map[i])
    key_to_a = defaultdict(list)
    key_to_b = defaultdict(list)
    for i, k in a_map.items():
        key_to_a[k].append(i)
    for i, k in b_map.items():
        key_to_b[k].append(i)
    key_recycled = sorted(k for k in inter
                          if sorted(key_to_a[k]) != sorted(key_to_b[k]))
    return {
        'identityVersion': FEATURE_KEY_VERSION,
        'a': a, 'b': b,
        'jaccard': round(len(inter) / len(union), 5) if union else None,
        'matchedKeys': len(inter), 'unionKeys': len(union),
        'sharedIds': len(shared_ids),
        'idReassigned': {'count': len(id_reassigned), 'ids': id_reassigned[:20]},
        'keyRecycled': {'count': len(key_recycled), 'keys': key_recycled[:20]},
        'verdict': ('IDENTITY_STABLE' if union and len(inter) == len(union) and not id_reassigned
                    else 'IDENTITY_DRIFT' if union else 'IDENTITY_EMPTY'),
        'note': 'ID 只作人类标签；跨轮对齐以 featureKey 为准。'
                'ID_REASSIGNED 表示同一 ID 已换内容，不得再用该 ID 做对齐证据。',
    }


def load_rows(path, what='JSONL'):
    """宽松读取：允许首行 census/meta（无 id），其余行必须是对象。"""
    if not path or not os.path.exists(path):
        die(f'{what} 输入不存在: {path}')
    rows = []
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            die(f'{what} 第 {ln} 行 JSON 解析失败: {e}')
        if not isinstance(obj, dict):
            die(f'{what} 第 {ln} 行不是对象')
        if 'id' not in obj and ('path' in obj or 'fingerprint' in obj):
            continue  # census/symbol 头
        rows.append(obj)
    if not rows:
        die(f'{what} 为空')
    return rows


def _self_test():
    a = {'id': 'FP-A-01', 'module': 'M', 'title': '打开设置', 'status': 'full',
         'symbolId': 'S1', 'sourceEvidence': 'src/settings.ts:10'}
    b = {'id': 'FP-A-02', 'module': 'M', 'title': '返回首页', 'status': 'full',
         'symbolId': 'S2', 'sourceEvidence': 'src/home.ts:20'}
    ka, kb = feature_key(a, 'fp'), feature_key(b, 'fp')
    assert ka != kb, '同 ID 换内容必须换 featureKey'
    same = {**a, 'id': 'FP-Z-99', 'sourceEvidence': 'src/settings.ts:999'}
    assert feature_key(same, 'fp') == ka, 'ID/行号不进入身份，同内容必须同键'
    contract = build_contract([a, b], 'fp')
    assert len({r['featureKey'] for r in contract}) == 2
    ver = verify_contract(contract, {'fp': [a, b]})
    assert ver['ok'], ver
    # 同 ID 换内容 → ID_REASSIGNED
    ver2 = verify_contract(contract, {'fp': [a, b]})
    assert ver2['ok']
    ver3 = verify_contract(build_contract([a, b], 'fp'), {'fp': [b, a]})
    assert ver3['ok'], '行序不影响身份'
    swapped = [a, {**b, 'title': '打开设置', 'symbolId': 'S1',
                   'sourceEvidence': 'src/settings.ts:10'}]
    ver4 = verify_contract(contract, {'fp': swapped})
    assert not ver4['ok'] and any(d['check'] in ('IDENTITY_SET_DRIFT', 'ID_REASSIGNED')
                                  for d in ver4['drifts']), ver4
    # 重复 featureKey（同内容多条）必须被识别
    dup = summarize_rows('fp', [a, {**a, 'id': 'FP-A-02'}])
    assert dup['duplicateFeatureKeys'], dup
    # 跨轮：同内容换 ID → 键匹配（ID 不是身份）
    a2 = {**a, 'id': 'FP-NEW-01'}
    d = diff_contracts(build_contract([a, b], 'fp'), build_contract([a2, b], 'fp'))
    assert d['matchedKeys'] == 2 and d['idReassigned']['count'] == 0, d
    # 同 ID 换内容 → ID_REASSIGNED
    a3 = {**a, 'title': '完全不同', 'symbolId': 'S9', 'sourceEvidence': 'src/x.ts:1'}
    d2 = diff_contracts(build_contract([a], 'fp'), build_contract([a3], 'fp'))
    assert d2['jaccard'] == 0.0 and d2['idReassigned']['count'] == 1, d2
    # 归一化与确定性
    assert norm_text('打开 设置（入口）') == norm_text('打开设置入口')
    assert feature_key(a, 'fp') == ka
    print('[feature-identity] SELF-TEST PASS（内容寻址 featureKey：ID/行号不进入身份 / '
          '同 ID 换内容=ID_REASSIGNED / 同内容换 ID 仍匹配 / 重复键识别 / 跨轮 diff / 确定性）')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd')

    b = sub.add_parser('build', help='生成 feature-contract.jsonl')
    b.add_argument('--kind', default='fp', choices=('fp', 'tc', 'trk'))
    b.add_argument('--input', required=True)
    b.add_argument('--out', default='feature-contract.jsonl')
    b.add_argument('--require-unique', action='store_true',
                   help='冻结前检查重复身份，有冲突时列出 ID 并停止写入')

    v = sub.add_parser('verify', help='校验契约与输入身份一致')
    v.add_argument('--contract', required=True)
    v.add_argument('--fp')
    v.add_argument('--tc')
    v.add_argument('--trk')
    v.add_argument('--out')

    d = sub.add_parser('diff', help='跨轮身份差异')
    d.add_argument('--a', required=True)
    d.add_argument('--b', required=True)
    d.add_argument('--out', default='identity-diff.json')

    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if a.cmd == 'build':
        rows = load_rows(a.input, a.kind.upper())
        contract = build_contract(rows, a.kind)
        s = summarize_contract(contract, a.kind)
        if s['duplicateFeatureKeys']:
            collisions = {key: [] for key in s['duplicateFeatureKeys']}
            for item in contract:
                if item['featureKey'] in collisions:
                    collisions[item['featureKey']].append(item['id'])
            log('重复身份与关联 ID ' + json.dumps(collisions, ensure_ascii=False))
            if a.require_unique:
                die('冻结前检查未通过。复核触发条件与可观察预期，禁止更换编号或删除样本消除冲突。')
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
        with open(a.out, 'w', encoding='utf-8') as f:
            for row in contract:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
        print(f"[feature-identity] build OK: {a.out} · kind={a.kind} · count={s['count']} · "
              f"coverage={s['coverage']} · duplicates={len(s['duplicateFeatureKeys'])} · "
              f"digest={str(s['featureKeySetSha256'])[:16]}…")
        return
    if a.cmd == 'verify':
        contract = load_rows(a.contract, 'feature-contract')
        inputs = {}
        for kind in ('fp', 'tc', 'trk'):
            p = getattr(a, kind)
            if p:
                inputs[kind] = load_rows(p, kind.upper())
        if not inputs:
            die('verify 至少需要一个 --fp/--tc/--trk')
        r = verify_contract(contract, inputs)
        if a.out:
            json.dump(r, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if r['ok']:
            print(f"[feature-identity] verify PASS: {a.contract}")
            return
        for d in r['drifts']:
            print(f"[feature-identity] DRIFT {d}", file=sys.stderr)
        sys.exit(2)
    if a.cmd == 'diff':
        A = [r for r in load_rows(a.a, 'A') if r.get('featureKey')]
        B = [r for r in load_rows(a.b, 'B') if r.get('featureKey')]
        if not A or not B:
            die('diff 需要两侧都含 featureKey 的契约（先 build）')
        r = diff_contracts(A, B)
        json.dump(r, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print(f"[feature-identity] diff {r['verdict']} · jaccard={r['jaccard']} · "
              f"matched={r['matchedKeys']}/{r['unionKeys']} · "
              f"idReassigned={r['idReassigned']['count']} · 输出 {a.out}")
        return
    if not getattr(a, 'cmd', None):
        ap.print_help()
        sys.exit(2)


if __name__ == '__main__':
    main()
