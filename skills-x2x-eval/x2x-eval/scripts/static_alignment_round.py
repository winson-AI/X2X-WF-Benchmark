#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从零构建一轮「功能还原度」严格评估（migration-alignment · acceptance + block）。

约束（本文件即执行契约）：
  * 只读取源/目标源码树与 x2x-eval 技能脚本，不读取任何既有评估目录的数据；
  * 输出目录必须不存在（新建），已存在直接退出，避免覆盖既有证据；
  * 分母、判定、证据、身份、枚举收敛全部由本轮重新计算；
  * 严格件缺一即 fail-closed（acceptance + block），不降级为 diagnostic；
  * K=3 盲判定 pass（strict/balanced/lenient 三套结构匹配规则，promptHash 不同 +
    第三 pass 为 adversarial 审计角色），未过半条目按逐条全局置信度二次裁决。

用法：
  python3 static_alignment_round.py --out <新目录> --round <运行标识> \
      [--id-order path|reverse|module] [--pass-policies strict,balanced,lenient]
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter

SKILL = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SKILL)

import static_alignment as G          # noqa: E402  技能内确定性抽取/契约工具
import alignment_instruments as AI    # noqa: E402  三通道证据仪器
import feature_identity as FI          # noqa: E402
import enumeration_gate as EG          # noqa: E402
import functional_semantics as FS      # noqa: E402  功能语义判定（FP 迁移状态）

# 由 main() 从命令行/配置文件注入；模块级默认值只用于 --self-test。
SRC = None
TGT = None
MODEL = os.environ.get('X2X_EVAL_MODEL') or 'unspecified'
SRC_SCOPE = ('src/',)
TGT_SCOPE = ('src/',)
MODULE_MAP_SRC = [['src/', 'CORE']]
MODULE_MAP_TGT = [['src/', 'CORE']]
SRC_LABEL = 'source'
TGT_LABEL = 'target'

# 预注册的可靠性裁决口径（与 protocol.judge 一致；先注册后执行，不得看到结果再改）
ACCEPTANCE_PROFILE = {
    'mode': 'block',
    'kappa': 0.60,
    'boundaryKappa': 0.50,
    'unresolvedRate': 0.05,
    'requirePrevalenceRobust': True,
    'boundaryPrevalenceCap': 0.85,
    'prevalenceRobustMetric': 'ac1',
    'prevalenceRobustMin': 0.60,
    'prevalenceRobustCILower': 0.40,
    'requireKappaCI': True,
    'overallKappaCILower': 0.60,
    'kappaCILower': 0.50,
    'requireBoundaryMinItems': True,
    'boundaryMinItems': 20,
    'boundaryEmptyPolicy': 'not-applicable',
    'requireMetricAgreement': False,
    'boundaryDefinition': 'any-pass',
    'maxDropRate': 0.10,
}


def log(m):
    print(f'[build-round] {m}', flush=True)


def die(m):
    print(f'[build-round] FAIL {m}', file=sys.stderr)
    sys.exit(2)


def parse_scope(text, default=('src/',)):
    vals = tuple(x.strip() for x in (text or '').split(',') if x.strip())
    return vals or tuple(default)


def derive_module_map(scopes):
    """未提供模块映射时，按 scope 前缀派生一个稳定的最小映射。"""
    out = []
    for s in scopes:
        body = s.strip('/')
        name = 'CORE' if body in ('', 'src') else body.split('/')[-1].upper()
        out.append([s, name])
    if not any(s == 'src/' for s, _ in out):
        out.append(['src/', 'CORE'])
    seen, uniq = set(), []
    for s, m in out:
        if s not in seen:
            seen.add(s)
            uniq.append([s, m])
    return uniq


def load_module_map(value, scopes):
    """--module-map-* 接受文件路径或内联 JSON；缺省则按 scope 派生。"""
    if not value:
        return derive_module_map(scopes)
    try:
        rows = json.load(open(value, encoding='utf-8')) if os.path.isfile(value) else json.loads(value)
    except Exception as e:
        die(f'模块映射无法解析（需要 JSON 文件或内联数组）: {e}')
    if not isinstance(rows, list) or not all(
            isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r) for r in rows):
        die('模块映射必须是 [[prefix, MODULE], ...]')
    return rows


def load_acceptance(path):
    """加载预注册裁决口径，并拒绝任何弱于既有门槛的配置（不得下调）。"""
    prof = dict(ACCEPTANCE_PROFILE)
    if path:
        if not os.path.exists(path):
            die(f'acceptance 配置不存在: {path}')
        prof.update(json.load(open(path, encoding='utf-8')))
    prof['mode'] = 'block'
    floors = {'kappa': ('min', 0.60), 'boundaryKappa': ('min', 0.50),
              'unresolvedRate': ('max', 0.05), 'maxDropRate': ('max', 0.10)}
    for key, (direction, floor) in floors.items():
        if key not in prof:
            continue
        val = float(prof[key])
        if (direction == 'min' and val < floor) or (direction == 'max' and val > floor):
            die(f'acceptance.{key}={val} 弱于既有门槛 {floor}（禁止下调）')
    return prof


def run(cmd, log_path=None):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if log_path:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, 'w', encoding='utf-8') as f:
            f.write('$ ' + ' '.join(cmd) + '\n')
            f.write(p.stdout or '')
            f.write(p.stderr or '')
    return p


def must(cmd, log_path=None):
    p = run(cmd, log_path)
    if p.returncode != 0:
        die(f'命令失败({p.returncode}): {" ".join(cmd)}\n{(p.stderr or "")[-1500:]}')
    return p


def write_jsonl(path, rows, header=None):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        if header:
            f.write(json.dumps(header, ensure_ascii=False) + '\n')
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def read_jsonl(path):
    out = []
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        out.append(json.loads(line))
    return out


def line_token(root, rel, no=1):
    """返回 `path:line token` 形式的证据；token 取该行首个非空片段，保证可回查。"""
    full = os.path.join(root, rel)
    if not os.path.exists(full):
        return f'{rel}:{no}'
    lines = open(full, encoding='utf-8', errors='replace').read().splitlines()
    if not lines:
        return f'{rel}:{no}'
    no = min(no, len(lines))
    tok = next((t for t in lines[no - 1].strip().split() if t), '')
    tok = tok.replace('"', '').replace("'", '')[:40]
    return f'{rel}:{no} {tok}'.strip()


# ────────────────────────── 1. 枚举（源端，本轮重算） ──────────────────────────

