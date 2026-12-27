#!/usr/bin/env python3
"""黄金集（goldenset）预留轨道。

当前没有人工标注的黄金集，本脚本只做两件事：
  1) 预留固定的目录/文件契约与骨架，后续 warmup 时直接填标注；
  2) 在黄金集就绪后，用同一套身份/对齐指标做「人工真值 vs 自动判定」的校验
     （precision / recall / F1 / Cohen κ），避免自动指标自说自话。

为什么单独预留：黄金集是方向 7 的校准依赖，必须与主评估解耦——没有黄金集时
主流程照常出诊断值，但不得把「自动一致」当成「人工验证通过」。

goldenset 目录契约（全部 UTF-8）：
  meta.json         {schema, version, createdAt, labeler, scope, note}
  features.jsonl    人工真值条目（每行一个 JSON；id 必须稳定）
  pairs.jsonl       人工确认的 old→new 对齐（可选；无则只评条目级）
  README.md         标注口径与边界说明

骨架由 `init` 生成，条目为空并标记 warmup 未完成；`check` 在空集上返回
WARMUP_NOT_READY（默认退出 0，`--strict` 退出 2），`score` 在空集上拒绝评分。
"""
import argparse
import hashlib
import json
import os
import sys

GOLDENSET_SCHEMA = 'goldenset-1'


def die(msg, code=1):
    print(f'[goldenset] FAIL {msg}', file=sys.stderr)
    sys.exit(code)


def log(msg):
    print(f'[goldenset] {msg}')


def _sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _read_jsonl(path):
    rows, errors = [], []
    if not os.path.exists(path):
        return rows, errors
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append({'file': os.path.basename(path), 'line': ln, 'error': str(e)})
            continue
        if not isinstance(obj, dict):
            errors.append({'file': os.path.basename(path), 'line': ln,
                           'error': '不是 JSON 对象'})
            continue
        rows.append(obj)
    return rows, errors


