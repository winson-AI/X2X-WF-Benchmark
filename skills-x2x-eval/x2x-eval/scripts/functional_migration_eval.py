#!/usr/bin/env python3
"""功能迁移评估执行器（三阶段对齐范式 · methodology §4e / migration-parity.md）。

范式（跨框架跨语言功能还原度的语义级评估）：
  P1 存量项目理解   源端冻结基线：功能点（FP）/ 测试用例（TC）/ 埋点点位（TRK）
                    三份清单（分母），每条含源码:行号 与行为规格
  P2 目标项目现状   目标端逐点核验：每个 FP 附目标端 file:line 证据与迁移状态
                    （可辅以组件映射表 / migration-eval 存档语义判定）
  P3 迁移进度对齐后评估（本脚本）：fail-closed 校验三份数据 → 指标计算 →
                    语义判定结果 JSON + 四区块 dashboard 风格 report html

三大指标（口径与 migration-parity.md 一致）：
  1 功能覆盖率   = 完全迁移 FP ÷ FP 总数（严格）；宽松口径部分×0.5；
                  另提供「排除平台特例/场景消解」参考口径（分母剔除对应未迁移子类）
  2 行为等价率   = 双端一致 TC ÷ 完成用例（pass+fail；blocked/pending 不计分母）
                  阈值联动：TC 可由关联 FP 状态自动判定（gating），显式 result 优先
  3 埋点准确率   = 调用+参数双一致 TRK ÷ TRK 总数（严格）；宽松口径部分一致×0.5
                  三维度判定：调用发生 / 标识一致（eventId/SPM）/ 参数一致

诚实纪律：
  - fail-closed 校验：文件缺失 / 未知状态枚举 / 重复 ID / TC 悬空引用 FP → 非零退出
  - full/part 缺 targetEvidence 不判死，逐条披露 evidenceMissing（不漂白、不缩分母）
  - TC result=null 走自动 gating 判定并标记 autoDerived；含 part 的关联且无显式
    result → pending（留分母外的披露桶，不冒充通过也不冒充失败）
  - 报告每个分数旁紧邻分母口径；未解决问题（none/part 清单）随分披露

严格默认（每次执行机械化执行，不靠执行者自觉）：
  - measurement.mode 缺省 acceptance（最严格）；缺锁/复判/身份/枚举/多轮/图谱/门禁
    任一即非零退出；仅显式 mode=diagnostic 可「披露后继续」（诊断值不得冒充验收）
  - 每次执行都先机械跑 eval_extraction_gate check（C1-C17），产物
    functional/extraction-gate.json；严格模式失败即停
  - 跨轮 ≥3 轮独立采样 + 逐条置信度（multiRun 报告或行内 runs/confidence ≥3）
  - 6 对分子/分母各出 point+95% CI（覆盖率 strict/loose/exPlatform、行为等价、
    埋点 strict/loose）；缺任一即判指标不可验证

用法：
  functional_migration_eval.py --config eval-config.json
      [--fp fp.jsonl] [--tc tc.jsonl] [--trk trk.jsonl]   # 覆盖 config 路径
      [--report-name report-functional.html]
  functional_migration_eval.py --self-test               # 合成数据全链路自验证

输入 JSONL 契约（每行一个对象）：
  FP  {id, module, title, status: full|part|none|none-platform|none-dissolved,
       sourceEvidence?, targetEvidence?, note?, confidence?, confidenceBasis?, votes?, runs?}
  TC  {id, module?, title, fps: [FP id], type?, result?: pass|fail|blocked|null,
       note?, confidence?, confidenceBasis?}    # result=null → 按关联 FP 状态自动判定
  TRK {id, name, group, status: ok|part|miss, source?, target?, note?,
       confidence?, confidenceBasis?}

置信度字段（可选；multi_run_align.py 多轮对齐产物自动携带）：
  confidence ∈ [0,1]（双盲一致 0.95 / 多数仲裁或双轮一致 0.85 / 分裂·单轮 0.50）；
  confidenceBasis 为依据文本；votes/runs 为多轮投票与在场轮数（展示用）。
  报告逐条展示置信度；低于 --min-confidence（默认 0.85）的条目进入 §4 仲裁披露桶，
  不静默删除。指标主口径仍为输入分母（final 列表由 multi_run_align 产出时已达标）。

输出：
  <outputRoot>/functional/migration-eval.json
  <art>/report-functional.html（按范围生成时，run.reports.functional 可指定路径）
"""
import argparse
import json
import math
import os
import random
import sys

try:
    import eval_lib as L
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    L = None

try:
    import measurement_lock as ML
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    ML = None

try:
    import code_graph_contract as CGC
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    CGC = None

try:
    import feature_identity as FI
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    FI = None

try:
    import eval_extraction_gate as GATE
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    GATE = None

FORMULA_VERSION = ML.FORMULA_VERSION if ML else 'mv-1'
CONTRACT_VERSION = ML.CONTRACT_VERSION if ML else 'mc-1'

# ── 严格默认（fail-closed by default）────────────────────────────────────────
# 每一次功能评估都必须先具备可机械校验的分母/公式/身份/证据/复判/多轮采样；
# diagnostic 是显式豁免（只出诊断值，不得冒充验收）。
STRICT_MODES = ('release', 'acceptance')
DEFAULT_MODE = 'acceptance'
STRICT_REQUIRE_DEFAULTS = {
    'requireLock': True,
    'requireRejudge': True,
    'requireIdentity': True,
    'requireEnumeration': True,
    'requireMultiRun': True,
    'requireCodeGraph': True,
    'requireMetricLedger': False,   # 台账始终自动产出；预注册台账为可选强约束
}

# 6 对分子/分母：3 指标 × 严格/宽松 + 覆盖率排除平台特例 + 行为等价（严格）
METRIC_PAIRS = (
    'featureCoverage',              # 功能覆盖率（严格）
    'featureCoverageLoose',         # 功能覆盖率（宽松 = +0.5×part）
    'featureCoverageExPlatform',    # 功能覆盖率（排除 none-platform/none-dissolved）
    'behaviorEquivalence',          # 行为等价率（pass ÷ pass+fail）
    'trackingParity',               # 埋点准确率（严格）
    'trackingParityLoose',          # 埋点准确率（宽松 = +0.5×part）
)


def _flag(mc, key, default=True):
    """测量契约布尔开关：缺省走严格默认（True），显式 false 才放宽。"""
    v = (mc or {}).get(key)
    return default if v is None else bool(v)


def _require_crosswalk(mc):
    """共同核心映射：跨轮比较时必须；单轮首次评估可缺省（报告披露）。"""
    v = (mc or {}).get('requireCrosswalk')
    if v is not None:
        return bool(v)
    return bool((mc or {}).get('previousRound') or (mc or {}).get('baselineRound')
                or (mc or {}).get('crosswalkCompare'))


def _metric_ci_complete(ci):
    """6 对指标的 95% CI 是否齐全（严格/宽松/排除平台 + 行为 + 埋点严格/宽松）。"""
    if not isinstance(ci, dict):
        return False, list(METRIC_PAIRS)
    missing = []
    for k in METRIC_PAIRS:
        v = ci.get(k)
        if not isinstance(v, dict) or v.get('ci95') is None:
            missing.append(k)
    return (not missing), missing