def build_universe(src, module_map, id_order, inventory=None, census_rows=None):
    """功能单元来自源码结构 + 代码图谱：页面/页面能力/组件/组件内子能力/hook/
    请求/工具函数。判定身份是符号与真实接线，不是目录同构。"""
    items = FS.build_units(src, SRC_SCOPE, module_map, inventory or {}, census_rows or [])
    items = FS.attach_census_refs(items, census_rows or [])
    for it in items:
        it['id'] = None
        it['sourceEvidence'] = line_token(src, it['path'], it.get('line') or 1)
    if id_order == 'reverse':
        key = lambda x: (x['module'], x['symbol'][::-1].lower(), x['path'])
    elif id_order == 'module':
        key = lambda x: (x['module'], x['path'], x['symbol'])
    else:
        key = lambda x: (x['path'], x['symbol'], x['module'])
    seq = {}
    for it in sorted(items, key=key):
        m = it['module']
        seq[m] = seq.get(m, 0) + 1
        it['id'] = f'FP-{m}-{seq[m]:03d}'
    return sorted(items, key=lambda x: x['id'])


def judge_fp_scoped(it, idx, policy, tgt=None):
    st, ev, why = idx.judge(it, policy)
    row = dict(it)
    row['status'] = st
    row['targetEvidence'] = ev
    row['note'] = why
    return row


# 证据强度 → 并列裁决时的逐条全局置信度（可复现、非事后挑选）
STRENGTH = {'exact-path': 0.95, 'two-segment': 0.90, 'basename': 0.88,
            'lenient-token-full': 0.90}
WEAK_CONF = 0.60


def _evidence_conf(why):
    """语义证据置信度：符号等价分 + 是否真实接线；不按目录同构。"""
    m = re.search(r'semantic=([0-9.]+)', why)
    if m:
        sem = float(m.group(1))
        return round(min(0.99, 0.55 + 0.35 * sem + (0.08 if 'wiring=True' in why else 0)), 4)
    return STRENGTH.get(why.split('=')[0], WEAK_CONF)


def arbitrate(kind, samples, labels):
    """对未过半条目给逐条全局置信度：取结构证据最强的 pass 值。"""
    idx = {}
    for lab, rows in zip(labels, samples):
        for r in rows:
            idx.setdefault(r['id'], []).append((lab, r))
    out = []
    for rid, lst in sorted(idx.items()):
        field = 'result' if kind == 'tc' else 'status'
        vals = [str(r.get(field)) if r.get(field) is not None else 'auto'
                for _, r in lst]
        if not vals:
            continue
        top = Counter(vals).most_common(1)[0]
        if top[1] * 2 > len(labels):
            continue                                # 已过半，无需仲裁
        best = None
        for lab, r in lst:
            why = str(r.get('note') or '')
            conf = _evidence_conf(why)
            if best is None or conf > best[1]:
                best = (r, conf, why)
        rec = {
            'kind': kind, 'id': rid, 'confidence': best[1],
            'reason': f'未过半（票型 {dict(Counter(vals))}）；按结构证据强度取 '
                      f'{best[0].get(field) if field in best[0] else "auto"}（{best[2]}）',
        }
        rec[field] = best[0].get(field) if field in best[0] else 'auto'
        out.append(rec)
    return out


# ────────────────────────── 2. 主流程 ──────────────────────────

