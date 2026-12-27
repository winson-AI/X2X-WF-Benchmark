#!/usr/bin/env python3
"""x2x-eval · 代码质量与性能报告生成器（统一版式，不逐轮手写）。

输入：`--config <code-quality-config.json>`，内容只有「两端仓库标签 + 各自的
`code_quality_metrics.py` 回执路径 + 可选阈值/说明」。报告里的每个数字都来自这两份回执，
本脚本不重新计算、不补数、不改写：回执里是 N-A 的地方，报告里也是 N-A 并带原因。

版式（与 UI 报告同族，主源唯一 `assets/code_quality_report_template.html`）：
  KPI → A 分母与证据边界 → B 代码质量指标 → C 性能指标 → D 未解决问题 → E 方法与环境
  C 段包含：产物与依赖规模、静态性能线索、运行时性能（设备侧采集回执）、评估耗时。

用法：
  python3 build_report_code_quality.py --config <code-quality-config.json> [--out <html>]
  python3 build_report_code_quality.py --self-test
产物：`report-code-quality.html` + `receipts/report-code-quality.json`（QA 回执，含模板哈希）
退出码：0=已生成 / 1=输入不可用（回执缺失、契约不符——fail-closed，不出半份报告）
"""
import argparse
import hashlib
import html
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(HERE, '..', 'assets', 'code_quality_report_template.html')
CONTRACT = 'code-quality-report-v1'
METRIC_CONTRACT = 'code-quality-metrics-v1'
DASH = '—'

# 展示顺序与分组：B 段（质量）与 C 段（性能）
QUALITY_PROBES = [
    ('size', '代码规模', [('codeLines', '代码行', 'int'), ('files', '文件数', 'int'),
                          ('languages', '语言数', 'int'), ('commentPerKloc', '注释密度（每千行）', 'num')]),
    ('complexity', '复杂度', [('functions', '函数数', 'int'),
                              ('ccn.p50', '圈复杂度 P50', 'num'), ('ccn.p90', '圈复杂度 P90', 'num'),
                              ('ccn.p95', '圈复杂度 P95', 'num'), ('ccn.max', '圈复杂度 最大', 'int'),
                              ('overCcn10', 'CCN>10 函数数', 'int'), ('overParams6', '参数>6 函数数', 'int'),
                              ('longFunctionSharePct', '超 100 行函数占比 %', 'num')]),
    ('duplication', '重复代码', [('duplicatedPct', '重复率（行）%', 'num'),
                                 ('duplicatedPctTokens', '重复率（令牌）%', 'num'),
                                 ('clones', '克隆块数', 'int'), ('duplicatedLines', '重复行数', 'int')]),
    ('dead-code', '未引用代码', [('files', '未引用文件', 'int'), ('exports', '未引用导出', 'int'),
                                 ('types', '未引用类型', 'int'), ('dependencies', '未用依赖', 'int'),
                                 ('devDependencies', '未用开发依赖', 'int'), ('unlisted', '未声明依赖', 'int'),
                                 ('unusedPerKloc', '每千行合计', 'num')]),
    ('lint', 'lint 密度', [('tool', '实际使用的 linter', 'raw'), ('files', '扫描文件数', 'int'),
                           ('findings', '诊断总数', 'int'), ('bySeverity', '按严重度', 'sev'),
                           ('findingsPerKloc', '每千行', 'num'), ('errorsPerKloc', '错误每千行', 'num')]),
    ('types', '类型检查', [('typeErrors', '类型错误数', 'int'), ('errorsPerKloc', '每千行', 'num')]),
    ('coverage', '测试覆盖 / 可达性', [('linesPct', '行覆盖 %（执行）', 'num'),
                                     ('branchesPct', '分支覆盖 %（执行）', 'num'),
                                     ('functionsPct', '函数覆盖 %（执行）', 'num'),
                                     ('testFiles', '测试文件数', 'int'),
                                     ('srcFiles', '源码文件数', 'int'),
                                     ('reachableSrcFiles', '测试可达源码文件', 'int'),
                                     ('reachableSharePct', '可达占比 %', 'num')]),
    ('cycles', '依赖结构', [('modules', '解析到的模块数', 'int'), ('cycles', '依赖环数', 'int'),
                            ('orphanModules', '孤立模块数', 'int')]),
    ('security', '安全扫描', [('semgrep', 'semgrep 命中', 'scan'), ('gitleaks', '密钥泄漏', 'scan')]),
    ('hygiene', '工程卫生', [('tsIgnore', '@ts-ignore 类', 'int'), ('eslintDisable', 'eslint-disable', 'int'),
                             ('debugLog', '调试输出', 'int'), ('todo', 'TODO/FIXME', 'int'),
                             ('emptyCatch', '空 catch', 'int'), ('perKloc', '每千行合计', 'num')]),
    ('hotspots', '变更热点', [('filesTracked', '窗口内变更文件', 'int'), ('revisions.p90', '提交数 P90', 'num'),
                              ('revisions.max', '提交数 最大', 'int')]),
]
PERF_PROBES = [
    ('artifacts', 'C.1 产物与依赖规模', [('sourceFiles', '源文件数', 'int'), ('sourceBytes', '源码体积', 'bytes'),
                                         ('deps', '运行时依赖数', 'int'), ('devDeps', '开发依赖数', 'int'),
                                         ('distBytes', 'dist 体积', 'bytes'), ('packBytes', 'pack 体积', 'bytes'),
                                         ('nodeModulesBytes', 'node_modules 体积', 'bytes'),
                                         ('lockFiles', '锁文件', 'list')]),
    ('perf-hints', 'C.2 静态性能线索', [('bigFiles', '超 1000 行的文件', 'int'),
                                        ('longFunctionsOver200', '超 200 行的函数', 'int'),
                                        ('patternHits.syncIo', '同步 IO 调用点', 'int'),
                                        ('patternHits.awaitInLoop', '循环内 await（近似）', 'int'),
                                        ('patternHits.anyEscape', 'any 逃逸', 'int')]),
    ('runtime-perf', 'C.3 运行时性能（设备侧）',
     [('ends', '双端采集结果', 'perf'), ('baseline', '线上基线', 'raw')]),
]
NA_LABEL = 'N-A'


def esc(x):
    return html.escape('' if x is None else str(x), quote=True)