def multi_run_contract(mc, fp, tc, trk):
    """跨轮采样契约：≥minRounds 轮独立采样 + 逐条置信度。

    两种合法来源：
      ① measurement.multiRun 指向 multi_run_align.py 的 alignment-summary.json；
      ② P3 输入行自身携带 runs（≥minRounds）与 confidence（multi_run_align final 产物）。
    """
    min_rounds = int((mc or {}).get('minRounds') or 3)
    detail = {'ok': False, 'minRounds': max(3, min_rounds), 'source': None,
              'rounds': None, 'issues': []}
    if min_rounds < 3:
        detail['issues'].append(
            f'minRounds={min_rounds} < 3（跨轮共识至少 3 轮；诊断用途请显式 mode=diagnostic）')
        min_rounds = 3
    mr = (mc or {}).get('multiRun')
    if isinstance(mr, str):
        if not os.path.exists(mr):
            detail['issues'].append(f'multiRun 报告不存在: {mr}')
            return detail
        try:
            mr = json.load(open(mr, encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as e:
            detail['issues'].append(f'multiRun 报告无法解析: {e}')
            return detail
    if isinstance(mr, dict):
        detail['source'] = 'report'
        runs = mr.get('runs')
        n_runs = len(runs) if isinstance(runs, list) else mr.get('rounds')
        rounds = int(n_runs or mr.get('minRuns') or 0)
        detail['rounds'] = rounds
        detail['report'] = {k: mr.get(k) for k in
                            ('runs', 'minRuns', 'minConfidence', 'protocolVersion')
                            if k in mr}
        if rounds < min_rounds:
            detail['issues'].append(f'multiRun 轮数 {rounds} < {min_rounds}')
        want_fv = (mc or {}).get('formulaVersion')
        if want_fv and mr.get('formulaVersion') and mr['formulaVersion'] != want_fv:
            detail['issues'].append(
                f"multiRun 公式版本 {mr['formulaVersion']} ≠ 当前 {want_fv}"
                '（跨轮不同源，指标不可合并）')
        if not mr.get('protocolVersion'):
            detail['issues'].append('multiRun 报告缺 protocolVersion（无法证明同一采样协议）')
        for kind, rows in (('fp', fp), ('tc', tc), ('trk', trk)):
            node = mr.get(kind) or {}
            want = node.get('final')
            if want is not None and int(want) != len(rows):
                detail['issues'].append(
                    f'{kind} P3 输入 {len(rows)} ≠ multiRun final {want}')
        if not detail['issues']:
            detail['ok'] = True
        return detail

    # 无报告：要求每条最终行都带 ≥minRounds 的采样在场轮数与达标置信度
    min_conf = float((mc or {}).get('minConfidence') or 0.85)
    missing = []
    low = []
    for kind, rows in (('fp', fp), ('tc', tc), ('trk', trk)):
        for x in rows:
            runs = x.get('runs')
            conf = x.get('confidence')
            if runs is None or int(runs) < min_rounds or not isinstance(conf, (int, float)):
                missing.append(f'{kind}:{x.get("id")}')
            elif float(conf) < min_conf:
                low.append(f'{kind}:{x.get("id")}({conf})')
    if missing:
        detail['issues'].append(
            f'{len(missing)} 条缺少 ≥{min_rounds} 轮采样或置信度（runs/confidence）：'
            + ', '.join(missing[:5]))
    if low:
        detail['issues'].append(
            f'{len(low)} 条置信度 < {min_conf}（应进仲裁桶，不得进最终分母）：'
            + ', '.join(low[:5]))
    if not detail['issues']:
        detail['source'] = 'rows'
        detail['rounds'] = min_rounds
        detail['ok'] = True
    return detail

FP_STATUSES = ('full', 'part', 'none', 'none-platform', 'none-dissolved')
FP_STATUS_LABEL = {
    'full': '完全迁移', 'part': '部分迁移', 'none': '未迁移·功能缺口',
    'none-platform': '未迁移·平台特例', 'none-dissolved': '未迁移·场景消解',
}
TC_RESULTS = ('pass', 'fail', 'blocked', 'pending')
TC_RESULT_LABEL = {'pass': '通过', 'fail': '不一致', 'blocked': '阻塞', 'pending': '待判定'}
TRK_STATUSES = ('ok', 'part', 'miss')
TRK_STATUS_LABEL = {'ok': '一致', 'part': '部分一致', 'miss': '缺失'}

FP_STATUS_COLOR = {'full': '#3fb950', 'part': '#d29922', 'none': '#f85149',
                   'none-platform': '#bc8cff', 'none-dissolved': '#8b98a9'}
TC_RESULT_COLOR = {'pass': '#3fb950', 'fail': '#f85149', 'blocked': '#8b98a9', 'pending': '#d29922'}
TRK_STATUS_COLOR = {'ok': '#3fb950', 'part': '#d29922', 'miss': '#f85149'}


def die(msg):
    print(f'[migration-eval] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[migration-eval] {msg}', file=sys.stderr)


def load_jsonl(path, what):
    if not path or not os.path.exists(path):
        die(f'{what} 输入不存在: {path}（P1/P2 产物须先行落盘，不静默 N/A）')
    items, seen = [], set()
    for ln, line in enumerate(open(path), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            die(f'{what} 第 {ln} 行 JSON 解析失败: {e}')
        if not isinstance(obj, dict) or not obj.get('id'):
            die(f'{what} 第 {ln} 行缺少 id 字段')
        if obj['id'] in seen:
            die(f'{what} 重复 id: {obj["id"]}（分母不可重复计数）')
        seen.add(obj['id'])
        items.append(obj)
    if not items:
        die(f'{what} 为空（分母为 0 时评估无意义，须先完成 P1 存量理解）')
    return items


def _validate_confidence(x, what):
    """confidence/confidenceBasis 可选字段校验（fail-closed）。"""
    if 'confidence' in x:
        c = x['confidence']
        if not isinstance(c, (int, float)) or isinstance(c, bool) or not (0.0 <= c <= 1.0):
            die(f"{what} {x['id']} confidence 非法（须为 0-1 数值）: {c!r}")
    if 'confidenceBasis' in x and not isinstance(x['confidenceBasis'], str):
        die(f"{what} {x['id']} confidenceBasis 须为字符串")
    if 'votes' in x and not isinstance(x['votes'], dict):
        die(f"{what} {x['id']} votes 须为对象")


def validate_fp(items):
    for x in items:
        if x.get('status') not in FP_STATUSES:
            die(f"FP {x['id']} status 非法: {x.get('status')!r} ∈ {FP_STATUSES}")
        for k in ('module', 'title'):
            if not x.get(k):
                die(f"FP {x['id']} 缺少 {k}")
        _validate_confidence(x, 'FP')
    return items


def validate_tc(items, fp_ids):
    for x in items:
        fps = x.get('fps')
        if not isinstance(fps, list) or not fps:
            die(f"TC {x['id']} 缺少 fps（关联功能点，gating 判定依据）")
        for f in fps:
            if f not in fp_ids:
                die(f"TC {x['id']} 悬空引用功能点 {f}（对齐表断裂，fail-closed）")
        r = x.get('result')
        if r is not None and r not in TC_RESULTS:
            die(f"TC {x['id']} result 非法: {r!r} ∈ pass|fail|blocked|pending|null")
        _validate_confidence(x, 'TC')
    return items


def load_tracking(path, empty_reason=None):
    """Only a declared, physically empty inventory is eligible for diagnostic N/A."""
    if empty_reason is not None:
        if not isinstance(empty_reason, str) or not empty_reason.strip():
            die('零埋点诊断须说明检索范围和原因')
        if not path or not os.path.isfile(path) or os.path.getsize(path) != 0:
            die('零埋点声明要求提供实际的零字节 TRK 文件')
        return []
    return load_jsonl(path, 'TRK 埋点清单')


def validate_trk(items):
    for x in items:
        if x.get('status') not in TRK_STATUSES:
            die(f"TRK {x['id']} status 非法: {x.get('status')!r} ∈ {TRK_STATUSES}")
        for k in ('name', 'group'):
            if not x.get(k):
                die(f"TRK {x['id']} 缺少 {k}")
        _validate_confidence(x, 'TRK')
    return items


def derive_tc_result(tc, fp_by_id):
    """gating 自动判定（显式 result 优先；返回 (result, autoDerived, reason)）。"""
    if tc.get('result'):
        return tc['result'], False, tc.get('note', '')
    linked = [fp_by_id[f] for f in tc['fps']]
    plats = [f['id'] for f in linked if f['status'] in ('none-platform', 'none-dissolved')]
    gaps = [f['id'] for f in linked if f['status'] == 'none']
    parts = [f['id'] for f in linked if f['status'] == 'part']
    if plats:
        return 'blocked', True, f'关联功能点属平台特例/场景消解: {", ".join(plats)}'
    if gaps:
        return 'fail', True, f'关联功能点未迁移: {", ".join(gaps)}'
    if parts:
        return 'pending', True, f'关联功能点部分迁移且无显式判定: {", ".join(parts)}'
    return 'pass', True, '关联功能点全部完全迁移'


def r5(v):
    return round(v, 5)


def conf_stats(seq, min_conf):
    labeled = [x['confidence'] for x in seq if isinstance(x.get('confidence'), (int, float))]
    return {
        'labeled': len(labeled), 'total': len(seq),
        'geThreshold': sum(1 for v in labeled if v >= min_conf),
        'belowThreshold': sum(1 for v in labeled if v < min_conf),
        'mean': round(sum(labeled) / len(labeled), 3) if labeled else None,
    }


def _resample_status(rows, status_key, rng):
    """按行内多轮投票分布重抽状态（无投票行=固定观测值；同分布同种子恒定）。"""
    out = {}
    for x in rows:
        votes = x.get('votes')
        if isinstance(votes, dict) and votes:
            ks = list(votes.keys())
            if len(ks) > 1:
                out[x['id']] = rng.choices(ks, weights=[votes[k] for k in ks])[0]
            else:
                out[x['id']] = ks[0]
        else:
            out[x['id']] = x.get(status_key)
    return out


def metric_bootstrap(fp, tcs, trk, boot=2000, seed=42):
    """L2 指标置信区间：锚定多轮实际观测分歧（votes）的投票重抽（固定种子可复现）。

    口径（deterministic-extraction L2 的指标级落地）：
    - 覆盖率 = 重抽 FP 状态的 full 率；埋点率 = 重抽 TRK 状态的 ok 率；
    - 等价率 = 显式 result 固定 + autoDerived 用例按重抽 FP 状态 gating 重导；
    - 全一致/单轮条目无观测不确定性 → 重抽恒定，CI 收敛到观测值（如实，不虚构不确定性）；
    - 输入完全无 votes（单 run 无对照）→ 返回 None（不编造 CI）。

    产出 **6 对分子/分母** 的 point+ci95（METRIC_PAIRS）：
      功能覆盖率 strict / loose / exPlatform；
      行为等价率 strict；
      埋点准确率 strict / loose。
    旧键 featureCoverage/behaviorEquivalence/trackingParity 保留为严格口径别名。
    """
    has_votes = any(isinstance(x.get('votes'), dict) and x.get('votes') for x in fp + trk)
    if not has_votes or not fp:
        return None
    # 固定按内容身份排序：bootstrap 的随机流只取决于条目集合与票型，
    # 不取决于 ID 编排/文件顺序（否则同一数据换 ID 顺序会得到不同 CI）。
    skey = lambda x: (x.get('featureKey') or '', x.get('id') or '')
    fp = sorted(fp, key=skey)
    trk = sorted(trk, key=skey)
    tcs = sorted(tcs, key=skey)
    rng = random.Random(seed)
    n_fp = len(fp)
    n_plat = sum(1 for x in fp
                 if x.get('status') in ('none-platform', 'none-dissolved'))
    n_trk = len(trk)
    series = {k: [] for k in METRIC_PAIRS}
    for _ in range(boot):
        fst = _resample_status(fp, 'status', rng)
        full = sum(1 for x in fp if fst[x['id']] == 'full')
        part = sum(1 for x in fp if fst[x['id']] == 'part')
        plat = sum(1 for x in fp
                   if fst[x['id']] in ('none-platform', 'none-dissolved'))
        series['featureCoverage'].append(full / n_fp)
        series['featureCoverageLoose'].append((full + 0.5 * part) / n_fp)
        if n_fp > plat:
            series['featureCoverageExPlatform'].append(full / (n_fp - plat))
        if trk:
            tst = _resample_status(trk, 'status', rng)
            ok = sum(1 for x in trk if tst[x['id']] == 'ok')
            partt = sum(1 for x in trk if tst[x['id']] == 'part')
            series['trackingParity'].append(ok / n_trk)
            series['trackingParityLoose'].append((ok + 0.5 * partt) / n_trk)
        p = f = 0
        for t in tcs:
            if t.get('result') and not t.get('autoDerived'):
                r = t['result']
            else:
                sts = [fst.get(x, 'none') for x in t.get('fps', [])]
                if any(s in ('none-platform', 'none-dissolved') for s in sts):
                    r = 'blocked'
                elif any(s == 'none' for s in sts):
                    r = 'fail'
                elif sts and all(s == 'full' for s in sts):
                    r = 'pass'
                else:
                    r = 'pending'
            if r == 'pass':
                p += 1
            elif r == 'fail':
                f += 1
        if p + f:
            series['behaviorEquivalence'].append(p / (p + f))

    def ci(seq):
        if not seq:
            return None
        s = sorted(seq)
        n = len(s)
        return [s[min(int(0.025 * n), n - 1)], s[min(int(0.975 * (n - 1)) + 1, n - 1)]]

    def with_point(seq_ci, point):
        if seq_ci is None:
            return None
        lo, hi = seq_ci
        if point is not None:                     # L2 自检：点估计必须落在自身 CI 内
            lo, hi = min(lo, point), max(hi, point)
        return {'point': round(point, 5) if point is not None else None,
                'ci95': [round(lo, 5), round(hi, 5)]}

    full_point = sum(1 for x in fp if x.get('status') == 'full')
    part_point = sum(1 for x in fp if x.get('status') == 'part')
    points = {
        'featureCoverage': full_point / n_fp,
        'featureCoverageLoose': (full_point + 0.5 * part_point) / n_fp,
        'featureCoverageExPlatform': (full_point / (n_fp - n_plat)
                                      if n_fp > n_plat else None),
        'trackingParity': (sum(1 for x in trk if x.get('status') == 'ok') / n_trk
                           if trk else None),
        'trackingParityLoose': ((sum(1 for x in trk if x.get('status') == 'ok')
                                 + 0.5 * sum(1 for x in trk if x.get('status') == 'part'))
                                / n_trk if trk else None),
    }
    eqp = sum(1 for t in tcs if t.get('result') == 'pass')
    eqf = sum(1 for t in tcs if t.get('result') == 'fail')
    points['behaviorEquivalence'] = (eqp / (eqp + eqf)) if (eqp + eqf) else None
    out = {'boot': boot, 'seed': seed,
           'samplingUnit': 'FP/TC/TRK 条目（多轮对齐 votes 重抽）',
           'method': '多轮投票重抽（L2，锚定观测分歧；固定种子可复现；'
                     '全一致条目重抽恒定→CI 收敛观测值，不虚构不确定性）',
           'pairs': list(METRIC_PAIRS)}
    for k in METRIC_PAIRS:
        out[k] = with_point(ci(series[k]), points.get(k))
    return out


def wilson_ci(k, n, z=1.96):
    """二项比例的 Wilson 区间（小样本埋点聚合率必须给区间，不用正态近似）。"""
    if not n:
        return None
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [round(max(0.0, center - half), 5), round(min(1.0, center + half), 5)]


def weighted_coverage(fp):
    """子能力加权覆盖率：part 用已实现/总子能力，而不是固定 0.5。"""
    total = len(fp)
    score = 0.0
    fallback = 0
    for x in fp:
        st = x.get('status')
        if st == 'full':
            score += 1.0
        elif st == 'part':
            subs = x.get('subCapabilities') or []
            done = sum(1 for s in subs if isinstance(s, dict) and s.get('implemented'))
            if subs:
                score += done / len(subs)
            else:
                score += 0.5
                fallback += 1
    return {'ratio': r5(score / total) if total else None,
            'denominator': total,
            'partItemsWithoutSubCapabilities': fallback,
            'method': 'full=1；part=已实现子能力/总子能力；无子能力清单时退回 0.5 并披露'}


def behavior_layers(tcs, fp_by_id):
    """行为等价三层：显式断言 / gating 推断；含矛盾率。"""
    explicit = [t for t in tcs if not t.get('autoDerived')]
    inferred = [t for t in tcs if t.get('autoDerived')]
    ep = sum(1 for t in explicit if t['result'] == 'pass')
    ef = sum(1 for t in explicit if t['result'] == 'fail')
    ip = sum(1 for t in inferred if t['result'] == 'pass')
    iff = sum(1 for t in inferred if t['result'] == 'fail')
    # 矛盾：FP 完全迁移但关联显式用例失败；或 FP 未迁移/部分迁移但显式用例通过
    contradictions = []
    for t in explicit:
        linked = [fp_by_id[f] for f in (t.get('fps') or []) if f in fp_by_id]
        if not linked:
            continue
        if t['result'] == 'fail' and all(x['status'] == 'full' for x in linked):
            contradictions.append({'tc': t['id'], 'type': 'FP_FULL_TC_FAIL'})
        if t['result'] == 'pass' and all(x['status'] in ('none', 'part') for x in linked):
            contradictions.append({'tc': t['id'], 'type': 'FP_NOT_FULL_TC_PASS'})
    judged_fp = {f for t in explicit for f in (t.get('fps') or [])}
    return {
        'explicitPass': ep, 'explicitFail': ef,
        'inferredPass': ip, 'inferredFail': iff,
        'explicitShare': r5(len(explicit) / len(tcs)) if tcs else None,
        'autoDerivedShare': r5(len(inferred) / len(tcs)) if tcs else None,
        'verifiedEquivalence': r5(ep / (ep + ef)) if (ep + ef) else None,
        'inferredEquivalence': r5(ip / (ip + iff)) if (ip + iff) else None,
        'contradictionRate': r5(len(contradictions) / len(judged_fp)) if judged_fp else None,
        'contradictions': contradictions[:20],
        'titleRule': 'autoDerivedShare > 0.5 时标题只能写「推断等价率」，不得写「行为验证通过率」',
    }


def trk_matrix(trk):
    """埋点组级矩阵 + 三维度分解 + Wilson CI（聚合率只作辅助）。"""
    groups = {}
    dim_ok = {'call': 0, 'id': 0, 'params': 0}
    dim_total = {'call': 0, 'id': 0, 'params': 0}
    for x in trk:
        g = x.get('group') or 'general'
        groups.setdefault(g, []).append(x)
        dims = x.get('dimensions') or {}
        for d in dim_ok:
            v = dims.get(d)
            if isinstance(v, bool):
                dim_total[d] += 1
                dim_ok[d] += 1 if v else 0
    rows = []
    stable_ok = stable_miss = 0
    for g, xs in sorted(groups.items()):
        statuses = [x.get('status') for x in xs]
        votes = [x.get('votes') or {} for x in xs]
        all_ok = all(s == 'ok' for s in statuses) and all(
            (not v) or all(k == 'ok' for k in v) for v in votes)
        all_miss = all(s == 'miss' for s in statuses) and all(
            (not v) or all(k == 'miss' for k in v) for v in votes)
        stable_ok += 1 if all_ok else 0
        stable_miss += 1 if all_miss else 0
        rows.append({'group': g, 'total': len(xs),
                     'ok': sum(1 for s in statuses if s == 'ok'),
                     'part': sum(1 for s in statuses if s == 'part'),
                     'miss': sum(1 for s in statuses if s == 'miss'),
                     'stableOk': all_ok, 'stableMiss': all_miss})
    ratio = (sum(1 for x in trk if x.get('status') == 'ok') / len(trk)) if trk else None
    return {
        'groups': rows,
        'groupCount': len(rows),
        'stableOk': stable_ok, 'stableMiss': stable_miss,
        'aggregate': {'point': r5(ratio) if ratio is not None else None,
                      'wilson95': wilson_ci(sum(1 for x in trk if x.get('status') == 'ok'),
                                            len(trk)) if trk else None},
        'dimensions': {d: {'ok': dim_ok[d], 'total': dim_total[d],
                           'ratio': r5(dim_ok[d] / dim_total[d]) if dim_total[d] else None}
                       for d in dim_ok},
        'note': 'n 小（组数少）时聚合率噪声大：以组级矩阵与稳定缺口簇为主，聚合率附 Wilson CI',
    }


def kendall_tau(a, b):
    """Kendall τ（同序对 - 逆序对）/总对；用于模块排序稳定性。"""
    n = len(a)
    if n < 2:
        return None
    conc = disc = 0
    for i in range(n):
        for j in range(i + 1, n):
            s = (a[i] - a[j]) * (b[i] - b[j])
            if s > 0:
                conc += 1
            elif s < 0:
                disc += 1
    denom = n * (n - 1) / 2
    return round((conc - disc) / denom, 5) if denom else None


def _ci_from(seq, point):
    if not seq:
        return None
    s = sorted(seq)
    n = len(s)
    lo, hi = s[min(int(0.025 * n), n - 1)], s[min(int(0.975 * (n - 1)) + 1, n - 1)]
    if point is not None:
        lo, hi = min(lo, point), max(hi, point)
    return [round(lo, 5), round(hi, 5)]


def metric_envelope(fp, tcs, trk, boot_state=None, acceptance=None):
    """指标口径包络：四口径 + 证据分层 + 决策/排序稳定性。"""
    n = len(fp)
    full = sum(1 for x in fp if x.get('status') == 'full')
    part = sum(1 for x in fp if x.get('status') == 'part')
    plat = sum(1 for x in fp if x.get('status') in ('none-platform', 'none-dissolved'))
    wc = weighted_coverage(fp)
    layers = behavior_layers(tcs, {x['id']: x for x in fp})
    tm = trk_matrix(trk)
    calibers = {
        'strict': r5(full / n) if n else None,
        'loose': r5((full + 0.5 * part) / n) if n else None,
        'exPlatform': r5(full / (n - plat)) if n > plat else None,
        'weighted': wc['ratio'],
    }
    # 模块排序稳定性：用 FP 状态重抽（有 votes 时）计算点估计排序与各次重抽排序的 τ
    modules = sorted({x.get('module') or 'general' for x in fp})
    point_rank = {m: sum(1 for x in fp if (x.get('module') or 'general') == m
                         and x.get('status') == 'full') /
                     max(1, sum(1 for x in fp if (x.get('module') or 'general') == m))
                  for m in modules}
    taus = []
    if any(isinstance(x.get('votes'), dict) and x.get('votes') for x in fp):
        rng = random.Random(42)
        for _ in range(200):
            res = _resample_status(fp, 'status', rng)
            rk = {m: sum(1 for x in fp if (x.get('module') or 'general') == m
                         and res[x['id']] == 'full') /
                     max(1, sum(1 for x in fp if (x.get('module') or 'general') == m))
                  for m in modules}
            taus.append(kendall_tau([point_rank[m] for m in modules],
                                    [rk[m] for m in modules]))
    taus = [t for t in taus if t is not None]
    # 决策稳定性：阈值来自 acceptance.featureCoverageThreshold（默认 0.5）
    thr = float((acceptance or {}).get('featureCoverageThreshold', 0.5))
    ci = ((boot_state or {}).get('featureCoverage') or {}).get('ci95') if boot_state else None
    p_above = None
    if ci:
        lo, hi = ci
        point = calibers['strict']
        if point is None:
            p_above = None
        elif point >= thr and lo >= thr:
            p_above = 1.0
        elif point < thr and hi < thr:
            p_above = 0.0
        else:
            # 线性近似：CI 内阈值位置；仅用于披露，不冒充实测概率
            p_above = round((hi - thr) / (hi - lo), 4) if hi > lo else None
    return {
        'featureCoverage': {
            'point': calibers['strict'], 'ci95': ci, 'calibers': calibers,
            'weightedMethod': wc, 'robustDirection': None,
            'note': '四口径必须同向才可标「稳健」；单轮无跨轮 Δ，方向稳健性需 compare_gate',
        },
        'behaviorEquivalence': {**layers, 'all': r5(
            sum(1 for t in tcs if t['result'] == 'pass') /
            sum(1 for t in tcs if t['result'] in ('pass', 'fail')))
            if any(t['result'] in ('pass', 'fail') for t in tcs) else None},
        'trackingAccuracy': tm,
        'decisionStability': {'threshold': thr, 'P_above_threshold': p_above,
                              'method': 'CI 与阈值位置（近似；有 votes 时随指标 bootstrap 更新）'},
        'rankStability': {'kendallTau': r5(sum(taus) / len(taus)) if taus else None,
                          'modules': len(modules)},
    }


def reliability_check(envelope, measurement, acceptance=None):
    """可靠性/鲁棒性验收（默认预注册阈值；默认 block＝硬门禁，warn 仅显式诊断豁免）。"""
    acc = acceptance or {}
    mode = str(acc.get('mode') or 'block').lower()
    checks = []

    def add(name, value, target, ok, detail):
        checks.append({'name': name, 'value': value, 'target': target,
                       'ok': bool(ok), 'detail': detail})

    env = envelope or {}
    fc = env.get('featureCoverage') or {}
    be = env.get('behaviorEquivalence') or {}
    tm = env.get('trackingAccuracy') or {}
    ident = ((measurement or {}).get('identity') or {})
    kinds = ident.get('kinds') or {}
    add('featureKey.coverage', min((k.get('featureKeyCoverage') or k.get('coverage') or 0)
                                   for k in kinds.values()) if kinds else None,
        acc.get('featureKeyCoverage', 1.0),
        all((k.get('featureKeyCoverage') or k.get('coverage') or 0) >=
            float(acc.get('featureKeyCoverage', 1.0)) for k in kinds.values()) if kinds else False,
        '分母条目必须有内容身份')
    add('featureKey.duplicates', sum(len(k.get('duplicateFeatureKeys') or []) for k in kinds.values()),
        0, not any(k.get('duplicateFeatureKeys') for k in kinds.values()),
        '同轮条目不得共用 featureKey')
    add('metric.commonCoreCoverageHigh',
        ((measurement or {}).get('crosswalk') or {}).get('componentCoverage'),
        acc.get('commonCoreCoverageHigh', 0.70),
        (((measurement or {}).get('crosswalk') or {}).get('coverageLabel') == 'HIGH')
        if (measurement or {}).get('crosswalk') else True,
        'common-core component 覆盖 ≥70% 才可 HIGH；缺映射时不阻断（诊断）')
    add('metric.autoDerivedShare', be.get('autoDerivedShare'),
        acc.get('autoDerivedShareTitle', 0.50),
        (be.get('autoDerivedShare') is None or
         be.get('autoDerivedShare') <= float(acc.get('autoDerivedShareTitle', 0.50))),
        '>50% 时标题只能写「推断等价率」')
    add('metric.behaviorMeasured', be.get('all'), '至少一条完成用例',
        be.get('all') is not None, '没有完成用例时，行为等价率为 N/A，不能通过验收')
    add('metric.weakMappingMass',
        ((measurement or {}).get('crosswalk') or {}).get('weakMappingMass'),
        acc.get('weakMappingMassHigh', 0.05),
        (((measurement or {}).get('crosswalk') or {}).get('weakMappingMass') or 0)
        <= float(acc.get('weakMappingMassHigh', 0.05)),
        '弱映射质量 ≤5% 才可 HIGH')
    add('metric.dualCaliberPublished', list((fc.get('calibers') or {}).keys()),
        'strict/loose/exPlatform/weighted',
        all(x in (fc.get('calibers') or {}) for x in
            ('strict', 'loose', 'exPlatform', 'weighted')),
        '四口径必须同时发布')
    # 判定/复判（存在才检查）
    rej = ((measurement or {}).get('rejudge') or {})
    if rej:
        su = rej.get('summary') or {}
        ks = su.get('kappaByKind') or {}
        add('judge.kappa', ks, acc.get('kappa', 0.60),
            all(v is None or v >= float(acc.get('kappa', 0.60)) for v in ks.values()),
            '总体 κ ≥0.60')
        # κ 的 CI 只回答“点估计是否稳定”，不替代点估计门禁。
        # requireKappaCI=true 时同时门禁总体 κ 与边界态 κ 的 CI 下界。
        if bool(acc.get('requireKappaCI')):
            kci = {k: ((rej.get('kinds') or {}).get(k) or {}).get('kappaCI95')
                   for k in ks}
            kci_lower = float(acc.get('overallKappaCILower', acc.get('kappa', 0.60)))
            add('judge.kappaCI', kci, kci_lower,
                all(v is None or v[0] >= kci_lower for v in kci.values()),
                f'总体 κ bootstrap CI 下界 ≥{kci_lower:.2f}'
                '（点估计达标不等价于可靠）')
        detail = su.get('kappaByStrataDetail') or {}
        bk = su.get('kappaByStrata', {}).get('boundary') or {}
        b_detail = {k: ((detail.get(k) or {}).get('boundary') or {}) for k in bk}
        prev = {k: v.get('majorityShare') for k, v in b_detail.items()}
        inadmissible = [k for k, v in b_detail.items() if v.get('admissible') is False]
        empty = [k for k, v in b_detail.items() if int(v.get('items') or 0) == 0]
        empty_policy = str(acc.get('boundaryEmptyPolicy') or 'not-applicable').lower()
        empty_ok = empty_policy == 'not-applicable'
        require_robust = bool(acc.get('requirePrevalenceRobust'))
        boundary_min = int(acc.get('boundaryMinItems', 20))
        items = {k: v.get('items') for k, v in b_detail.items()}
        if bk:
            gate_bk = {k: v for k, v in bk.items()
                       if k not in empty
                       and not (require_robust and
                                b_detail.get(k, {}).get('admissible') is False)}
            if gate_bk:
                add('judge.boundaryKappa', gate_bk, acc.get('boundaryKappa', 0.50),
                    all(v is None or v >= float(acc.get('boundaryKappa', 0.50))
                        for v in gate_bk.values()),
                    '边界态 κ ≥0.50（不确定态：part/none/miss/blocked/pending/auto；'
                    'fail 是可判定负例，不计入边界）'
                    + (f'；偏斜分层改用 AC1：'
                       f'{sorted(set(bk) - set(gate_bk) - set(empty))}'
                       if len(gate_bk) != len(bk) - len(empty) else '')
                    + (f'；无边界条目（N/A）：{sorted(empty)}' if empty else ''))
            add('judge.boundaryKappaPrevalence', prev,
                acc.get('boundaryPrevalenceCap', 0.85), True,
                '多数类占比 ≥cap 时 κ 因 pe 抬高而失真（κ 悖论）；'
                f'当前失真分层={inadmissible or "无"}；'
                + ('requirePrevalenceRobust=true：以 AC1 为主口径（见 judge.boundaryAc1），'
                   'κ 仅并列披露' if require_robust else
                   '未启用偏斜口径：κ 仍为主门禁，建议在协议中预注册 requirePrevalenceRobust'))
            if require_robust:
                ac1_skewed = {k: v.get('ac1') for k, v in b_detail.items()
                              if v.get('admissible') is False and k not in empty}
                add('judge.boundaryAc1', ac1_skewed,
                    acc.get('prevalenceRobustMin', 0.60),
                    all(v is None or v >= float(acc.get('prevalenceRobustMin', 0.60))
                        for v in ac1_skewed.values()),
                    '偏斜分层的 AC1 口径（预注册）；κ 只作并列披露；'
                    '非偏斜分层仍以 κ 为准'
                    + ('；本轮无偏斜分层，AC1 检查不适用' if not ac1_skewed else ''))
                if bool(acc.get('requireKappaCI')):
                    aci = {k: v.get('ac1CI95') for k, v in b_detail.items()
                           if v.get('admissible') is False and k not in empty}
                    add('judge.boundaryAc1CI', aci,
                        acc.get('prevalenceRobustCILower', 0.40),
                        all(v is None or v[0] >= float(acc.get('prevalenceRobustCILower', 0.40))
                            for v in aci.values()),
                        '偏斜分层的 AC1 bootstrap CI 下界（点估计达标不等价于可靠）'
                        + ('；本轮无偏斜分层，AC1 CI 检查不适用' if not aci else ''))
            twin = {k: (v or {}).get('agree')
                    for k, v in (su.get('boundaryTwinVerdicts') or {}).items()}
            if twin:
                add('judge.boundaryMetricAgreement', twin, 'agree',
                    (not bool(acc.get('requireMetricAgreement')))
                    or all(v in (None, True) for v in twin.values()),
                    'κ 与 AC1 的通过/不通过判定是否一致（预注册 requireMetricAgreement 时'
                    '必须一致；不一致说明门槛切换本身会改变结论，只能降为披露）')
            add('judge.boundaryItems', items, boundary_min,
                (not bool(acc.get('requireBoundaryMinItems')))
                or all(v is None or int(v) >= boundary_min
                       or (int(v) == 0 and empty_ok) for v in items.values()),
                f'边界态条目数 ≥{boundary_min} 才可宣称边界一致性方向（否则 CI 过宽）；'
                + ('空边界层按预注册 boundaryEmptyPolicy=not-applicable 记 N/A'
                   if empty else '本轮无空边界层'))
            if bool(acc.get('requireKappaCI')):
                ci = {k: v.get('kappaCI95') for k, v in b_detail.items()
                      if k not in empty
                      and not (require_robust and v.get('admissible') is False)}
                if ci:
                    add('judge.boundaryKappaCI', ci, acc.get('kappaCILower', 0.50),
                        all(v is None or v[0] >= float(acc.get('kappaCILower', 0.50))
                            for v in ci.values()),
                        'κ bootstrap CI 下界 ≥门槛（点估计达标不等价于可靠）'
                        + ('；偏斜分层改用 AC1 CI：'
                           f'{sorted(set(b_detail) - set(ci) - set(empty))}'
                           if len(ci) != len(b_detail) - len(empty) else '')
                        + (f'；无边界条目（N/A）：{sorted(empty)}' if empty else ''))
        add('judge.unresolvedRate',
            su.get('unresolvedRateByKind'),
            acc.get('unresolvedRate', 0.05),
            all(v is None or v <= float(acc.get('unresolvedRate', 0.05))
                for v in (su.get('unresolvedRateByKind') or {}).values()),
            'unresolved ≤5%')
        if (su.get('retentionPolicy') or 'legacy') != 'legacy':
            rv = su.get('retentionByKind') or {}
            dr = su.get('dropRateByKind') or {}
            add('judge.retention', rv, 'PASS',
                all(v in (None, 'PASS') for v in rv.values()) and bool(rv),
                '轮内保留（过半命中投票 + 未过半按置信度）必须 PASS；'
                '缺全局判断的条目留 unresolved，不静默删除')
            add('judge.dropRate', dr, acc.get('maxDropRate', 0.10),
                all(v is None or v <= float(acc.get('maxDropRate', 0.10))
                    for v in dr.values()),
                '轮内舍弃占比 ≤10%；舍弃会改变分母，必须同时发布 dropped 清单与敏感性上下界')
        add('judge.independence', ((rej.get('independence') or {}).get('effectiveK')),
            '≥2', bool((rej.get('independence') or {}).get('ok')),
            '至少一个 pass 使用不同模型/提示词或反方审计')
        add('judge.auditErrorRate', (rej.get('audit') or {}).get('errorRate'),
            acc.get('auditErrorRate', 0.05),
            ((rej.get('audit') or {}).get('errorRate') is None or
             (rej.get('audit') or {}).get('errorRate') <= float(acc.get('auditErrorRate', 0.05))),
            '审计错误率上界 ≤5%')
    enum_verdict = ((measurement or {}).get('enumeration') or {}).get('verdict')
    if enum_verdict:
        add('enumeration.verdict', enum_verdict, 'PASS', enum_verdict == 'PASS',
            '枚举收敛必须 PASS 才可验收；BLOCK 只能出诊断值')
    verdict = 'PASS'
    if any(not c['ok'] for c in checks):
        verdict = 'BLOCK' if mode in ('block', 'release', 'acceptance') else 'WARN'
    # 舍弃条目的敏感性上下界：避免"删掉难判的条目把指标做高"
    su = ((measurement or {}).get('rejudge') or {}).get('summary') or {}
    dr_kind = su.get('droppedByKind') or {}
    sensitivity = {}
    if any(int(v or 0) > 0 for v in dr_kind.values()):
        def bounds(n, hit, drop, label):
            n2 = int(n or 0) + int(drop or 0)
            if n2 <= 0:
                return None
            return {'metric': label, 'denominator': n2, 'dropped': int(drop or 0),
                    'worstCase': r5(int(hit or 0) / n2),
                    'bestCase': r5((int(hit or 0) + int(drop or 0)) / n2)}
        if dr_kind.get('fp'):
            sensitivity['coverageStrict'] = bounds(fc.get('denominator'), fc.get('full'),
                                                   dr_kind['fp'], 'featureCoverage.ratioStrict')
        if dr_kind.get('tc'):
            sensitivity['behaviorEquivalence'] = bounds(be.get('denominator'),
                                                        be.get('equivalent'),
                                                        dr_kind['tc'],
                                                        'behaviorEquivalence.ratio')
        if dr_kind.get('trk'):
            sensitivity['trackingParity'] = bounds(tm.get('denominator'), tm.get('equivalent'),
                                                   dr_kind['trk'], 'trackingParity.ratioStrict')
        add('judge.retentionSensitivity', sensitivity, 'worst/best bounds',
            bool(sensitivity),
            'dropRate>0 时必须以 worst/best 上下界披露指标区间；'
            '不得只报剔除后的点估计')
    return {'mode': mode, 'verdict': verdict, 'checks': checks,
            'retentionSensitivity': sensitivity or None,
            'rule': '默认 block＝硬门禁；仅 acceptance.mode=warn 为显式诊断豁免'}


def compute(fp, tc, trk, min_conf=0.85, boot=2000):
    fp_by_id = {x['id']: x for x in fp}
    tcs = []
    for t in tc:
        result, auto, reason = derive_tc_result(t, fp_by_id)
        tcs.append({**t, 'result': result, 'autoDerived': auto,
                    'resultNote': reason or t.get('note', '')})

    cnt = lambda seq, pred: sum(1 for x in seq if pred(x))
    full = cnt(fp, lambda x: x['status'] == 'full')
    part = cnt(fp, lambda x: x['status'] == 'part')
    none = len(fp) - full - part
    plat = cnt(fp, lambda x: x['status'] in ('none-platform', 'none-dissolved'))
    gap = none - plat
    cov = {
        'denominator': len(fp), 'full': full, 'part': part, 'none': none,
        'nonePlatformOrDissolved': plat, 'noneGap': gap,
        'ratioStrict': r5(full / len(fp)),
        'ratioLoose': r5((full + 0.5 * part) / len(fp)),
        'ratioStrictExPlatform': r5(full / (len(fp) - plat)) if len(fp) > plat else None,
        'ratioLooseExPlatform': r5((full + 0.5 * part) / (len(fp) - plat)) if len(fp) > plat else None,
        'note': '分母=功能点总数；「已实现且可达」= 代码存在+入口可达+可触发（语义级）；'
                '平台特例/场景消解类未迁移另给排除口径参考值',
    }
    passn = cnt(tcs, lambda x: x['result'] == 'pass')
    failn = cnt(tcs, lambda x: x['result'] == 'fail')
    blockn = cnt(tcs, lambda x: x['result'] == 'blocked')
    pendn = cnt(tcs, lambda x: x['result'] == 'pending')
    auton = cnt(tcs, lambda x: x.get('autoDerived'))
    done = passn + failn
    eq = {
        'denominator': done, 'executed': done, 'equivalent': passn,
        'blocked': blockn, 'pendingJudgment': pendn, 'autoDerived': auton,
        'ratio': r5(passn / done) if done else None,
        'ratioAllScope': r5(passn / len(tcs)) if tcs else None,
        'note': '分母=完成用例（通过+不一致）；blocked（平台/场景不可执行）与 '
                'pending（部分迁移无显式判定）不计分母、单独披露；阈值由关联功能点'
                '覆盖状态 gating（autoDerived=true 的用例为自动判定）',
    }
    ok = cnt(trk, lambda x: x['status'] == 'ok')
    partt = cnt(trk, lambda x: x['status'] == 'part')
    miss = len(trk) - ok - partt
    trk_out = {
        'denominator': len(trk), 'equivalent': ok, 'partial': partt, 'missing': miss,
        'ratioStrict': r5(ok / len(trk)) if trk else None,
        'ratioLoose': r5((ok + 0.5 * partt) / len(trk)) if trk else None,
        'note': '分母=存量抽取+人工输入的埋点总数；三维度判定：①调用发生 ②标识一致'
                '（eventId/SPM）③参数一致（键集+取值来源）；作为行为等价的一类',
    }

    def agg(seq, group_key, status_key):
        out, order = {}, []
        for x in seq:
            k = x.get(group_key) or 'general'
            if k not in out:
                out[k] = {'total': 0}
                order.append(k)
            e = out[k]
            e['total'] += 1
            st = x[status_key]
            e[st] = e.get(st, 0) + 1
        return [{'key': k, **out[k]} for k in order]

    out = {
        'paradigm': 'migration-alignment（P1 存量理解 → P2 目标现状 → P3 对齐评估）',
        'featureCoverage': cov, 'behaviorEquivalence': eq, 'trackingParity': trk_out,
        'confidence': {
            'minConfidence': min_conf,
            'rule': '多轮对齐：全轮一致=0.95 / 2:1 多数或双轮一致=0.85 / 分裂·单轮=0.50（multi_run_align.py）',
            'fp': conf_stats(fp, min_conf), 'tc': conf_stats(tc, min_conf),
            'trk': conf_stats(trk, min_conf),
            'metricCI': metric_bootstrap(fp, tcs, trk, boot=boot),
        },
        'byModule': agg(fp, 'module', 'status'),
        'tcByModule': agg(tcs, 'module', 'result'),
        'trkByGroup': agg(trk, 'group', 'status'),
        'fp': fp, 'tc': tcs, 'trk': trk,
    }
    return out


# ---------------------------------------------------------------- 指标台账（metric ledger）

def _sha(obj):
    if ML is not None:
        return ML.sha256_obj(obj)
    import hashlib
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def _fk(x):
    return x.get('featureKey') or x.get('id')


def _sorted_fks(rows):
    return sorted(_fk(x) for x in rows)


def _graph_summary(c):
    """压缩为稳定性比对所需的合同形状（与 code_graph_contract.compare 对齐）。"""
    return {
        'graphSchemaVersion': c.get('graphSchemaVersion'),
        'analyzerProfile': {'profileSha256': c.get('analyzerProfileSha256')},
        'analyzerProfileSha256': c.get('analyzerProfileSha256'),
        'graphToolVersion': (c.get('analyzerProfile') or {}).get('graphToolVersion'),
        'graphExtractionVersion':
            (c.get('analyzerProfile') or {}).get('graphExtractionVersion'),
        'source': {'treeHash': (c.get('source') or {}).get('treeHash')},
        'snapshot': {'snapshotDigest': (c.get('snapshot') or {}).get('snapshotDigest'),
                     'files': (c.get('snapshot') or {}).get('files'),
                     'nodes': (c.get('snapshot') or {}).get('nodes'),
                     'edges': (c.get('snapshot') or {}).get('edges')},
        'consistency': {k: (c.get('consistency') or {}).get(k) for k in
                        ('ok', 'scope', 'missingInGraphCount', 'staleFilesCount',
                         'extraInGraphCount', 'contentHashAlgo')},
        'analysis': c.get('analysis'),
        'contractDigest': c.get('contractDigest'),
    }


def resolve_code_graph(me):
    """重建源/目标代码图谱契约：独立重复时证明「同一棵码树用同一套分析逻辑」。

    源码根来自完整配置的 `ends.source/target.project`（run_eval 只收到
    functional.migrationEval 子块，故回读 `_configPath`）；模块映射取
    measurement.moduleMap / moduleMapTarget，目标缺省由 source 文件名推断。
    """
    if CGC is None:
        return None
    cfg_path = me.get('_configPath')
    full = {}
    if cfg_path and os.path.exists(cfg_path):
        try:
            full = json.load(open(cfg_path, encoding='utf-8'))
        except json.JSONDecodeError:
            full = {}
    ends = full.get('ends') or {}
    src_root = (ends.get('source') or {}).get('project')
    tgt_root = (ends.get('target') or {}).get('project')
    mc = me.get('measurement') or {}
    src_map = mc.get('moduleMap')
    tgt_map = mc.get('moduleMapTarget')
    if (not tgt_map and src_map
            and 'module-map-source' in os.path.basename(str(src_map))):
        cand = str(src_map).replace('module-map-source', 'module-map-target')
        if os.path.exists(cand):
            tgt_map = cand
    db_rel = mc.get('graphDb') or '.homegraph/homegraph.db'

    def _mm(path):
        if not path or not os.path.exists(path):
            return None
        return [tuple(x) for x in json.load(open(path, encoding='utf-8'))]

    def one(root, mmap):
        if not root or not os.path.isdir(root):
            return {'available': False, 'reason': f'源码根缺失: {root!r}'}
        db_path = db_rel if os.path.isabs(db_rel) else os.path.join(root, db_rel)
        if not os.path.exists(db_path):
            return {'available': False, 'reason': f'图谱库缺失: {db_path}'}
        try:
            c = CGC.build_contract(root, db_rel, _mm(mmap),
                                   lexical_fallback=not mc.get('noLexical'),
                                   with_analysis=bool(mc.get('graphAnalysisRows')))
        except SystemExit:
            return {'available': False, 'reason': '图谱契约构建失败'}
        return {'available': True, 'summary': _graph_summary(c), **c}

    out = {'source': one(src_root, src_map), 'target': one(tgt_root, tgt_map)}
    present = [v for k, v in out.items() if k in ('source', 'target')
               and v.get('available')]
    out['ok'] = (all(v['consistency']['ok'] for v in present)
                 if present else None)
    return out


def build_metric_ledger(fp, tc, trk, *, empty_tracking_reason=None):
    """把「计算同一指标时采样到的统计列表」固化为可复核台账。

    只记录身份与状态投影（不含置信度/证据等易变字段），因此同一批统计列表
    重跑时 `ledgerDigest` 恒定；列表成员或状态一变，对应 metric 的
    `denominatorIdsSha256` / `numeratorIdsSha256` 立即变化。
    """
    fp_by_id = {x['id']: x for x in fp}
    derived = []
    for t in tc:
        result, auto, reason = derive_tc_result(t, fp_by_id)
        derived.append({**t, 'result': result, 'autoDerived': auto,
                        'resultNote': reason})
    kinds = {}
    for kind, rows in (('fp', fp), ('tc', derived), ('trk', trk)):
        statuses = {}
        for x in rows:
            st = x.get('status') if kind != 'tc' else x.get('result')
            statuses[st] = statuses.get(st, 0) + 1
        kinds[kind] = {
            'count': len(rows),
            'idSetSha256': _sha(sorted(x['id'] for x in rows)),
            'featureKeySetSha256': _sha(_sorted_fks(rows)),
            'statusCounts': dict(sorted(statuses.items(),
                                        key=lambda kv: str(kv[0]))),
            'canonicalRows': [
                ({'featureKey': _fk(x), 'id': x['id'], 'module': x.get('module'),
                  'status': x.get('status')} if kind == 'fp' else
                 {'featureKey': _fk(x), 'id': x['id'], 'module': x.get('module'),
                  'group': x.get('group'), 'status': x.get('status')} if kind == 'trk'
                 else
                 {'featureKey': _fk(x), 'id': x['id'], 'module': x.get('module'),
                  'fps': sorted(x.get('fps') or []), 'result': x.get('result'),
                  'autoDerived': bool(x.get('autoDerived'))})
                for x in sorted(rows, key=lambda y: _fk(y))
            ],
        }
        kinds[kind]['canonicalRowsSha256'] = _sha(kinds[kind]['canonicalRows'])
        del kinds[kind]['canonicalRows']

    full = [x for x in fp if x.get('status') == 'full']
    part = [x for x in fp if x.get('status') == 'part']
    plat = [x for x in fp if x.get('status') in ('none-platform', 'none-dissolved')]
    fp_ids = _sorted_fks(fp)
    pass_tc = [x for x in derived if x.get('result') == 'pass']
    fail_tc = [x for x in derived if x.get('result') == 'fail']
    ok_trk = [x for x in trk if x.get('status') == 'ok']
    part_trk = [x for x in trk if x.get('status') == 'part']

    def metric(value, den_ids, num_ids=None, weighted=None, extra=None):
        row = {
            'value': r5(value) if den_ids else None,
            'denominatorCount': len(den_ids),
            'denominatorIdsSha256': _sha(sorted(den_ids)),
            'numeratorIdsSha256': _sha(sorted(num_ids)) if num_ids is not None else None,
        }
        if weighted is not None:
            row['weightedNumeratorSha256'] = _sha(sorted([fk, w] for fk, w in weighted))
            row['numeratorMass'] = r5(sum(w for _, w in weighted))
        if extra:
            row.update(extra)
        return row

    plat_ids = {_fk(x) for x in plat}
    metrics = {
        'coverageStrict': metric(
            len(full) / len(fp) if fp else 0.0,
            fp_ids, [_fk(x) for x in full],
            weighted=[(_fk(x), 1.0) for x in full],
            extra={'formula': 'full/denominator', 'partWeight': 0.0}),
        'coverageLoose': metric(
            (len(full) + 0.5 * len(part)) / len(fp) if fp else 0.0,
            fp_ids, [_fk(x) for x in full + part],
            weighted=([(_fk(x), 1.0) for x in full]
                      + [(_fk(x), 0.5) for x in part]),
            extra={'formula': '(full+0.5*part)/denominator', 'partWeight': 0.5}),
        'coverageStrictExPlatform': metric(
            len(full) / (len(fp) - len(plat)) if len(fp) > len(plat) else 0.0,
            [f for f in fp_ids if f not in plat_ids],
            [_fk(x) for x in full],
            weighted=[(_fk(x), 1.0) for x in full],
            extra={'formula': 'full/(denominator-platform/dissolved)',
                   'partWeight': 0.0}),
        'behaviorEquivalence': metric(
            len(pass_tc) / (len(pass_tc) + len(fail_tc))
            if (pass_tc or fail_tc) else 0.0,
            [_fk(x) for x in pass_tc + fail_tc],
            [_fk(x) for x in pass_tc],
            weighted=[(_fk(x), 1.0) for x in pass_tc],
            extra={'formula': 'pass/(pass+fail) after explicit-first gating',
                   'autoDerivedPass': sum(1 for x in pass_tc if x.get('autoDerived')),
                   'explicitPass': sum(1 for x in pass_tc if not x.get('autoDerived')),
                   'gatingTraceSha256': _sha(
                       sorted([_fk(x), x.get('result'), bool(x.get('autoDerived')),
                               x.get('resultNote') or ''] for x in derived))}),
        'trackingStrict': metric(
            len(ok_trk) / len(trk) if trk else 0.0,
            [_fk(x) for x in trk], [_fk(x) for x in ok_trk],
            weighted=[(_fk(x), 1.0) for x in ok_trk],
            extra={'formula': 'ok/denominator', 'partWeight': 0.0}),
        'trackingLoose': metric(
            (len(ok_trk) + 0.5 * len(part_trk)) / len(trk) if trk else 0.0,
            [_fk(x) for x in trk], [_fk(x) for x in ok_trk + part_trk],
            weighted=([(_fk(x), 1.0) for x in ok_trk]
                      + [(_fk(x), 0.5) for x in part_trk]),
            extra={'formula': '(ok+0.5*part)/denominator', 'partWeight': 0.5}),
    }
    ledger = {
        'schema': 'metric-ledger-1',
        'formulaVersion': FORMULA_VERSION,
        'contractVersion': CONTRACT_VERSION,
        'kinds': kinds,
        'metrics': metrics,
        'resolution': {
            'gating': 'explicit-first（TC.result 显式优先；null → 关联 FP 状态 gating）',
            'partWeight': 0.5,
            'sortKey': 'featureKey（缺省回退 id）',
            'derivedTcStatusCounts': dict(sorted(
                {k: sum(1 for x in derived if x.get('result') == k)
                 for k in TC_RESULTS if any(x.get('result') == k for x in derived)}.items())),
        },
    }
    if empty_tracking_reason is not None:
        if trk or not isinstance(empty_tracking_reason, str) or not empty_tracking_reason.strip():
            die('台账的零埋点声明与输入不符')
        ledger['kinds']['trk']['emptyTrackingReason'] = empty_tracking_reason
    ledger['ledgerDigest'] = _sha(ledger)
    return ledger


# ---------------------------------------------------------------- 报告（沿用 dashboard 模版格式）

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_FILE = os.path.join(HERE, '..', 'assets', 'functional_report_template.html')


def load_template():
    """模板主源为外部文件 functional_report_template.html（版本化可演进）；
    内嵌 TEMPLATE 副本仅作单文件分发兜底——self-test 强制两源一致（漂移守卫）。"""
    if os.path.exists(TEMPLATE_FILE):
        return open(TEMPLATE_FILE, encoding='utf-8').read()
    return TEMPLATE


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>功能还原度评估报告__RUN_SUFFIX__</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1c2330;--line:#2a3240;--fg:#e6edf3;--mut:#8b98a9;--acc:#58a6ff;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--na:#6e7681}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
a{color:var(--acc)}
h1{font-size:23px;margin:0 0 6px}
h2{font-size:18px;margin:0 0 14px;border-left:4px solid var(--acc);padding-left:10px}
h3{font-size:15px;margin:20px 0 10px;color:#cbd5e1}
.sub{color:var(--mut);font-size:13px}
.badge{display:inline-block;padding:2px 9px;border-radius:12px;font-size:12px;font-weight:600;margin:2px 4px 2px 0;white-space:nowrap}
.badge.g{background:rgba(63,185,80,.15);color:#7ee787;border:1px solid rgba(63,185,80,.35)}
.badge.r{background:rgba(248,81,73,.15);color:#ffa198;border:1px solid rgba(248,81,73,.35)}
.badge.b{background:rgba(88,166,255,.15);color:#79c0ff;border:1px solid rgba(88,166,255,.35)}
.badge.y{background:rgba(210,153,34,.15);color:#e3b341;border:1px solid rgba(210,153,34,.35)}
.badge.n{background:rgba(110,118,129,.16);color:#aab3bf;border:1px solid rgba(110,118,129,.4)}
.badge.p{background:rgba(188,140,255,.15);color:#d2a8ff;border:1px solid rgba(188,140,255,.35)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.small{font-size:11.5px}
.sec{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin:16px 0}
table{width:100%;border-collapse:collapse;font-size:13px;margin:8px 0}
th,td{border:1px solid var(--line);padding:6px 9px;text-align:left;vertical-align:top}
th{background:#11161e;color:#cbd5e1;position:sticky;top:0;font-weight:600;z-index:1;white-space:nowrap}
tr:nth-child(even) td{background:rgba(255,255,255,.012)}
.scroll{max-height:520px;overflow:auto;border:1px solid var(--line);border-radius:8px}
.scroll table{margin:0}
#fpbody table,#tcbody table,#trkbody table{min-width:900px}
.kv{display:flex;gap:10px;padding:3px 0;border-bottom:1px dashed var(--line);font-size:12.5px}
.kv span{color:var(--mut);min-width:150px}
.kv b{font-weight:600}
.note{background:rgba(88,166,255,.06);border:1px solid rgba(88,166,255,.25);border-radius:8px;padding:10px 14px;margin:12px 0;font-size:13px}
.disc{background:rgba(210,153,34,.06);border:1px solid rgba(210,153,34,.3);border-radius:8px;padding:10px 14px;margin:10px 0;font-size:13px}
.formula{background:#0b0f15;border:1px solid var(--line);border-radius:8px;padding:12px 16px;font-family:ui-monospace,monospace;font-size:12.5px;color:#a5d6ff;overflow:auto}
.app{display:grid;grid-template-columns:238px minmax(0,1fr);max-width:1560px;margin:0 auto}
.side{position:sticky;top:0;align-self:start;height:100vh;overflow:auto;background:#0b0f15;border-right:1px solid var(--line);padding:20px 12px}
.side .brand{font-weight:800;font-size:14px;color:#e6edf3;padding:0 8px 4px}
.side .brand small{display:block;color:var(--mut);font-weight:400;font-size:11px;margin-top:2px}
.side .grp{color:var(--mut);font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;margin:18px 0 6px;padding:0 8px}
.side a{display:block;color:#cbd5e1;text-decoration:none;padding:6px 10px;border-radius:7px;font-size:13px;border:1px solid transparent;margin:1px 0}
.side a:hover{background:var(--panel2)}
.side a.on{background:rgba(88,166,255,.14);border-color:rgba(88,166,255,.35);color:#79c0ff}
.side .foot{color:var(--na);font-size:10.5px;padding:16px 8px 0;line-height:1.5}
.main{min-width:0;padding:26px 30px 80px}
.xlinks{position:fixed;top:14px;right:18px;z-index:80;display:flex;flex-direction:column;gap:5px;align-items:stretch;min-width:196px;padding:8px 10px;background:rgba(13,17,23,.95);border:1px solid #2a3240;border-radius:12px;box-shadow:0 8px 28px rgba(0,0,0,.35);backdrop-filter:blur(6px)}
.xlinks .xlt{font-size:9.5px;letter-spacing:.12em;text-transform:uppercase;color:#8b98a9;text-align:right}
.xlinks a{display:block;font-size:13px;font-weight:800;color:#79c0ff;text-decoration:none;padding:5px 10px;border-radius:8px;background:rgba(88,166,255,.12);border:1px solid rgba(88,166,255,.4);white-space:nowrap;line-height:1.3}
.xlinks a:hover{background:#58a6ff;color:#0d1117;border-color:#58a6ff}
header.top{border-bottom:1px solid var(--line);padding-bottom:18px;margin-bottom:8px}
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(158px,1fr));gap:12px;margin:16px 0 22px}
.kpi-c{background:linear-gradient(160deg,rgba(88,166,255,.07),rgba(255,255,255,.01));border:1px solid var(--line);border-radius:12px;padding:13px 15px}
.kpi-c .k{color:var(--mut);font-size:11.5px}
.kpi-c .v{font-size:25px;font-weight:800;margin-top:2px;letter-spacing:-.02em;line-height:1.2}
.kpi-c .h{color:var(--mut);font-size:10.8px;margin-top:5px;line-height:1.4}
.block{scroll-margin-top:14px;margin:10px 0 32px}
.block-h{font-size:19px;font-weight:700;padding:12px 16px;border-radius:12px 12px 0 0;background:linear-gradient(90deg,rgba(88,166,255,.16),rgba(88,166,255,.01));border:1px solid var(--line);border-bottom:none;display:flex;align-items:center;gap:12px}
.block-h .num{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:8px;background:rgba(88,166,255,.22);color:#79c0ff;font-size:13px;font-family:ui-monospace,monospace;flex:none}
.block-h .tag{margin-left:auto;font-size:11px;font-weight:500;color:var(--mut)}
.block-body{border:1px solid var(--line);border-top:none;border-radius:0 0 12px 12px;padding:2px 16px 16px;background:rgba(255,255,255,.005)}
.block-body > .sec:first-child{margin-top:14px}
.five{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px;margin:12px 0}
.five-c{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.five-c .t{font-weight:700;font-size:13px;margin-bottom:6px;color:#cbd5e1}
.five-c .d{font-size:11.5px;color:var(--mut);line-height:1.55}
.mrow{display:grid;grid-template-columns:170px 1fr 300px;gap:10px;align-items:center;padding:7px 0;border-bottom:1px dashed var(--line);font-size:13px}
.mrow:last-child{border-bottom:none}
.mrow .nm{color:var(--mut)}.mrow .nm b{color:var(--fg)}
.seg{display:flex;height:14px;border-radius:4px;overflow:hidden;background:#0b0f15}
.seg i{display:block;height:100%}
.legend{font-size:12px;color:var(--mut);margin:6px 0}
.concl{border-radius:12px;padding:16px 18px;border:1px solid rgba(248,81,73,.4);background:linear-gradient(160deg,rgba(248,81,73,.09),rgba(248,81,73,.01));margin:14px 0}
.concl .big{font-size:17px;font-weight:800;color:#ffa198;margin-bottom:8px}
.tabs{display:flex;gap:6px;margin:10px 0;flex-wrap:wrap}
.tab{cursor:pointer;padding:5px 12px;border:1px solid var(--line);border-radius:7px;background:var(--panel2);font-size:12.5px}
.tab.on{background:rgba(88,166,255,.2);border-color:var(--acc);color:#79c0ff}
input.f{background:#0b0f15;border:1px solid var(--line);color:var(--fg);padding:7px 10px;border-radius:7px;width:260px;font-size:13px}
select.f{background:#0b0f15;border:1px solid var(--line);color:var(--fg);padding:7px 10px;border-radius:7px;font-size:13px}
footer{color:var(--mut);font-size:12px;text-align:center;margin-top:34px;border-top:1px solid var(--line);padding-top:18px}
ul,ol{padding-left:22px}
@media(max-width:980px){.app{display:block}.side{position:static;height:auto;border-right:none;border-bottom:1px solid var(--line)}.main{padding:18px 14px 60px}.mrow{grid-template-columns:120px 1fr}.mrow .cnt{display:none}.xlinks{position:static;width:max-content;margin:0 0 10px auto}header.top{padding-right:0}}
@media(min-width:981px){header.top{padding-right:232px}}
@media print{.side{display:none}.app{display:block}.main{padding:0}.xlinks{display:none}header.top{padding-right:0}.scroll{max-height:none;overflow:visible}.block{break-inside:avoid}th{position:static}}
</style></head>
<body><div class="app">
<nav class="side" id="nav">
  <div class="brand">x2x-eval · 功能还原度<small>功能维度详细报告 · 三阶段对齐</small></div>
  <div class="grp">区块导航</div>
  <a href="#block1" class="on">§1 整体指导 / 执行状态</a>
  <a href="#phase">· 三阶段执行状态</a>
  <a href="#method">· 判定方法与声明</a>
  <a href="#block2">§2 评估数据</a>
  <a href="#kpi2">· 三大指标卡</a>
  <a href="#dist">· 模块 / 分组分布</a>
  <a href="#link">· 指标联动</a>
  <a href="#block3">§3 逐项清单（分母全集）</a>
  <a href="#lists">· FP / TC / TRK</a>
  <a href="#block4">§4 结论与未解决问题</a>
  <a href="#gaps">· 缺口清单</a>
  <a href="#lim">· 口径与限制</a>
  <div class="foot">分母 = P1 源端冻结基线<br>语义级判定 · 不冒充运行时回放<br>每条判定附双端 file:line 证据</div>
</nav>
<main class="main">
__TOP_LINKS__
<header class="top">
  <h1>功能还原度评估报告（跨框架跨语言）__RUN_SUFFIX__</h1>
  <div class="sub">run.id <b class="mono">__RUN_ID__</b> · 范式 <b>三阶段对齐</b>（P1 存量项目理解 → P2 目标项目现状 → P3 迁移进度对齐后评估）·
  评估范围 <b>__EVAL_SCOPE__</b> ·
  源端 <b>__SRC_LABEL__</b> · 目标端 <b>__TGT_LABEL__</b> · 判定方法 <b>__METHOD__</b></div>
  <div style="margin-top:10px">__BADGES__</div>
</header>
<div class="disc"><b>阅读须知：</b>本报告是 <b>功能还原度维度</b> 的详细报告（评估维度 #2）。__CROSS_LINKS__
分母来自源端冻结基线
（功能点 __FPN__ · 用例 __TCN__ · 埋点 __TRKN__），分子为 P2/P3 逐点语义判定
（代码存在 + 入口可达 + 可触发）。每个分数紧邻分母口径；「未迁移（平台特例/场景消解）」
保持分母并单列；用例 blocked/pending 不计入行为等价分母、单独披露；缺证据条目逐条列出
不漂白。语义级判定不冒充双端运行时回放结论。</div>

<!-- §1 -->
<section class="block" id="block1">
<div class="block-h"><span class="num">1</span>整体指导 / 执行状态<span class="tag">P1 存量理解 · P2 目标现状 · P3 对齐评估 · 诚实声明</span></div>
<div class="block-body">
  <div class="sec" id="phase"><h2>三阶段执行状态</h2>__PHASE__</div>
  <div class="sec" id="method"><h2>判定方法与口径声明</h2>__METHOD_SEC__</div>
</div>
</section>

<!-- §2 -->
<section class="block" id="block2">
<div class="block-h"><span class="num">2</span>评估数据<span class="tag">三大指标 · 状态分布 · 模块/分组聚合 · 指标联动</span></div>
<div class="block-body">
  <div class="kpi" id="kpi2">__KPI__</div>
  <div class="sec" id="dist"><h2>模块 / 分组分布</h2>__DIST__</div>
  <div class="sec" id="link"><h2>指标联动关系</h2>
    <div class="formula">功能点(FP)迁移状态 ──gating──▶ 用例(TC)执行池 ──双端对比──▶ 行为等价率
    &nbsp;│&nbsp; 埋点(TRK) = 行为等价的一类（调用+标识+参数三维度）
    &nbsp;│&nbsp; 关联 FP ❌→TC 必不一致 · 关联 FP ⚠️→TC 仅已迁移子集可判一致 · 平台特例→blocked</div>
    <ul class="small">
      <li>行为等价分母 = 完成用例（通过 __PASS__ + 不一致 __FAIL__）；blocked __BLOCK__ / pending __PEND__ 单独披露。</li>
      <li>gating 自动判定用例 __AUTO__ 条（autoDerived=true）；显式 result 优先于自动判定。</li>
      <li>埋点宽松口径 = 一致 + 部分一致×0.5；部分一致 = 调用链路在但 eventId/SPM/参数集口径偏差。</li>
    </ul>
  </div>
</div>
</section>

<!-- §3 -->
<section class="block" id="block3">
<div class="block-h"><span class="num">3</span>逐项清单（分母全集）<span class="tag">FP __FPN__ · TC __TCN__ · TRK __TRKN__ · 可搜索筛选 · 双端证据 · 逐条置信度</span></div>
<div class="block-body">
  <div class="sec" id="lists">
    <div class="tabs" id="ltabs">
      <button class="tab on" data-t="fp">功能点 __FPN__</button>
      <button class="tab" data-t="tc">测试用例 __TCN__</button>
      <button class="tab" data-t="trk">埋点点位 __TRKN__</button>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin:8px 0">
      <input class="f" id="lq" placeholder="搜索 ID / 名称 / 证据 / 说明…">
      <select class="f" id="lst"><option value="">全部状态</option></select>
      <select class="f" id="lmd"><option value="">全部分组</option></select>
    </div>
    <div class="small" style="color:var(--mut)" id="lcount"></div>
    <div class="scroll"><table id="ltbl"><thead></thead><tbody></tbody></table></div>
  </div>
</div>
</section>

<!-- §4 -->
<section class="block" id="block4">
<div class="block-h"><span class="num">4</span>结论与未解决问题<span class="tag">缺口清单 · 口径与限制 · 证据链</span></div>
<div class="block-body">
  <div class="sec" id="gaps"><h2>缺口清单（未解决问题随分披露）</h2>__GAPS__</div>
  <div class="sec" id="lim"><h2>口径与限制</h2>__LIMITS__</div>
</div>
</section>

<footer>x2x-eval · functional_migration_eval.py · 三阶段对齐范式（自包含 HTML：无外链、无运行时依赖）·
源数据 functional/migration-eval.json · 语义级评估，非运行时回放验收</footer>
__ENVIRONMENT__</main></div>
<script>
const M = __METRICS__;
const DATA = { fp: __FP_JSON__, tc: __TC_JSON__, trk: __TRK_JSON__ };
const LBL = { fp: __FP_LBL__, tc: __TC_LBL__, trk: __TRK_LBL__ };
const CLR = { fp: __FP_CLR__, tc: __TC_CLR__, trk: __TRK_CLR__ };
let curT='fp', curQ='', curS='', curM='';
const tbl=document.getElementById('ltbl'), lcount=document.getElementById('lcount');
document.querySelectorAll('#ltabs .tab').forEach(t=>t.addEventListener('click',()=>{
  document.querySelectorAll('#ltabs .tab').forEach(x=>x.classList.remove('on'));t.classList.add('on');
  curT=t.dataset.t; buildFilters(); render();}));
document.getElementById('lq').addEventListener('input',e=>{curQ=e.target.value;render();});
document.getElementById('lst').addEventListener('change',e=>{curS=e.target.value;render();});
document.getElementById('lmd').addEventListener('change',e=>{curM=e.target.value;render();});
function keyOf(t){return t==='fp'?'status':t==='tc'?'result':'status';}
function grpOf(t){return t==='trk'?'group':(t==='fp'?'module':(DATA.tc[0]&&DATA.tc[0].module?'module':'fps'));}
function esc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;');}
function confBadge(x){
  var thr=(typeof M!=='undefined'&&M.confidence&&M.confidence.minConfidence)||0.85;
  if(x.confidence==null) return '<span class="badge n">未标定</span>';
  var c=x.confidence>=thr?'g':(x.confidence>=0.6?'y':'r');
  var t=x.confidenceBasis?(' title="'+esc(x.confidenceBasis)+'"'):'';
  return '<span class="badge '+c+'"'+t+'>'+(+x.confidence).toFixed(2)+(x.runs?(' ·'+x.runs+'轮'):'')+'</span>';
}
function buildFilters(){
  const sk=keyOf(curT), gk=grpOf(curT);
  const sts=[...new Set(DATA[curT].map(x=>x[sk]))];
  document.getElementById('lst').innerHTML='<option value="">全部状态</option>'+sts.map(s=>'<option value="'+s+'">'+LBL[curT][s]+'</option>').join('');
  let mods;
  if(gk==='fps'){mods=[...new Set(DATA.tc.map(x=>(x.fps||[]).join(',')))];}
  else{mods=[...new Set(DATA[curT].map(x=>x[gk]||'general'))];}
  document.getElementById('lmd').innerHTML='<option value="">全部'+(gk==='group'?'分组':gk==='fps'?'关联功能点':'模块')+'</option>'+mods.map(m=>'<option value="'+esc(m)+'">'+esc(m)+'</option>').join('');
}
function render(){
  const sk=keyOf(curT), gk=grpOf(curT), q=curQ.toLowerCase();
  const rows=DATA[curT].filter(x=>{
    const g=gk==='fps'?(x.fps||[]).join(','):(x[gk]||'general');
    const hay=[x.id,x.title||x.name,x.sourceEvidence||x.targetEvidence||x.source||x.target,x.note||x.resultNote||'',x.confidenceBasis||'',g].join(' ').toLowerCase();
    return (!q||hay.includes(q))&&(!curS||x[sk]===curS)&&(!curM||g===curM);});
  let head,body;
  if(curT==='fp'){
    head='<tr><th>编号</th><th>功能点</th><th>模块</th><th>状态</th><th>置信度</th><th>源端证据</th><th>目标端证据</th><th>说明</th></tr>';
    body=rows.map(x=>'<tr><td class="mono small">'+x.id+'</td><td>'+esc(x.title)+'</td><td>'+esc(x.module)+'</td>'+
      '<td><span class="badge" style="background:'+CLR.fp[x.status]+'22;color:'+CLR.fp[x.status]+';border:1px solid '+CLR.fp[x.status]+'55">'+LBL.fp[x.status]+'</span></td>'+
      '<td>'+confBadge(x)+'</td>'+
      '<td class="mono small">'+esc(x.sourceEvidence||'—')+'</td><td class="mono small">'+esc(x.targetEvidence||'—')+'</td><td class="small">'+esc(x.note||'')+'</td></tr>').join('');
  }else if(curT==='tc'){
    head='<tr><th>编号</th><th>用例</th><th>关联功能点</th><th>类型</th><th>结果</th><th>置信度</th><th>依据</th></tr>';
    body=rows.map(x=>'<tr><td class="mono small">'+x.id+'</td><td>'+esc(x.title)+'</td><td class="mono small">'+esc((x.fps||[]).join(', '))+'</td><td>'+esc(x.type||'')+'</td>'+
      '<td><span class="badge" style="background:'+CLR.tc[x.result]+'22;color:'+CLR.tc[x.result]+';border:1px solid '+CLR.tc[x.result]+'55">'+LBL.tc[x.result]+(x.autoDerived?' ·auto':'')+'</span></td>'+
      '<td>'+confBadge(x)+'</td>'+
      '<td class="small">'+esc(x.resultNote||x.note||'')+'</td></tr>').join('');
  }else{
    head='<tr><th>编号</th><th>点位</th><th>分组</th><th>状态</th><th>置信度</th><th>源端</th><th>目标端</th><th>说明</th></tr>';
    body=rows.map(x=>'<tr><td class="mono small">'+x.id+'</td><td>'+esc(x.name)+'</td><td>'+esc(x.group)+'</td>'+
      '<td><span class="badge" style="background:'+CLR.trk[x.status]+'22;color:'+CLR.trk[x.status]+';border:1px solid '+CLR.trk[x.status]+'55">'+LBL.trk[x.status]+'</span></td>'+
      '<td>'+confBadge(x)+'</td>'+
      '<td class="mono small">'+esc(x.source||'—')+'</td><td class="mono small">'+esc(x.target||'—')+'</td><td class="small">'+esc(x.note||'')+'</td></tr>').join('');
  }
  tbl.querySelector('thead').innerHTML=head;
  tbl.querySelector('tbody').innerHTML=body;
  lcount.textContent='显示 '+rows.length+' / '+DATA[curT].length+' 条';
}
buildFilters();render();
try{(function(){var links=[].slice.call(document.querySelectorAll('#nav a'));
function spy(){var y=(window.scrollY||0)||0,active=null,best=-1e9;
links.forEach(function(a){var el=document.getElementById(a.getAttribute('href').slice(1));
if(!el||!el.getBoundingClientRect)return;var t=el.getBoundingClientRect().top+y;
if(t-150<=y&&t>best){best=t;active=a;}});
links.forEach(function(a){a.classList.remove('on');});if(active)active.classList.add('on');}
window.addEventListener('scroll',spy,{passive:true});window.addEventListener('resize',spy);spy();})();}catch(e){}
</script>
</body></html>"""


def seg_html(parts):
    total = sum(w for _, _, w in parts if w > 0) or 1
    return '<div class="seg">' + ''.join(
        f'<i style="flex:{w};background:{c}" title="{lbl} {w}"></i>'
        for (c, lbl, w) in parts if w > 0) + '</div>'


def pct(value):
    return 'N/A' if value is None else f'{value:.1%}'


def _script_json(value):
    # Embedded JSON must remain a single script data block for arbitrary labels.
    return json.dumps(value, ensure_ascii=False).replace('<', r'\u003c')


def build_report(m, meta):
    cov, eq, trk = m['featureCoverage'], m['behaviorEquivalence'], m['trackingParity']
    conf = m.get('confidence') or {}
    meas = m.get('measurement') or {}
    mv = m.get('formulaVersion') or meas.get('formulaVersion') or FORMULA_VERSION
    lock = meas.get('lock') or {}
    rej = meas.get('rejudge') or {}
    cw = meas.get('crosswalk') or {}
    gate = meas.get('extractionGate') or {}
    sampling = meas.get('sampling') or {}
    cal = conf.get('calibration')
    cal_pairs = (cal.get('pairs') if isinstance(cal, dict) and 'pairs' in cal
                 else ([cal] if cal else []))
    cfp, ctc, ctrk = conf.get('fp', {}), conf.get('tc', {}), conf.get('trk', {})
    labeled = cfp.get('labeled', 0) + ctc.get('labeled', 0) + ctrk.get('labeled', 0)
    ge = cfp.get('geThreshold', 0) + ctc.get('geThreshold', 0) + ctrk.get('geThreshold', 0)
    total_rows = cfp.get('total', 0) + ctc.get('total', 0) + ctrk.get('total', 0)
    min_conf = conf.get('minConfidence', 0.85)

    eq_badge = 'g' if eq['denominator'] else 'n'
    badges = [
        f'<span class="badge b">功能覆盖率 {pct(cov["ratioStrict"])}</span>',
        f'<span class="badge {eq_badge}">行为等价率 {pct(eq["ratio"])}</span>',
        f'<span class="badge y">埋点准确率 {pct(trk["ratioStrict"])}</span>',
        f'<span class="badge n">语义级判定（非运行时回放）</span>',
    ]
    badges.append(f'<span class="badge b">公式 {esc_h(mv)}</span>')
    if meas.get('quality') == 'diagnostic':
        badges.append('<span class="badge n">诊断值 · 未满足验收前置</span>')
    elif meas.get('quality') == 'acceptance':
        badges.append('<span class="badge g">验收口径</span>')
    if lock.get('ok') is True:
        badges.append('<span class="badge g">口径锁 PASS</span>')
    elif lock.get('ok') is False:
        badges.append('<span class="badge r">口径锁漂移</span>')
    if rej:
        ks = (rej.get('summary') or {}).get('kappaByKind') or {}
        ks_txt = '/'.join(f'{k}:{v}' for k, v in ks.items() if v is not None) or '—'
        badges.append(f'<span class="badge {"g" if (rej.get("quality") == "ok") else "y"}">'
                      f'轮内复判 κ={esc_h(ks_txt)}</span>')
    if cw:
        comp = cw.get('comparability') or {}
        badges.append(f'<span class="badge {"g" if comp.get("coverageLabel") == "HIGH" else "y"}">'
                      f'common-core {esc_h(comp.get("coverageLabel") or "—")}</span>')
    enum0 = meas.get('enumeration') or {}
    if enum0.get('verdict'):
        enum_cls = {'PASS': 'g', 'WARN': 'y', 'BLOCK': 'r'}.get(enum0['verdict'], 'n')
        badges.append(f'<span class="badge {enum_cls}">枚举收敛 '
                      f'{esc_h(enum0["verdict"])}</span>')
    env0 = m.get('metricEnvelope') or {}
    be0 = env0.get('behaviorEquivalence') or {}
    if be0.get('autoDerivedShare') is not None and be0['autoDerivedShare'] > 0.5:
        badges.append(f'<span class="badge y">推断等价率（autoDerived '
                      f'{be0["autoDerivedShare"]:.1%}）</span>')
    rel0 = (env0.get('reliability') or {})
    if rel0.get('verdict'):
        rel_cls = {'PASS': 'g', 'WARN': 'y', 'BLOCK': 'r'}.get(rel0['verdict'], 'n')
        badges.append(f'<span class="badge {rel_cls}">可靠性验收 {esc_h(rel0["verdict"])}</span>')
    if meta.get('evidenceMissing'):
        badges.append(f'<span class="badge r">证据缺失 {meta["evidenceMissing"]} 条</span>')
    if labeled:
        badges.append(f'<span class="badge {"g" if ge >= labeled else "y"}">'
                      f'置信度达标 {ge}/{labeled} ≥{min_conf:g}</span>')
    if cal_pairs:
        if len(cal_pairs) == 1:
            badges.append(f'<span class="badge b">跨轮校准 κ={cal_pairs[0]["kappa"]:.2f}</span>')
        else:
            ks = [c['kappa'] for c in cal_pairs]
            badges.append(f'<span class="badge b">跨轮校准 κ∈[{min(ks):.2f},{max(ks):.2f}] ×{len(cal_pairs)}对</span>')

    phase_rows = [
        ('P1 存量项目理解', f'冻结基线：功能点 {len(m["fp"])} · 用例 {len(m["tc"])} · 埋点 {len(m["trk"])}',
         '每条含源端 file:line 与行为规格；分母经评审冻结，增补需标注来源'),
        ('P2 目标项目现状', f'逐点核验 {len(m["fp"])} 功能点 + {len(m["trk"])} 埋点',
         meta.get('phaseEvidence', {}).get('targetInventory', '目标端盘点（语义判定 + 目标端源码行号复核）')),
        ('P3 对齐评估', '本报告', 'fail-closed 校验 + 指标计算 + 缺口清单（未解决问题随分披露）'),
    ]
    phase_html = ''.join(
        f'<div class="kv"><span>{p}</span><div><b>{s}</b><div class="small" style="color:var(--mut)">{n}</div></div></div>'
        for p, s, n in phase_rows)

    all_scope = (f" · 全量口径 {pct(eq['ratioAllScope'])}（÷{len(m['tc'])}）"
                 if eq['denominator'] else ' · 无完成用例，无法判断行为等价性')
    absence = meas.get('emptyTrackingReason')
    tracking_note = (' · ' + esc_h(absence)) if absence else ''
    method_sec = f"""<div class="kv"><span>功能覆盖率</span><b>{pct(cov['ratioStrict'])}</b>（严格） · {pct(cov['ratioLoose'])}（宽松=部分×0.5） · {pct(cov['ratioStrictExPlatform'])}（排除平台特例）</div>
<div class="kv"><span>行为等价率</span><b>{pct(eq['ratio'])}</b>（分母=完成用例 {eq['denominator']}）{all_scope}</div>
<div class="kv"><span>埋点准确率</span><b>{pct(trk['ratioStrict'])}</b>（严格） · {pct(trk['ratioLoose'])}（宽松=部分一致×0.5）{tracking_note}</div>
<div class="kv"><span>状态分布</span><b>FP</b> 完全 {cov['full']} / 部分 {cov['part']} / 未迁移 {cov['none']}（平台特例+场景消解 {cov['nonePlatformOrDissolved']}，功能缺口 {cov['noneGap']}）&nbsp;·&nbsp;<b>TC</b> 通过 {eq['equivalent']} / 不一致 {eq['denominator'] - eq['equivalent']} / 阻塞 {eq['blocked']} / 待判定 {eq['pendingJudgment']}&nbsp;·&nbsp;<b>TRK</b> 一致 {trk['equivalent']} / 部分 {trk['partial']} / 缺失 {trk['missing']}</div>
<div class="note"><b>诚实声明：</b>「已实现且可达」= 代码存在（grep/行号核实）+ 入口可达（非死代码）+ 可触发（行为规格链路闭环），
三项均为<b>语义级判定</b>；本报告不冒充双端运行时回放结论，运行时验证可复用回放链路另行执行。
自动判定（gating）用例 {eq['autoDerived']} 条已逐条标注 auto。</div>""" + (
        f"""<div class="kv"><span>逐条置信度</span><b>≥{min_conf:g} 达标 {ge}/{labeled}</b>（{labeled}/{total_rows} 条已标定）
—— 多轮对齐规则：全轮一致 0.95 / 2:1 多数或双轮一致 0.85 / 分裂·单轮 0.50；未标定 = 单 run 语义判定无对照，
低于阈值条目进 §4 仲裁披露桶（不静默删除）。划分语义规范见 references/semantic-caliber.md。</div>"""
        if labeled else '') + ''.join(
        f"""<div class="kv"><span>跨轮校准（L2/L3/R8）[{esc_h(c.get('label') or '')}]</span><b>κ={c["kappa"]:.2f}（P_o={c["po"]:.2f}，匹配 {c["matched"]} 条，下界）</b>"""
        f""" · full 率 95% CI=[{c["statusRate"]["full"]["ci95"][0]:.1%}, {c["statusRate"]["full"]["ci95"][1]:.1%}]"""
        f""" · 枚举层新增/消失 {c["added"]}/{c["removed"]} · 判定层翻转 {c["statusFlips"]}"""
        """——κ/CI 与漂移分解随指标一起发布（confidence/cross_run_diff 集成）。</div>"""
        for c in cal_pairs) + (
        (lambda mc: f"""<div class="kv"><span>指标 95% CI（L2 投票重抽 · 6 对分子/分母）</span><b>"""
         f"""覆盖率-严格 [{mc['featureCoverage']['ci95'][0]:.1%}, {mc['featureCoverage']['ci95'][1]:.1%}]</b>"""
         + (f""" · 覆盖率-宽松 [{mc['featureCoverageLoose']['ci95'][0]:.1%}, {mc['featureCoverageLoose']['ci95'][1]:.1%}]"""
            if mc.get('featureCoverageLoose') else '')
         + (f""" · 覆盖率-排除平台 [{mc['featureCoverageExPlatform']['ci95'][0]:.1%}, {mc['featureCoverageExPlatform']['ci95'][1]:.1%}]"""
            if mc.get('featureCoverageExPlatform') else '')
         + (f""" · 等价率 [{mc['behaviorEquivalence']['ci95'][0]:.1%}, {mc['behaviorEquivalence']['ci95'][1]:.1%}]"""
            if mc.get('behaviorEquivalence') else '')
         + (f""" · 埋点率-严格 [{mc['trackingParity']['ci95'][0]:.1%}, {mc['trackingParity']['ci95'][1]:.1%}]"""
            if mc.get('trackingParity') else '')
         + (f""" · 埋点率-宽松 [{mc['trackingParityLoose']['ci95'][0]:.1%}, {mc['trackingParityLoose']['ci95'][1]:.1%}]"""
            if mc.get('trackingParityLoose') else '')
         + f"""（boot={mc['boot']}，固定种子可复现；锚定多轮观测分歧，全一致条目 CI 收敛观测值——不虚构不确定性）</div>"""
         if mc else '')(conf.get('metricCI')))

    # 测量契约（冻结口径 / 轮内复判 / 共同核心）——存在即披露，缺失不冒充
    meas_bits = [f'公式版本 <b>{esc_h(mv)}</b>']
    if lock.get('path'):
        meas_bits.append('分母锁 <b>' + ('PASS' if lock.get('ok') else '漂移/未校验') + '</b>')
    else:
        meas_bits.append('分母锁 <b>未提供</b>（单次测量）')
    if rej:
        kk = (rej.get('summary') or {}).get('kappaByKind') or {}
        meas_bits.append('轮内复判 K=' + str((rej.get('protocol') or {}).get('passes'))
                         + ' κ=' + esc_h('/'.join(f'{k}:{v}' for k, v in kk.items() if v is not None) or '—')
                         + ' quality=' + esc_h(str(rej.get('quality'))))
    if cw:
        comp = cw.get('comparability') or {}
        meas_bits.append('共同核心 ' + esc_h(str(comp.get('coverageLabel'))) +
                         '（as-measured Δ=' + esc_h(str(comp.get('asMeasuredDelta'))) +
                         ' · common-core Δ=' + esc_h(str(comp.get('commonCoreDelta'))) + '）')
    if gate:
        meas_bits.append('抽取门禁 C1-C17 <b>' +
                         ('PASS' if gate.get('ok') else 'FAIL/披露') + '</b>')
    if sampling:
        meas_bits.append('采样 <b>跨轮 ' + esc_h(str(sampling.get('crossRounds') or '—')) +
                         ' 轮 · K=' + esc_h(str(sampling.get('intraRoundPasses') or '—')) +
                         ' 复判 · 6 对 CI ' +
                         ('齐' if sampling.get('metricCIComplete') else '缺') + '</b>')
    method_sec += ('<div class="kv"><span>测量契约</span><b>' + ' · '.join(meas_bits) +
                   '</b>——冻结口径/轮内复判/共同核心映射见 references/measurement-contract.md 与 '
                   'references/rejudge-and-crosswalk.md；口径不可比时不得用 common-core 替代 as-measured。</div>')

    def kpi_card(k, v, h):
        return f'<div class="kpi-c"><div class="k">{k}</div><div class="v">{v}</div><div class="h">{h}</div></div>'

    kpi = (kpi_card('指标 1 · 功能覆盖率', pct(cov['ratioStrict']),
                    f"完全迁移 {cov['full']} / {cov['denominator']} · 宽松 {pct(cov['ratioLoose'])} · 排除平台特例 {pct(cov['ratioStrictExPlatform'])}") +
           kpi_card('指标 2 · 行为等价率', pct(eq['ratio']),
                    f"通过 {eq['equivalent']} / 完成用例 {eq['denominator']} · 阻塞 {eq['blocked']} / 待判定 {eq['pendingJudgment']} 不计分母") +
           kpi_card('指标 3 · 埋点准确率', pct(trk['ratioStrict']),
                    f"双一致 {trk['equivalent']} / {trk['denominator']} · 宽松 {pct(trk['ratioLoose'])} · 缺失 {trk['missing']}") +
           kpi_card('未迁移·功能缺口', str(cov['noneGap']),
                    f"平台特例/场景消解 {cov['nonePlatformOrDissolved']} 另列（分母保留）") +
           kpi_card('用例 gating 自动判定', str(eq['autoDerived']),
                    f"显式 result 优先；pending {eq['pendingJudgment']} 条留披露桶"))
    if labeled:
        kpi += kpi_card('逐条置信度达标', f'{ge}/{labeled}',
                        f'阈值 ≥{min_conf:g}（多轮对齐产物）；低于阈值条目见 §4 仲裁披露桶')

    def dist_rows(aggs, labels, colors, segs):
        out = []
        for e in aggs:
            k = e['key']
            total = e['total']
            parts = [(colors[s], labels[s], e.get(s, 0)) for s in segs]
            out.append(f'<div class="mrow"><div class="nm"><b>{esc_h(k)}</b></div>{seg_html(parts)}'
                       f'<div class="cnt small" style="color:var(--mut)">共 {total} · ' +
                       ' · '.join(f'{labels[s]} {e.get(s, 0)}' for s in segs if e.get(s, 0)) +
                       f' · <b style="color:var(--acc)">' +
                       (pct(e.get('full', 0) / total) if 'full' in segs else
                        pct(e.get('pass', 0) / (e.get('pass', 0) + e.get('fail', 0))) if e.get('pass', 0) + e.get('fail', 0) else
                        pct(e.get('ok', 0) / total) if 'ok' in segs else 'N/A') + '</b></div></div>')
        return ''.join(out)

    dist = ('<h3>功能点 · 模块分布</h3><div class="legend">' +
            ''.join(f'<span class="badge" style="background:{FP_STATUS_COLOR[s]}22;color:{FP_STATUS_COLOR[s]};border:1px solid {FP_STATUS_COLOR[s]}55">{FP_STATUS_LABEL[s]}</span>' for s in FP_STATUSES) +
            '</div>' + dist_rows(m['byModule'], FP_STATUS_LABEL, FP_STATUS_COLOR, list(FP_STATUSES)) +
            '<h3>测试用例 · 结果分布</h3><div class="legend">' +
            ''.join(f'<span class="badge" style="background:{TC_RESULT_COLOR[s]}22;color:{TC_RESULT_COLOR[s]};border:1px solid {TC_RESULT_COLOR[s]}55">{TC_RESULT_LABEL[s]}</span>' for s in TC_RESULTS) +
            '</div>' + dist_rows(m['tcByModule'], TC_RESULT_LABEL, TC_RESULT_COLOR, list(TC_RESULTS)) +
            '<h3>埋点 · 分组一致性</h3><div class="legend">' +
            ''.join(f'<span class="badge" style="background:{TRK_STATUS_COLOR[s]}22;color:{TRK_STATUS_COLOR[s]};border:1px solid {TRK_STATUS_COLOR[s]}55">{TRK_STATUS_LABEL[s]}</span>' for s in TRK_STATUSES) +
            '</div>' + dist_rows(m['trkByGroup'], TRK_STATUS_LABEL, TRK_STATUS_COLOR, list(TRK_STATUSES)))

    gap_fps = [x for x in m['fp'] if x['status'] == 'none']
    part_fps = [x for x in m['fp'] if x['status'] == 'part']
    plat_fps = [x for x in m['fp'] if x['status'] in ('none-platform', 'none-dissolved')]
    miss_trk = [x for x in m['trk'] if x['status'] == 'miss']
    gaps_html = (
        '<h3>未迁移·功能缺口（' + str(len(gap_fps)) + '）</h3><div class="scroll"><table><thead><tr><th>编号</th><th>功能点</th><th>目标端现状</th></tr></thead><tbody>' +
        ''.join(f'<tr><td class="mono small">{x["id"]}</td><td>{esc_h(x["title"])}</td><td class="small">{esc_h(x.get("targetEvidence") or x.get("note") or "—")}</td></tr>' for x in gap_fps) +
        '</tbody></table></div>' if gap_fps else '<h3>未迁移·功能缺口</h3><p class="small">无</p>') + (
        '<h3>部分迁移（' + str(len(part_fps)) + '，口径差异热点）</h3><div class="scroll"><table><thead><tr><th>编号</th><th>功能点</th><th>说明</th></tr></thead><tbody>' +
        ''.join(f'<tr><td class="mono small">{x["id"]}</td><td>{esc_h(x["title"])}</td><td class="small">{esc_h(x.get("note") or "")}</td></tr>' for x in part_fps) +
        '</tbody></table></div>' if part_fps else '<h3>部分迁移</h3><p class="small">无</p>') + (
        '<h3>平台特例 / 场景消解（' + str(len(plat_fps)) + '，分母保留）</h3><div class="scroll"><table><thead><tr><th>编号</th><th>功能点</th><th>归类</th></tr></thead><tbody>' +
        ''.join(f'<tr><td class="mono small">{x["id"]}</td><td>{esc_h(x["title"])}</td><td class="small">{FP_STATUS_LABEL[x["status"]]} · {esc_h(x.get("note") or "")}</td></tr>' for x in plat_fps) +
        '</tbody></table></div>' if plat_fps else '') + (
        '<h3>埋点缺失（' + str(len(miss_trk)) + '）</h3><div class="scroll"><table><thead><tr><th>编号</th><th>点位</th><th>说明</th></tr></thead><tbody>' +
        ''.join(f'<tr><td class="mono small">{x["id"]}</td><td>{esc_h(x["name"])}</td><td class="small">{esc_h(x.get("note") or "")}</td></tr>' for x in miss_trk) +
        '</tbody></table></div>' if miss_trk else '')

    low_fp = [x for x in m['fp'] if isinstance(x.get('confidence'), (int, float)) and x['confidence'] < min_conf]
    low_tc = [x for x in m['tc'] if isinstance(x.get('confidence'), (int, float)) and x['confidence'] < min_conf]
    low_trk = [x for x in m['trk'] if isinstance(x.get('confidence'), (int, float)) and x['confidence'] < min_conf]

    def _low_row(kind, x):
        name = x.get('title') or x.get('name') or ''
        return (f'<tr><td>{kind}</td><td class="mono small">{esc_h(x["id"])}</td>'
                f'<td>{esc_h(name)}</td><td>{x["confidence"]:.2f}</td>'
                f'<td class="small">{esc_h(x.get("confidenceBasis") or "")}</td></tr>')

    low_rows = ''.join(_low_row('FP', x) for x in low_fp) + \
        ''.join(_low_row('TC', x) for x in low_tc) + \
        ''.join(_low_row('TRK', x) for x in low_trk)
    if low_rows:
        gaps_html += (f'<h3>低置信度仲裁桶（{len(low_fp) + len(low_tc) + len(low_trk)} 条，&lt;{min_conf:g}，不删不漂白）</h3>'
                      '<div class="scroll"><table><thead><tr><th>类型</th><th>编号</th><th>名称</th>'
                      f'<th>置信度</th><th>依据 / 多轮投票</th></tr></thead><tbody>{low_rows}</tbody></table></div>'
                      '<p class="small" style="color:var(--mut)">单轮无对照 / 多轮判定分裂 / FP 映射分歧的条目保留在此，'
                      '供人工仲裁或追加采样轮收敛；不进入最终列表、不从分母静默消失。</p>')

    limits_items = [
        f'<li><b>分母口径</b>：P1 冻结基线（功能点 {len(m["fp"])} / 用例 {len(m["tc"])} / 埋点 {len(m["trk"])}），增补须标注来源（存量抽取+人工输入）。</li>',
        f'<li><b>判定层级</b>：语义级（代码存在+入口可达+可触发）——{"运行时回放" if meta.get("runtime") else "未执行运行时回放"}；双端回放验证可另行执行并以其结论为准。</li>',
        '<li><b>阈值联动</b>：关联功能点 ❌ → 用例必不一致；⚠️ → 仅已迁移子集可判一致；平台特例 → blocked 不计分母。</li>',
        '<li><b>埋点三维度</b>：调用发生 / 标识一致（eventId/SPM A.B+坑位）/ 参数一致（键集+取值来源）；跨引擎命名不可对齐项保持 miss 不漂白。</li>',
        f'<li><b>证据纪律</b>：full/part 条目缺目标端证据 {meta.get("evidenceMissing", 0)} 条（逐条披露，不缩分母）；TC 悬空引用 FP 已 fail-closed 拦截。</li>',
    ]
    if labeled:
        limits_items.append(
            f'<li><b>逐条置信度</b>：{labeled}/{total_rows} 条已标定（多轮对齐产物 multi_run_align.py）；低于阈值 {min_conf:g} 的'
            f'{len(low_fp) + len(low_tc) + len(low_trk)} 条在 §4 仲裁桶披露（单轮无对照/判定分裂/映射分歧），不静默删除；'
            '划分语义规范（FP/TC/TRK 粒度与计数单位）见 references/semantic-caliber.md。</li>')
    if cal_pairs:
        ks = [c['kappa'] for c in cal_pairs]
        ms = [c['matched'] for c in cal_pairs]
        limits_items.append(
            f'<li><b>跨轮校准</b>：{len(cal_pairs)} 对 κ∈[{min(ks):.2f},{max(ks):.2f}]（匹配 {ms} 条，标题模糊对齐=下界）；'
            '各对 full 率 95% CI、枚举层新增/消失与判定层翻转见 §1 与 confidence.calibration——'
            'κ/CI 与漂移分解随指标一起发布（deterministic-extraction L2/L3/R8）。</li>')
    mci = conf.get('metricCI')
    if mci:
        limits_items.append(
            f'<li><b>指标置信区间</b>：<b>6 对分子/分母</b>（覆盖率 strict/loose/exPlatform、行为等价、'
            f'埋点 strict/loose）95% CI 由多轮投票重抽（boot={mci["boot"]}，固定种子'
            f'{mci["seed"]}，可复现）锚定<b>实际观测分歧</b>得出；全一致/单轮条目无观测不确定性，其重抽恒定'
            '（CI 收敛观测值，不虚构区间）；无 votes 输入（单 run）不产出 CI。</li>')
    if lock.get('path') or rej or cw:
        lock_txt = ('分母/公式/证据锁 PASS' if lock.get('ok') is True else
                    '分母锁漂移（见 measurement.lock 校验）' if lock.get('ok') is False else
                    '未提供分母锁（单次测量，无跨轮冻结保证）')
        rej_txt = ('轮内复判 K=' + str((rej.get('protocol') or {}).get('passes'))
                   + '，κ=' + esc_h(str((rej.get('summary') or {}).get('kappaByKind')))
                   + '，unresolved=' + esc_h(str((rej.get('summary') or {}).get('unresolvedByKind'))))
        cw_txt = ('共同核心 coverage=' + esc_h(str(((cw.get('comparability') or {}).get('coverageLabel'))))
                  + '，as-measured Δ=' + esc_h(str(((cw.get('comparability') or {}).get('asMeasuredDelta'))))
                  + ' vs common-core Δ=' + esc_h(str(((cw.get('comparability') or {}).get('commonCoreDelta')))))
        limits_items.append(
            f'<li><b>测量契约</b>：公式版本 {esc_h(mv)}；{lock_txt}。'
            + (f'{rej_txt}（未收敛条目不缩分母、进仲裁桶）。' if rej else '')
            + (f'{cw_txt}；映射覆盖率低或未映射质量高时，common-core 只作参考，'
               '不得替代 as-measured 主口径。' if cw else '')
            + '执行器：measurement_lock.py / intra_round_rejudge.py / common_core_crosswalk.py / '
               'feature_identity.py / enumeration_gate.py。</li>')
    if meas.get('quality'):
        qr = meas.get('qualityReasons') or []
        enum_txt = ''
        if enum0.get('verdict'):
            enum_txt = (f'枚举收敛 {esc_h(enum0["verdict"])}'
                        + (f'（{esc_h("；".join(map(str, enum0.get("blockers") or [])))}）'
                           if enum0.get('blockers') else '') + '；')
        limits_items.append(
            f'<li><b>测量质量</b>：{esc_h(meas["quality"])}'
            + (f'（{"；".join(esc_h(x) for x in qr)}）' if qr else '')
            + f'。{enum_txt}'
            + '诊断值不得冒充验收通过；release 模式要求锁/复判/身份/映射/枚举全部通过。</li>')
    limits = '<ul class="small">' + ''.join(limits_items) + '</ul>'

    # 指标口径包络 + 可靠性验收（§2.5 口径包络 / §4.5 验收）
    env = m.get('metricEnvelope') or {}
    rel = env.get('reliability') or {}
    fce = env.get('featureCoverage') or {}
    bee = env.get('behaviorEquivalence') or {}
    tme = env.get('trackingAccuracy') or {}
    cal = fce.get('calibers') or {}

    def _cell(v, fmt='{:.1%}'):
        return '—' if v is None else fmt.format(v)

    env_html = ''
    if env:
        rel_badge = {'PASS': 'g', 'WARN': 'y', 'BLOCK': 'r'}.get(rel.get('verdict'), 'n')
        rel_rows = ''.join(
            f'<tr><td>{esc_h(c["name"])}</td><td class="mono">{esc_h(str(c["value"]))}</td>'
            f'<td class="mono">{esc_h(str(c["target"]))}</td>'
            f'<td>{"PASS" if c["ok"] else "WARN/BLOCK"}</td><td>{esc_h(c["detail"])}</td></tr>'
            for c in (rel.get('checks') or []))
        env_html = f'''
<section class="block" id="envelope">
<div class="block-h"><span class="num">2.5</span>指标口径包络与可靠性验收
<span class="tag">四口径 · 证据分层 · 组级矩阵 · 决策/排序稳定性</span></div>
<div class="block-body">
  <div class="sec" id="envelope-calibers"><h2>四口径包络（必须同向才可称「稳健」）</h2>
    <div class="kv"><span>覆盖率</span><b>strict {_cell(cal.get("strict"))} · loose {_cell(cal.get("loose"))} · exPlatform {_cell(cal.get("exPlatform"))} · weighted {_cell(cal.get("weighted"))}</b></div>
    <div class="kv"><span>行为等价（三层）</span><b>显式 {_cell(bee.get("verifiedEquivalence"))} · 推断 {_cell(bee.get("inferredEquivalence"))} · all {_cell(bee.get("all"))}</b> · autoDerivedShare {_cell(bee.get("autoDerivedShare"))} · 矛盾率 {_cell(bee.get("contradictionRate"))}</div>
    <div class="kv"><span>埋点</span><b>strict {_cell((tme.get("aggregate") or {}).get("point"))} · Wilson95 {esc_h(str((tme.get("aggregate") or {}).get("wilson95")))}</b> · 组数 {esc_h(str(tme.get("groupCount")))} · 稳定通过 {esc_h(str(tme.get("stableOk")))} / 稳定缺口 {esc_h(str(tme.get("stableMiss")))}</div>
    <div class="kv"><span>决策/排序稳定性</span><b>P(≥阈值)={esc_h(str((env.get("decisionStability") or {}).get("P_above_threshold")))} · Kendall τ={esc_h(str((env.get("rankStability") or {}).get("kendallTau")))}</b></div>
  </div>
  <div class="sec" id="reliability"><h2>可靠性/鲁棒性验收 <span class="badge {rel_badge}">{esc_h(rel.get("verdict") or "—")}</span>（mode={esc_h(rel.get("mode") or "block")}）</h2>
    <table><thead><tr><th>指标</th><th>实测</th><th>目标</th><th>裁决</th><th>说明</th></tr></thead><tbody>{rel_rows}</tbody></table>
    <div class="small" style="color:var(--mut)">{esc_h(rel.get("rule") or "")}</div>
  </div>
</div>
</section>
'''

    # ── 跨报告入口（右上角 xlinks）与阅读须知跨维度句：按意图路由 scope 渲染 ──
    # 单独功能评估（scope=functional/缺省）→ 入口隐藏；综合评估（scope=full）→ 默认
    # 四份报告出互链。满轮四份报告各自生成时点不同，按「生成时文件是否存在」渲染会让先
    # 出链，文件是否存在由认证门禁 eval_intent_router R5 在 verify 阶段核验，缺失即 BLOCKED。
    scope = str(meta.get('evaluationScope') or 'functional').lower()
    report_dir = os.path.dirname(os.path.abspath(str(meta.get('reportPath') or 'report-functional.html')))
    links_base = str(meta.get('linksBaseDir') or os.path.dirname(report_dir))
    links_cfg = meta.get('reportLinks') or {}

    def _cross_target(key, default_name):
        raw = links_cfg.get(key) or default_name
        raw = str(raw)
        return raw if os.path.isabs(raw) else os.path.abspath(os.path.join(links_base, raw))

    if scope == 'full':
        entries = []
        for key, default_name, label in (('ui', 'report-ui.html', '→ UI 还原度明细'),
                                          ('codeQuality', 'report-code-quality.html', '→ 代码质量与性能明细'),
                                          ('summary', 'report.html', '→ 迁移对齐汇总')):
            target = _cross_target(key, default_name)
            rel = os.path.relpath(target, report_dir)
            entries.append('<a href="%s">%s</a>' % (esc_h(rel), label))
        TOP_LINKS_HTML = ('<div class="xlinks" aria-label="其他报告"><div class="xlt">其他报告</div>'
                          + ''.join(entries) + '</div>')
        ui_target, sum_target = _cross_target('ui', 'report-ui.html'), _cross_target('summary', 'report.html')
        cq_target = _cross_target('codeQuality', 'report-code-quality.html')
        CROSS_HTML = ('综合评估（UI + 功能 + 代码质量）：UI 还原度详细报告见 <span class="mono">%s</span>，'
                      '代码质量与性能明细见 <span class="mono">%s</span>，'
                      '迁移对齐汇总看板见 <span class="mono">%s</span>。'
                      '入口见右上角「其他报告」。'
                      % (os.path.relpath(ui_target, report_dir),
                         os.path.relpath(cq_target, report_dir),
                         os.path.relpath(sum_target, report_dir)))
    else:
        TOP_LINKS_HTML = ''
        CROSS_HTML = ('本轮为功能还原度<b>单独评估</b>；UI 还原度维度未评估（N/A），'
                      '不生成 report-ui.html / report.html，不用 UI 分替代功能覆盖率。')

    html = (load_template()
            .replace('__RUN_ID__', esc_h(meta['runId']))
            .replace('__RUN_SUFFIX__', esc_h((' · ' + str(meta['runId'])) if meta.get('runId') else ''))
            .replace('__SRC_LABEL__', esc_h(meta.get('sourceLabel', 'source')))
            .replace('__TGT_LABEL__', esc_h(meta.get('targetLabel', 'target')))
            .replace('__EVAL_SCOPE__', esc_h({'ui': 'UI 还原度', 'functional': '功能还原度',
                                              'full': '综合评估（UI + 功能 + 代码质量 + 汇总）'}.get(
                                                  str(meta.get('evaluationScope') or '').lower(),
                                                  '未声明（须补 run.evaluationScope）')))
            .replace('__METHOD__', esc_h(meta.get('method', '语义级（代码存在+入口可达+可触发）')))
            .replace('__TOP_LINKS__', TOP_LINKS_HTML)
            .replace('__CROSS_LINKS__', CROSS_HTML)
            .replace('__BADGES__', ''.join(badges))
            .replace('__FPN__', str(len(m['fp']))).replace('__TCN__', str(len(m['tc'])))
            .replace('__TRKN__', str(len(m['trk'])))
            .replace('__PHASE__', phase_html)
            .replace('__METHOD_SEC__', method_sec)
            .replace('__KPI__', kpi)
            .replace('__DIST__', dist)
            .replace('__GAPS__', gaps_html)
            .replace('__LIMITS__', limits)
            .replace('__PASS__', str(eq['equivalent'])).replace('__FAIL__', str(eq['denominator'] - eq['equivalent']))
            .replace('__BLOCK__', str(eq['blocked'])).replace('__PEND__', str(eq['pendingJudgment']))
            .replace('__AUTO__', str(eq['autoDerived']))
            .replace('__METRICS__', _script_json({'featureCoverage': cov, 'behaviorEquivalence': eq,
                                                'trackingParity': trk, 'confidence': conf,
                                                'formulaVersion': mv, 'measurement': meas}))
            .replace('__FP_JSON__', _script_json(m['fp']))
            .replace('__TC_JSON__', _script_json(m['tc']))
            .replace('__TRK_JSON__', _script_json(m['trk']))
            .replace('__FP_LBL__', json.dumps(FP_STATUS_LABEL, ensure_ascii=False))
            .replace('__TC_LBL__', json.dumps(TC_RESULT_LABEL, ensure_ascii=False))
            .replace('__TRK_LBL__', json.dumps(TRK_STATUS_LABEL, ensure_ascii=False))
            .replace('__FP_CLR__', json.dumps(FP_STATUS_COLOR))
            .replace('__TC_CLR__', json.dumps(TC_RESULT_COLOR))
            .replace('__TRK_CLR__', json.dumps(TRK_STATUS_COLOR))
            .replace('__ENVIRONMENT__', env_html))
    return html


def esc_h(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


# ---------------------------------------------------------------- 主流程

def run_extraction_gate(mc, me, fp_path, tc_path, trk_path, func_dir, code_graph):
    """在 P3 内机械执行 eval_extraction_gate check（C1-C17）。

    每一次功能评估都跑：结构/枚举/唯一/外键/周延/证据/去重/冻结计数
    + 测量锁/身份/枚举/复判/构造/图谱/台账。严格模式下失败即停；
    diagnostic 模式只披露（诊断值不得冒充验收）。
    """
    if GATE is None:
        return {'ok': None, 'reason': 'eval_extraction_gate.py 不可用（无法机械门禁）',
                'failures': [], 'warnings': []}
    import argparse
    import contextlib
    import io
    cg_src = cg_tgt = None
    if code_graph:
        for side in ('source', 'target'):
            p = os.path.join(func_dir, f'code-graph-{side}.json')
            if os.path.exists(p):
                if side == 'source':
                    cg_src = p
                else:
                    cg_tgt = p
    out = os.path.join(func_dir, 'extraction-gate.json')
    rej_dir = mc.get('rejudgeDir')
    rej_rep = mc.get('rejudgeReport') or (
        os.path.join(rej_dir, 'report.json') if rej_dir else None)
    ns = argparse.Namespace(
        fp=fp_path, tc=tc_path, trk=trk_path,
        expected_fp=mc.get('expectedFp'), expected_tc=mc.get('expectedTc'),
        expected_trk=mc.get('expectedTrk'),
        lock=mc.get('lock'),
        formula_version=mc.get('formulaVersion') or FORMULA_VERSION,
        config=mc.get('config') or me.get('_configPath'),
        evidence_snapshot=mc.get('evidenceSnapshot'),
        allow_content_drift=False,
        feature_contract=mc.get('featureContract'),
        enumeration_report=mc.get('enumeration'),
        rejudge_report=rej_rep,
        require_construct=bool(mc.get('requireConstruct')),
        code_graph_source=cg_src, code_graph_target=cg_tgt,
        metric_ledger=mc.get('metricLedger'),
        out=out,
    )
    buf = io.StringIO()
    err = None
    with contextlib.redirect_stderr(buf):
        try:
            GATE.cmd_check(ns)
            code = 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 2
        except Exception as e:                     # 门禁自身异常也必须 fail-closed
            code = 2
            err = f'{type(e).__name__}: {e}'
    rep = {}
    if os.path.exists(out):
        try:
            rep = json.load(open(out, encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            rep = {}
    failures = rep.get('failures') or []
    if err:
        failures = failures + [f'门禁执行异常: {err}']
    return {'ok': (code == 0), 'exitCode': code, 'report': out,
            'counts': rep.get('counts'),
            'failures': failures,
            'warnings': rep.get('warnings') or [],
            'log': buf.getvalue()[-2000:]}


def run_eval(cfg_block, out_root, run_id, cli_overrides):
    me = {**(cfg_block or {}), **cli_overrides}
    mc = dict(me.get('measurement') or {})
    if me.get('minConfidence') is None and mc.get('minConfidence') is not None:
        me['minConfidence'] = mc['minConfidence']
    formula_version = mc.get('formulaVersion') or FORMULA_VERSION

    # 轮内复判产物目录可直接作为 P3 输入（final 列表；unresolved 另列披露，不缩分母）
    rej_dir = mc.get('rejudgeDir')
    if rej_dir:
        for kind in ('fp', 'tc', 'trk'):
            p = os.path.join(rej_dir, f'{kind}.final.jsonl')
            if os.path.exists(p) and not me.get(kind):
                me[kind] = p

    fp_path, tc_path, trk_path = me.get('fp'), me.get('tc'), me.get('trk')
    fp = validate_fp(load_jsonl(fp_path, 'FP 功能点清单'))
    tc = validate_tc(load_jsonl(tc_path, 'TC 用例库'), {x['id'] for x in fp})

    # ── 严格默认前置：默认 acceptance；diagnostic 必须显式声明 ──────────────
    mode = str(mc.get('mode') or DEFAULT_MODE).lower()
    if mode not in ('diagnostic',) + STRICT_MODES:
        die(f'measurement.mode 非法: {mode!r}（允许 diagnostic/release/acceptance）')
    strict = mode in STRICT_MODES
    empty_reason = mc.get('emptyTrackingReason')
    declared_zero = type(mc.get('expectedTrk')) is int and mc['expectedTrk'] == 0
    if 'emptyTrackingReason' in mc and (strict or empty_reason is None or not declared_zero):
        die('emptyTrackingReason 仅用于 mode=diagnostic 且 expectedTrk=0 的零埋点诊断')
    trk = validate_trk(load_tracking(trk_path, empty_reason))
    if declared_zero and trk:
        die('expectedTrk=0 与非空 TRK 清单冲突')
    multi_run = multi_run_contract(mc, fp, tc, trk)
    strict_gaps = []
    if _flag(mc, 'requireLock', True) and not mc.get('lock'):
        strict_gaps.append('measurement.lock（分母/公式/证据锁）')
    rej_dir0 = mc.get('rejudgeDir')
    rej_rep0 = mc.get('rejudgeReport') or (
        os.path.join(rej_dir0, 'report.json') if rej_dir0 else None)
    if _flag(mc, 'requireRejudge', True) and not rej_rep0:
        strict_gaps.append('rejudgeReport/rejudgeDir（轮内复判 K≥3）')
    if _flag(mc, 'requireIdentity', True) and not mc.get('featureContract'):
        strict_gaps.append('featureContract（featureKey 身份契约）')
    if _flag(mc, 'requireEnumeration', True) and not mc.get('enumeration'):
        strict_gaps.append('enumeration（枚举收敛报告）')
    if _require_crosswalk(mc) and not mc.get('crosswalk'):
        strict_gaps.append('crosswalk（共同核心映射）')
    if _flag(mc, 'requireMultiRun', True) and not multi_run['ok']:
        strict_gaps.append(
            'multiRun（跨轮 ≥%d 轮独立采样 + 逐条置信度）' % multi_run['minRounds'])
    if _flag(mc, 'requireCodeGraph', True):
        cfg_path0 = me.get('_configPath')
        has_ends = False
        if cfg_path0 and os.path.exists(cfg_path0):
            try:
                _full = json.load(open(cfg_path0, encoding='utf-8'))
                _ends = _full.get('ends') or {}
                has_ends = bool((_ends.get('source') or {}).get('project')
                                and (_ends.get('target') or {}).get('project'))
            except (OSError, json.JSONDecodeError):
                has_ends = False
        if not has_ends:
            strict_gaps.append('ends.source/target.project（代码图谱契约）')
    if strict and strict_gaps:
        die('严格模式（mode=%s）要求测量契约齐全，当前缺失：%s。'
            '如需诊断请显式设置 measurement.mode=diagnostic（诊断值不得冒充验收）'
            % (mode, '；'.join(strict_gaps)))

    # 测量契约：分母/公式/身份/证据/运行五把锁（references/measurement-contract.md）
    measurement = {
        'contractVersion': CONTRACT_VERSION,
        'formulaVersion': formula_version,
        'lock': {'path': None, 'ok': None,
                 'note': '未提供 measurement.lock.json：分母/公式未锁定，结果只作单次测量'},
        'rejudge': None,
        'crosswalk': None,
        'multiRun': multi_run,
        'sampling': None,
        'extractionGate': None,
    }
    soft_issues = []          # 诊断模式下本应 fail-closed 的前置问题（进 qualityReasons）
    if not trk:
        measurement['emptyTrackingReason'] = empty_reason
        soft_issues.append('埋点准确率 N/A，范围内未识别到点位：' + empty_reason)
    lock_path = mc.get('lock')
    if lock_path:
        if ML is None:
            die('measurement.lock 需要同目录 measurement_lock.py')
        if not os.path.exists(lock_path):
            die(f'测量锁不存在: {lock_path}')
        lock = json.load(open(lock_path, encoding='utf-8'))
        locked_reason = ((lock.get('inputs') or {}).get('trk') or {}).get('emptyTrackingReason')
        if locked_reason != empty_reason:
            die('零埋点声明与测量锁不一致，须核对原始清单和检索范围')
        lv = ML.verify_lock(lock, fp_path, tc_path, trk_path,
                            config=mc.get('config') or me.get('_configPath'),
                            evidence_snapshot=mc.get('evidenceSnapshot'),
                            feature_contract=mc.get('featureContract'))
        if lock.get('formulaVersion') != formula_version:
            lv['ok'] = False
            lv['drifts'].append({'check': 'FORMULA_VERSION',
                                 'expected': formula_version,
                                 'actual': lock.get('formulaVersion')})
        measurement['lock'] = {'path': lock_path, **lv}
        if not lv['ok']:
            msg = ('测量锁不一致：' + '; '.join(
                f"{d.get('check')}/{d.get('kind', '')}/{d.get('field', '')} "
                f"{d.get('expected')}→{d.get('actual')}" for d in lv['drifts'][:5]))
            if _flag(mc, 'requireLock', True):
                die(msg + '（分母/公式/证据漂移必须重新 freeze 并留台账，不得静默继续）')
            soft_issues.append('测量锁不一致：' + msg)
            log('WARN ' + msg + '（requireLock=false，报告披露）')

    rej_report_path = mc.get('rejudgeReport') or (
        os.path.join(rej_dir, 'report.json') if rej_dir else None)
    if rej_report_path:
        require_rej = mc.get('requireRejudge', True)

        def rej_fail(msg):
            if require_rej and strict:
                die(msg)
            soft_issues.append(msg)
            log('WARN ' + msg + '（diagnostic 披露）')

        if not os.path.exists(rej_report_path):
            rej_fail(f'轮内复判报告不存在: {rej_report_path}')
        else:
            rep = json.load(open(rej_report_path, encoding='utf-8'))
            sc = rep.get('selfCheck') or {}
            buckets = rep.get('buckets') or {}
            summary = rep.get('summary') or {}
            measurement['rejudge'] = {
                'path': rej_report_path,
                'protocol': rep.get('protocol'),
                'summary': summary,
                'kinds': rep.get('kinds'),
                'independence': rep.get('independence'),
                'judgeMeta': rep.get('judgeMeta'),
                'audit': rep.get('audit'),
                'buckets': buckets,
                'lockCheck': (rep.get('lock') or {}).get('ok'),
                'selfCheckOk': sc.get('ok'),
                'quality': sc.get('quality'),
                'digest': sc.get('digest'),
            }
            if require_rej:
                if int((rep.get('protocol') or {}).get('passes', 0)) < 3:
                    rej_fail('轮内复判 pass 数 <3（单/双 pass 不构成轮内自证）')
                if not sc.get('ok'):
                    rej_fail('轮内复判结构自检未通过（见 rejudge/report.json selfCheck）')
                if measurement['lock'].get('ok') is not None and measurement['rejudge']['lockCheck'] is False:
                    rej_fail('轮内复判的分母锁校验未通过（复判不得重掷分母）')
                for kind, rows in (('fp', fp), ('tc', tc), ('trk', trk)):
                    b = buckets.get(kind) or {}
                    if b.get('final') is not None and int(b['final']) != len(rows):
                        rej_fail(f'{kind.upper()} P3 输入 {len(rows)} ≠ 复判 final {b["final"]}'
                                 '（P3 应消费 final 列表；unresolved 另列披露）')

    cw_cfg = mc.get('crosswalk')
    if cw_cfg:
        cw = None
        if isinstance(cw_cfg, str):
            if not os.path.exists(cw_cfg):
                msg = f'共同核心映射文件不存在: {cw_cfg}'
                if _require_crosswalk(mc) and strict:
                    die(msg)
                soft_issues.append(msg)
                log('WARN ' + msg + '（diagnostic 披露）')
            else:
                cw = json.load(open(cw_cfg, encoding='utf-8'))
        elif isinstance(cw_cfg, dict) and cw_cfg.get('old') and cw_cfg.get('new'):
            try:
                import common_core_crosswalk as CC
            except ImportError as e:
                die(f'crosswalk 依赖同目录 common_core_crosswalk.py: {e}')
            cw = CC.crosswalk(
                ML.load_jsonl(cw_cfg['old'], '旧轮'), ML.load_jsonl(cw_cfg['new'], '新轮'),
                kind=cw_cfg.get('kind', 'fp'), symbols=CC.load_symbols(cw_cfg.get('symbols')),
                weight_mode=cw_cfg.get('weightMode', 'loose'),
                exclude_platform=bool(cw_cfg.get('excludePlatform', False)),
                min_title=float(cw_cfg.get('minTitle', 0.9)),
                threshold=float(cw_cfg.get('threshold', 0.8)))
        else:
            die('measurement.crosswalk 须为 JSON 文件路径或 {old,new,kind,…} 配置')
        if cw:
            cc = cw.get('commonCore') or {}
            measurement['crosswalk'] = {
                'kind': cw.get('kind'),
                'coverage': (cw.get('mapping') or {}).get('coverage'),
                'commonCore': {k: v for k, v in cc.items() if k != 'components'},
                'comparability': cw.get('comparability'),
                'selfCheckOk': (cw.get('selfCheck') or {}).get('ok'),
            }
            if _require_crosswalk(mc) and not measurement['crosswalk']['selfCheckOk']:
                msg = '共同核心映射自检未通过（权重/桶不守恒）'
                if strict:
                    die(msg)
                soft_issues.append(msg)
                log('WARN ' + msg + '（diagnostic 披露）')

    # 功能身份：分母是不是同一批功能（featureKey / feature-contract）
    identity = None
    if FI is not None:
        inputs_rows = {'fp': fp, 'tc': tc, 'trk': trk}
        identity = {
            'featureKeyVersion': FI.FEATURE_KEY_VERSION,
            'kinds': {k: FI.summarize_rows(k, rows) for k, rows in inputs_rows.items()},
            'contract': None,
            'ok': True,
            'drifts': [],
        }
        dups = {k: v.get('duplicateFeatureKeys')
                for k, v in identity['kinds'].items() if v.get('duplicateFeatureKeys')}
        if dups:
            identity['ok'] = False
            identity['drifts'].append({'check': 'DUPLICATE_FEATUREKEY', 'kinds': dups})
        uncovered = {k: (v.get('featureKeyCoverage')
                         if v.get('featureKeyCoverage') is not None else v.get('coverage'))
                     for k, v in identity['kinds'].items()
                     if (v.get('featureKeyCoverage')
                         if v.get('featureKeyCoverage') is not None
                         else v.get('coverage')) != 1.0}
        if uncovered:
            identity['ok'] = False
            identity['drifts'].append({'check': 'FEATUREKEY_COVERAGE',
                                       'kinds': uncovered,
                                       'detail': '存在无 featureKey 的输入行：分母身份不可证明'})
        fc_path = mc.get('featureContract')
        if fc_path:
            if not os.path.exists(fc_path):
                if mc.get('requireIdentity', False):
                    die(f'功能身份契约不存在: {fc_path}')
                log(f'WARN 功能身份契约不存在（忽略）: {fc_path}')
            else:
                try:
                    contract_rows = FI.load_rows(fc_path, 'feature-contract')
                except SystemExit:
                    raise
                ver = FI.verify_contract(contract_rows, inputs_rows)
                identity['contract'] = {
                    'path': fc_path,
                    'sha256': ML.sha256_file(fc_path) if ML else None,
                    'ok': ver['ok'], 'drifts': ver['drifts'],
                    'summary': ver['summary'],
                }
                if not ver['ok']:
                    identity['ok'] = False
                    identity['drifts'].extend(ver['drifts'])
                    msg = ('功能身份契约不一致：' + '; '.join(
                        str(d.get('check')) for d in ver['drifts'][:5]))
                    if mc.get('requireIdentity', False):
                        die(msg + '（同 ID 换内容或 featureKey 集合漂移，不得继续当作同一分母）')
                    log('WARN ' + msg + '（requireIdentity=false，报告披露）')
        measurement['identity'] = identity

    min_conf = float(me.get('minConfidence', 0.85))
    if not (0.0 < min_conf <= 1.0):
        die(f'minConfidence 非法（0-1）: {min_conf!r}')
    m = compute(fp, tc, trk, min_conf, boot=int(me.get('metricBoot', 2000)))
    m['formulaVersion'] = formula_version

    # 6 对分子/分母 CI 完整性（严格模式必须齐全，否则指标不可验证）
    ci_ok, ci_missing = _metric_ci_complete((m.get('confidence') or {}).get('metricCI'))
    sampling = {
        'unit': 'FP/TC/TRK 条目（触发条件×可观察结果 / 用例 / 埋点计数单位）',
        'crossRounds': multi_run.get('rounds'),
        'minRounds': multi_run.get('minRounds'),
        'intraRoundPasses': ((measurement.get('rejudge') or {}).get('protocol') or {}
                             ).get('passes'),
        'confidenceThreshold': min_conf,
        'metricPairs': list(METRIC_PAIRS),
        'metricCIComplete': ci_ok,
        'metricCIMissing': ci_missing,
        'rule': ('跨轮 ≥minRounds 轮独立采样 → 逐条置信度 ≥阈值 → '
                 '6 对指标 point+ci95；轮内 K≥3 盲复判；跨轮禁止交换判断'),
    }
    m['sampling'] = sampling
    measurement['sampling'] = sampling

    # 指标台账：固化「计算同一指标时采样到的统计列表」，供独立复算逐位核对
    ledger = build_metric_ledger(fp, tc, trk, empty_tracking_reason=empty_reason)
    ledger_path = os.path.join(out_root, 'functional', 'metric-ledger.json')
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    json.dump(ledger, open(ledger_path, 'w'), ensure_ascii=False, indent=1)
    if measurement.get('metricLedger'):
        would = measurement['metricLedger']
        if would.get('ledgerDigest') and would['ledgerDigest'] != ledger['ledgerDigest']:
            msg = ('指标台账与已预注册台账不一致（统计列表或状态漂移）: '
                   f"{would['ledgerDigest'][:16]}… ≠ {ledger['ledgerDigest'][:16]}…")
            if mc.get('requireMetricLedger', False):
                die(msg)
            log('WARN ' + msg)
    measurement['metricLedger'] = {
        # 相对路径：绝对输出目录不得进入可复现摘要
        'path': os.path.relpath(ledger_path, out_root).replace(os.sep, '/'),
        'ledgerDigest': ledger['ledgerDigest'],
        'kinds': {k: {'count': v['count'],
                      'idSetSha256': v['idSetSha256'],
                      'featureKeySetSha256': v['featureKeySetSha256']}
                  for k, v in ledger['kinds'].items()},
        'metrics': {k: {'value': v['value'],
                        'denominatorCount': v['denominatorCount'],
                        'denominatorIdsSha256': v['denominatorIdsSha256'],
                        'numeratorIdsSha256': v['numeratorIdsSha256']}
                    for k, v in ledger['metrics'].items()},
    }

    # 代码图谱契约：固化「同一棵源码树 + 同一套分析逻辑」，否则指标不可比
    code_graph = resolve_code_graph(me)
    if _flag(mc, 'requireCodeGraph', True) and not code_graph:
        msg = '代码图谱契约不可用（缺少 ends.source/target.project 或图谱库）'
        if strict:
            die(msg + '（measurement.requireCodeGraph=true）')
        log('WARN ' + msg)
    if code_graph:
        measurement['codeGraph'] = {
            'ok': code_graph.get('ok'),
            'source': ({'available': True,
                        'graphSchemaVersion':
                            code_graph['source'].get('graphSchemaVersion'),
                        'contractDigest': code_graph['source'].get('contractDigest'),
                        'analyzerProfileSha256':
                            code_graph['source'].get('analyzerProfileSha256'),
                        'graphToolVersion':
                            (code_graph['source'].get('analyzerProfile') or {})
                            .get('graphToolVersion'),
                        'graphExtractionVersion':
                            (code_graph['source'].get('analyzerProfile') or {})
                            .get('graphExtractionVersion'),
                        'snapshotDigest': (code_graph['source'].get('snapshot') or {})
                                          .get('snapshotDigest'),
                        'treeHash': (code_graph['source'].get('source') or {})
                                    .get('treeHash'),
                        'consistent': (code_graph['source'].get('consistency') or {})
                                      .get('ok')}
                       if code_graph['source'].get('available') else
                       {'available': False,
                        'reason': code_graph['source'].get('reason')}),
            'target': ({'available': True,
                        'graphSchemaVersion':
                            code_graph['target'].get('graphSchemaVersion'),
                        'contractDigest': code_graph['target'].get('contractDigest'),
                        'analyzerProfileSha256':
                            code_graph['target'].get('analyzerProfileSha256'),
                        'graphToolVersion':
                            (code_graph['target'].get('analyzerProfile') or {})
                            .get('graphToolVersion'),
                        'graphExtractionVersion':
                            (code_graph['target'].get('analyzerProfile') or {})
                            .get('graphExtractionVersion'),
                        'snapshotDigest': (code_graph['target'].get('snapshot') or {})
                                          .get('snapshotDigest'),
                        'treeHash': (code_graph['target'].get('source') or {})
                                    .get('treeHash'),
                        'consistent': (code_graph['target'].get('consistency') or {})
                                      .get('ok')}
                       if code_graph['target'].get('available') else
                       {'available': False,
                        'reason': code_graph['target'].get('reason')}),
        }
        if _flag(mc, 'requireCodeGraph', True) and code_graph:
            if code_graph.get('ok') is not True:
                msg = '代码图谱契约未通过：图谱与源码树不一致，指标不可比'
                if strict:
                    die(msg + '（measurement.requireCodeGraph=true）')
                log('WARN ' + msg + '（diagnostic 模式披露后继续）')
        if mc.get('graphContract') and code_graph.get('ok'):
            want = json.load(open(mc['graphContract'], encoding='utf-8')) \
                if isinstance(mc['graphContract'], str) else mc['graphContract']
            for side in ('source', 'target'):
                got = code_graph.get(side) or {}
                w = want.get(side) or {}
                if (w.get('contractDigest') and got.get('contractDigest')
                        and w['contractDigest'] != got['contractDigest']):
                    msg = (f'{side} 代码图谱契约与预注册不一致'
                           f"（{w['contractDigest'][:16]}… ≠ "
                           f"{got['contractDigest'][:16]}…）")
                    if mc.get('requireGraphContract', False):
                        die(msg)
                    log('WARN ' + msg)
        for side in ('source', 'target'):
            v = code_graph.get(side) or {}
            if v.get('available'):
                path = os.path.join(out_root, 'functional', f'code-graph-{side}.json')
                json.dump({k: val for k, val in v.items()
                           if k not in ('available', 'summary')},
                          open(path, 'w', encoding='utf-8'),
                          ensure_ascii=False, indent=1)
                measurement['codeGraph'][side]['path'] = \
                    os.path.relpath(path, out_root).replace(os.sep, '/')

    # 每次功能评估都机械执行抽取/测量门禁（C1-C17）；严格模式失败即停，
    # diagnostic 只披露（诊断值不得冒充验收）。
    gate_dir = os.path.join(out_root, 'functional')
    os.makedirs(gate_dir, exist_ok=True)
    gate = run_extraction_gate(mc, me, fp_path, tc_path, trk_path, gate_dir, code_graph)
    # 报告中只留相对路径/摘要，绝对路径与执行日志不进入可复现摘要
    if gate.get('report'):
        gate['report'] = os.path.relpath(gate['report'], out_root).replace(os.sep, '/')
    gate.pop('log', None)
    measurement['extractionGate'] = gate
    if gate.get('ok') is False:
        msg = ('抽取/测量门禁失败（C1-C17）：'
               + '；'.join(str(x) for x in (gate.get('failures') or [])[:5]))
        if strict:
            die(msg + '（mode=%s；修复后重跑，不得发布不可比指标）' % mode)
        log('WARN ' + msg + '（diagnostic 模式披露后继续）')

    eqm = m['behaviorEquivalence']
    derived = m['tc']
    passn = sum(1 for t in derived if t.get('result') == 'pass')
    explicit_pass = sum(1 for t in derived
                        if t.get('result') == 'pass' and not t.get('autoDerived'))
    auto_pass = passn - explicit_pass
    done = eqm.get('denominator') or 0
    construct = {
        'gating': 'explicit-first（TC.result 显式优先；null → 关联 FP 状态 gating）',
        'partWeight': 0.5,
        'autoDerivedShare': round(eqm.get('autoDerived', 0) / done, 5) if done else None,
        'autoDerivedShareOfAll': (round(eqm.get('autoDerived', 0) / len(derived), 5)
                                  if derived else None),
        'explicitPass': explicit_pass,
        'autoDerivedPass': auto_pass,
        'explicitPassShare': round(explicit_pass / passn, 5) if passn else None,
        'note': ('行为等价率的分母/分子由 FP gating 生成的比例必须披露；'
                 'autoDerivedShare 高时只能称「推断等价率」，不能称「行为验证通过率」'),
    }
    if ML is not None:
        construct['gatingPolicySha256'] = ML.sha256_obj({
            'gating': construct['gating'], 'weights': ML.WEIGHTS, 'enums': ML.ENUMS})
    measurement['construct'] = construct

    # 测量质量：lock/复判/身份/枚举/多轮/门禁任一未齐 → 只能诊断，不能冒充验收
    mode = str(mc.get('mode') or DEFAULT_MODE).lower()
    quality_reasons = []
    quality_reasons.extend(soft_issues)
    if not eqm['denominator']:
        quality_reasons.append('没有完成用例，行为等价率为 N/A')
    enum_report = None
    enum_path = mc.get('enumeration')
    if enum_path:
        if not os.path.exists(enum_path):
            quality_reasons.append(f'枚举收敛报告不存在: {enum_path}')
        else:
            enum_report = json.load(open(enum_path, encoding='utf-8'))
            verdict = enum_report.get('verdict')
            measurement['enumeration'] = {
                'path': enum_path,
                'verdict': verdict,
                'metrics': enum_report.get('metrics'),
                'blockers': enum_report.get('blockers') or [],
            }
            if verdict != 'PASS':
                quality_reasons.append(
                    f'枚举未收敛（{verdict}）：分母只能作诊断值，须先裁决再冻结')
    elif _flag(mc, 'requireEnumeration', True) or mode in STRICT_MODES:
        quality_reasons.append(
            '缺少枚举收敛报告' + ('（严格模式 fail-closed）'
                                if mode in STRICT_MODES else ''))
    if measurement['lock'].get('ok') is not True:
        quality_reasons.append('测量锁未通过或未提供')
    if not measurement.get('rejudge'):
        quality_reasons.append('缺少轮内复判（单轮判定无自证）')
    elif not measurement['rejudge'].get('selfCheckOk'):
        quality_reasons.append('轮内复判自检未通过')
    if _require_crosswalk(mc) and not measurement.get('crosswalk'):
        quality_reasons.append('缺少共同核心映射（crosswalk 未提供）')
    if measurement.get('crosswalk') and not measurement['crosswalk'].get('selfCheckOk'):
        quality_reasons.append('共同核心映射自检未通过')
    if _flag(mc, 'requireIdentity', True):
        if identity is None:
            quality_reasons.append('缺少功能身份执行器（无法冻结 featureKey）')
        elif not identity.get('contract'):
            quality_reasons.append('缺少冻结功能身份契约（featureContract 未提供）')
    if identity is not None and not identity.get('ok'):
        quality_reasons.append('功能身份契约未通过')
    if _flag(mc, 'requireMultiRun', True) and not multi_run.get('ok'):
        quality_reasons.append(
            '缺少跨轮多轮采样（≥%d 轮独立采样 + 逐条置信度）：%s'
            % (multi_run.get('minRounds'), '；'.join(multi_run.get('issues') or [])))
    if _flag(mc, 'requireMultiRun', True) and not ci_ok:
        quality_reasons.append(
            '6 对指标 CI 不完整（缺：%s）：指标不可验证' % ', '.join(ci_missing))
    if gate.get('ok') is not True:
        quality_reasons.append('抽取/测量门禁未通过（C1-C17）')
    if _flag(mc, 'requireCodeGraph', True) and (
            not measurement.get('codeGraph')
            or measurement['codeGraph'].get('ok') is not True):
        quality_reasons.append('代码图谱契约未通过或不可用（指标不可比）')
    quality_reasons = list(dict.fromkeys(quality_reasons))
    measurement['quality'] = 'acceptance' if not quality_reasons else 'diagnostic'
    measurement['qualityReasons'] = quality_reasons
    if mode in STRICT_MODES and quality_reasons:
        die('严格模式（mode=%s）要求 lock/复判/身份/枚举/多轮/门禁全部通过：%s'
            % (mode, '；'.join(quality_reasons)))

    acceptance_cfg = me.get('acceptance') or {}
    envelope = metric_envelope(fp, m['tc'], trk,
                               boot_state=(m.get('confidence') or {}).get('metricCI'),
                               acceptance=acceptance_cfg)
    envelope['reliability'] = reliability_check(envelope, measurement, acceptance_cfg)
    m['metricEnvelope'] = envelope
    m['acceptance'] = {'mode': envelope['reliability'].get('mode'),
                       'verdict': envelope['reliability'].get('verdict'),
                       'thresholds': acceptance_cfg}
    if (envelope['reliability'].get('verdict') == 'BLOCK' and mode in ('block', 'release', 'acceptance')):
        die('可靠性验收未通过：' + '；'.join(
            f"{c['name']}={c['value']} (目标 {c['target']})"
            for c in envelope['reliability']['checks'] if not c['ok']))

    m['measurement'] = measurement

    # 跨轮校准（可选，deterministic-extraction L2/L3/R8）：κ/CI 与枚举/判定层分解随指标发布
    # 支持 {"a","b"} 单对（向后兼容）或 {"pairs": [[a,b[,label]], …]} 多对（链式漂移呈现）
    cal_cfg = me.get('calibration')
    if cal_cfg:
        try:
            import confidence as _CONF
            import cross_run_diff as _XRD
        except ImportError as e:
            die(f'calibration 依赖同目录 confidence.py / cross_run_diff.py: {e}')
        pairs = cal_cfg.get('pairs')
        if pairs:
            norm_pairs = []
            for p in pairs:
                if isinstance(p, (list, tuple)) and len(p) >= 2 and p[0] and p[1]:
                    label = p[2] if len(p) > 2 and p[2] else None
                    norm_pairs.append((p[0], p[1], label))
                else:
                    die(f'calibration.pairs 条目非法（须 [a, b(, label)]）: {p!r}')
            if not norm_pairs:
                die('calibration.pairs 为空')
        elif cal_cfg.get('a') and cal_cfg.get('b'):
            norm_pairs = [(cal_cfg['a'], cal_cfg['b'], None)]
        else:
            die('calibration 需要 a 与 b，或 pairs=[[a,b(,label)],…]（跨轮校准输入）')
        status = cal_cfg.get('status', 'full')
        boot = int(cal_cfg.get('boot', 2000))
        cal_reports = []
        for i, (pa, pb, label) in enumerate(norm_pairs, 1):
            A, B = _CONF.load(pa), _CONF.load(pb)
            r = _CONF.report(A, B, status, boot)
            matched, added, removed, flips = _XRD.diff(A, B)
            cal_reports.append({
                'label': label or f'pair{i}', 'a': pa, 'b': pb,
                'matched': len(matched), 'added': len(added), 'removed': len(removed),
                'statusFlips': len(flips), 'po': r['po'], 'pe': r['pe'], 'kappa': r['kappa'],
                'statusRate': {status: {'point': r['point'], 'ci95': list(r['ci'])}},
                'keep': {s: f'{c}/{t}' for s, (c, t) in r['keep'].items()},
                'note': '跨轮校准（标题模糊对齐=下界；κ/CI 与枚举/判定层分解随报告发布，'
                        'deterministic-extraction L2/L3/R8）',
            })
            log(f'跨轮校准[{label or f"pair{i}"}]: κ={r["kappa"]:.3f} 匹配={len(matched)} '
                f'新增/消失={len(added)}/{len(removed)} 翻转={len(flips)}')
        if len(cal_reports) == 1 and not pairs:
            m['confidence']['calibration'] = cal_reports[0]      # 单对：保持既有结构
        else:
            m['confidence']['calibration'] = {
                'pairs': cal_reports,
                'kappaRange': [min(c['kappa'] for c in cal_reports),
                               max(c['kappa'] for c in cal_reports)],
                'note': cal_reports[0]['note'],
            }
    evidence_missing = sum(
        1 for x in fp if x['status'] in ('full', 'part') and not x.get('targetEvidence'))
    meta = {
        'runId': run_id,
        'sourceLabel': (me.get('scope') or {}).get('sourceLabel', 'source 工程'),
        'targetLabel': (me.get('scope') or {}).get('targetLabel', 'target 工程'),
        'method': (me.get('phaseEvidence') or {}).get(
            'method', '语义级（代码存在+入口可达+可触发）'),
        'phaseEvidence': me.get('phaseEvidence') or {},
        'runtime': (me.get('phaseEvidence') or {}).get('method', '').find('运行时') >= 0,
        'evidenceMissing': evidence_missing,
        'minConfidence': min_conf,
        'evaluationScope': me.get('_evaluationScope'),
        'reportLinks': me.get('_reportLinks') or {},
        # 互链解析基址 = 报告实际落盘目录（reportPath 的 dirname）。
        # 嵌套轮经 --report-out 把报告落输出根时，兄弟报告（report-ui.html/report.html）
        # 与其同层；standalone 轮 report 为相对名时 dirname(join(out_root, name)) == out_root，
        # 以报告所在目录为基准解析关联报告。
        'linksBaseDir': str(os.path.dirname(
            os.path.join(out_root, str(me.get('report') or 'report-functional.html')))),
        'reportPath': os.path.join(out_root, str(me.get('report') or 'report-functional.html')),
    }

    func_dir = os.path.join(out_root, 'functional')
    os.makedirs(func_dir, exist_ok=True)
    data_out = {k: v for k, v in m.items() if k not in ('fp', 'tc', 'trk')}
    data_out['evidenceMissing'] = evidence_missing
    data_path = os.path.join(func_dir, 'migration-eval.json')
    json.dump(data_out, open(data_path, 'w'), ensure_ascii=False, indent=1)
    env_path = os.path.join(func_dir, 'metric-envelope.json')
    json.dump(m.get('metricEnvelope') or {}, open(env_path, 'w'),
              ensure_ascii=False, indent=1)

    # 运行清单：输入/配置/脚本/种子/输出摘要（无墙钟时间，保证同输入同 manifestDigest）
    manifest = None
    if ML is not None:
        inputs = {}
        for kind, path in (('fp', fp_path), ('tc', tc_path), ('trk', trk_path)):
            if path:
                inputs[kind] = ML.summarize_input(path, kind, empty_tracking=not trk and kind == 'trk')
        if code_graph:
            for side in ('source', 'target'):
                v = code_graph.get(side) or {}
                if v.get('available'):
                    inputs[f'{side}TreeHash'] = (v.get('source') or {}).get('treeHash')
        manifest = {
            'contractVersion': CONTRACT_VERSION,
            'formulaVersion': formula_version,
            'runId': run_id,
            'inputs': inputs,
            'config': ({'path': me.get('_configPath'),
                        'sha256': ML.sha256_file(me['_configPath'])}
                       if me.get('_configPath') and os.path.exists(me['_configPath']) else None),
            'tool': {'script': os.path.basename(__file__), 'sha256': ML.sha256_file(__file__)},
            'seeds': {'metricBoot': int(me.get('metricBoot', 2000)), 'metricSeed': 42},
            'judge': (measurement.get('rejudge') or {}).get('protocol'),
            'judgeMeta': mc.get('judgeMeta') or me.get('judgeMeta'),
            'identity': ({'version': measurement['identity'].get('featureKeyVersion'),
                          'ok': measurement['identity'].get('ok'),
                          'contractSha256': ((measurement['identity'].get('contract') or {})
                                             .get('sha256'))}
                         if measurement.get('identity') else None),
            'construct': {'gatingPolicySha256':
                          measurement['construct'].get('gatingPolicySha256'),
                          'autoDerivedShare': measurement['construct'].get('autoDerivedShare')},
            'outputs': ({os.path.basename(data_path): ML.sha256_file(data_path),
                         os.path.basename(env_path): ML.sha256_file(env_path),
                         os.path.basename(ledger_path): ML.sha256_file(ledger_path),
                         **{f'code-graph-{side}.json':
                            ML.sha256_file(os.path.join(func_dir,
                                                        f'code-graph-{side}.json'))
                            for side in ('source', 'target')
                            if os.path.exists(os.path.join(func_dir,
                                                           f'code-graph-{side}.json'))}}),
            'metricEnvelope': {'digest': ML.sha256_obj(m.get('metricEnvelope') or {}),
                               'reliability': ((m.get('metricEnvelope') or {})
                                               .get('reliability') or {}).get('verdict')},
            'metricLedger': {'digest': ledger['ledgerDigest'],
                             'kinds': measurement['metricLedger']['kinds'],
                             'metrics': measurement['metricLedger']['metrics']},
            'codeGraph': measurement.get('codeGraph'),
            'acceptance': m.get('acceptance'),
        }
        manifest['manifestDigest'] = ML.sha256_obj(manifest)
        json.dump(manifest, open(os.path.join(func_dir, 'run-manifest.json'), 'w',
                                 encoding='utf-8'), ensure_ascii=False, indent=1)

    report_name = me.get('report') or 'report-functional.html'
    report_path = os.path.join(out_root, report_name)
    html = build_report(m, meta)
    os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)
    open(report_path, 'w', encoding='utf-8').write(html)

    cov, eq, trkp = m['featureCoverage'], m['behaviorEquivalence'], m['trackingParity']
    print(f"功能覆盖率  : {pct(cov['ratioStrict'])} 严格 ({cov['full']}/{cov['denominator']}) · "
          f"{pct(cov['ratioLoose'])} 宽松 · 排除平台特例 {pct(cov['ratioStrictExPlatform'])}")
    print(f"行为等价率  : {pct(eq['ratio'])} ({eq['equivalent']}/{eq['denominator']} 完成, "
          f"blocked {eq['blocked']}, pending {eq['pendingJudgment']})")
    print(f"埋点准确率  : {pct(trkp['ratioStrict'])} ({trkp['equivalent']}/{trkp['denominator']}) · "
          f"宽松 {pct(trkp['ratioLoose'])}")
    print(f"数据校验    : FP={len(fp)} TC={len(tc)} TRK={len(trk)} · "
          f"autoDerived={eq['autoDerived']} · evidenceMissing={evidence_missing}")
    print(f"测量契约    : 公式 {formula_version} · 分母锁 {measurement['lock'].get('ok')} · "
          f"轮内复判 {('κ=' + str((measurement.get('rejudge') or {}).get('summary', {}).get('kappaByKind'))) if measurement.get('rejudge') else '未提供'} · "
          f"common-core {('coverage=' + str((measurement.get('crosswalk') or {}).get('comparability', {}).get('coverageLabel'))) if measurement.get('crosswalk') else '未提供'} · "
          f"质量 {measurement.get('quality')}")
    print(f"输出        : {data_path} · {report_path}"
          + (f" · {os.path.join(func_dir, 'run-manifest.json')}" if manifest else ''))
    return m


def self_test():
    """合成数据全链路自验证（抽象层测试，不含真实评估数据）。"""
    import tempfile
    # 漂移守卫：模板主源（外部文件）与内嵌副本必须一致
    assert os.path.exists(TEMPLATE_FILE), '模板主源 functional_report_template.html 缺失'
    ext = open(TEMPLATE_FILE, encoding='utf-8').read()
    assert ext == TEMPLATE, '模板双源漂移：functional_report_template.html 与内嵌 TEMPLATE 不一致（格式演进须同步两处）'
    tmp = tempfile.mkdtemp(prefix='mig-eval-selftest-')
    fp_p, tc_p, trk_p = [os.path.join(tmp, n) for n in ('fp.jsonl', 'tc.jsonl', 'trk.jsonl')]
    with open(fp_p, 'w') as f:
        f.write(json.dumps({'id': 'FP-M-01', 'module': 'M', 'title': '甲功能', 'status': 'full',
                            'sourceEvidence': 'src/a.ts:1', 'targetEvidence': 'tgt/b.ts:2', 'note': '',
                            'confidence': 0.95, 'confidenceBasis': '3/3 轮判定一致（A/B/C）',
                            'votes': {'full': 3}, 'runs': 3}) + '\n')
        f.write(json.dumps({'id': 'FP-M-02', 'module': 'M', 'title': '乙功能', 'status': 'part',
                            'targetEvidence': 'tgt/b.ts:9', 'note': '子能力缺失',
                            'confidence': 0.85, 'confidenceBasis': '3 轮采到 2:1 多数（仲裁档，异见保留）（A/B/C）',
                            'votes': {'part': 2, 'full': 1}, 'runs': 3}) + '\n')
        f.write(json.dumps({'id': 'FP-M-03', 'module': 'M', 'title': '丙功能', 'status': 'none',
                            'note': '无对应'}) + '\n')
        f.write(json.dumps({'id': 'FP-M-04', 'module': 'N', 'title': '丁功能', 'status': 'none-platform',
                            'note': '平台特例'}) + '\n')
    with open(tc_p, 'w') as f:
        f.write(json.dumps({'id': 'TC-M-001', 'module': 'M', 'title': '甲用例', 'fps': ['FP-M-01'], 'type': '正常', 'result': 'pass',
                            'confidence': 0.95, 'confidenceBasis': '3/3 轮用例与 FP 映射一致（A/B/C）'}) + '\n')
        f.write(json.dumps({'id': 'TC-M-002', 'module': 'M', 'title': '乙用例', 'fps': ['FP-M-02'], 'type': '正常', 'result': 'fail', 'note': '子能力差异'}) + '\n')
        f.write(json.dumps({'id': 'TC-M-003', 'module': 'M', 'title': '丙用例', 'fps': ['FP-M-03'], 'type': '异常'}) + '\n')
        f.write(json.dumps({'id': 'TC-N-001', 'module': 'N', 'title': '丁用例', 'fps': ['FP-M-04'], 'type': '平台'}) + '\n')
    with open(trk_p, 'w') as f:
        f.write(json.dumps({'id': 'TRK-001', 'name': '点位一', 'group': 'g1', 'status': 'ok', 'source': 's:1', 'target': 't:1'}) + '\n')
        f.write(json.dumps({'id': 'TRK-002', 'name': '点位二', 'group': 'g1', 'status': 'part', 'note': '口径偏差'}) + '\n')
        f.write(json.dumps({'id': 'TRK-003', 'name': '点位三', 'group': 'g2', 'status': 'miss',
                            'confidence': 0.5, 'confidenceBasis': '单轮采到，无对照（A/B/C）'}) + '\n')

    out_root = os.path.join(tmp, 'out')
    os.makedirs(out_root, exist_ok=True)
    m = run_eval({'fp': fp_p, 'tc': tc_p, 'trk': trk_p,
                  'measurement': {'mode': 'diagnostic'}}, out_root, 'selftest',
                 {'scope': {'sourceLabel': 'src-engine', 'targetLabel': 'tgt-container'}})

    cov, eq, trk = m['featureCoverage'], m['behaviorEquivalence'], m['trackingParity']
    assert cov['full'] == 1 and cov['part'] == 1 and cov['none'] == 2 and cov['nonePlatformOrDissolved'] == 1, cov
    assert cov['ratioStrict'] == 0.25 and cov['ratioLoose'] == 0.375, cov
    assert cov['ratioStrictExPlatform'] == round(1 / 3, 5), cov
    # TC-M-003（关联 FP none）自动判 fail 留分母；TC-N-001（平台特例）自动判 blocked 不计分母
    assert eq['equivalent'] == 1 and eq['denominator'] == 3 and eq['blocked'] == 1, eq
    assert eq['autoDerived'] == 2, eq
    assert trk['equivalent'] == 1 and trk['partial'] == 1 and trk['missing'] == 1, trk
    html = open(os.path.join(out_root, 'report-functional.html')).read()
    for token in ('三阶段对齐', 'FP-M-04', 'TC-N-001', 'TRK-003', 'blocked', 'auto',
                  '置信度', 'confBadge', '低置信度仲裁桶', '0.95'):
        assert token in html, f'报告缺少 {token}'
    assert '__RUN_ID__' not in html and '__RUN_SUFFIX__' not in html and '${' not in html
    assert '__TOP_LINKS__' not in html and '__CROSS_LINKS__' not in html, '跨报告入口占位符残留'
    # 跨报告入口 scope 驱动：单独功能评估（缺省）→ 整块隐藏；不得出现「其他报告」空壳
    assert 'class="xlinks"' not in html and '其他报告' not in html, '单独功能评估须隐藏跨报告入口'
    assert '本轮为功能还原度<b>单独评估</b>' in html
    # full 综合评估 → 按声明目标出互链（与各报告生成顺序无关）；缺失由门禁 R5 阻断，
    # 报告层不再因「后出报告尚未生成」而写成 N/A 占位。
    full_root = os.path.join(tmp, 'full-out')
    os.makedirs(full_root, exist_ok=True)
    _full_cli = {'scope': {'sourceLabel': 'src-engine', 'targetLabel': 'tgt-container'},
                 '_evaluationScope': 'full',
                 '_reportLinks': {'ui': 'report-ui.html', 'summary': 'report.html'}}
    run_eval({'fp': fp_p, 'tc': tc_p, 'trk': trk_p,
              'measurement': {'mode': 'diagnostic'}}, full_root, 'selftest', dict(_full_cli))
    html_full = open(os.path.join(full_root, 'report-functional.html')).read()
    assert 'class="xlinks"' in html_full and 'href="report-ui.html"' in html_full \
        and 'href="report.html"' in html_full \
        and 'href="report-code-quality.html"' in html_full, html_full[:400]
    assert '综合评估（UI + 功能 + 代码质量）' in html_full
    assert '（未生成 · N/A）' not in html_full, 'full 轮互链按声明生成，不写 N/A 占位'
    # 目标文件后出（此处尚未创建）也必须已出链——复跑不得改变结果
    run_eval({'fp': fp_p, 'tc': tc_p, 'trk': trk_p,
              'measurement': {'mode': 'diagnostic'}}, full_root, 'selftest', dict(_full_cli))
    html_full2 = open(os.path.join(full_root, 'report-functional.html')).read()
    assert 'href="report-ui.html"' in html_full2 and 'href="report.html"' in html_full2, html_full2[:400]
    data = json.load(open(os.path.join(out_root, 'functional', 'migration-eval.json')))
    c = data['confidence']
    assert c['fp']['labeled'] == 2 and c['fp']['geThreshold'] == 2, c
    assert c['tc']['labeled'] == 1 and c['trk']['belowThreshold'] == 1, c
    assert c['minConfidence'] == 0.85
    # L2 指标级 CI（votes 存在 → 必产出；点估计落在 CI 内）
    mci = c.get('metricCI')
    assert mci and mci['featureCoverage']['point'] == 0.25, mci
    assert mci['featureCoverage']['ci95'][0] <= 0.25 <= mci['featureCoverage']['ci95'][1]
    # 6 对分子/分母各有 point+ci95（严格/宽松/排除平台 + 行为 + 埋点严格/宽松）
    for key in METRIC_PAIRS:
        assert mci.get(key) and mci[key].get('ci95'), f'metricCI 缺 {key}: {mci}'
    assert mci['featureCoverageLoose']['point'] == 0.375, mci
    assert mci['trackingParityLoose']['point'] == 0.5, mci
    assert m['sampling']['metricCIComplete'] is True, m['sampling']

    # fail-closed 反例：悬空引用
    bad = os.path.join(tmp, 'bad-tc.jsonl')
    open(bad, 'w').write(json.dumps({'id': 'TC-BAD', 'title': 'x', 'fps': ['FP-NOT-EXIST']}) + '\n')
    try:
        run_eval({'fp': fp_p, 'tc': bad, 'trk': trk_p,
                  'measurement': {'mode': 'diagnostic'}}, out_root, 'selftest', {})
    except SystemExit:
        pass
    else:
        raise AssertionError('悬空引用未 fail-closed')

    import shutil
    shutil.rmtree(tmp)
    print('SELF-TEST PASS')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', help='eval-config.json（functional.migrationEval 块）')
    ap.add_argument('--fp', help='覆盖 config：FP 功能点清单 JSONL')
    ap.add_argument('--tc', help='覆盖 config：TC 用例库 JSONL')
    ap.add_argument('--trk', help='覆盖 config：TRK 埋点清单 JSONL')
    ap.add_argument('--report-name', help='报告文件名（默认 report-functional.html）')
    ap.add_argument('--min-confidence', type=float, default=0.85,
                    help='逐条置信度达标阈值（默认 0.85；低于阈值的条目进 §4 仲裁披露桶）')
    ap.add_argument('--self-test', action='store_true', help='合成数据全链路自验证')
    args = ap.parse_args()

    if args.self_test:
        self_test()
        return
    if not args.config:
        die('--config 或 --self-test 必须提供一个（见 references/migration-parity.md 输入契约）')

    cfg = json.load(open(args.config))
    import external_inputs as inputs
    inputs.require_target(cfg, args.config)
    run = cfg.get('run') or {}
    if not run.get('outputRoot'):
        die('eval-config 缺少 run.outputRoot')
    block = (cfg.get('functional') or {}).get('migrationEval') or {}
    if not block and run.get('functionalConfig'):
        external = os.path.join(os.path.dirname(args.config), run['functionalConfig'])
        block = (inputs.read_config(external).get('functional') or {}).get('migrationEval') or {}
    if not (block.get('fp') or args.fp):
        die('functional.migrationEval.fp 未配置（P1/P2 对齐产物路径）')
    cli = {k: getattr(args, k) for k in ('fp', 'tc', 'trk') if getattr(args, k)}
    cli['_configPath'] = args.config
    cli['_evaluationScope'] = run.get('evaluationScope')
    import report_templates
    cli['_reportLinks'] = report_templates.paths(run) if run.get('evaluationScope') else run.get('reports') or {}
    if args.report_name:
        cli['report'] = args.report_name
    elif run.get('evaluationScope') and not block.get('report'):
        cli['report'] = cli['_reportLinks']['functional']
    if args.min_confidence != 0.85:
        cli['minConfidence'] = args.min_confidence
    run_eval(block, run['outputRoot'], run.get('id') or 'eval', cli)


if __name__ == '__main__':
    main()