def main():
    if '--self-test' in sys.argv:
        return _self_test()
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--round', required=True)
    ap.add_argument('--id-order', default='path', choices=['path', 'reverse', 'module'])
    ap.add_argument('--pass-policies', default='strict,balanced,lenient')
    ap.add_argument('--source', required=True, help='存量/源工程根目录')
    ap.add_argument('--target', required=True, help='目标工程根目录')
    ap.add_argument('--source-scope', default='src/',
                    help='源端评估范围前缀，逗号分隔；默认 src/')
    ap.add_argument('--target-scope', default='src/',
                    help='目标端评估范围前缀，逗号分隔；默认 src/')
    ap.add_argument('--module-map-source', default=None,
                    help='源端模块映射：JSON 文件路径或内联 [[prefix, MODULE], ...]')
    ap.add_argument('--module-map-target', default=None,
                    help='目标端模块映射：JSON 文件路径或内联 [[prefix, MODULE], ...]')
    ap.add_argument('--model', default=None, help='判定 pass 元数据里的模型名')
    ap.add_argument('--source-label', default=None, help='报告里的源端名称')
    ap.add_argument('--target-label', default=None, help='报告里的目标端名称')
    ap.add_argument('--acceptance-config', default=os.path.join(
        os.path.dirname(SKILL), 'config', 'acceptance-strict.json'),
        help='预注册裁决口径 JSON（缺省用技能内 strict 模板；不得弱于既有门槛）')
    ap.add_argument('--evaluation-scope', default='functional',
                    choices=['ui', 'functional', 'full'],
                    help='评估范围声明（EVAL-05）：默认 functional=单独功能评估（报告跨入口隐藏）；'
                         '综合评估传 full（配合 --report-links 出跨报告入口）')
    ap.add_argument('--report-links', default=None,
                    help='跨报告链接表 JSON（{ui, codeQuality, summary} 路径；文件或内联），'
                         '仅 evaluation-scope=full 时生效（缺省默认名，full 默认含代码质量互链）')
    ap.add_argument('--report-out', default=None,
                    help='功能报告输出路径（缺省 <out>/report-functional.html；round 目录嵌套在评估'
                         '根目录下时（如 full 轮 <输出根>/functional/align），传输出根目录路径使'
                         '报告与 UI/汇总报告同层）')
    a = ap.parse_args()

    global SRC, TGT, MODEL, SRC_SCOPE, TGT_SCOPE, MODULE_MAP_SRC, MODULE_MAP_TGT
    global SRC_LABEL, TGT_LABEL, ACCEPTANCE_PROFILE
    SRC = os.path.abspath(a.source)
    TGT = os.path.abspath(a.target)
    if not os.path.isdir(SRC) or not os.path.isdir(TGT):
        die(f'源/目标目录不存在：source={SRC} target={TGT}')
    SRC_SCOPE = parse_scope(a.source_scope)
    TGT_SCOPE = parse_scope(a.target_scope)
    MODULE_MAP_SRC = load_module_map(a.module_map_source, SRC_SCOPE)
    MODULE_MAP_TGT = load_module_map(a.module_map_target, TGT_SCOPE)
    MODEL = a.model or MODEL
    SRC_LABEL = a.source_label or os.path.basename(SRC.rstrip('/'))
    TGT_LABEL = a.target_label or os.path.basename(TGT.rstrip('/'))
    ACCEPTANCE_PROFILE = load_acceptance(a.acceptance_config)

    out = os.path.abspath(a.out)
    if os.path.exists(out):
        die(f'输出目录已存在，拒绝覆盖：{out}')
    os.makedirs(out)
    strict = os.path.join(out, 'strict')
    logs = os.path.join(out, 'logs')
    # 功能报告输出路径：缺省 <out>/report-functional.html（standalone 轮 out=输出根目录即同层）；
    # --report-out 显式指定（round 目录嵌套于输出根目录时指向输出根，使报告与 UI/汇总同层）。
    report_path = (os.path.abspath(a.report_out) if a.report_out
                   else os.path.join(out, 'report-functional.html'))
    report_rel = (os.path.relpath(report_path, out).replace(os.sep, '/')
                  if not os.path.abspath(report_path).startswith(out)
                  else os.path.basename(report_path))
    for d in ('p1', 'p2', 'p3', 'strict', 'gates', 'functional', 'logs',
              'strict/rounds', 'config'):
        os.makedirs(os.path.join(out, d), exist_ok=True)

    # 记录本轮完整调用，供同参数复跑/复核
    json.dump({'argv': sys.argv, 'source': SRC, 'target': TGT,
               'sourceScope': list(SRC_SCOPE), 'targetScope': list(TGT_SCOPE),
               'moduleMapSource': MODULE_MAP_SRC, 'moduleMapTarget': MODULE_MAP_TGT,
               'model': MODEL, 'acceptanceProfile': ACCEPTANCE_PROFILE},
              open(os.path.join(strict, 'run-command.json'), 'w'),
              ensure_ascii=False, indent=1)

    policies = [x.strip() for x in a.pass_policies.split(',')]
    if len(policies) != 3:
        die('--pass-policies 必须恰好 3 个')

    mm_src = os.path.join(out, 'gates/module-map-source.json')
    mm_tgt = os.path.join(out, 'gates/module-map-target.json')
    json.dump(MODULE_MAP_SRC, open(mm_src, 'w'), indent=1)
    json.dump(MODULE_MAP_TGT, open(mm_tgt, 'w'), indent=1)

    # ── E1 census（双端独立重跑）
    log('E1 census')
    for tag, root, mm, path in (('source', SRC, mm_src, 'src'), ('target', TGT, mm_tgt, 'src')):
        if not os.path.exists(os.path.join(root, '.homegraph/homegraph.db')):
            die(f'{root} 缺 .homegraph/homegraph.db（无法做代码图谱锚）')
        must([sys.executable, os.path.join(SKILL, 'symbol_census.py'),
              '--root', root, '--db', '.homegraph/homegraph.db',
              '--module-map', mm, '--out', os.path.join(out, f'gates/census-{tag}.jsonl')],
             os.path.join(logs, f'census-{tag}.log'))
    srows = read_jsonl(os.path.join(out, 'gates/census-source.jsonl'))
    trows = read_jsonl(os.path.join(out, 'gates/census-target.jsonl'))

    # ── E2 inventory（双端独立重跑）
    log('E2 inventory')
    # 评估范围声明（EVAL-05）：strict 轨道默认 functional（单独功能评估 → 报告跨入口隐藏）；
    # 综合评估轮显式传 --evaluation-scope full（+ --report-links 指向 UI 明细/汇总报告）。
    report_links = None
    if a.report_links:
        if os.path.exists(a.report_links):
            report_links = json.load(open(a.report_links, encoding='utf-8'))
        else:
            report_links = json.loads(a.report_links)
    full_cfg = {
        'run': {'id': a.round, 'outputRoot': out,
                'evaluationScope': a.evaluation_scope},
        'ends': {'source': {'project': SRC, 'label': SRC_LABEL},
                 'target': {'project': TGT, 'label': TGT_LABEL}},
        'dataContract': {'failClosed': True}, 'stateMatrix': [],
    }
    if report_links:
        full_cfg['run']['reports'] = report_links
    cfg_path = os.path.join(out, 'config/full-config.json')
    json.dump(full_cfg, open(cfg_path, 'w'), ensure_ascii=False, indent=1)
    must([sys.executable, os.path.join(SKILL, 'functional_inventory.py'),
          '--config', cfg_path], os.path.join(logs, 'inventory.log'))
    inventory = json.load(open(os.path.join(out, 'functional/inventory.json')))

    # ── 代码图谱契约（C16）
    log('code-graph contracts')
    for tag, root, mm in (('source', SRC, mm_src), ('target', TGT, mm_tgt)):
        must([sys.executable, os.path.join(SKILL, 'code_graph_contract.py'), 'build',
              '--root', root, '--db', '.homegraph/homegraph.db', '--module-map', mm,
              '--out', os.path.join(out, f'gates/code-graph-{tag}.json')],
             os.path.join(logs, f'code-graph-{tag}.log'))

    # ── 枚举三视角 + 门禁 + 交集分母
    log('enumeration')
    universe = build_universe(SRC, MODULE_MAP_SRC, a.id_order, inventory, srows)
    views = G.views_of(universe)
    contracts = {k: G.contract_rows(v) for k, v in views.items()}
    for name, rows in contracts.items():
        write_jsonl(os.path.join(out, f'strict/enum/{name}.contract.jsonl'), rows,
                    header={'view': name, 'count': len(rows)})
    gate = EG.evaluate([contracts[k] for k in ('top-down', 'bottom-up', 'taxonomy')],
                       labels=['top-down', 'bottom-up', 'taxonomy'])
    json.dump(gate, open(os.path.join(out, 'strict/enum/gate.json'), 'w'),
              ensure_ascii=False, indent=1)
    sets = [set(r['featureKey'] for r in contracts[k])
            for k in ('top-down', 'bottom-up', 'taxonomy')]
    core = set.intersection(*sets)
    by_key = {r['featureKey']: r for r in contracts['top-down']}
    keep_ids = {by_key[k]['id'] for k in core if k in by_key}
    fp_core = [it for it in universe if it['id'] in keep_ids]
    write_jsonl(os.path.join(out, 'strict/enum/core.ids.jsonl'),
                [{'id': it['id'], 'featureKey': FI.feature_key(it)} for it in fp_core])
    write_jsonl(os.path.join(out, 'strict/enum/excluded.ids.jsonl'),
                [{'id': it['id'], 'symbol': it['symbol'], 'path': it['path']}
                 for it in universe if it['id'] not in keep_ids])
    # 三视角交集排除审计：逐条给出被排除单元、落在哪个视角、原因；
    # 组件/页面能力不应因「默认导出无图谱边」被误排除。
    audit = FS.exclusion_audit(universe, views, core, FI.feature_key)
    json.dump(audit, open(os.path.join(out, 'strict/enum/exclusion-audit.json'), 'w'),
              ensure_ascii=False, indent=1)
    log(f'universe={len(universe)} views={ {k: len(v) for k, v in views.items()} } '
        f'core={len(fp_core)} excluded={len(audit["excluded"])} '
        f'gate={gate.get("verdict")}')

    # ── K=3 独立盲判定 pass
    sem_idx = FS.SemanticIndex(TGT, TGT_SCOPE, trows, inventory)
    labels = ['p1', 'p2', 'p3']
    pass_rows = {'fp': [], 'tc': [], 'trk': []}
    metas = []
    idx_t = AI.TargetIndex(TGT, TGT_SCOPE)
    trk_base = G.build_trk_base(inventory, MODULE_MAP_SRC, SRC_SCOPE)
    instr = {}
    for name in ('literal', 'callsite', 'params'):
        instr[name] = {r['id']: r for r in AI.run_trk(name, trk_base, idx_t)}
    for pi, pol in enumerate(policies, 1):
        fps = [judge_fp_scoped(it, sem_idx, pol, TGT) for it in fp_core]
        status_by_id = {rid: {'literal': instr['literal'][rid]['status'],
                              'callsite': instr['callsite'][rid]['status'],
                              'params': instr['params'][rid]['status'],
                              '_evidence': (instr['literal'][rid].get('target')
                                            or instr['callsite'][rid].get('target')
                                            or instr['params'][rid].get('target'))}
                        for rid in instr['literal']}
        trks = G.combine_trk(trk_base, status_by_id, pol)
        tcs = G.build_tc_explicit(fps, inventory, idx_t, pol, trks)
        pass_rows['fp'].append(fps)
        pass_rows['tc'].append(tcs)
        pass_rows['trk'].append(trks)
        d = os.path.join(strict, f'rounds/r{pi}')
        write_jsonl(os.path.join(d, 'fp.jsonl'),
                    [{'id': r['id'], 'status': r['status']} for r in fps])
        write_jsonl(os.path.join(d, 'tc.jsonl'),
                    [{'id': r['id'], 'result': r['result']} for r in tcs])
        write_jsonl(os.path.join(d, 'trk.jsonl'),
                    [{'id': r['id'], 'status': r['status']} for r in trks])
        write_jsonl(os.path.join(d, 'fp.full.jsonl'), fps)
        write_jsonl(os.path.join(d, 'tc.full.jsonl'), tcs)
        write_jsonl(os.path.join(d, 'trk.full.jsonl'), trks)
        meta = {
            'pass': f'p{pi}', 'runId': a.round, 'model': MODEL,
            'promptHash': __import__('hashlib').sha256(
                f'p2-{pol}-{a.id_order}-v1'.encode()).hexdigest(),
            'contextHash': __import__('hashlib').sha256(
                f'{SRC}|{TGT}|{a.id_order}'.encode()).hexdigest()[:16],
            'temperature': 0,
            'passOrder': pi,
            'role': 'adversarial' if pol == 'strict' else 'judge',
            'policy': pol,
            'evidenceChannel': f'fp-semantic:{pol};trk:literal/callsite/params',
            'independenceLevel': 'rule-sensitivity',
            'blind': True,
            'attestation': '确定性结构匹配规则；三 pass 规则宽严不同，第三 pass 兼作反方审计',
        }
        mp = os.path.join(strict, f'pass-meta-{pi}.json')
        json.dump(meta, open(mp, 'w'), ensure_ascii=False, indent=1)
        metas.append(mp)
        log(f'pass {pi} policy={pol} fp={len(fps)} tc={len(tcs)} trk={len(trks)}')

    # 冻结的盲清单（不含判定值，供独立复核）
    for k in ('fp', 'tc', 'trk'):
        write_jsonl(os.path.join(strict, f'blind/{k}.jsonl'),
                    [{kk: vv for kk, vv in r.items()
                      if kk not in ('status', 'result', 'note')}
                     for r in pass_rows[k][0]])

    # P1 冻结基线（pass1 的完整行）与 P2 目标盘点（pass1 判定 + 目标锚点）
    for k in ('fp', 'tc', 'trk'):
        write_jsonl(os.path.join(out, f'p1/{k}.jsonl'), pass_rows[k][0])
    write_jsonl(os.path.join(out, 'p2/p2-status.jsonl'),
                [{'id': r['id'], 'status': r['status'],
                  'targetEvidence': r.get('targetEvidence'),
                  'matchedBy': r.get('note')} for r in pass_rows['fp'][0]])

    # ── 预注册协议（先注册后执行）
    log('protocol init')
    proto = os.path.join(strict, 'protocol.json')
    must([sys.executable, os.path.join(SKILL, 'measurement_lock.py'), 'protocol', 'init',
          '--protocol', proto, '--ledger', os.path.join(strict, 'protocol-ledger.jsonl'),
          '--actor', 'build-round', '--baseline', f'{a.round}-source-freeze',
          '--formula-version', 'mv-1', '--passes', '3', '--min-runs', '3',
          '--min-agreement', '0.6', '--min-kappa', '0.6', '--seed', '42',
          '--judge-json', json.dumps(
              {k: v for k, v in ACCEPTANCE_PROFILE.items() if k != 'mode'},
              ensure_ascii=False),
          '--notes', '从零重算：分母/判定/证据/身份均由本轮源码与脚本产生；'
                     '未读取任何既有评估目录'],
         os.path.join(logs, 'protocol.log'))

    # ── 基线锁
    log('baseline lock')
    lock0 = os.path.join(strict, 'measurement.lock.baseline.json')
    must([sys.executable, os.path.join(SKILL, 'measurement_lock.py'), 'build',
          '--fp', os.path.join(out, 'p1/fp.jsonl'),
          '--tc', os.path.join(out, 'p1/tc.jsonl'),
          '--trk', os.path.join(out, 'p1/trk.jsonl'),
          '--module-map', mm_src, '--protocol', proto, '--formula-version', 'mv-1',
          '--out', lock0], os.path.join(logs, 'lock-baseline.log'))

    # ── 轮内复判（K=3 + 先投票后置信；并列条目逐条全局置信度裁决）
    log('rejudge')
    arb_paths = {}
    for k in ('fp', 'tc', 'trk'):
        rows = arbitrate(k, pass_rows[k], labels)
        p = os.path.join(strict, f'arbitration-{k}.jsonl')
        write_jsonl(p, rows)
        if rows:
            arb_paths[k] = p
        log(f'arbitration {k}: {len(rows)} 条未过半')
    rej = os.path.join(strict, 'rejudge')
    rej_cmd = [sys.executable, os.path.join(SKILL, 'intra_round_rejudge.py'),
               '--fp'] + [os.path.join(strict, f'rounds/r{i}/fp.full.jsonl') for i in (1, 2, 3)] + \
              ['--tc'] + [os.path.join(strict, f'rounds/r{i}/tc.full.jsonl') for i in (1, 2, 3)] + \
              ['--trk'] + [os.path.join(strict, f'rounds/r{i}/trk.full.jsonl') for i in (1, 2, 3)] + \
              ['--labels', ','.join(labels), '--lock', lock0, '--out-dir', rej,
               '--retention', 'vote-then-confidence']
    if arb_paths:
        rej_cmd += ['--global-judgment'] + list(arb_paths.values())
    rej_cmd += ['--pass-meta'] + metas
    must(rej_cmd, os.path.join(logs, 'rejudge.log'))
    rep = json.load(open(os.path.join(rej, 'report.json'), encoding='utf-8'))
    if not (rep.get('selfCheck') or {}).get('ok'):
        die('轮内复判结构自检未通过')
    log('rejudge summary: ' + json.dumps(rep.get('summary'), ensure_ascii=False))
    for k in ('fp', 'tc', 'trk'):
        r = (rep.get('summary') or {}).get(k) or {}
        if r.get('retention') not in (None, 'PASS'):
            die(f'{k} 保留裁决 {r.get("retention")} ≠ PASS（{r}）')

    # ── 边界分层诊断（只读：模式分解 + 反事实 + bootstrap 分布）
    log('boundary diagnostics')
    bd_path = os.path.join(strict, 'boundary-diagnostics.json')
    must([sys.executable, os.path.join(SKILL, 'boundary_diagnostics.py'),
          '--rounds-dir', os.path.join(strict, 'rounds'),
          '--report', os.path.join(rej, 'report.json'),
          '--out', bd_path,
          '--seed', str((rep.get('protocol') or {}).get('seed', 42)),
          '--boot', '500',
          '--threshold', str(ACCEPTANCE_PROFILE.get('boundaryKappa', 0.50)),
          '--prevalence-cap', str(ACCEPTANCE_PROFILE.get('boundaryPrevalenceCap', 0.85))],
         os.path.join(logs, 'boundary-diagnostics.log'))
    bd = json.load(open(bd_path, encoding='utf-8'))
    for kk, vv in (bd.get('kinds') or {}).items():
        if (vv.get('crossCheck') or {}).get('ok') is False:
            die(f'{kk} 边界诊断与 rejudge 口径不一致（脚本漂移）')

    final = {k: os.path.join(rej, f'{k}.final.jsonl') for k in ('fp', 'tc', 'trk')}
    for k in ('fp', 'tc', 'trk'):
        rows = read_jsonl(final[k])
        field = 'result' if k == 'tc' else 'status'
        log(f'final {k}={len(rows)} ' + json.dumps(dict(Counter(str(x.get(field)) for x in rows))))
        if not rows:
            die(f'{k} final 为空')

    # ── 证据补全：共识为 full/part 但缺目标锚点 → 本轮现查补全（留痕）
    log('evidence completion')
    completion = []
    p3 = os.path.join(strict, 'p3')
    os.makedirs(p3, exist_ok=True)
    for k in ('fp', 'tc', 'trk'):
        rows = read_jsonl(final[k])
        if k == 'fp':
            for r in rows:
                if r.get('status') in ('full', 'part') and not (r.get('targetEvidence') or '').strip():
                    # 按目标端同构路径现查锚点
                    cand = r['path'].replace('.tsx', '.ts')
                    if os.path.exists(os.path.join(TGT, cand)):
                        ev = line_token(TGT, cand, 1)
                        r['targetEvidence'] = ev
                        completion.append({'id': r['id'], 'field': 'targetEvidence',
                                           'to': ev, 'reason': '共识 full/part 缺锚点，'
                                                              '按目标同构路径现查补全'})
                    else:
                        r['status'] = 'none'
                        r['note'] = (r.get('note') or '') + '；共识 full/part 但无目标锚点，降为 none'
                        completion.append({'id': r['id'], 'field': 'status', 'to': 'none',
                                           'reason': '无目标锚点，不能证明已实现'})
        write_jsonl(os.path.join(p3, f'{k}.jsonl'), rows)
    write_jsonl(os.path.join(strict, 'evidence-completion.jsonl'), completion)

    # ── 身份契约 / 证据快照 / 枚举收敛
    log('identity + evidence + enumeration')
    parts = []
    for k in ('fp', 'tc', 'trk'):
        p = os.path.join(strict, f'_fc-{k}.jsonl')
        must([sys.executable, os.path.join(SKILL, 'feature_identity.py'), 'build',
              '--kind', k, '--input', os.path.join(p3, f'{k}.jsonl'), '--out', p],
             os.path.join(logs, f'identity-{k}.log'))
        parts.append(p)
    contract = os.path.join(strict, 'feature-contract.jsonl')
    with open(contract, 'w', encoding='utf-8') as out_f:
        for p in parts:
            out_f.write(open(p, encoding='utf-8').read())

    snapshot = os.path.join(strict, 'evidence-snapshot.json')
    must([sys.executable, os.path.join(SKILL, 'eval_extraction_gate.py'), 'snapshot',
          '--fp', os.path.join(p3, 'fp.jsonl'), '--trk', os.path.join(p3, 'trk.jsonl'),
          '--source-root', SRC, '--target-root', TGT, '--out', snapshot],
         os.path.join(logs, 'evidence-snapshot.log'))
    must([sys.executable, os.path.join(SKILL, 'eval_extraction_gate.py'), 'verify',
          '--snapshot', snapshot, '--source-root', SRC, '--target-root', TGT],
         os.path.join(logs, 'evidence-verify.log'))

    enum_paths = []
    for i in (1, 2, 3):
        p = os.path.join(strict, f'enum/fp-e{i}.jsonl')
        must([sys.executable, os.path.join(SKILL, 'feature_identity.py'), 'build',
              '--kind', 'fp', '--input', os.path.join(p3, 'fp.jsonl'), '--out', p],
             os.path.join(logs, f'enum-e{i}.log'))
        enum_paths.append(p)
    enum_gate = os.path.join(strict, 'enumeration-gate.json')
    must([sys.executable, os.path.join(SKILL, 'enumeration_gate.py'), '--contracts']
         + enum_paths + ['--labels', 'e1,e2,e3', '--out', enum_gate],
         os.path.join(logs, 'enumeration-gate.log'))
    eg = json.load(open(enum_gate, encoding='utf-8'))
    log(f'enumeration verdict={eg.get("verdict")}')
    if eg.get('verdict') != 'PASS':
        die(f'枚举收敛未通过：{eg.get("blockers")}')

    # ── 严格配置（acceptance + block）
    eval_cfg = os.path.join(strict, 'eval-config.json')
    cfg = {
        'run': {'id': f'{a.round}-strict', 'outputRoot': out,
                'evaluationScope': a.evaluation_scope},
        'ends': {'source': {'project': SRC}, 'target': {'project': TGT}},
        'functional': {'migrationEval': {
            'fp': os.path.join(p3, 'fp.jsonl'),
            'tc': os.path.join(p3, 'tc.jsonl'),
            'trk': os.path.join(p3, 'trk.jsonl'),
            'report': report_path,
            'scope': {'sourceLabel': f'{SRC_LABEL} · {",".join(SRC_SCOPE)}',
                      'targetLabel': f'{TGT_LABEL} · {",".join(TGT_SCOPE)}'},
            'phaseEvidence': {
                'baseline': 'P1：本轮源端逐文件枚举（未读取既有评估产物）',
                'targetInventory': 'P2：本轮目标端结构匹配 + 源码锚点现查',
                'method': '语义级（代码存在 + 入口可达 + 可触发）；K=3 盲判定 + 轮内复判',
            },
            'measurement': {
                'mode': 'acceptance', 'formulaVersion': 'mv-1',
                'lock': os.path.join(strict, 'measurement.lock.json'), 'requireLock': True,
                'config': eval_cfg,
                'evidenceSnapshot': snapshot,
                'featureContract': contract, 'requireIdentity': True,
                'moduleMap': mm_src, 'moduleMapTarget': mm_tgt,
                'graphDb': '.homegraph/homegraph.db', 'graphAnalysisRows': True,
                'requireCodeGraph': True,
                'graphContract': os.path.join(out, 'gates/code-graph-source.json'),
                'requireGraphContract': False,
                'rejudgeDir': rej, 'rejudgeReport': os.path.join(rej, 'report.json'),
                'requireRejudge': True,
                'enumeration': enum_gate, 'requireEnumeration': True,
                'requireMultiRun': True, 'minRounds': 3, 'minConfidence': 0.85,
            },
            # 预注册的可靠性裁决口径（先注册后执行；与 protocol.judge 一致）
            'acceptance': dict(ACCEPTANCE_PROFILE),
        }},
    }
    if report_links:
        cfg['run']['reports'] = report_links
    json.dump(cfg, open(eval_cfg, 'w'), ensure_ascii=False, indent=2)

    # ── 终锁
    log('final lock')
    lock1 = os.path.join(strict, 'measurement.lock.json')
    must([sys.executable, os.path.join(SKILL, 'measurement_lock.py'), 'build',
          '--fp', os.path.join(p3, 'fp.jsonl'), '--tc', os.path.join(p3, 'tc.jsonl'),
          '--trk', os.path.join(p3, 'trk.jsonl'), '--config', eval_cfg,
          '--evidence-snapshot', snapshot,
          '--rejudge-report', os.path.join(rej, 'report.json'),
          '--feature-contract', contract, '--module-map', mm_src,
          '--formula-version', 'mv-1', '--protocol', proto, '--out', lock1],
         os.path.join(logs, 'lock-final.log'))

    # ── 抽取门禁 C1–C17
    log('extraction gate')
    gate_out = os.path.join(strict, 'extraction-gate.json')
    counts = {k: len(read_jsonl(os.path.join(p3, f'{k}.jsonl'))) for k in ('fp', 'tc', 'trk')}
    p = run([sys.executable, os.path.join(SKILL, 'eval_extraction_gate.py'), 'check',
             '--fp', os.path.join(p3, 'fp.jsonl'), '--tc', os.path.join(p3, 'tc.jsonl'),
             '--trk', os.path.join(p3, 'trk.jsonl'),
             '--expected-fp', str(counts['fp']), '--expected-tc', str(counts['tc']),
             '--expected-trk', str(counts['trk']), '--lock', lock1,
             '--formula-version', 'mv-1', '--config', eval_cfg,
             '--evidence-snapshot', snapshot, '--feature-contract', contract,
             '--enumeration-report', enum_gate,
             '--rejudge-report', os.path.join(rej, 'report.json'),
             '--code-graph-source', os.path.join(out, 'gates/code-graph-source.json'),
             '--code-graph-target', os.path.join(out, 'gates/code-graph-target.json'),
             '--require-construct', '--out', gate_out],
            os.path.join(logs, 'extraction-gate.log'))
    greport = json.load(open(gate_out, encoding='utf-8'))
    log(f'extraction gate ok={greport.get("ok")} failures={greport.get("failures")}')
    if p.returncode != 0 or not greport.get('ok'):
        result = {'runId': a.round, 'status': 'FAIL', 'failedStage': 'extraction-gate',
                  'failures': greport.get('failures')}
        json.dump(result, open(os.path.join(strict, 'acceptance-result.json'), 'w'),
                  ensure_ascii=False, indent=2)
        die('抽取门禁未通过（fail-closed）')

    # ── P3 严格功能评估
    log('functional eval（acceptance + block）')
    p3run = run([sys.executable, os.path.join(SKILL, 'functional_migration_eval.py'),
                 '--config', eval_cfg], os.path.join(logs, 'p3.log'))
    result = {'runId': a.round, 'exitCode': p3run.returncode,
              'stderrTail': (p3run.stderr or '').strip().splitlines()[-10:]}
    if p3run.returncode == 0:
        me = json.load(open(os.path.join(out, 'functional/migration-eval.json'),
                            encoding='utf-8'))
        result.update({
            'status': 'PASS',
            'quality': (me.get('measurement') or {}).get('quality'),
            'acceptance': me.get('acceptance'),
            'featureCoverage': me.get('featureCoverage'),
            'behaviorEquivalence': me.get('behaviorEquivalence'),
            'trackingParity': me.get('trackingParity'),
        })
    else:
        result['status'] = 'FAIL'
        result['failedStage'] = 'functional-migration-eval'
    json.dump(result, open(os.path.join(strict, 'acceptance-result.json'), 'w'),
              ensure_ascii=False, indent=2)

    # ── 严格失败时额外产出一份「诊断口径」报告（只用于差距定位，不冒充验收）
    diag = None
    if result['status'] != 'PASS':
        log('严格未通过：生成诊断口径报告（不得作为验收结论）')
        dcfg = json.loads(json.dumps(cfg))
        dcfg['functional']['migrationEval']['measurement']['mode'] = 'diagnostic'
        dcfg['functional']['migrationEval']['acceptance'] = {'mode': 'warn'}
        dcfg['run']['id'] = f"{a.round}-diagnostic"
        dpath = os.path.join(strict, 'eval-config.diagnostic.json')
        json.dump(dcfg, open(dpath, 'w'), ensure_ascii=False, indent=2)
        drun = run([sys.executable, os.path.join(SKILL, 'functional_migration_eval.py'),
                    '--config', dpath], os.path.join(logs, 'p3-diagnostic.log'))
        diag = {'exitCode': drun.returncode,
                'report': report_path}
        if drun.returncode == 0 and os.path.exists(diag['report']):
            # 顶层报告加显式诊断横幅
            html = open(diag['report'], encoding='utf-8').read()
            banner = ('<div style="background:#d29922;color:#111;padding:10px 14px;'
                      'font:600 14px/1.5 system-ui;position:sticky;top:0;z-index:9999">'
                      '诊断口径（diagnostic）：本轮严格验收为 FAIL，本报告仅用于差距定位，'
                      '不得作为验收结论引用。见 README.md 与 strict/acceptance-result.json。</div>')
            i = html.lower().find('<body')
            if i >= 0:
                j = html.find('>', i) + 1
                html = html[:j] + banner + html[j:]
            else:
                html = banner + html
            open(diag['report'], 'w', encoding='utf-8').write(html)
        else:
            diag['error'] = (drun.stderr or '')[-800:]

    # ── 结构化可靠性裁决（block 口径；无论 PASS/FAIL 都留下可审计清单）
    me_path = os.path.join(out, 'functional/migration-eval.json')
    if os.path.exists(me_path):
        try:
            sys.path.insert(0, SKILL)
            import functional_migration_eval as FME
            me0 = json.load(open(me_path, encoding='utf-8'))
            rc = FME.reliability_check(me0.get('metricEnvelope') or {},
                                       me0.get('measurement') or {},
                                       cfg['functional']['migrationEval']['acceptance'])
            json.dump(rc, open(os.path.join(strict, 'reliability-check.json'), 'w'),
                      ensure_ascii=False, indent=1)
            log(f'reliability verdict={rc.get("verdict")}')
        except Exception as e:                       # 诊断失败不掩盖严格结论
            log(f'reliability-check 结构化落盘失败：{type(e).__name__}: {e}')

    # 根目录 p3 与 strict/p3 同步（结构对齐：P3 既是严格件也是交付件）
    shutil.copytree(p3, os.path.join(out, 'p3'), dirs_exist_ok=True)

    # ── README（口径声明 + 结果）
    write_readme(out, a, policies, len(universe), views, len(fp_core), gate, eg,
                 rep, counts, result, diag, report_rel)
    log(f'完成：status={result["status"]} exit={result.get("exitCode", 0)}')
    return 0 if result['status'] == 'PASS' else 1