def cmd_init(a):
    if os.path.exists(a.out) and not a.force:
        die(f'目录已存在（加 --force 覆盖骨架文件，不动已有内容）: {a.out}')
    os.makedirs(a.out, exist_ok=True)
    meta_path = os.path.join(a.out, 'meta.json')
    if not os.path.exists(meta_path) or a.force:
        meta = {
            'schema': GOLDENSET_SCHEMA,
            'version': 1,
            'status': 'warmup',
            'labeler': a.labeler,
            'scope': a.scope,
            'note': '骨架已生成，条目为空；完成人工标注后将 status 改为 ready',
        }
        json.dump(meta, open(meta_path, 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1, sort_keys=True)
    for name, header in (('features.jsonl', '人工真值条目：id/module/title/status/anchors'),
                         ('pairs.jsonl', '人工对齐：old/new/decision/evidence')):
        p = os.path.join(a.out, name)
        if not os.path.exists(p) or a.force:
            with open(p, 'w', encoding='utf-8') as f:
                f.write(f'# {header}\n')
    readme = os.path.join(a.out, 'README.md')
    if not os.path.exists(readme) or a.force:
        open(readme, 'w', encoding='utf-8').write(
            '# 黄金集（预留）\n\n'
            '本目录是人工标注黄金集的预留位。当前为空，主评估照常产出诊断值，'
            '但不得声称「人工验证通过」。\n\n'
            '## 标注口径\n'
            '- 条目级：每条真值必须有稳定 id 与源码/证据锚；状态枚举与主流程一致。\n'
            '- 对齐级：old→new 的 decision ∈ match / split / merge / unmatch，'
            '并附证据；ID-only 对齐不得标 match。\n\n'
            '## warmup 待办（TODO）\n'
            '1. 抽取分层样本（至少覆盖 part/none/翻转边界，稳定态可抽样）。\n'
            '2. 双人独立标注 + 分歧仲裁，记录标注者与仲裁结论。\n'
            '3. 把 meta.json 的 status 改为 ready，并填 labeler/scope。\n'
            '4. 运行 `goldenset.py score` 得到 precision/recall/F1/κ，'
            '与自动指标并排披露。\n')
    log(f'骨架已生成: {a.out}（status=warmup；填条目后改 meta.json status=ready）')


def cmd_check(a):
    d = a.goldenset
    if not os.path.isdir(d):
        die(f'黄金集目录不存在: {d}')
    meta_path = os.path.join(d, 'meta.json')
    errors = []
    meta = {}
    if not os.path.exists(meta_path):
        errors.append({'file': 'meta.json', 'error': '缺失'})
    else:
        try:
            meta = json.load(open(meta_path, encoding='utf-8'))
        except json.JSONDecodeError as e:
            errors.append({'file': 'meta.json', 'error': str(e)})
    if meta and meta.get('schema') != GOLDENSET_SCHEMA:
        errors.append({'file': 'meta.json',
                       'error': f'schema 应为 {GOLDENSET_SCHEMA}'})
    feats, e1 = _read_jsonl(os.path.join(d, 'features.jsonl'))
    pairs, e2 = _read_jsonl(os.path.join(d, 'pairs.jsonl'))
    errors.extend(e1 + e2)
    ids = [r.get('id') for r in feats]
    missing_id = [i for i, x in enumerate(ids) if not x]
    dup = sorted({x for x in ids if x and ids.count(x) > 1})
    if missing_id:
        errors.append({'file': 'features.jsonl',
                       'error': f'{len(missing_id)} 条缺 id'})
    if dup:
        errors.append({'file': 'features.jsonl', 'error': f'重复 id: {dup[:10]}'})
    for r in pairs:
        if r.get('decision') not in ('match', 'split', 'merge', 'unmatch', None):
            errors.append({'file': 'pairs.jsonl',
                           'error': f'未知 decision: {r.get("decision")!r}'})
    ready = (meta.get('status') == 'ready' and feats and not errors)
    status = 'READY' if ready else ('WARMUP_NOT_READY' if not errors else 'INVALID')
    result = {
        'schema': GOLDENSET_SCHEMA,
        'goldenset': d,
        'ready': bool(ready),
        'status': status,
        'metaStatus': meta.get('status'),
        'features': len(feats),
        'pairs': len(pairs),
        'errors': errors,
        'fileHashes': {n: _sha_file(os.path.join(d, n))
                       for n in ('meta.json', 'features.jsonl', 'pairs.jsonl')
                       if os.path.exists(os.path.join(d, n))},
        'rule': 'warmup/空集只告警；主流程不得把自动一致当人工验证通过',
    }
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if errors:
        sys.exit(1)
    if not ready and a.strict:
        sys.exit(2)


def _prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = (2 * p * r / (p + r)) if (p is not None and r is not None and p + r) else None
    return p, r, f1


def _kappa(pairs):
    """Cohen κ（二分类：预测对齐 vs 人工对齐）用于对齐判定一致性。"""
    if not pairs:
        return None
    a = [1 if p['gold'] else 0 for p in pairs]
    b = [1 if p['pred'] else 0 for p in pairs]
    n = len(pairs)
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return round((po - pe) / (1 - pe), 5) if pe != 1 else None


def cmd_score(a):
    d = a.goldenset
    check = {'features': len(_read_jsonl(os.path.join(d, 'features.jsonl'))[0])}
    if not check['features']:
        die('黄金集为空：拒绝评分（先完成 warmup 标注）', 2)
    feats, e1 = _read_jsonl(os.path.join(d, 'features.jsonl'))
    pairs, e2 = _read_jsonl(os.path.join(d, 'pairs.jsonl'))
    if e1 or e2:
        die(f'黄金集解析错误: {e1 + e2}')
    pred, e3 = _read_jsonl(a.predictions)
    if e3:
        die(f'预测文件解析错误: {e3}')
    gold_ids = {r['id'] for r in feats}
    item_preds = [r for r in pred if r.get('status')]
    pair_preds = [r for r in pred if r.get('new')]
    pred_by = {r['id']: r for r in item_preds if r.get('id')}

    # 条目级：自动判定是否命中人工真值，且状态一致
    tp = fp = fn = 0
    status_mismatch = []
    for gid in gold_ids:
        g = next(r for r in feats if r['id'] == gid)
        p = pred_by.get(gid)
        if p is None:
            fn += 1
            continue
        if p.get('status') == g.get('status'):
            tp += 1
        else:
            fp += 1
            status_mismatch.append({'id': gid, 'gold': g.get('status'),
                                    'pred': p.get('status')})
    for pid in pred_by:
        if pid not in gold_ids:
            fp += 1
    p, r, f1 = _prf(tp, fp, fn)

    # 对齐级（有 pairs 才算）
    align_pairs = []
    if pairs:
        pred_pairs = {(x.get('old'), x.get('new')) for x in pair_preds}
        for pr in pairs:
            gold = pr.get('decision') == 'match'
            pred_flag = (pr.get('old'), pr.get('new')) in pred_pairs
            align_pairs.append({'old': pr.get('old'), 'new': pr.get('new'),
                                'gold': gold, 'pred': pred_flag})
    out = {
        'schema': GOLDENSET_SCHEMA,
        'goldenset': d,
        'predictions': a.predictions,
        'itemLevel': {'truePositive': tp, 'falsePositive': fp, 'falseNegative': fn,
                      'precision': round(p, 5) if p is not None else None,
                      'recall': round(r, 5) if r is not None else None,
                      'f1': round(f1, 5) if f1 is not None else None,
                      'statusMismatch': status_mismatch[:20]},
        'alignmentLevel': {'pairs': len(align_pairs),
                           'kappa': _kappa(align_pairs),
                           'agreement': round(
                               sum(1 for x in align_pairs if x['gold'] == x['pred'])
                               / len(align_pairs), 5) if align_pairs else None},
        'rule': '黄金集分数与自动指标必须并列披露；κ 低说明对齐判定不可信，'
                '不得用平均分掩盖',
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))