def load(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        die('回执不可读 %s：%s' % (path, e))


def die(msg):
    print('[fail-closed] %s' % msg, file=sys.stderr)
    raise SystemExit(1)


def get_path(row, dotted):
    cur = row.get('metrics') if row else None
    for part in dotted.split('.'):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def fmt(val, kind, end=None):
    if val is None or val == '' or (isinstance(val, float) and val != val):
        return '<span class="na">%s</span>' % NA_LABEL
    if kind == 'bytes':
        mb = val / 1048576.0
        return '%s <span class="small ev">(%s)</span>' % (f'{val:,}', ('%.1f MB' % mb) if mb >= 1 else ('%.0f KB' % (val / 1024)))
    if kind == 'list':
        return '、'.join('<span class="mono small">%s</span>' % esc(v) for v in val) if val else DASH
    if kind == 'int':
        return f'{int(val):,}'
    if kind == 'num':
        return ('%g' % round(float(val), 3))
    if kind == 'perf':
        return perf_cell(val, end)
    if kind == 'sev' and isinstance(val, dict):
        return ' · '.join('%s %s' % (esc(k), v) for k, v in sorted(val.items())) or DASH
    if kind == 'scan' and isinstance(val, dict):
        if val.get('status') == NA_LABEL:
            return '<span class="na">%s</span> <span class="small ev">%s</span>' % (NA_LABEL, esc(val.get('naReason')))
        bits = ['%s 条' % val.get('findings', val.get('secrets', DASH))]
        if isinstance(val.get('bySeverity'), dict):
            bits.append('（' + ' · '.join('%s %s' % (k, v) for k, v in sorted(val['bySeverity'].items())) + '）')
        if val.get('errors'):
            bits.append('，工具报错 %s 条' % val['errors'])
        return ''.join(str(x) for x in bits)
    if kind == 'raw' and isinstance(val, dict):
        if val.get('na'):
            return '<span class="na">%s</span> <span class="small ev">%s</span>' % (NA_LABEL, esc(val['na']))
        return '<span class="mono small">%s</span>' % esc(json.dumps(val, ensure_ascii=False)[:220])
    if isinstance(val, (dict, list)):
        return '<span class="mono small">%s</span>' % esc(json.dumps(val, ensure_ascii=False)[:220])
    return esc(val)


def _secs(v):
    """耗时展示：多个工具的耗时求和；本地探测（不调外部工具）显示「本地」。"""
    if v is None:
        return '本地'
    if isinstance(v, list):
        vals = [x for x in v if isinstance(x, (int, float))]
        return ('%.1f' % sum(vals)) if vals else '本地'
    return v


def perf_cell(ends, end=None):
    """设备侧采集结果 → 单元格。只取本列对应的端（否则两列会重复显示双端）。"""
    if not isinstance(ends, dict):
        return DASH
    m = ends.get(end) if end else None
    if not isinstance(m, dict):
        return '<br>'.join('<b>%s</b>：%s' % (esc(k), perf_cell(v, k))
                           for k, v in sorted(ends.items()) if isinstance(v, dict)) or DASH
    bits = []
    cs = m.get('coldStart') or {}
    kind = {'cold': '冷启动', 'warm': '温启动'}.get(cs.get('launchKind'), '启动')
    if cs.get('totalTimeMean') is not None:
        bits.append('%s %sms（%s 次，%s–%sms）' % (kind, cs['totalTimeMean'], cs.get('runs'),
                                                cs.get('totalTimeMin'), cs.get('totalTimeMax')))
    elif cs.get('firstLaunchMs') is not None:
        bits.append('%s 首启 %sms（样本不足，不给均值）' % (kind, cs['firstLaunchMs']))
    elif cs.get('na'):
        bits.append('启动 %s' % esc(cs['na']))
    pf = m.get('pageFirstFrame') or {}
    if pf.get('meanMs') is not None:
        bits.append('页面首帧 %sms（%s 次，%s–%sms；判据 %s）'
                    % (pf['meanMs'], pf.get('runs'), pf.get('minMs'), pf.get('maxMs'),
                       pf.get('blankCriterion')))
    elif pf.get('na'):
        bits.append('页面首帧 %s' % esc(pf['na']))
    mem = m.get('memory') or {}
    if mem.get('pssTotalKb') is not None:
        bits.append('PSS %.0f MB' % (mem['pssTotalKb'] / 1024.0))
    elif mem.get('na'):
        bits.append('内存 %s' % esc(mem['na']))
    cpu = m.get('cpu') or {}
    if cpu.get('cpuPercent') is not None:
        bits.append('CPU %.1f%%（%s）' % (cpu['cpuPercent'], cpu.get('channel') or '-'))
    elif cpu.get('na'):
        bits.append('CPU %s' % esc(cpu['na']))
    return '；'.join(bits) or ('<span class="na">%s</span>' % NA_LABEL)


def status_badge(row):
    if not row:
        return '<span class="badge y">无该行</span>'
    if row['status'] == 'OK':
        return '<span class="badge g">OK</span>'
    return '<span class="badge r">%s</span>' % NA_LABEL


def evidence_line(row):
    if not row:
        return ''
    ev = row.get('evidence') or {}
    bits = []
    for k in ('tool', 'source', 'version', 'seconds'):
        if ev.get(k) is not None:
            bits.append('%s=%s' % (k, ev[k]))
    cmd = ev.get('cmd')
    if cmd:
        bits.append(' '.join(cmd) if isinstance(cmd, list) else str(cmd))
    if ev.get('note'):
        bits.append(ev['note'])
    return '<div class="ev">%s</div>' % esc(' · '.join(str(b) for b in bits))


def probe_rows(rows_by_end, pid, items):
    """一个探测项 → 一张「指标 | 源端 | 目标端 | 说明」表。"""
    out = ['<table><thead><tr><th>指标</th><th class="num">源端</th><th class="num">目标端</th><th>口径与说明</th></tr></thead><tbody>']
    for dotted, label, kind in items:
        vals = [fmt(get_path((rows_by_end.get(e) or {}).get(pid), dotted), kind, e) for e in ENDS]
        note = NOTES.get(dotted, '')
        out.append('<tr><td>%s</td><td class="num">%s</td><td class="num">%s</td><td class="small">%s</td></tr>'
                   % (esc(label), vals[0], vals[1], esc(note)))
    out.append('</tbody></table>')
    return ''.join(out)


NOTES = {
    'codeLines': 'scc/tokei/cloc 实测；口径见证据行里的工具名',
    'commentPerKloc': '注释行 × 1000 ÷ 代码行',
    'ccn.p90': '函数级圈复杂度分位数；P90 超阈值只作定位',
    'duplicatedPct': '词法克隆：同逻辑换写法测不出，副本漂移后也不再判重',
    'unusedPerKloc': '依赖被扫项目的入口配置；入口没配全会虚高',
    'errorsPerKloc': '规则集来自被扫项目自身，跨项目不可直接比',
    'linesPct': '只读既有覆盖率报告；本轮没有跑被扫项目的测试',
    'ends.source.pageFirstFrame.meanMs': '从下命令到画面非空白，含宿主启动与容器加载；'
                                        '与 Activity 首帧不同口径',
    'reachableSharePct': '静态可达性：测试沿相对 import 触达的源码占比，不等于执行覆盖率',
    'reachableSrcFiles': '含传递 import；动态 require / 构建期注入 / 反射看不见',
    'cycles': '0 环的前提是解析到了模块（modules>0），否则整项记 N-A',
    'typeErrors': '被扫项目自带 tsc 版本；跨版本不可互比',
    'bigFiles': '文件行数 > 1000',
    'longFunctionsOver200': '函数体行数 > 200',
    'patternHits.syncIo': '正则命中，含误报；要定结论需实测',
    'patternHits.awaitInLoop': '近似（for/while 之后出现的 await），不看作用域',
    'perKloc': '工程卫生计数 ÷ 千行；是否算问题由项目规则裁决',
    'revisions.p90': 'git 时间窗内的提交次数分布（复杂度数据来自 lizard）',
}
ENDS = ('source', 'target')


def build_html(cfg, docs, template, ctx=None):
    ctx = ctx or {}
    run = cfg.get('run') or {}
    ends_cfg = cfg.get('ends') or {}
    labels = {e: (ends_cfg.get(e) or {}).get('label') or (ends_cfg.get(e) or {}).get('repo') or e
              for e in ENDS}
    rows = {e: {r['probe']: r for r in (docs.get(e) or {}).get('rows', [])} for e in ENDS}
    summ = {e: (docs.get(e) or {}).get('summary', {}) for e in ENDS}

    # KPI：源端/目标端两行呈现，相同指标同列索引对齐（列头=指标名，行头=端别）
    kpi_cols = [
        ('codeLines', '代码行', 'int', 'size'),
        ('ccn.p90', '圈复杂度 P90', 'num', 'complexity'),
        ('duplicatedPct', '重复率 %', 'num', 'duplication'),
        ('errorsPerKloc', '类型错误/千行', 'num', 'types'),
        ('cycles', '依赖环', 'int', 'cycles'),
    ]
    kpi = ['<div class="kpi2">', '<div class="kpi2-corner">指标</div>']
    for _d, label, _k, _u in kpi_cols:
        kpi.append('<div class="kpi2-h">%s</div>' % esc(label))
    kpi.append('<div class="kpi2-h">探测项 OK/总数</div>')
    for e in ENDS:
        kpi.append('<div class="kpi2-end">%s端<small>%s</small></div>'
                   % ('源' if e == 'source' else '目标', esc(labels[e])))
        for dotted, _label, kind, unit in kpi_cols:
            v = get_path(rows[e].get(unit), dotted)  # rows[端][探测项] → metrics
            kpi.append('<div class="card"><div class="v">%s</div>'
                       '<div class="n">%s</div></div>' % (fmt(v, kind), esc(unit)))
        kpi.append('<div class="card"><div class="v">%s/%s</div>'
                   '<div class="n">OK / 总数（N-A %s 项）</div></div>'
                   % (summ[e].get('ok', 0), summ[e].get('probes', 0), summ[e].get('na', 0)))
    kpi.append('</div>')

    # A 分母与证据边界
    all_probes = [p for p, _l, _i in QUALITY_PROBES] + [p for p, _l, _i in PERF_PROBES]
    a = ['<div class="disc"><b>诊断口径</b>：本报告是代码质量与性能的量化诊断，'
         '不替代 UI 还原度或功能还原度结论，也不与它们的分数互算。'
         '每个数字都回溯到一次工具实测（命令、版本、耗时见各项证据行）；'
         '工具缺失、未授权运行、解析失败一律记 <b>%s</b> 并留在分母，不填 0、不剔除。</div>' % NA_LABEL]
    a.append('<table><thead><tr><th>探测项</th><th>说明</th><th>源端</th><th>目标端</th></tr></thead><tbody>')
    for pid in all_probes:
        rs = [rows[e].get(pid) for e in ENDS]
        desc = next((r['desc'] for r in rs if r), (docs.get('source') or {}).get('desc', {}).get(pid, pid))
        a.append('<tr><td class="mono">%s</td><td class="small">%s</td><td>%s</td><td>%s</td></tr>'
                 % (esc(pid), esc(desc), status_badge(rs[0]), status_badge(rs[1])))
    a.append('</tbody></table>')
    a.append('<div class="kv"><b>分母</b><span>双端各 %s 个探测项；OK 源端 %s / 目标端 %s，'
             '%s 项 %s（原因见 D 段）</span>'
             '<b>阈值来源</b><span>%s</span>'
             '<b>工具可用性</b><span>%s</span></div>'
             % (len(all_probes), summ['source'].get('ok', 0), summ['target'].get('ok', 0),
                summ['source'].get('na', 0), NA_LABEL,
                esc(json.dumps((docs.get('source') or {}).get('thresholds', {}), ensure_ascii=False)),
                esc('、'.join(sorted(t for t, v in ((docs.get('source') or {}).get('toolAvailability') or {}).items()
                                     if not v.get('available'))) or '全部可用')))

    # B 质量
    b = []
    for pid, title, items in QUALITY_PROBES:
        present = any(rows[e].get(pid) for e in ENDS)
        if not present:
            continue
        b.append('<h3>%s <span class="mono small">%s</span></h3>' % (esc(title), esc(pid)))
        b.append(probe_rows(rows, pid, items))
        b.append(evidence_line(rows['source'].get(pid) or rows['target'].get(pid)))
        if pid == 'hotspots':
            b.append(hotspot_table(rows))
        if pid == 'perf-hints':
            pass
    # C 性能
    c = ['<h3>C.0 说明</h3><div class="disc">性能分三层：'
         '<b>C.1 产物与依赖规模</b>（本地实测体积与依赖数）、'
         '<b>C.2 静态性能线索</b>（正则/复杂度定位，不是性能结论）、'
         '<b>C.3 运行时性能</b>（设备侧冷启动/内存/CPU，来自 perf_baseline.py 的同轮回执；没采到就记 %s）、'
         '<b>C.4 评估耗时</b>（本次每个探测项的工具耗时）。</div>' % NA_LABEL]
    for pid, title, items in PERF_PROBES:
        if not any(rows[e].get(pid) for e in ENDS):
            continue
        c.append('<h3>%s <span class="mono small">%s</span></h3>' % (esc(title), esc(pid)))
        c.append(probe_rows(rows, pid, items))
        c.append(evidence_line(rows['source'].get(pid) or rows['target'].get(pid)))
        if pid == 'runtime-perf':
            c.append(perf_compare_table(rows))
        if pid == 'perf-hints':
            c.append(top_functions_table(rows))
    c.append('<h3>C.4 评估耗时</h3>')
    c.append('<table><thead><tr><th>探测项</th><th class="num">源端耗时(s)</th><th class="num">目标端耗时(s)</th></tr></thead><tbody>')
    for pid in all_probes:
        s = _secs((rows['source'].get(pid) or {}).get('evidence', {}).get('seconds'))
        t = _secs((rows['target'].get(pid) or {}).get('evidence', {}).get('seconds'))
        c.append('<tr><td class="mono">%s</td><td class="num">%s</td><td class="num">%s</td></tr>'
                 % (esc(pid), s, t))
    c.append('</tbody></table>')
    c.append('<div class="ev">整轮耗时：源端 %ss · 目标端 %ss（含工具启动与解析）。'
             '「本地」表示该探测项不调外部工具（读文件或 git），无单独工具耗时。</div>'
             % (summ['source'].get('wallSec', DASH), summ['target'].get('wallSec', DASH)))

    # D 未解决
    d = ['<table><thead><tr><th>端</th><th>探测项</th><th>%s 原因</th></tr></thead><tbody>' % NA_LABEL]
    for e in ENDS:
        for r in (docs.get(e) or {}).get('rows', []):
            if r['status'] != 'OK':
                d.append('<tr><td>%s</td><td class="mono">%s</td><td class="small">%s</td></tr>'
                         % (esc(labels[e]), esc(r['probe']), esc(r.get('naReason'))))
    d.append('</tbody></table>')
    hints = {}
    for e in ENDS:
        hints.update((docs.get(e) or {}).get('installHints') or {})
    if hints:
        d.append('<h3>缺失工具与安装指引</h3><div class="kv">')
        for t, h in sorted(hints.items()):
            d.append('<b class="mono">%s</b><span class="mono small">%s</span>' % (esc(t), esc(h)))
        d.append('</div>')
    d.append('<div class="warnbox"><b>跨端不可直接互比的边界</b><ul>'
             '<li>两端仓库的<b>代码范围不同</b>（目录结构、是否含类型声明与工具代码），规模类与计数类指标不能当成「谁更好」的结论；'
             '要比较必须先取共同核心范围。</li>'
             '<li>重复率、未引用代码、lint 密度都<b>依赖被扫项目自身的配置完整度</b>（入口、规则集、忽略清单），配置不同结果不可比。</li>'
             '<li>C.2 的线索来自正则与复杂度近似，<b>不构成性能结论</b>；性能结论要设备侧实测。</li>'
             '<li>本报告与 UI 还原度、功能还原度分数<b>互不加权、互不替代</b>。</li></ul></div>')

    # E 方法与环境
    e_ = ['<h3>工具与版本</h3><table><thead><tr><th>端</th><th>探测项</th><th>工具</th>'
          '<th>来源</th><th>版本</th></tr></thead><tbody>']
    for end in ENDS:
        for r in (docs.get(end) or {}).get('rows', []):
            ev = r.get('evidence') or {}
            if ev.get('tool'):
                e_.append('<tr><td>%s</td><td class="mono">%s</td><td class="mono">%s</td>'
                          '<td>%s</td><td class="mono small">%s</td></tr>'
                          % (esc(labels[end]), esc(r['probe']), esc(ev.get('tool')),
                             esc(ev.get('source') or '-'), esc(ev.get('version') or '-')))
    e_.append('</tbody></table>')
    e_.append('<h3>复现</h3><div class="kv">'
              '<b>指标计算</b><span class="mono small">python3 code_quality_metrics.py '
              '--paths &lt;repo&gt;/src --out &lt;回执&gt; --project-config</span>'
              '<b>报告生成</b><span class="mono small">python3 build_report_code_quality.py --config &lt;本文件&gt;</span>'
              '<b>运行时性能</b><span class="mono small">python3 perf_baseline.py --config &lt;eval-config.json&gt;'
              '（会 force-stop 宿主，设备空闲时再跑）</span></div>')
    e_.append('<div class="ev">输入回执：源端 %s · 目标端 %s</div>'
              % (esc((docs.get('source') or {}).get('_path')), esc((docs.get('target') or {}).get('_path'))))

    badges = []
    for e in ENDS:
        g = ((docs.get(e) or {}).get('gate') or {})
        v = g.get('verdict', 'NOT-RUN')
        cls = {'PASS': 'g', 'BLOCKED': 'r'}.get(v, 'y')
        over = '（%s 项超线）' % len(g.get('blocked', [])) if g.get('blocked') else ''
        if v == 'NOT-RUN' and g.get('blocked'):
            # 没开裁决时不能写成「超标」，只说明按预注册阈值有几项越线
            over = '（按预注册阈值 %s 项越线，未启用裁决）' % len(g['blocked'])
        badges.append('<span class="badge %s">%s 阈值裁决：%s%s</span>'
                      % (cls, esc(labels[e]), esc(v), over))
    badges.append('<span class="badge b">诊断口径 · 非验收</span>')
    badges.append('<span class="badge">%s</span>' % esc('评估范围 ' + str(run.get('evaluationScope') or 'code-quality')))

    # 跨报告入口：单报告范围（scope=code-quality 或未声明）整块隐藏——
    # eval_intent_router R5 会检查「单报告范围不得出现跨入口」；综合评估默认四份报告互链
    scope = str(run.get('evaluationScope') or 'code-quality')
    xlinks = ''
    if scope != 'code-quality':
        root = os.path.dirname(os.path.abspath(ctx.get('configPath') or '.'))
        out_path = os.path.abspath(ctx.get('outPath') or os.path.join(root, 'report-code-quality.html'))
        if run.get('outputRoot'):
            root = os.path.dirname(os.path.abspath(run['outputRoot']))
        entries = cross_links(run, root, os.path.dirname(out_path), scope)
        if entries:
            xlinks = ('<div class="xlinks" aria-label="其他报告"><div class="xlt">其他报告</div>'
                      + ''.join(entries) + '</div>')

    island = {'contract': CONTRACT, 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
              'scope': scope,
              'runId': run.get('id'), 'labels': labels,
              'summary': summ, 'thresholds': (docs.get('source') or {}).get('thresholds'),
              'na': {e: [r['probe'] for r in (docs.get(e) or {}).get('rows', []) if r['status'] != 'OK']
                     for e in ENDS}}
    out = template
    for key, val in [
        ('__HEADER_META__', 'run.id <b class="mono">%s</b> · 源端 <b>%s</b> · 目标端 <b>%s</b> · 生成于 <b>%s</b>%s'
         % (esc(run.get('id') or '-'), esc(labels['source']), esc(labels['target']),
            time.strftime('%Y-%m-%d %H:%M'),
            ' · ' + esc(run.get('scopeNote')) if run.get('scopeNote') else '')),
        ('__HEADER_BADGES__', ''.join(badges)),
        ('__FOOT_NOTE__', esc(run.get('footNote') or '指标来自工具实测；N-A 保留在分母')),
        ('__TOP_LINKS__', xlinks),
        ('__KPI__', ''.join(kpi)),
        ('__DENOM__', ''.join(a)),
        ('__QUALITY__', ''.join(b)),
        ('__PERF__', ''.join(c)),
        ('__LIMITS__', ''.join(d)),
        ('__METHOD__', ''.join(e_)),
    ]:
        out = out.replace(key, val)
    out = out.replace('__DATA_ISLAND__', json.dumps(island, ensure_ascii=False).replace('</', '<\\/'))
    return out, island


CROSS_TARGETS = (('ui', 'report-ui.html', '→ UI 还原度明细'),
                 ('functional', 'report-functional.html', '→ 功能还原度明细'),
                 ('summary', 'report.html', '→ 迁移对齐汇总'))


PERF_METRICS = (('Activity 首帧（am start -W 均值）',
                   lambda m: (m.get('coldStart') or {}).get('totalTimeMean'), 'ms'),
                  ('页面首帧（命令→画面非空白均值）',
                   lambda m: (m.get('pageFirstFrame') or {}).get('meanMs'), 'ms'),
                  ('内存 PSS', lambda m: (m.get('memory') or {}).get('pssTotalKb'), 'kb'),
                  ('瞬时 CPU', lambda m: (m.get('cpu') or {}).get('cpuPercent'), 'pct'))


def perf_compare_table(rows):
    """双端性能对照表（同一份设备侧回执，按端拆列 + 倍率）。

    两列都从**同一份** ends 取数，避免「两端列显示同一个数」的假对照；
    取不到的端显示 N-A，倍率只在两端都有数时给出。"""
    ends = {}
    for e in ENDS:
        m = ((rows[e].get('runtime-perf') or {}).get('metrics') or {}).get('ends') or {}
        ends.update(m)
    if not ends:
        return ''
    out = ['<h3 class="small">C.3.1 双端对照</h3>',
           '<table><thead><tr><th>指标</th><th class="num">源端</th><th class="num">目标端</th>'
           '<th class="num">目标/源</th></tr></thead><tbody>']
    for label, pick, unit in PERF_METRICS:
        vals, cells = {}, {}
        for e in ('source', 'target'):
            v = pick(ends.get(e) or {})
            vals[e] = v
            cells[e] = DASH if v is None else ('%.0f MB' % (v / 1024.0) if unit == 'kb'
                                               else ('%.1f%%' % v if unit == 'pct' else '%sms' % v))
        ratio = DASH
        if vals['source'] and vals['target'] is not None and vals['source']:
            ratio = '%.2f×' % (vals['target'] / vals['source'])
        out.append('<tr><td>%s</td><td class="num">%s</td><td class="num">%s</td>'
                   '<td class="num">%s</td></tr>' % (esc(label), cells['source'], cells['target'], ratio))
    out.append('</tbody></table>')
    out.append('<div class="ev">Activity 首帧只到 Activity 首帧；页面首帧是从下命令到画面非空白的墙钟时间，'
               '含宿主启动、容器加载与页面渲染，两者口径不同不可互换。</div>')
    return ''.join(out)


def cross_links(run, root, here_dir, scope):
    """按 `run.reports` 声明渲染跨报告链接。与 UI/汇总报告同一口径：**按声明渲染，不按文件
    是否存在**——否则先出的报告必然把后出的写成 N/A；文件存在性由 eval_intent_router R5 核验。
    综合评估（full）默认含 UI/功能/汇总三份互链（四份报告两两互链），run.reports 只覆写
    文件名；非 full 范围仅对声明目标出链（code-quality 单独评估整块隐藏跨入口）。"""
    reports = run.get('reports') or {}
    out = []
    for key, default, label in CROSS_TARGETS:
        if scope != 'full' and key not in reports:
            continue
        name = reports.get(key) or default
        target = name if os.path.isabs(name) else os.path.abspath(os.path.join(root, name))
        out.append('<a href="%s">%s</a>'
                   % (esc(os.path.relpath(target, here_dir)), esc(label)))
    return out


def hotspot_table(rows):
    out = ['<h3 class="small">热点 Top（提交次数 × 复杂度分位）</h3>',
           '<table><thead><tr><th>端</th><th>文件</th><th class="num">提交次数</th><th class="num">最大 CCN</th>'
           '<th class="num">热点分</th></tr></thead><tbody>']
    for e in ENDS:
        for x in ((rows[e].get('hotspots') or {}).get('metrics', {}) or {}).get('top', [])[:8]:
            out.append('<tr><td>%s</td><td class="mono small">%s</td><td class="num">%s</td>'
                       '<td class="num">%s</td><td class="num">%s</td></tr>'
                       % (esc(e), esc(os.path.basename(x.get('file', ''))), x.get('revisions'),
                          x.get('maxCcn'), x.get('hotspot')))
    out.append('</tbody></table>')
    return ''.join(out)


def top_functions_table(rows):
    out = ['<h3 class="small">高复杂度函数 Top（复杂度来自 lizard）</h3>',
           '<table><thead><tr><th>端</th><th>函数</th><th class="num">CCN</th><th class="num">行数</th>'
           '<th>文件</th></tr></thead><tbody>']
    for e in ENDS:
        for x in ((rows[e].get('perf-hints') or {}).get('metrics', {}) or {}).get('topCcnFunctions', [])[:8]:
            out.append('<tr><td>%s</td><td class="mono small">%s</td><td class="num">%s</td>'
                       '<td class="num">%s</td><td class="mono small">%s</td></tr>'
                       % (esc(e), esc(x.get('name')), x.get('ccn'), x.get('nloc'),
                          esc(os.path.basename(x.get('file', '')))))
    out.append('</tbody></table>')
    return ''.join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--out', default=None)
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return _selftest()
    if not a.config:
        die('需要 --config（或 --self-test）')
    cfg = load(a.config)
    import report_templates
    config_dir = os.path.dirname(os.path.abspath(a.config))
    run = cfg.get('run') or {}
    root = os.path.dirname(os.path.abspath(run['outputRoot'])) if run.get('outputRoot') else config_dir
    docs = {}
    for e in ENDS:
        spec = (cfg.get('ends') or {}).get(e) or {}
        # 一份轮次配置两用：既支持本维度自己的 ends.<端>.receipt，
        # 也支持评估主配置的写法（缺省时按 <轮次目录>/receipts/code-quality-<端>.json 取）
        path = (os.path.join(config_dir, spec['receipt']) if spec.get('receipt') else
                os.path.join(root, 'receipts', 'code-quality-%s.json' % e))
        doc = load(path)
        if doc.get('contract') != METRIC_CONTRACT:
            die('%s 的回执契约不是 %s（%s）' % (e, METRIC_CONTRACT, doc.get('contract')))
        if not doc.get('rows'):
            die('%s 的回执没有 rows（%s）' % (e, path))
        doc['_path'] = path
        docs[e] = doc
    out0 = a.out or (report_templates.paths(run)['codeQuality'] if run.get('outputRoot')
                     else os.path.join(root, 'report-code-quality.html'))
    if not os.path.exists(TEMPLATE_PATH):
        die('模板缺失：%s' % TEMPLATE_PATH)
    template = open(TEMPLATE_PATH, encoding='utf-8').read()
    body, island = build_html(cfg, docs, template, {'configPath': a.config, 'outPath': out0})
    out = out0
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = out + '.tmp.%d' % os.getpid()
    open(tmp, 'w', encoding='utf-8').write(body)
    os.replace(tmp, out)
    qa = {'contract': CONTRACT, 'generatedAt': island['generatedAt'], 'runId': island['runId'],
          'scope': island.get('scope'), 'crossLinks': bool(island.get('scope')) and
                  (cfg.get('run') or {}).get('evaluationScope') != 'code-quality',
          'report': os.path.basename(out), 'bytes': len(body.encode('utf-8')),
          'template': os.path.basename(TEMPLATE_PATH),
          'templateSha256': hashlib.sha256(open(TEMPLATE_PATH, 'rb').read()).hexdigest(),
          'inputs': {e: docs[e]['_path'] for e in ENDS},
          'inputSha256_16': {e: hashlib.sha256(open(docs[e]['_path'], 'rb').read()).hexdigest()[:16]
                             for e in ENDS},
          'summary': island['summary'], 'na': island['na'],
          'semantics': '报告只呈现回执里的数值；N-A 保留分母，不补数、不改写'}
    receipt_write(os.path.join(root, 'receipts', 'report-code-quality.json'), qa)
    print('  报告 %s（%s KB）· 分母 %s 项/端 · N-A 源端 %s 目标端 %s'
          % (out, round(qa['bytes'] / 1024.0), sum(1 for _ in QUALITY_PROBES) + sum(1 for _ in PERF_PROBES),
             len(island['na']['source']), len(island['na']['target'])))
    return 0


def receipt_write(path, doc):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp.%d' % os.getpid()
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- 自测

def _mk_doc(probes, na_probes=(), gate_blocked=(), wall=3.2, gate_requested=True):
    rows = []
    for pid, metrics in probes.items():
        rows.append({'probe': pid, 'desc': pid + ' 说明', 'status': 'OK', 'naReason': None,
                     'metrics': metrics, 'evidence': {'tool': pid + '-tool', 'source': 'local',
                                                      'version': '1.0', 'seconds': 0.4}})
    for pid in na_probes:
        rows.append({'probe': pid, 'desc': pid + ' 说明', 'status': NA_LABEL,
                     'naReason': 'tool-missing: %s 未安装' % pid, 'metrics': {}, 'evidence': {}})
    ok = len(probes)
    return {'contract': METRIC_CONTRACT, 'rows': rows,
            'summary': {'probes': len(rows), 'ok': ok, 'na': len(na_probes),
                        'naProbes': list(na_probes), 'wallSec': wall,
                        'naBreakdown': {p: 'tool-missing' for p in na_probes}},
            'thresholds': {'duplicationPctMax': 3.0}, 'toolAvailability': {'lizard': {'available': True, 'via': 'local'},
                                                                           'semgrep': {'available': False, 'via': None}},
            'installHints': {'semgrep': 'pipx install semgrep'},
            'gate': {'requested': bool(gate_requested), 'checks': [], 'blocked': list(gate_blocked),
                     'verdict': ('NOT-RUN' if not gate_requested
                                 else ('BLOCKED' if gate_blocked else 'PASS'))}}


def _selftest():
    fails = []

    def ck(name, cond):
        print('  %s %s' % ('ok ' if cond else 'FAIL', name))
        if not cond:
            fails.append(name)

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        src = _mk_doc({'size': {'codeLines': 47951, 'files': 210, 'languages': 3, 'commentPerKloc': 134.0},
                       'complexity': {'functions': 2475, 'ccn': {'p50': 2.0, 'p90': 8.0, 'p95': 12.0, 'max': 115},
                                      'overCcn10': 120, 'overParams6': 9, 'longFunctionSharePct': 1.2},
                       'duplication': {'duplicatedPct': 17.7, 'duplicatedPctTokens': 17.0, 'clones': 482,
                                       'duplicatedLines': 10322},
                       'dead-code': {'files': 19, 'exports': 81, 'types': 72, 'dependencies': 0,
                                     'devDependencies': 0, 'unlisted': 14, 'unusedPerKloc': 3.98},
                       'types': {'typeErrors': 0, 'errorsPerKloc': 0.0},
                       'cycles': {'modules': 365, 'cycles': 6, 'orphanModules': 16},
                       'hygiene': {'tsIgnore': 27, 'eslintDisable': 0, 'debugLog': 130, 'todo': 4,
                                   'emptyCatch': 3, 'perKloc': 3.42},
                       'hotspots': {'filesTracked': 194, 'revisions': {'p90': 13.8, 'max': 30},
                                    'top': [{'file': '/x/a.ts', 'revisions': 14, 'maxCcn': 668, 'hotspot': 1.0}]},
                       'artifacts': {'sourceFiles': 208, 'sourceBytes': 4_000_000, 'deps': 4, 'devDeps': 3,
                                     'distBytes': 5_300_000, 'nodeModulesBytes': 151_000_000,
                                     'lockFiles': ['yarn.lock']},
                       'perf-hints': {'bigFiles': 8, 'longFunctionsOver200': 3,
                                      'patternHits': {'syncIo': 5, 'awaitInLoop': 2, 'anyEscape': 40},
                                      'topCcnFunctions': [{'name': 'f', 'file': '/x/a.ts', 'ccn': 115, 'nloc': 400}]},
                        'runtime-perf': {'ends': {'source': {'coldStart': {'totalTimeMean': 812, 'runs': 5,
                                                                           'totalTimeMin': 700, 'totalTimeMax': 900},
                                                   'memory': {'pssTotalKb': 400000},
                                                   'pageFirstFrame': {'meanMs': 2752, 'runs': 3,
                                                                      'minMs': 2612, 'maxMs': 2860,
                                                                      'blankCriterion': 'std>12 ∨ 色数≥300'}},
                                         'target': {'coldStart': {'totalTimeMean': 6138.7, 'runs': 3,
                                                                  'totalTimeMin': 4002, 'totalTimeMax': 8722},
                                                    'pageFirstFrame': {'na': 'pageLaunch.target 未配置'}}},
                                         'baseline': {'na': '未提供线上基线，采用双端对照口径'}},
                        'lint': {'tool': 'oxlint', 'files': 246, 'findings': 443,
                                 'bySeverity': {'warning': 443}, 'findingsPerKloc': 9.24,
                                 'errorsPerKloc': 0.0},
                        'coverage': {'testFiles': 12, 'srcFiles': 208, 'reachableSrcFiles': 96,
                                 'reachableSharePct': 46.15, 'executedCoverage': None},
                        'security': {'semgrep': {'findings': 1, 'bySeverity': {'WARNING': 1}, 'errors': 0},
                                     'gitleaks': {'secrets': 0, 'rc': 0}}},
                      na_probes=(),
                      gate_blocked=['duplication.duplicatedPct=17.7 (> 3.0)'], gate_requested=False)
        tgt = _mk_doc({'size': {'codeLines': 7328, 'files': 173, 'languages': 2, 'commentPerKloc': 9.1},
                       'complexity': {'functions': 637, 'ccn': {'p50': 2.0, 'p90': 10.0, 'p95': 15.0, 'max': 267},
                                      'overCcn10': 40, 'overParams6': 3, 'longFunctionSharePct': 0.6},
                       'duplication': {'duplicatedPct': 6.6, 'duplicatedPctTokens': 5.4, 'clones': 39,
                                       'duplicatedLines': 479},
                       'dead-code': {'files': 109, 'exports': 0, 'types': 0, 'dependencies': 1,
                                     'devDependencies': 6, 'unlisted': 0, 'unusedPerKloc': 15.83},
                       'types': {'typeErrors': 23, 'errorsPerKloc': 3.14},
                       'cycles': {'modules': 97, 'cycles': 0, 'orphanModules': 31},
                       'hygiene': {'tsIgnore': 0, 'eslintDisable': 0, 'debugLog': 0, 'todo': 0,
                                   'emptyCatch': 1, 'perKloc': 0.14},
                       'hotspots': {'filesTracked': 338, 'revisions': {'p90': 6.0, 'max': 17}, 'top': []},
                       'artifacts': {'sourceFiles': 220, 'sourceBytes': 900_000, 'deps': 1, 'devDeps': 8,
                                     'distBytes': 5_700_000, 'lockFiles': ['yarn.lock']},
                       'perf-hints': {'bigFiles': 2, 'longFunctionsOver200': 1,
                                      'patternHits': {'syncIo': 0, 'awaitInLoop': 0, 'anyEscape': 3},
                                      'topCcnFunctions': []},
                       # 两端回执都嵌入同一份设备侧采集结果，各自列只渲染自己那一端
                       'runtime-perf': {'ends': {'source': {'coldStart': {'totalTimeMean': 812, 'runs': 5,
                                                                         'totalTimeMin': 700, 'totalTimeMax': 900},
                                                 'memory': {'pssTotalKb': 400000},
                                                 'pageFirstFrame': {'meanMs': 2752, 'runs': 3,
                                                                    'minMs': 2612, 'maxMs': 2860,
                                                                    'blankCriterion': 'std>12 ∨ 色数≥300'}},
                                                'target': {'coldStart': {'totalTimeMean': 6138.7, 'runs': 3,
                                                                         'totalTimeMin': 4002, 'totalTimeMax': 8722},
                                                           'pageFirstFrame': {'na': 'pageLaunch.target 未配置'}}},
                                        'baseline': {'na': '未提供线上基线，采用双端对照口径'}}},
                      na_probes=('lint', 'coverage', 'security'),
                      gate_blocked=['duplication.duplicatedPct=6.6 (> 3.0)'])
        for d, name in ((src, 'code-quality-source.json'), (tgt, 'code-quality-target.json')):
            receipt_write(os.path.join(td, 'receipts', name), d)
        cfg = {'run': {'id': 'unit-test', 'scopeNote': '范围说明', 'footNote': '脚注'},
               'ends': {'source': {'label': 'repo-a', 'receipt': 'receipts/code-quality-source.json'},
                        'target': {'label': 'repo-b', 'receipt': 'receipts/code-quality-target.json'}}}
        receipt_write(os.path.join(td, 'cfg.json'), cfg)
        template = open(TEMPLATE_PATH, encoding='utf-8').read()
        docs = {'source': src, 'target': tgt}
        body, island = build_html(cfg, docs, template)

        ck('所有占位符都已替换',
           not any(t in body for t in ('__KPI__', '__DENOM__', '__QUALITY__', '__PERF__', '__LIMITS__',
                                       '__METHOD__', '__DATA_ISLAND__', '__HEADER_META__',
                                       '__HEADER_BADGES__', '__FOOT_NOTE__', '__TOP_LINKS__')))
        ck('标题通用（不带轮次标识；run.id 只在正文元信息里）',
           '<title>代码质量与性能评估报告</title>' in body
           and 'unit-test' not in body.split('<title>')[1].split('</title>')[0])
        ck('KPI 双端数值来自回执', '47,951' in body and '7,328' in body)
        ck('KPI 源/目标两行同列对齐（列头指标名 + 行头端别）',
           '<div class="kpi2">' in body and body.count('<div class="kpi2-h">') == 6
           and '<div class="kpi2-end">源端' in body and '<div class="kpi2-end">目标端' in body
           and body.index('<div class="kpi2-end">源端') < body.index('<div class="kpi2-end">目标端'))
        ck('左导航总览组 KPI 在 A 之前', body.index('href="#kpi"') < body.index('href="#a"'))
        ck('N-A 项在分母表与 D 段都出现', body.count('security') >= 2 and 'tool-missing' in body)
        ck('空值显示 N-A 而不是 0', 'class="na">N-A' in body)
        ck('运行时性能有回执时展示冷启动/内存', '812ms' in body and 'PSS 391 MB' in body)
        ck('页面首帧与 Activity 首帧分列，各列只渲染自己那一端（缺失端显示原因）',
           '页面首帧 2752ms' in body and '页面首帧 pageLaunch.target 未配置' in body
           and body.count('页面首帧 2752ms') == 1)
        ck('双端对照表按端拆列并给出倍率（不是两列同一个数）',
           'C.3.1 双端对照' in body and 'Activity 首帧（am start -W 均值）' in body
           and '7.56×' in body)
        # 每端一列：源端列里不该出现「target：」这种把双端塞进同一格的旧行为
        ck('C.3 每列只渲染自己那一端（不重复双端）',
           'target ：' not in body and 'source ：' not in body
           and '<b>target</b>' not in body.split('C.3 运行时性能')[1].split('C.4')[0])
        ck('线上基线缺失时给原因而不是裸 JSON', '未提供线上基线' in body and '&quot;na&quot;' not in body)
        ck('运行时性能缺失时给出采集命令', 'perf_baseline.py' in body)
        ck('覆盖率行显示静态可达性', '46.15' in body and '96' in body and '不等于执行覆盖率' in body)
        ck('阈值裁决状态进入徽章', 'BLOCKED' in body)
        ck('未启用裁决时不写成「超标」，只说越线数量',
           '未启用裁决' in body and '超标' not in body)
        ck('缺失工具安装指引列出', 'pipx install semgrep' in body)
        ck('lint 行显示实际 linter 与按严重度计数',
           'oxlint' in body and 'warning 443' in body)
        ck('安全扫描行紧凑渲染（不贴原始 JSON）',
           '1 条（WARNING 1）' in body and '&quot;findings&quot;' not in body)
        ck('目标端 lint 缺失时仍显示 N-A 而不是 0',
           body.count('class="na">N-A') >= 2)
        ck('不可比边界被披露', '跨端不可直接互比' in body and '不构成性能结论' in body)
        ck('诊断声明在质量指标之前', body.index('诊断口径') < body.index('<h2 id="b"'))
        ck('数据岛可解析且与摘要一致', json.loads(body.split('id="data-island">')[1]
                                                  .split('</script>')[0].replace('<\\/', '</'))['na']['target']
           == ['lint', 'coverage', 'security'])
        ck('热点表与高复杂度函数表渲染', 'a.ts' in body and 'CCN' in body)
        # 跨报告入口：单报告范围（scope=code-quality）整块隐藏；综合范围按 run.reports 出链
        ck('单报告范围不出现跨报告入口', 'class="xlinks"' not in body and '其他报告' not in body)
        cfg_multi = json.loads(json.dumps(cfg))
        cfg_multi['run']['evaluationScope'] = 'full'
        cfg_multi['run']['reports'] = {'ui': 'report-ui.html', 'summary': 'report.html'}
        body2, _ = build_html(cfg_multi, docs, template, {'configPath': os.path.join(td, 'cfg.json'),
                                                          'outPath': os.path.join(td, 'report-code-quality.html')})
        ck('综合范围默认出四份报告互链（run.reports 只覆写文件名）',
           'class="xlinks"' in body2 and 'href="report-ui.html"' in body2 and 'href="report.html"' in body2
           and 'href="report-functional.html"' in body2)
        # fail-closed：契约不符或缺行时不产出报告
        import subprocess
        bad = dict(cfg)
        bad['ends']['source']['receipt'] = 'receipts/missing.json'
        receipt_write(os.path.join(td, 'bad.json'), bad)
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--config', os.path.join(td, 'bad.json')],
                           capture_output=True, text=True)
        ck('回执缺失 → 退出码 1 且不产出报告', r.returncode == 1 and 'fail-closed' in r.stderr
           and not os.path.exists(os.path.join(td, 'report-code-quality.html')))
        wrong = _mk_doc({'size': {'codeLines': 1}})
        wrong['contract'] = 'other-v1'
        receipt_write(os.path.join(td, 'receipts', 'wrong.json'), wrong)
        bad2 = {'run': {}, 'ends': {'source': {'receipt': 'receipts/wrong.json'},
                                    'target': {'receipt': 'receipts/code-quality-target.json'}}}
        receipt_write(os.path.join(td, 'bad2.json'), bad2)
        r2 = subprocess.run([sys.executable, os.path.abspath(__file__), '--config', os.path.join(td, 'bad2.json')],
                            capture_output=True, text=True)
        ck('契约不符 → 拒绝生成', r2.returncode == 1 and '契约' in r2.stderr)
    print('SELF-TEST %s（%d 项失败）' % ('PASS' if not fails else 'FAIL', len(fails)))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