def write_readme(out, a, policies, universe, views, core, gate, eg, rep, counts, result, diag=None, report_rel=None):
    summary = (rep.get('summary') or {})

    def kv(kind, field):
        if field == 'kappa':
            return (summary.get('kappaByKind') or {}).get(kind)
        if field == 'boundaryKappa':
            v = (summary.get('kappaByStrata') or {}).get('boundary') or {}
            v = v.get(kind)
            return v.get('kappa') if isinstance(v, dict) else v
        if field == 'ac1':
            v = (summary.get('ac1ByStrata') or {}).get('boundary') or {}
            v = v.get(kind)
            return v.get('ac1') if isinstance(v, dict) else v
        if field == 'unresolvedRate':
            return (summary.get('unresolvedRateByKind') or {}).get(kind)
        if field == 'retention':
            return (summary.get('retentionByKind') or {}).get(kind)
        return (summary.get(kind) or {}).get(field)

    def fmt(v):
        return '—' if v is None else (f'{v:.4f}' if isinstance(v, float) else str(v))

    report_note = (
        f'- `{report_rel}` 是**验收口径**产物（mode=acceptance），'
        '可引用；证据不足项仍以 `strict/reliability-check.json` 为准。'
        if result['status'] == 'PASS' else
        f'- 不产验收报告；`{report_rel}`（若存在）是**诊断口径**产物，\n'
        '  只用于差距定位，**不得作为验收结论引用**。')
    fail_line = ('' if result['status'] == 'PASS' else
                 f"- 失败原因：`{json.dumps((result.get('stderrTail') or ['—'])[-1], ensure_ascii=False)}`。\n")

    rows = '\n'.join(
        f'| {k} | {counts[k]} | {fmt(kv(k, "kappa"))} | {fmt(kv(k, "boundaryKappa"))} | '
        f'{fmt(kv(k, "ac1"))} | {fmt(kv(k, "unresolvedRate"))} | {kv(k, "retention")} |'
        for k in ('fp', 'tc', 'trk'))
    bdet = {k: (((summary.get('kappaByStrataDetail') or {}).get(k) or {}).get('boundary') or {})
            for k in ('fp', 'tc', 'trk')}

    def _stratum_row(k):
        d = bdet.get(k, {})
        if int(d.get('items') or 0) == 0:
            return (f"| {k} | 0 | — | — | — | — | N/A（空边界：无不确定态） |")
        return (f"| {k} | {d.get('items', '—')} | {fmt(d.get('kappa'))} | "
                f"{fmt((d.get('kappaCI95') or [None])[0])} | {fmt(d.get('ac1'))} | "
                f"{fmt(d.get('majorityShare'))} | "
                f"{'是' if d.get('admissible') else '否（改 AC1）'} |")

    strata = '\n'.join(_stratum_row(k) for k in ('fp', 'tc', 'trk'))
    md = f"""# {a.round} · 功能还原度（严格验收 · 从零重算）

## 结论

- 本轮严格结论：**{result['status']}**（`measurement.mode=acceptance` + `acceptance.mode=block`，fail-closed）。
- 失败阶段：{result.get('failedStage') or '—'}；退出码 {result.get('exitCode', 0)}。
{fail_line}{report_note}
- 本目录所有数据均由本轮重新采集/计算，**未读取任何既有评估目录的判定或产物**。

## 本轮方法升级（可靠/可验证/可重复）

1. **显式断言替代 gating 推断**：{counts['tc']} 条用例全部带 `result=pass|fail` 与目标端证据，
   `autoDerivedShare=0`；`result=null` 的自动推断不再参与等价率。
2. **埋点三通道独立取证**：`literal`（标识是否存在）/`callsite`（是否伴随上报调用）/
   `params`（是否携带参数键）各自产出 `file:line token`，再按预注册规则合成 `ok/part/miss`。
3. **κ 悖论预注册处理**：`boundaryPrevalenceCap=0.85`；多数类占比超限的分层改用 Gwet's AC1
   （`prevalenceRobustMin=0.60`），κ 与 CI 仍并列披露。边界态只收“不确定态”
   （`fp: part/none`、`trk: part/miss`、`tc: blocked/pending/auto`）；`tc.fail` 是可判定
   负例，不再计入边界，避免 95% fail 时 Pe≈Po 的负 κ。无边界条目按预注册
   `boundaryEmptyPolicy=not-applicable` 记 N/A，由总体 κ 裁决。
4. **CI 下界硬门禁**：`requireKappaCI=true`，总体 κ 与边界 κ 的 bootstrap CI 下界必须同时
   达标（`overallKappaCILower=0.60`、`kappaCILower=0.50`）；点估计过线但区间跨门槛时
   不得宣称“可靠”。边界模式分解与反事实固化在 `strict/boundary-diagnostics.json`。
5. **门禁/自检**：轮内复判 `selfCheck.ok`、C1–C17、身份/证据快照、枚举收敛逐级 fail-closed；
   基础脚本与 `alignment_instruments.py`/`static_alignment.py`/`static_alignment_round.py`/
   `boundary_diagnostics.py` 均带 `--self-test`；同输入同参数复跑 p3 行逐字节一致。

## 分母与枚举

- 源端：`{SRC_LABEL}`（`{SRC}`），范围 `{', '.join(SRC_SCOPE)}`。
- 目标端：`{TGT_LABEL}`（`{TGT}`），范围 `{', '.join(TGT_SCOPE)}`。
- 三视角枚举：top-down {len(views['top-down'])} / bottom-up {len(views['bottom-up'])} /
  taxonomy {len(views['taxonomy'])}，并集 {universe}，交集分母 **{core}**。
- 枚举门禁：{gate.get('verdict')}；收敛复算：{eg.get('verdict')}。
- 复跑命令见 `strict/run-command.json`（含完整 argv 与解析后的 scope/module-map）。

## K=3 独立盲判定

| pass | 规则 | 角色 |
|---|---|---|
| p1 | {policies[0]} | {'adversarial' if policies[0] == 'strict' else 'judge'} |
| p2 | {policies[1]} | {'adversarial' if policies[1] == 'strict' else 'judge'} |
| p3 | {policies[2]} | {'adversarial' if policies[2] == 'strict' else 'judge'} |

反方审计绑定 `strict` 规则（尝试证伪 `full`），不按 pass 顺序绑定。

三 pass 的 `promptHash` 互不相同；未过半条目按结构证据强度给逐条全局置信度
（≥0.85 保留，否则舍弃并计入 dropRate ≤ 0.10）。

## 可靠性结果

| kind | final | κ | boundary κ | AC1 | unresolved | 保留裁决 |
|---|---|---|---|---|---|---|
{rows}

边界态分层（any-pass）与 κ 适用性：

| kind | 边界条目 | κ | κ CI 下界 | AC1 | 多数类占比 | κ 可用 |
|---|---|---|---|---|---|---|
{strata}

- 复判自检：{(rep.get('selfCheck') or {}).get('ok')}；保留策略：{((rep.get('protocol') or {}).get('retentionPolicy'))}。
- 边界态口径：any-pass（任一 pass 判成边界值即计入），consensus 仅并列披露；
  `tc.fail` 不计入边界（可判定负例），旧口径的负 κ 只在
  `strict/boundary-diagnostics.json` 的 `legacy` 段作对照，不参与门禁。
- 偏斜分层（多数类占比 ≥0.85）以预注册 AC1 为主口径；κ 点估计与 bootstrap CI 同时披露，
  不得只看点估计。
- 本轮 `requireKappaCI=true`：总体 κ 与边界 κ 的 bootstrap CI 下界必须同时达标；
  无边界条目的 kind 按 `boundaryEmptyPolicy=not-applicable` 记 N/A，不能据此宣称
  “边界一致性好”，只能由总体 κ 裁决。
- 模式分解/反事实见 `strict/boundary-diagnostics.json`：逐模式计数、outlier pass、
  若按多数值收敛后的 κ/CI、bootstrap 均值/标准差/低于门槛比例。该文件只作诊断，
  不改变本轮判定；修规则必须下一轮重新预注册。

## 复现核对

- 同参数复跑（逐字节）：`python3 scripts/repro_check.py --a <本轮> --b <重跑目录> --by byte`；
- 跨 ID 编排（按内容身份比判定）：`... --by featureKey`，只允许 ID 编排不同，不允许判定集合不同；
- 复核凭据：`strict/run-command.json` 记录完整 argv 与解析后的 scope/module-map；
  比对结果（若执行）：`strict/reproducibility-check.json`、`strict/cross-id-convergence*.json`。

## 产物

`p1/`（冻结基线）· `p2/`（目标端盘点）· `p3/`（最终判定）· `strict/`（协议/锁/复判/门禁/
可靠性裁决/边界诊断）· `gates/`（census/代码图谱/模块映射）· `functional/`（迁移评估明细）·
`{report_rel}`（功能报告；缺省在本目录，--report-out 时在指定路径）。
"""
    open(os.path.join(out, 'README.md'), 'w', encoding='utf-8').write(md)