def _self_test():
    import tempfile
    import shutil
    td = tempfile.mkdtemp(prefix='goldenset-')
    try:
        class A:
            out = os.path.join(td, 'gs')
            force = False
            labeler = 'selftest'
            scope = 'selftest'
        cmd_init(A)
        assert os.path.exists(os.path.join(td, 'gs', 'meta.json'))
        # 空集 check：严格模式退出 2
        class B:
            goldenset = os.path.join(td, 'gs')
            strict = True
        try:
            cmd_check(B)
            raise AssertionError('空集严格模式应退出 2')
        except SystemExit as e:
            assert e.code == 2, e.code
        # 填一条并改 ready：严格模式通过
        meta = json.load(open(os.path.join(td, 'gs', 'meta.json'), encoding='utf-8'))
        meta['status'] = 'ready'
        json.dump(meta, open(os.path.join(td, 'gs', 'meta.json'), 'w'), ensure_ascii=False)
        with open(os.path.join(td, 'gs', 'features.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'id': 'F1', 'status': 'full', 'module': 'm',
                                'title': 't'}, ensure_ascii=False) + '\n')
        with open(os.path.join(td, 'gs', 'pairs.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'old': 'O1', 'new': 'N1', 'decision': 'match',
                                'evidence': 'x'}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'old': 'O2', 'new': 'N2', 'decision': 'unmatch',
                                'evidence': 'y'}, ensure_ascii=False) + '\n')
        class C:
            goldenset = os.path.join(td, 'gs')
            strict = True
        cmd_check(C)
        # 预测：条目命中 + 一条漂移；对齐命中
        pred = os.path.join(td, 'pred.jsonl')
        with open(pred, 'w', encoding='utf-8') as f:
            f.write(json.dumps({'id': 'F1', 'status': 'full'}) + '\n')
            f.write(json.dumps({'id': 'F2', 'status': 'part'}) + '\n')
            f.write(json.dumps({'id': 'F1', 'old': 'O1', 'new': 'N1'}) + '\n')
        class D:
            goldenset = os.path.join(td, 'gs')
            predictions = pred
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_score(D)
        out = json.loads(buf.getvalue())
        assert out['itemLevel']['truePositive'] == 1
        assert out['itemLevel']['falsePositive'] == 1
        assert out['alignmentLevel']['kappa'] == 1.0
        print('[goldenset] SELF-TEST PASS（骨架生成 / 空集 WARMUP_NOT_READY / '
              '条目级 P/R/F1 / 对齐级 κ / 严格模式退出码）')
    finally:
        shutil.rmtree(td, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description='黄金集预留与人工真值校验')
    sub = ap.add_subparsers(dest='cmd')
    i = sub.add_parser('init', help='生成黄金集骨架')
    i.add_argument('--out', required=True)
    i.add_argument('--labeler', default=None)
    i.add_argument('--scope', default=None)
    i.add_argument('--force', action='store_true')
    c = sub.add_parser('check', help='校验黄金集结构与就绪状态')
    c.add_argument('--goldenset', required=True)
    c.add_argument('--strict', action='store_true',
                   help='未就绪（warming/空集）时退出 2')
    s = sub.add_parser('score', help='人工真值 vs 自动预测')
    s.add_argument('--goldenset', required=True)
    s.add_argument('--predictions', required=True)
    sub.add_parser('--self-test', help=argparse.SUPPRESS)
    ap.add_argument('--self-test', action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if a.cmd == 'init':
        cmd_init(a)
    elif a.cmd == 'check':
        cmd_check(a)
    elif a.cmd == 'score':
        cmd_score(a)
    else:
        ap.print_help()


if __name__ == '__main__':
    main()