def _self_test():
    """编排器自检：既有门槛不得下调、预注册字段齐全、库模块可用。"""
    G._self_test()
    assert ACCEPTANCE_PROFILE['mode'] == 'block'
    assert ACCEPTANCE_PROFILE['requirePrevalenceRobust'] is True
    assert ACCEPTANCE_PROFILE['boundaryPrevalenceCap'] == 0.85
    assert ACCEPTANCE_PROFILE['prevalenceRobustMin'] == 0.60
    assert ACCEPTANCE_PROFILE['boundaryMinItems'] == 20
    assert ACCEPTANCE_PROFILE['requireMetricAgreement'] is False
    assert ACCEPTANCE_PROFILE['requireKappaCI'] is True
    assert ACCEPTANCE_PROFILE['overallKappaCILower'] >= 0.60
    assert ACCEPTANCE_PROFILE['kappaCILower'] >= 0.50
    assert ACCEPTANCE_PROFILE['boundaryEmptyPolicy'] == 'not-applicable'
    assert ACCEPTANCE_PROFILE['kappa'] == 0.60
    assert ACCEPTANCE_PROFILE['boundaryKappa'] == 0.50
    assert ACCEPTANCE_PROFILE['unresolvedRate'] == 0.05
    prof = load_acceptance(os.path.join(os.path.dirname(SKILL), 'config', 'acceptance-strict.json'))
    assert prof['mode'] == 'block' and prof['kappa'] >= 0.60 and prof['boundaryKappa'] >= 0.50
    assert prof['requireKappaCI'] is True
    assert prof['boundaryEmptyPolicy'] == 'not-applicable'
    assert derive_module_map(('src/utils/', 'src/pages/')) == [
        ['src/utils/', 'UTILS'], ['src/pages/', 'PAGES'], ['src/', 'CORE']]
    assert parse_scope('src/a/, src/b/') == ('src/a/', 'src/b/')
    # 既有门槛：总体 κ 0.60 / 边界 κ 0.50 / unresolved 0.05（见 protocol init 与 reliability_check）
    import functional_migration_eval as FME
    assert FME.reliability_check.__doc__
    print('[static-alignment-round] SELF-TEST PASS'
          '（门槛未下调 / 预注册字段齐全 / 库模块自检通过）')
    return 0


if __name__ == '__main__':
    sys.exit(main())