#!/usr/bin/env python3
"""x2x-eval · 代码质量指标（工具调用入口，**尚未接入评估流水线**）。

定位：把通用代码质量指标（规模、复杂度、重复率、死代码、lint/类型密度、覆盖率、
依赖环、安全与变更热点）统一成「一条命令 → 一份机器可读回执」。本脚本只做三件事：
调用外部工具、解析成标准指标、如实记录取不到数的原因。它不参与 UI 还原度或功能
还原度的任何评分，也不被报告与门禁读取（接入是后续单独确认的事）。

纪律（与技能既有口径一致）：
  - **不编造**：工具缺失、超时、解析失败一律记 `status=N-A` 并留在分母里，
    填 0 或悄悄剔除都不允许；每个指标都带证据（命令、工具版本、耗时、原始报告路径）。
  - **不写脏被扫目录**：所有报告写到临时目录；默认不把被扫项目的工具配置当成本脚本的配置
    （见 `--project-config`），避免「用项目自己的宽松配置量出好看的分」。
  - **可复现**：同一输入两次运行，除生成时刻、单条命令耗时与临时报告目录外逐字段一致；
    要连报告路径也一致，用 `--scratch` 固定临时目录。
  - **npx 回退**：本地没有该命令时可用 `npx --yes <pkg>` 现取现用，回执里标
    `source=npx-unpinned`（未固定版本的注册表包，供应链风险由使用者判断）；
    `--no-npx` 关闭这条回退。

用法：
  python3 code_quality_metrics.py --paths <dir>[,<dir>…] [--out <回执.json>]
                                  [--only size,complexity,duplication,…] [--list]
                                  [--config eval-config.json]   # 读可选 codeQuality 段
                                  [--gate]                      # 超阈值即退出码 2
                                  [--self-test]
产物：默认写到第一个被扫目录的 `receipts/code-quality-metrics.json`
      （contract `code-quality-metrics-v1`）；扫只读的源项目时请显式 `--out` 指到轮次目录外。
退出码：0=全部探测有结论（含 N/A）/ 1=运行错误 / 2=`--gate` 下有指标超阈值。
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

CONTRACT = 'code-quality-metrics-v1'
NA = 'N-A'
OK = 'OK'

# 预注册阈值（可被 --config 的 codeQuality.thresholds 覆写；轮内不得下调）
DEFAULT_THRESHOLDS = {
    'duplicationPctMax': 3.0,      # 参考 Sonar way「新代码重复率 ≤3%」，此处按全量口径给警戒线
    'coverageLinesMin': 80.0,      # 参考 Sonar way「新代码覆盖率 ≥80%」
    'ccnP90Max': 15.0,             # 函数圈复杂度 P90 上限
    'longFunctionSharePctMax': 5.0,  # 超 100 行的函数占比
}

# 探测项：id → (说明, 主工具, 备选工具)
PROBES = [
    ('size', '代码规模（行数/文件数，按语言）', 'scc', ['tokei', 'cloc']),
    ('complexity', '函数级圈复杂度与长度（lizard）', 'lizard', []),
    ('duplication', '重复代码占比（jscpd）', 'jscpd', []),
    ('dead-code', '未用文件/导出/依赖（knip，JS/TS）', 'knip', []),
    ('lint', 'lint 违规密度（项目 eslint → ruff → 零配置 oxlint）', 'eslint', ['ruff', 'oxlint']),
    ('types', '类型错误密度（tsc --noEmit）', 'tsc', []),
    ('coverage', '测试覆盖率（读既有覆盖率报告）', None, []),
    ('cycles', '依赖环与孤立模块（dependency-cruiser 或 madge）', 'depcruise', ['madge']),
    ('security', '安全规则命中与密钥泄漏（semgrep / gitleaks）', 'semgrep', ['gitleaks']),
    ('hotspots', '变更热点（git 既有 × 复杂度，纯本地）', 'git', []),
    ('artifacts', '产物与依赖规模（体积/文件数/依赖数，纯本地）', None, []),
    ('perf-hints', '静态性能线索（大文件、超长函数、同步 IO、循环内 await）', None, []),
    ('hygiene', '工程卫生（ts-ignore、eslint-disable、调试输出、待办标记）', None, []),
    ('runtime-perf', '运行时性能（读 perf_baseline.py 的采集回执）', None, []),
]

WATCHED_TOOLS = ('scc', 'tokei', 'cloc', 'lizard', 'jscpd', 'knip', 'eslint', 'ruff',
                 'tsc', 'depcruise', 'madge', 'semgrep', 'gitleaks', 'git')

# 缺失工具的安装指引（回执里只列本次真缺的那些）
INSTALL_HINTS = {
    'scc': 'brew install scc', 'tokei': 'brew install tokei', 'cloc': 'brew install cloc',
    'lizard': 'python3 -m pip install lizard（或 brew install lizard）',
    'jscpd': 'npm i -g jscpd', 'knip': 'npm i -g knip',
    'eslint': '在被扫项目内 npm i -D eslint（规则集属于项目，全局装也仍需项目配置）',
    'ruff': 'pipx install ruff', 'tsc': 'npm i -g typescript',
    'depcruise': 'npm i -g dependency-cruiser', 'madge': 'npm i -g madge',
    'semgrep': 'pipx install semgrep', 'gitleaks': 'brew install gitleaks',
}
PROBE_IDS = [p[0] for p in PROBES]
SRC_EXTS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.vue', '.svelte', '.html', '.css',
            '.css', '.less', '.scss', '.py', '.go', '.rs', '.java', '.kt', '.swift')
SKIP_DIRS = ('node_modules', '.git', 'dist', 'build', 'pack', 'coverage', '.next', 'out',
             '__pycache__', '.nyc_output', 'vendor')
DESC = {p[0]: p[1] for p in PROBES}


# ---------------------------------------------------------------- 基础工具

def _json_from(text):
    """从可能被日志/警告污染的标准输出里取出第一个 JSON 值。

    实测 dependency-cruiser 全局安装时会先往 stdout 打一段 WARNING 横幅，直接
    json.loads 会失败；工具自身的告警不该让指标变成「解析失败」。取不到返回 None。"""
    if not text:
        return None
    dec = json.JSONDecoder()
    starts = [i for i in (text.find('{'), text.find('[')) if i >= 0]
    for i in sorted(starts):
        try:
            obj, _end = dec.raw_decode(text[i:])
            return obj
        except Exception:
            continue
    return None


def _module_importable(mod):
    """当前解释器能否 import 某个模块（决定 `-m` 回退是否可用）。"""
    import importlib.util
    try:
        return importlib.util.find_spec(mod) is not None
    except Exception:
        return False


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime())


def receipt_write(path, doc):
    """原子写（临时文件 + os.replace），避免中断留下半份 JSON。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp.%d' % os.getpid()
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
        f.write('\n')
    os.replace(tmp, path)


def load_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def percentile(vals, p):
    """线性插值分位数（p ∈ 0..1）；空列表返回 None。"""
    if not vals:
        return None
    s = sorted(vals)
    if len(s) == 1:
        return float(s[0])
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return float(s[lo] + (s[hi] - s[lo]) * (k - lo))


def percentiles(vals, ps=(0.5, 0.9, 0.95)):
    return {'n': len(vals), 'mean': round(statistics.mean(vals), 3) if vals else None,
            **{'p%d' % int(p * 100): (round(percentile(vals, p), 3) if vals else None) for p in ps},
            'max': round(max(vals), 3) if vals else None}


def sha16(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:16]


class Probe:
    """一次探测的结果容器：状态 + 指标 + 证据。N-A 时必须写原因，不留空值。"""

    def __init__(self, pid):
        self.id = pid
        self.desc = DESC[pid]
        self.status = NA
        self.naReason = 'not-run'
        self.metrics = {}
        self.evidence = {}

    def ok(self, metrics, evidence, note=None):
        self.status = OK
        self.naReason = None
        self.metrics = metrics
        self.evidence = evidence
        if note:
            self.evidence['note'] = note
        return self

    def na(self, reason, evidence=None):
        self.status = NA
        self.naReason = reason
        self.evidence = dict(evidence or {})
        return self

    def as_row(self):
        return {'probe': self.id, 'desc': self.desc, 'status': self.status,
                'naReason': self.naReason, 'metrics': self.metrics, 'evidence': self.evidence}


class Runner:
    """外部命令执行器：统一超时、临时目录、命令与版本的留痕。"""

    def __init__(self, ctx):
        self.ctx = ctx

    def resolve(self, name):
        """返回 (argv 前缀, source)。优先级：被扫项目自带的 node_modules/.bin → PATH → 模块回退 → npx。

        项目自带版本优先是有验证理由的：dependency-cruiser 全局安装时找不到 TypeScript
        转译器（它只在**自己**的安装目录里找），扫 TS 项目会得到 0 模块的假干净结果；
        用项目本地的安装就能解析。"""
        local_bin = os.path.join(self.ctx.get('projectRoot') or '', 'node_modules', '.bin', name)
        if os.path.exists(local_bin) and os.access(local_bin, os.X_OK):
            return [local_bin], 'project-local'
        if shutil.which(name):
            return [name], 'local'
        # onlyPathTools：自测里只用桩目录，避免「本机恰好装了 ruff/semgrep」让断言随环境漂移
        if not self.ctx.get('onlyPathTools'):
            found = find_user_bin(name, self.ctx.get('extraBins') or ())
            if found:
                return [found], 'user-bin'
            mod = MODULE_FALLBACK.get(name)
            if mod and _module_importable(mod[-1]):
                return [sys.executable] + mod, 'python-module'
        pkg = NPX_PACKAGES.get(name)
        if pkg and self.ctx.get('npx', True) and shutil.which('npx'):
            return ['npx', '--yes', pkg], 'npx-unpinned'
        return None, None

    def run(self, name, args, cwd=None, timeout=None, stdin=None):
        argv, source = self.resolve(name)
        if argv is None:
            return {'missing': True, 'tool': name, 'cmd': [name] + list(args)}
        cmd = argv + list(args)
        env = None
        # 绝对路径调用（项目 node_modules/.bin 或 pip --user 目录）时把它的目录并进 PATH：
        # 实测 pip 版 semgrep 的入口脚本会 execvp('pysemgrep')，PATH 里没有就报
        # 「No such file or directory」——工具找不到自己的同伴
        if os.path.isabs(cmd[0]):
            env = dict(os.environ, PATH=os.path.dirname(cmd[0]) + os.pathsep + os.environ.get('PATH', ''))
        t0 = time.time()
        try:
            p = subprocess.run(cmd, cwd=cwd, timeout=timeout or self.ctx['timeoutSec'],
                               capture_output=True, text=True, input=stdin, env=env)
            out, err, rc = p.stdout, p.stderr, p.returncode
        except subprocess.TimeoutExpired:
            return {'timeout': True, 'tool': name, 'cmd': cmd, 'source': source,
                    'seconds': round(time.time() - t0, 1)}
        except Exception as e:                       # 命令本身跑不起来（权限/ENOEXEC 等）
            return {'error': str(e)[:200], 'tool': name, 'cmd': cmd, 'source': source}
        return {'missing': False, 'tool': name, 'cmd': cmd, 'source': source,
                'rc': rc, 'stdout': out, 'stderr': err, 'seconds': round(time.time() - t0, 1)}

    def version(self, name):
        r = self.run(name, ['--version'], timeout=60)
        if r.get('missing') or r.get('timeout') or r.get('error') or r.get('rc') not in (0, None):
            return r.get('tool') and (r.get('missing') and 'missing' or 'unknown')
        text = (r.get('stdout') or r.get('stderr') or '').strip().splitlines()
        return text[0][:120] if text else 'unknown'


MODULE_FALLBACK = {'lizard': ['-m', 'lizard'],      # 命令不在 PATH 但模块可导入时用
                   'semgrep': ['-m', 'semgrep']}
# pip --user / pipx 装的可执行文件常常不在 PATH 上（实测 lizard 落在 ~/Library/Python/3.9/bin），
# 所以除了 which()，还要按惯例安装目录再找一遍
USER_BIN_GLOBS = ('~/.local/bin', '~/Library/Python/*/bin', '~/.pyenv/shims')

def find_user_bin(name, extra_dirs=()):
    '''在 PATH 之外的常见安装目录里找命令；返回绝对路径或 None。'''
    import glob as _glob
    for pat in tuple(extra_dirs) + USER_BIN_GLOBS:
        for d in _glob.glob(os.path.expanduser(pat)):
            cand = os.path.join(d, name)
            if os.path.exists(cand) and os.access(cand, os.X_OK):
                return cand
    return None


NPX_PACKAGES = {'jscpd': 'jscpd', 'knip': 'knip', 'eslint': 'eslint', 'lizard': None,
                'depcruise': 'dependency-cruiser', 'madge': 'madge', 'scc': None,
                'tokei': None, 'cloc': None, 'tsc': 'typescript', 'semgrep': None,
                'gitleaks': None, 'ruff': None, 'git': None}


# ---------------------------------------------------------------- 各探测项

def probe_size(ctx, run):
    """规模类工具按 scc → tokei → cloc 顺序取第一个能跑的（口径不同，回执里记用了哪个）。"""
    for tool in ('scc', 'tokei', 'cloc'):
        args = {'scc': ['--format', 'json'], 'tokei': ['--output', 'json'], 'cloc': ['--json']}[tool]
        r = _run_paths(run, tool, args, ctx)
        if r.get('missing') or r.get('timeout') or r.get('error') or r.get('rc') not in (0, None):
            continue
        parsed = {'scc': _parse_scc, 'tokei': _parse_tokei, 'cloc': _parse_cloc}[tool](r['stdout'])
        if parsed:
            return Probe('size').ok(parsed, {'tool': tool, 'source': r['source'],
                                             'version': run.version(tool), 'seconds': r['seconds'],
                                             'cmd': r['cmd']})
    return Probe('size').na('tool-missing-or-failed: scc/tokei/cloc 均不可用')


def project_root_of(path):
    """被扫目录所在项目的根：向上找 package.json / tsconfig.json / .git，找不到就返回原目录。

    knip、eslint、tsc 都要在项目根跑才认得入口与配置；只把 `src` 传给脚本时若按 `src`
    当项目根，它们会直接失败或给出假结果。"""
    selected = os.path.realpath(path)
    home = os.path.realpath(os.path.expanduser('~'))
    d = selected
    while True:
        parent = os.path.dirname(d)
        # A personal package.json must not turn a detached module into a scan of HOME.
        if d == home or parent == d:
            return selected
        if any(os.path.exists(os.path.join(d, f)) for f in ('package.json', 'tsconfig.json', '.git')):
            return d
        d = parent


def kloc_of(ctx, run):
    """每千行的分母。规模探测（size）没在本次范围里时按需补跑一次，并在证据里注明；
    拿不到行数就返回 None——密度记 N/A，不按「1 行」兜底，免得凭空造出巨大或极小的密度。"""
    if ctx.get('codeLines') is None:
        row = probe_size(ctx, run)
        if row.status == OK:
            ctx['codeLines'] = row.metrics.get('codeLines')
            ctx['klocVia'] = 'size-probe-auto-run'
        else:
            ctx['klocVia'] = 'unavailable:' + (row.naReason or '')
    cl = ctx.get('codeLines')
    return (cl / 1000.0) if cl else None


def _run_paths(run, tool, args, ctx):
    return run.run(tool, args + ctx['paths'])


def _parse_scc(text):
    rows = _json_from(text)
    if not isinstance(rows, list):
        return None
    per, tot = {}, {'files': 0, 'code': 0, 'comment': 0, 'blank': 0, 'complexity': 0}
    for x in rows:
        if not isinstance(x, dict) or x.get('Name') == 'total':
            continue
        name = x.get('Name', '?')
        # scc 的 Files 是逐文件明细数组，文件数在 Count 里
        cnt = x.get('Count')
        fl = x.get('Files')
        files = cnt if isinstance(cnt, int) else (len(fl) if isinstance(fl, list) else 0)
        per[name] = {'files': files, 'code': x.get('Code', 0),
                     'comment': x.get('Comment', 0), 'blank': x.get('Blank', 0)}
        for k in ('files', 'code', 'comment', 'blank'):
            tot[k] += per[name][k] or 0
        tot['complexity'] += x.get('Complexity', 0) or 0
    if not per:
        return None
    comment_lines = sum(v['comment'] for v in per.values())
    body = tot['code'] or 1
    return {'languages': len(per), 'files': tot['files'], 'codeLines': tot['code'],
            'sccComplexityPerFile': round(tot['complexity'] / max(tot['files'], 1), 2),
            'commentLines': tot['comment'], 'blankLines': tot['blank'],
            'commentPerKloc': round(comment_lines * 1000.0 / body, 1),
            'byLanguage': {k: v['code'] for k, v in sorted(per.items(), key=lambda kv: -kv[1]['code'])[:10]}}


def _parse_tokei(text):
    d = _json_from(text)
    per = {k: v for k, v in d.items() if isinstance(v, dict) and k != 'Total'}
    if not per:
        return None
    tot = sum(v.get('code', 0) for v in per.values())
    com = sum(v.get('comments', 0) for v in per.values())
    return {'languages': len(per), 'files': sum(v.get('reports', 0) for v in per.values()),
            'codeLines': tot, 'commentLines': com, 'blankLines': sum(v.get('blanks', 0) for v in per.values()),
            'commentPerKloc': round(com * 1000.0 / (tot or 1), 1),
            'byLanguage': {k: v.get('code', 0) for k, v in sorted(per.items(), key=lambda kv: -kv[1].get('code', 0))[:10]}}


def _parse_cloc(text):
    d = _json_from(text)
    per = {k: v for k, v in d.items() if isinstance(v, dict) and k not in ('header', 'SUM')}
    if not per:
        return None
    tot = sum(v.get('code', 0) for v in per.values())
    com = sum(v.get('comment', 0) for v in per.values())
    return {'languages': len(per), 'files': sum(v.get('nFiles', 0) for v in per.values()),
            'codeLines': tot, 'commentLines': com, 'blankLines': sum(v.get('blank', 0) for v in per.values()),
            'commentPerKloc': round(com * 1000.0 / (tot or 1), 1),
            'byLanguage': {k: v.get('code', 0) for k, v in sorted(per.items(), key=lambda kv: -kv[1].get('code', 0))[:10]}}


def _lizard_functions(text):
    """lizard --csv → 函数列表（name/file/nloc/ccn/params）。

    实测 lizard 1.26 的 `--csv` **没有表头**，列序固定为
    `nloc,ccn,token,param,length,ID,path,function,signature,start,end`；
    个别版本/发行会带表头。两种都吃：首行含列名时按列名取，否则按列序取。"""
    fns = []
    lines = (text or '').splitlines()
    if not lines:
        return fns
    header = [h.strip().lower() for h in next(csv.reader(io.StringIO(lines[0])), [])]
    named = 'ccn' in header and 'nloc' in header
    rows = csv.reader(io.StringIO('\n'.join(lines[1:] if named else lines)))
    for row in rows:
        if not row:
            continue
        try:
            if named:
                g = lambda k: row[header.index(k.lower())] if k.lower() in header else ''
                nloc, ccn, par = g('nloc'), g('ccn'), g('parameter_count')
                name = g('ID')
                loc = g('location')
                path = re.split(r':\d+', loc)[0].strip('"') if loc else ''
            else:
                if len(row) < 7:
                    continue
                nloc, ccn, par, name, path = row[0], row[1], row[3], row[5], row[6]
            fns.append({'name': name.strip('"'), 'file': path.strip('"'),
                        'nloc': int(float(nloc)), 'ccn': int(float(ccn)),
                        'params': int(float(par))})
        except Exception:
            continue
    return fns


def probe_complexity(ctx, run):
    r = _run_paths(run, 'lizard', ['--csv', '-C', '0'], ctx)
    if r.get('missing'):
        return Probe('complexity').na('tool-missing: lizard（pip install lizard）')
    if r.get('timeout') or r.get('error'):
        return Probe('complexity').na('tool-timeout' if r.get('timeout') else 'tool-error: ' + r.get('error', ''),
                                      {'cmd': r.get('cmd')})
    fns = _lizard_functions(r.get('stdout') or '')
    if not fns:
        return Probe('complexity').na('parse-failed-or-empty: lizard 没有输出任何函数',
                                      {'cmd': r['cmd'], 'stderr': (r.get('stderr') or '')[:300]})
    ccn = [f['ccn'] for f in fns]
    nloc = [f['nloc'] for f in fns]
    per_file = {}
    for f in fns:
        per_file.setdefault(f['file'], []).append(f['ccn'])
    ctx['fns'] = fns
    ctx['ccnByFile'] = {k: max(v) for k, v in per_file.items()}
    return Probe('complexity').ok(
        {'functions': len(fns), 'ccn': percentiles(ccn), 'nlocPerFunction': percentiles(nloc),
         'overCcn10': sum(1 for c in ccn if c > 10),
         'overParams6': sum(1 for f in fns if f['params'] > 6),
         'longFunctions': sum(1 for n in nloc if n > 100),
         'longFunctionSharePct': round(100.0 * sum(1 for n in nloc if n > 100) / len(nloc), 2)},
        {'tool': 'lizard', 'source': r['source'], 'version': run.version('lizard'),
         'seconds': r['seconds'], 'cmd': r['cmd'], 'outputSha256_16': sha16(r['stdout'])})


def probe_duplication(ctx, run):
    out = os.path.join(ctx['scratch'], 'jscpd')
    r = _run_paths(run, 'jscpd', ['-r', 'json', '--output', out,
                                 '--min-tokens', str(ctx.get('minTokens', 50)),
                                 '--ignore', ctx.get('ignore', '**/node_modules/**,**/dist/**,**/build/**')], ctx)
    if r.get('missing'):
        return Probe('duplication').na('tool-missing: jscpd（npx --yes jscpd）')
    rep = load_json(os.path.join(out, 'jscpd-report.json'), None)
    if r.get('timeout'):
        return Probe('duplication').na('tool-timeout', {'cmd': r.get('cmd')})
    if not isinstance(rep, dict) or 'statistics' not in rep:
        return Probe('duplication').na('parse-failed: 没有 jscpd-report.json',
                                       {'cmd': r.get('cmd'), 'rc': r.get('rc'),
                                        'stderr': (r.get('stderr') or '')[:300]})
    st = rep.get('statistics', {}).get('total', {})
    ctx['dupReport'] = os.path.join(out, 'jscpd-report.json')
    return Probe('duplication').ok(
        {'duplicatedPct': round(float(st.get('percentage') or 0), 3),
         'duplicatedPctTokens': round(float(st.get('percentageTokens') or 0), 3),
         'clones': st.get('clones'), 'duplicatedLines': st.get('duplicatedLines'),
         'sources': st.get('sources')},
        {'tool': 'jscpd', 'source': r['source'], 'version': run.version('jscpd'),
         'seconds': r['seconds'], 'cmd': r['cmd'], 'report': ctx['dupReport'],
         'note': '词法克隆：同逻辑换写法测不出；副本漂移后也不再判为重复'})


def probe_dead_code(ctx, run):
    if not ctx.get('projectConfig'):
        return Probe('dead-code').na('needs-project-config: knip 依赖被扫项目的入口与插件配置，'
                                     '须显式 --project-config 才运行（避免用错入口得出假的「未用代码」）')
    r = run.run('knip', ['--reporter', 'json'], cwd=ctx['projectRoot'])
    if r.get('missing'):
        return Probe('dead-code').na('tool-missing: knip')
    if r.get('timeout') or r.get('rc') not in (0, 1, None):
        return Probe('dead-code').na('tool-timeout' if r.get('timeout') else 'tool-failed rc=%s' % r.get('rc'),
                                     {'cmd': r['cmd']})
    d = _json_from(r['stdout'])
    if not isinstance(d, dict):
        return Probe('dead-code').na('parse-failed: knip --reporter json 输出不可解析', {'cmd': r['cmd']})
    keys = ('files', 'exports', 'types', 'enumMembers', 'dependencies', 'devDependencies', 'unlisted')
    counts = {}
    for it in d.get('issues', []):
        for k in keys:
            if isinstance(it.get(k), list):
                counts[k] = counts.get(k, 0) + len(it[k])
    total = sum(counts.values())
    k = kloc_of(ctx, run)
    ev = {'tool': 'knip', 'source': r['source'], 'version': run.version('knip'),
          'seconds': r['seconds'], 'cmd': r['cmd'],
          'exitCodeMeaning': 'knip 有问题即 exit 1，非错误'}
    if ctx.get('klocVia') == 'size-probe-auto-run':
        ev['denominatorNote'] = '规模探测不在本次范围，为算密度自动补跑了一次 size'
    return Probe('dead-code').ok(dict(counts, unusedPerKloc=(round(total / k, 2) if k else None)), ev)


LANG_EXTS = {'eslint': ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.vue', '.svelte'),
               'oxlint': ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.vue', '.svelte'),
               'ruff': ('.py',)}


def _applies(name, root, ctx):
    '''该 linter 在这份代码上有没有东西可测；没有就跳过，别把「没测」记成「0 命中」。'''
    exts = LANG_EXTS.get(name)
    if not exts:
        return True
    for base in list(ctx['paths']) + [root]:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            if any(f.endswith(exts) for f in filenames):
                return True
    return False


def _lint_attempt(run, name, args, root, ctx):
    """跑一个 lint 工具，返回 (结果, 说明)。说明里带上 rc/缺失原因，N-A 时能看出是哪一步断的。"""
    r = run.run(name, args, cwd=root)
    if r.get('missing'):
        return None, '%s: 未安装' % name
    if r.get('timeout'):
        return None, '%s: 超时 %ss' % (name, r.get('seconds'))
    if r.get('error'):
        return None, '%s: 无法执行 %s' % (name, r['error'])
    if r.get('rc') not in (0, 1, None):
        lines = [l.strip() for l in (r.get('stderr') or r.get('stdout') or '').splitlines() if l.strip()]
        hint = next((l for l in lines if re.search(r'couldn\'t|cannot|not found|error|failed|no config',
                                                   l, re.I) and not l.startswith('Oops')),
                    lines[0] if lines else '')
        return r, '%s: rc=%s %s' % (name, r.get('rc'), hint[:150])
    return r, '%s: rc=%s' % (name, r.get('rc'))


LINT_CANDIDATES = [
    # (工具, 参数, 输出形状, 规则来源)  —— 依次尝试，第一个能解析出结果的即用
    ('eslint', ['-f', 'json', '.'], 'eslint', 'project-config（规则集来自被扫项目）'),
    ('ruff', ['check', '--output-format', 'json', '.'], 'ruff', 'project-config（规则集来自被扫项目）'),
    ('oxlint', ['--format', 'json', '.'], 'oxlint', 'own-defaults（零配置，不读被扫项目配置）'),
]


def _lint_parse(shape, text):
    """按工具输出形状取诊断列表；取不到返回 None（换下一个候选，而不是记 0）。"""
    d = _json_from(text)
    if shape == 'eslint' and isinstance(d, list):
        return ([{'severity': 'error'}] * 0 if not d else
                [{'severity': 'error', 'n': x.get('errorCount', 0), 'w': x.get('warningCount', 0)}
                 for x in d if isinstance(x, dict)]), len(d)
    if shape == 'ruff' and isinstance(d, list):
        return [{'severity': x.get('severity', 'unknown')} for x in d if isinstance(x, dict)], None
    if shape == 'oxlint' and isinstance(d, dict) and isinstance(d.get('diagnostics'), list):
        return d['diagnostics'], d.get('number_of_files')
    if shape == 'oxlint' and isinstance(d, list):
        return d, None
    return None, None


def probe_lint(ctx, run):
    if not ctx.get('projectConfig'):
        return Probe('lint').na('needs-project-config: lint 规则集属于被扫项目，须显式 --project-config')
    root = ctx['projectRoot']
    attempts = []
    for name, args, shape, ruleset in LINT_CANDIDATES:
        if name == 'eslint' and not os.path.exists(os.path.join(root, 'package.json')):
            attempts.append('eslint: 项目没有 package.json，跳过')
            continue
        if not _applies(name, root, ctx):
            attempts.append('%s: 范围内没有它负责的语言文件，跳过' % name)
            continue
        r, note = _lint_attempt(run, name, args, root, ctx)
        attempts.append(note)
        if r is None:
            continue
        diags, nfiles = _lint_parse(shape, r['stdout'])
        if diags is None:
            attempts.append('%s: 输出不可解析（rc=%s）' % (name, r.get('rc')))
            continue
        sev = {}
        for x in diags:
            if x.get('n') is not None:                      # eslint 的文件级汇总
                sev['error'] = sev.get('error', 0) + int(x['n'])
                sev['warning'] = sev.get('warning', 0) + int(x['w'] or 0)
            else:
                sev[x.get('severity', 'unknown')] = sev.get(x.get('severity', 'unknown'), 0) + 1
        errors = sev.get('error', 0)
        total = sum(sev.values())
        k = kloc_of(ctx, run)
        metrics = {'findings': total, 'bySeverity': sev, 'tool': name,
                   'files': nfiles, 'findingsPerKloc': (round(total / k, 2) if k else None),
                   'errorsPerKloc': (round(errors / k, 2) if k else None)}
        ev = {'tool': name, 'source': r['source'], 'version': run.version(name),
              'seconds': r['seconds'], 'cmd': r['cmd'], 'projectRoot': root, 'ruleset': ruleset}
        if attempts:
            ev['attempts'] = [a for a in attempts if a]
        return Probe('lint').ok(metrics, ev)
    return Probe('lint').na('no-lint-runner: ' + '；'.join(a for a in attempts if a),
                           {'projectRoot': root, 'attempts': attempts})


def probe_types(ctx, run):
    root = ctx['projectRoot']
    if not os.path.exists(os.path.join(root, 'tsconfig.json')):
        return Probe('types').na('no-tsconfig: 被扫目录没有 tsconfig.json，类型密度不适用')
    r = run.run('tsc', ['--noEmit', '--pretty', 'false'], cwd=root, timeout=ctx['timeoutSec'])
    if r.get('missing'):
        return Probe('types').na('tool-missing: tsc')
    if r.get('timeout'):
        return Probe('types').na('tool-timeout: tsc --noEmit', {'cmd': r['cmd']})
    text = (r.get('stdout') or '') + (r.get('stderr') or '')
    n = len(re.findall(r'error TS\d+', text))
    k = kloc_of(ctx, run)
    return Probe('types').ok({'typeErrors': n, 'errorsPerKloc': (round(n / k, 2) if k else None)},
                             {'tool': 'tsc', 'source': r['source'], 'version': run.version('tsc'),
                              'seconds': r['seconds'], 'cmd': r['cmd'], 'rc': r.get('rc')})


TEST_FILE_RE = re.compile(r'(^|/)(tests?|__tests__)/|\.test\.|_test\.|^test[-_.]', re.I)
# 测试里以字符串形式引用的源码路径（vm 加载、fixture 表、构建期注入都算）
STRING_PATH_RE = re.compile(r"""['"]((?:\.{0,2}/|src/|pages/|components/)[^'"\n]*?\.(?:ts|tsx|js|jsx|mjs|cjs|mts))['"]""")
IMPORT_RE = re.compile(r'(?:from\s+|import\s+|require\s*\(\s*)[\'"](\.[^\'"]+)[\'"]')
CODE_EXTS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.mts')


def _walk_tests(ctx):
    """测试文件（不受源码扩展名白名单限制，但跳过依赖目录）。"""
    out = []
    for root in dict.fromkeys([ctx['projectRoot'], *ctx['paths']]):
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                fp = os.path.join(dirpath, fn)
                if fn.endswith(CODE_EXTS) and (TEST_FILE_RE.search(fp.replace(os.sep, '/'))
                                               or TEST_FILE_RE.search(fn)):
                    out.append(fp)
    return sorted(set(out))


EXT_SWAP = {'.js': ('.ts', '.tsx', '.mts', '.cts'), '.mjs': ('.mts', '.ts'), '.cjs': ('.cts', '.ts')}


def _resolve_spec(from_file, spec):
    """相对 import 说明符 → 磁盘上的文件；找不到返回 None。

    三种写法都要吃：无扩展名（补全扩展名 / index 目录）、TS 里写 `.js`（实际文件是 `.ts`）、
    以及直接写全扩展名。"""
    base = os.path.normpath(os.path.join(os.path.dirname(from_file), spec))
    cands = [base] + [base + e for e in CODE_EXTS] + [os.path.join(base, 'index' + e) for e in CODE_EXTS]
    stem, ext = os.path.splitext(base)
    if ext in EXT_SWAP:
        cands += [stem + e for e in EXT_SWAP[ext]]
        cands += [os.path.join(stem + e, 'index' + e) for e in ('.ts', '.tsx')]
    for cand in cands:
        if os.path.isfile(cand):
            return cand
    return None


def _resolve_from_roots(spec, ctx):
    """字符串路径常是「仓库根相对」（'src/x.ts'）而不是文件相对 → 再按扫描根试一次。"""
    if spec.startswith('.'):
        return None
    for root in list(ctx['paths']) + [ctx.get('projectRoot') or '.']:
        hit = _resolve_spec(os.path.join(root, '_'), spec)
        if hit:
            return hit
    return None


def test_reachability(ctx):
    """测试文件沿相对 import 能触达的源码文件集合（含传递）。

    这是**静态可达性**，不是执行覆盖率：import 了但没跑到的分支不算覆盖，
    动态 require、构建期注入、运行时反射也看不见。它回答的是「测试根本没摸到的文件有多少」，
    在没有覆盖率报告时仍给出可复现的测试触达口径。"""
    files = sorted(set([f for f, _n, _b in _walk_sources(ctx)] + _walk_tests(ctx)))

    def is_test(f):
        p = f.replace(os.sep, '/')
        return bool(TEST_FILE_RE.search(p) or TEST_FILE_RE.search(os.path.basename(p)))

    tests = [f for f in files if is_test(f)]
    roots = [os.path.abspath(r) + os.sep for r in ctx['paths']]
    src = {os.path.abspath(f) for f in files
           if any(os.path.abspath(f).startswith(r) for r in roots)}
    test_paths = {os.path.abspath(t) for t in tests}
    seen, stack, str_refs = set(), sorted(test_paths), 0
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        try:
            text = open(cur, encoding='utf-8', errors='replace').read()
        except Exception:
            continue
        specs = IMPORT_RE.findall(text)
        if cur in test_paths:
            # 测试常用字符串路径加载源码（vm/构建期注入/fixture 表），静态 import 看不见
            paths = STRING_PATH_RE.findall(text)
            specs.extend(paths)
            str_refs += len(paths)
        for spec in specs:
            hit = _resolve_spec(cur, spec) or _resolve_from_roots(spec, ctx)
            if hit and os.path.abspath(hit) not in seen:
                stack.append(os.path.abspath(hit))
    reachable = sorted(seen & src)
    never = sorted(src - seen)
    return {'testFiles': len(tests), 'srcFiles': len(src),
            'reachableSrcFiles': len(reachable),
            'reachableSharePct': (round(100.0 * len(reachable) / len(src), 2) if src else None),
            'stringPathRefs': str_refs,      # 引号里的路径字面量（可能与 import 重叠）
            'unreachableSample': [os.path.relpath(p, os.path.abspath(ctx['paths'][0])) for p in never[:10]]}


def probe_coverage(ctx, run):
    """优先读既有覆盖率报告（执行覆盖率）；没有报告时给静态可达性，两者分列不混算。"""
    cands = []
    for root in ctx['paths']:
        cands += [os.path.join(root, 'coverage', 'coverage-summary.json'),
                  os.path.join(root, 'coverage-summary.json'),
                  os.path.join(root, 'coverage.json'),
                  os.path.join(root, '.coverage', 'coverage.json')]
    for p in cands:
        d = load_json(p, None)
        if not isinstance(d, dict):
            continue
        if 'total' in d and isinstance(d['total'], dict):          # istanbul json-summary
            t = d['total']
            return Probe('coverage').ok(
                {'linesPct': t.get('lines', {}).get('pct'), 'branchesPct': t.get('branches', {}).get('pct'),
                 'functionsPct': t.get('functions', {}).get('pct'), 'statementsPct': t.get('statements', {}).get('pct')},
                {'tool': 'coverage-report', 'report': p, 'flavor': 'istanbul-json-summary'})
        if 'totals' in d and isinstance(d['totals'], dict):         # coverage.py json
            t = d['totals']
            return Probe('coverage').ok(
                {'linesPct': round(t.get('percent_covered', 0.0), 2),
                 'branchesPct': round(t.get('percent_covered_branches', 0.0), 2) if 'percent_covered_branches' in t else None,
                 'statements': t.get('num_statements')},
                {'tool': 'coverage-report', 'report': p, 'flavor': 'coverage-py-json'})
    hints = []
    for base in (ctx['projectRoot'],) + tuple(ctx['paths']):
        pkg = load_json(os.path.join(base, 'package.json'), None)
        if isinstance(pkg, dict):
            scripts = pkg.get('scripts') or {}
            cov = [k for k, v in scripts.items() if 'coverage' in str(v) or 'coverage' in k]
            hints.append('%s: scripts %s，覆盖率脚本 %s'
                         % (os.path.basename(base), sorted(scripts) or '无', cov or '无'))
            break
    reach = test_reachability(ctx)
    return Probe('coverage').ok(
        dict(reach, executedCoverage=None,
             note='静态可达性（测试沿相对 import 触达的源码占比），不等于执行覆盖率'),
        {'tool': 'static-import-graph',
         'coverageEntry': ('none' if hints and '覆盖率脚本 无' in (hints[0] or '') else 'unknown'),
         'entryHints': hints,
         'naExecuted': ('no-coverage-report: 没找到覆盖率报告；本轮未运行被扫项目的测试（consent 类动作）'
                        + ('；'.join(hints) or '')),
         'note': '执行覆盖率仍为 N-A（未跑测试）；本行给出的是可复现的静态可达性'})


def _cycles_from_depcruise(ctx, run, r):
    """depcruise JSON → (metrics, evidence)；没有模块（等于没分析到）返回 None。"""
    d = _json_from(r.get('stdout') or '')
    mods = (d or {}).get('modules') if isinstance(d, dict) else None
    if not mods:
        return None
    cycles = set()
    for m in mods:
        for dep in m.get('dependencies', []) or []:
            cyc = dep.get('cycle')
            if cyc:
                names = [c.get('name') if isinstance(c, dict) else c for c in cyc]
                cycles.add(' → '.join(sorted({str(x) for x in names})))
    summ = (d or {}).get('summary', {}) or {}

    def cnt(v):
        return v if isinstance(v, int) else len(v or [])

    return ({'cycles': len(cycles), 'modules': len(mods),
             'orphanModules': sum(1 for m in mods if m.get('orphan')),
             'errors': cnt(summ.get('error')), 'warnings': cnt(summ.get('warn'))},
            {'tool': 'depcruise', 'source': r['source'], 'version': run.version('depcruise'),
             'seconds': r['seconds'], 'cmd': r['cmd'], 'topCycles': sorted(cycles)[:10],
             'note': 'dependency-cruiser 只画 JS/TS 依赖图；Python 侧的环需另配工具'})


def probe_cycles(ctx, run):
    """依赖环：0 个模块不等于 0 个环——分析器没吃进文件时必须记 N-A。"""
    notes = []
    # --no-config：dependency-cruiser 17 在没有配置文件时会拒绝运行（提示改用 --no-config）
    r = _run_paths(run, 'depcruise', ['--output-type', 'json', '--no-config'], ctx)
    if r.get('missing'):
        notes.append('depcruise 未安装')
    elif r.get('timeout'):
        notes.append('depcruise 超时 %ss' % r.get('seconds'))
    elif r.get('rc') not in (0, 1, None):
        notes.append('depcruise rc=%s' % r.get('rc'))
    else:
        got = _cycles_from_depcruise(ctx, run, r)
        if got:
            return Probe('cycles').ok(*got)
        notes.append('depcruise(%s) 分析到 0 个模块：全局安装时常缺 typescript 转译器，'
                     '`depcruise --info` 可确认' % r.get('source'))
    r = _run_paths(run, 'madge', ['--json'], ctx)
    if r.get('missing') or r.get('timeout'):
        notes.append('madge %s' % ('超时' if r.get('timeout') else '未安装'))
        return Probe('cycles').na('no-graph-runner: ' + '；'.join(notes), {'attempts': notes})
    d = _json_from(r.get('stdout') or '')
    if not isinstance(d, dict) or not d.get('graph'):
        notes.append('madge(%s) 也没解析到模块' % r.get('source'))
        return Probe('cycles').na('no-graph-runner: ' + '；'.join(notes) + '——0 模块不等于 0 环',
                                  {'attempts': notes, 'cmd': r['cmd']})
    cyc = d.get('cycles') or []
    return Probe('cycles').ok(
        {'cycles': len(cyc), 'modules': len(d.get('graph') or {}),
         'orphanModules': len(d.get('orphans') or [])},
        {'tool': 'madge', 'source': r['source'], 'version': run.version('madge'),
         'seconds': r['seconds'], 'cmd': r['cmd'], 'topCycles': [' → '.join(c) for c in cyc[:10]],
         'fallbackFrom': '；'.join(notes) if notes else None})


def probe_security(ctx, run):
    out = {}
    ev = {}
    r = _run_paths(run, 'semgrep', ['--json', '--quiet', '--config', ctx.get('semgrepRules', 'p/default')], ctx)
    if not r.get('missing') and not r.get('timeout'):
        d = _json_from(r['stdout'])
        if isinstance(d, dict):
            sev = {}
            for x in d.get('results', []):
                # 实测 semgrep 1.136 的顶层 severity 为 null，等级在 extra.severity
                lvl = x.get('severity') or (x.get('extra') or {}).get('severity') or 'UNKNOWN'
                sev[lvl] = sev.get(lvl, 0) + 1
            out['semgrep'] = {'findings': len(d.get('results', [])), 'bySeverity': sev,
                              'errors': len(d.get('errors', []) or [])}
            ev['semgrep'] = {'cmd': r['cmd'], 'version': run.version('semgrep'), 'seconds': r['seconds']}
        else:
            out['semgrep'] = {'status': NA, 'naReason': 'parse-failed: semgrep --json 输出不可解析'}
    else:
        hint = ''
        if r.get('rc') not in (0, None):
            lines = [l.strip() for l in ((r.get('stderr') or '') + (r.get('stdout') or '')).splitlines() if l.strip()]
            hint = ' rc=%s %s' % (r.get('rc'), (lines[-1] if lines else '')[:120])
        out['semgrep'] = {'status': NA,
                          'naReason': ('tool-missing: semgrep' if r.get('missing')
                                       else ('timeout' if r.get('timeout') else 'run-failed') + hint)}
    g = _run_paths(run, 'gitleaks', ['detect', '--no-git', '--report-format', 'json',
                                    '--report-path', os.path.join(ctx['scratch'], 'gitleaks.json')], ctx)
    if not g.get('missing') and not g.get('timeout'):
        rep = load_json(os.path.join(ctx['scratch'], 'gitleaks.json'), [])
        out['gitleaks'] = {'secrets': len(rep) if isinstance(rep, list) else None,
                           'rc': g.get('rc')}
        ev['gitleaks'] = {'cmd': g['cmd'], 'version': run.version('gitleaks'), 'seconds': g['seconds']}
    else:
        out['gitleaks'] = {'status': NA,
                           'naReason': ('tool-missing: gitleaks' if g.get('missing')
                                        else 'timeout' if g.get('timeout') else 'run-failed')}
    if 'semgrep' in out and out['semgrep'].get('status') == NA and out['gitleaks'].get('status') == NA:
        return Probe('security').na('tool-missing: semgrep 与 gitleaks 都不可用')
    tools = [k for k in ('semgrep', 'gitleaks') if isinstance(out.get(k), dict) and out[k].get('status') != NA]
    ver = ' + '.join('%s %s' % (k, (ev.get(k) or {}).get('version')) for k in tools if (ev.get(k) or {}).get('version'))
    return Probe('security').ok(
        out, {'tool': '+'.join(tools) or None, 'version': ver or None,
              'seconds': [ (ev.get(k) or {}).get('seconds') for k in tools ] or None,
              'cmds': [ (ev.get(k) or {}).get('cmd') for k in tools ] or None,
              'detail': ev,
              'note': 'semgrep CE 只做单文件/单函数数据流；跨文件属 Pro 引擎'})


def _git_churn(root, since_days):
    """git log → 每个文件的提交次数与增删行数（纯本地，不需要外部工具）。"""
    cmd = ['git', '-C', root, 'log', '--since=%d days ago' % since_days,
           '--name-only', '--pretty=format:%H']
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        return None
    revs = {}
    for line in (p.stdout or '').splitlines():
        line = line.strip()
        if not line or re.fullmatch(r'[0-9a-f]{7,40}', line):
            continue
        revs[line] = revs.get(line, 0) + 1
    return revs


def probe_hotspots(ctx, run):
    scored, roots = [], ctx['paths']
    revs_all = {}
    for root in roots:
        git_root = root if os.path.isdir(os.path.join(root, '.git')) else None
        if git_root is None:
            p = subprocess.run(['git', '-C', root, 'rev-parse', '--show-toplevel'],
                               capture_output=True, text=True)
            git_root = p.stdout.strip() if p.returncode == 0 else None
        if git_root is None:
            continue
        r = _git_churn(git_root, ctx.get('sinceDays', 90))
        if r is None:
            continue
        for f, n in r.items():
            revs_all[os.path.join(git_root, f)] = revs_all.get(os.path.join(git_root, f), 0) + n
    if not revs_all:
        return Probe('hotspots').na('no-git-history: 被扫目录不在 git 仓库内，或时间窗内没有提交')
    ccn = ctx.get('ccnByFile') or {}
    both = [f for f in revs_all if f in ccn]
    if not both:
        return Probe('hotspots').na('no-complexity-join: 变更热点需要 complexity 探测的函数复杂度（先跑 complexity）',
                                    {'filesWithRevs': len(revs_all)})
    rv = [revs_all[f] for f in both]
    cv = [ccn[f] for f in both]
    pr = {f: (sorted(rv).index(revs_all[f]) + 1) / len(rv) for f in both}
    pc = {f: (sorted(cv).index(ccn[f]) + 1) / len(cv) for f in both}
    scored = sorted(both, key=lambda f: -(pr[f] * pc[f]))[:ctx.get('topN', 20)]
    return Probe('hotspots').ok(
        {'windowDays': ctx.get('sinceDays', 90), 'filesTracked': len(revs_all),
         'filesWithComplexity': len(both),
         'revisions': percentiles([float(x) for x in rv]),
         'top': [{'file': f, 'revisions': revs_all[f], 'maxCcn': ccn[f],
                  'hotspot': round(pr[f] * pc[f], 4)} for f in scored]},
        {'tool': 'git', 'source': 'local',
         'formula': 'percentile(revisions) × percentile(maxCcn)；只排序不定级',
         'note': '复杂度来自 lizard；无复杂度数据的文件不参与排序（不是 0 分）'})


def _walk_sources(ctx):
    """被扫目录里的源文件（跳过依赖/产物目录）；返回 [(path, 行数, 字节)]。"""
    out = []
    for root in ctx['paths']:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                if not fn.endswith(SRC_EXTS):
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    with open(fp, 'rb') as f:
                        data = f.read()
                except Exception:
                    continue
                out.append((fp, data.count(b'\n') + 1, len(data)))
    return out


def _dir_bytes(path):
    if not os.path.isdir(path):
        return None
    tot = 0
    for dp, dn, fns in os.walk(path):
        for fn in fns:
            try:
                tot += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
    return tot


def probe_artifacts(ctx, run):
    """产物与依赖规模：体积、依赖数、锁文件。全部本地读取，不跑被扫项目的构建。"""
    root = ctx['projectRoot']
    pkg = load_json(os.path.join(root, 'package.json'), None) or {}
    m = {'deps': len(pkg.get('dependencies') or {}), 'devDeps': len(pkg.get('devDependencies') or {}),
         'lockFiles': sorted(f for f in os.listdir(root)
                             if f in ('package-lock.json', 'yarn.lock', 'pnpm-lock.yaml'))
         if os.path.isdir(root) else [],
         'scripts': sorted((pkg.get('scripts') or {}).keys())[:12]}
    for name in ('dist', 'build', 'pack', 'out'):
        b = _dir_bytes(os.path.join(root, name))
        if b:
            m['%sBytes' % name] = b
    nm = _dir_bytes(os.path.join(root, 'node_modules'))
    if nm:
        m['nodeModulesBytes'] = nm
    files = _walk_sources(ctx)
    if files:
        m['sourceFiles'] = len(files)
        m['sourceBytes'] = sum(x[2] for x in files)
        m['largestFiles'] = [{'file': f, 'lines': n} for f, n, _ in
                             sorted(files, key=lambda x: -x[1])[:5]]
    if not (m.get('deps') or m.get('sourceFiles')):
        return Probe('artifacts').na('no-project: 既没有 package.json 也没有可扫源文件')
    return Probe('artifacts').ok(m, {'tool': 'local-fs', 'root': root,
                                     'note': '只读目录与文件元数据；没有执行被扫项目的构建'})


HINT_PATTERNS = {
    'syncIo': r'\b(?:fs\.)?readFileSync\s*\(|\bexecSync\s*\(|\bspawnSync\s*\(',
    'awaitInLoop': r'^\s*(?:const|let|var)?\s*[^=]*=\s*await\b',
    'dynamicImportInHandler': r'\bimport\s*\(',
    'anyEscape': r':\s*any\b|as\s+any\b',
    'deepTernary': r'\?[^\n;]*\?|\?[^\n;]*:',
}


def probe_perf_hints(ctx, run):
    """静态性能线索：这些是**定位线索**，不是结论——是否真的慢要实测。"""
    files = _walk_sources(ctx)
    hits = {k: [] for k in HINT_PATTERNS}
    for fp, _n, size in files:
        if size > 2_000_000:
            continue
        try:
            text = open(fp, encoding='utf-8', errors='replace').read()
        except Exception:
            continue
        in_loop = 0
        for line in text.splitlines():
            for key, pat in HINT_PATTERNS.items():
                if key == 'awaitInLoop':
                    if re.match(r'\s*(?:for|while)\b', line):
                        in_loop += 1
                    elif in_loop > 0 and re.search(pat, line):
                        hits[key].append('%s' % fp)
                    elif not line.strip():
                        pass
                    continue
                if re.search(pat, line):
                    hits[key].append(fp)
    counts = {k: len(v) for k, v in hits.items()}
    big = [{'file': f, 'lines': n} for f, n, _ in files if n > 1000]
    fns = ctx.get('fns') or []
    long_fns = [x for x in fns if x['nloc'] > 200]
    hot_fns = sorted(fns, key=lambda x: -x['ccn'])[:10]
    row = Probe('perf-hints').ok(
        {'filesScanned': len(files), 'bigFiles': len(big), 'bigFilesList': big[:10],
         'longFunctionsOver200': len(long_fns),
         'topCcnFunctions': [{'name': x['name'], 'file': x['file'], 'ccn': x['ccn'],
                              'nloc': x['nloc']} for x in hot_fns if x['ccn'] > 15],
         'patternHits': counts},
        {'tool': 'local-regex', 'patterns': HINT_PATTERNS,
         'note': '正则粗筛（循环内 await 用「出现过 for/while 之后的 await」近似，不看作用域）'
                 '——只用于定位可疑点，不能当作性能结论'})
    return row


HYGIENE_PATTERNS = {
    'tsIgnore': r'@ts-ignore|@ts-nocheck|@ts-expect-error',
    'eslintDisable': r'eslint-disable',
    'debugLog': r'\bconsole\.(log|debug)\s*\(|\bprint\s*\(',
    'todo': r'\b(?:TODO|FIXME|HACK|XXX)\b',
    'emptyCatch': r'catch\s*(?:\([^)]*\))?\s*\{\s*\}',
    'hardcodedTestId': r'\b(?:data-testid|testId)\s*=',
}


def probe_hygiene(ctx, run):
    files = _walk_sources(ctx)
    hits = {k: 0 for k in HYGIENE_PATTERNS}
    per_file = {}
    for fp, _n, size in files:
        if size > 2_000_000:
            continue
        try:
            text = open(fp, encoding='utf-8', errors='replace').read()
        except Exception:
            continue
        for key, pat in HYGIENE_PATTERNS.items():
            c = len(re.findall(pat, text))
            if c:
                hits[key] += c
                per_file[fp] = per_file.get(fp, 0) + c
    top = sorted(per_file.items(), key=lambda kv: -kv[1])[:8]
    k = kloc_of(ctx, run)
    total = sum(hits.values())
    return Probe('hygiene').ok(
        dict(hits, total=total, perKloc=(round(total / k, 2) if k else None),
             topFiles=[{'file': f, 'count': n} for f, n in top]),
        {'tool': 'local-regex', 'patterns': HYGIENE_PATTERNS,
         'note': '计数不等于判定：调试输出与待办标记是否算问题由项目自身规则裁决'})


def probe_runtime_perf(ctx, run):
    """运行时性能：本脚本不碰设备，只读 perf_baseline.py 的采集回执。"""
    cands = []
    if ctx.get('perfReceipt'):
        cands.append(ctx['perfReceipt'])
    for base in (ctx.get('artDir'), ctx['paths'][0], ctx['projectRoot']):
        if not base:
            continue
        cands += [os.path.join(base, 'perf', 'baseline.json'),
                  os.path.join(base, 'receipts', 'perf-baseline.json')]
    for p in cands:
        d = load_json(p, None)
        if isinstance(d, dict) and d:
            ends = {e: d[e] for e in ('source', 'target') if isinstance(d.get(e), dict)}
            if ends:
                return Probe('runtime-perf').ok(
                    {'ends': ends, 'baseline': d.get('baseline')},
                    {'tool': 'perf_baseline.py', 'report': p,
                     'note': '数值来自同轮设备侧采集回执；本脚本不重复采集'})
    return Probe('runtime-perf').na(
        'no-perf-receipt: 本轮没有设备侧性能采集。需要时用 '
        '`perf_baseline.py --config <eval-config.json>`（冷启动/内存/CPU，会 force-stop 宿主；'
        '设备空闲时再跑），配置里需有 ends.<end>.driver.package 与 driver.activity')


PROBE_FN = {'size': probe_size, 'complexity': probe_complexity, 'duplication': probe_duplication,
            'dead-code': probe_dead_code, 'lint': probe_lint, 'types': probe_types,
            'coverage': probe_coverage, 'cycles': probe_cycles, 'security': probe_security,
            'hotspots': probe_hotspots, 'artifacts': probe_artifacts,
            'perf-hints': probe_perf_hints, 'hygiene': probe_hygiene,
            'runtime-perf': probe_runtime_perf}


# ---------------------------------------------------------------- 汇总与门禁

def gate_check(rows, thr):
    """只裁决「有数」的指标；N-A 不参与判定也不剔除分母，单独列出。"""
    out, blocked = [], []

    def add(probe_id, metric, value, limit, direction):
        if value is None:
            return
        bad = value > limit if direction == 'max' else value < limit
        out.append({'probe': probe_id, 'metric': metric, 'value': value,
                    'limit': limit, 'direction': direction, 'exceeded': bool(bad)})
        if bad:
            blocked.append('%s.%s=%s (%s %s)' % (probe_id, metric, value,
                                                 '>' if direction == 'max' else '<', limit))

    by = {r['probe']: r for r in rows}
    d = by.get('duplication')
    if d and d['status'] == OK:
        add('duplication', 'duplicatedPct', d['metrics'].get('duplicatedPct'),
            thr['duplicationPctMax'], 'max')
        add('duplication', 'duplicatedPctTokens', d['metrics'].get('duplicatedPctTokens'),
            thr['duplicationPctMax'], 'max')
    c = by.get('complexity')
    if c and c['status'] == OK:
        add('complexity', 'ccn.p90', (c['metrics'].get('ccn') or {}).get('p90'), thr['ccnP90Max'], 'max')
        add('complexity', 'longFunctionSharePct', c['metrics'].get('longFunctionSharePct'),
            thr['longFunctionSharePctMax'], 'max')
    v = by.get('coverage')
    if v and v['status'] == OK:
        add('coverage', 'linesPct', v['metrics'].get('linesPct'), thr['coverageLinesMin'], 'min')
    return out, blocked


def build(ctx, only):
    run = Runner(ctx)
    rows = []
    t0 = time.time()
    order = [p for p in PROBE_IDS if p in only]
    for pid in order:
        try:
            row = PROBE_FN[pid](ctx, run).as_row()
        except Exception as e:                        # 探测内部异常也记 N-A，不整体失败
            row = Probe(pid).na('probe-exception: %s' % str(e)[:160]).as_row()
        if pid == 'size' and row['status'] == OK:
            ctx['codeLines'] = row['metrics'].get('codeLines')
        rows.append(row)
    na = [r['probe'] for r in rows if r['status'] == NA]
    ctx['wallSec'] = round(time.time() - t0, 1)
    # 可用性按「本脚本实际能不能调起来」判定：PATH 里有、或有 Python 模块回退、或可 npx 现取
    avail = {}
    for t in WATCHED_TOOLS:
        argv, via = run.resolve(t)
        avail[t] = {'available': argv is not None, 'via': via}
    missing = [t for t, v in avail.items() if not v['available']]
    doc = {'contract': CONTRACT, 'generatedAt': now_iso(), 'paths': ctx['paths'],
           'missingTools': missing,
           'installHints': {t: INSTALL_HINTS[t] for t in missing if t in INSTALL_HINTS},
           'toolAvailability': avail,
           'npxFallback': ctx.get('npx', True), 'projectConfig': bool(ctx.get('projectConfig')),
           'projectRoot': ctx['projectRoot'],
           'thresholds': ctx['thresholds'], 'rows': rows,
           'summary': {'probes': len(rows), 'ok': len(rows) - len(na), 'na': len(na),
                       'naProbes': na,
                       'naBreakdown': {r['probe']: r['naReason'] for r in rows if r['status'] == NA},
                       'wallSec': ctx.get('wallSec'),
                       'probeSeconds': {r['probe']: r['evidence'].get('seconds') for r in rows}},
           'semantics': ('代码质量指标的工具调用入口：每条指标都来自本次外部工具实测，缺工具/未授权运行'
                         '一律记 N-A 并留在分母，不填 0、不剔除；本回执不参与 UI 或功能还原度评分，'
                         '也不被报告与门禁读取（未接入流水线）')}
    checks, blocked = gate_check(rows, ctx['thresholds'])
    doc['gate'] = {'requested': bool(ctx.get('gate')), 'checks': checks, 'blocked': blocked,
                   'verdict': ('NOT-RUN' if not ctx.get('gate') else ('BLOCKED' if blocked else 'PASS'))}
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--project-root', help='显式项目根，默认上溯不进入用户主目录或文件系统根')
    ap.add_argument('--paths', default='', help='被扫目录，逗号分隔（默认当前目录）')
    ap.add_argument('--config', default=None, help='可选：读其中的 codeQuality 段（阈值/时间窗/忽略）')
    ap.add_argument('--out', default=None, help='回执路径，默认 <第一个被扫目录>/receipts/code-quality-metrics.json')
    ap.add_argument('--only', default='', help='逗号分隔的探测项子集（默认全部）')
    ap.add_argument('--list', action='store_true', help='列出探测项与本机工具可用性后退出')
    ap.add_argument('--gate', action='store_true', help='按阈值裁决，超标退出码 2')
    ap.add_argument('--project-config', action='store_true',
                    help='允许使用被扫项目自身的工具配置/入口（knip、eslint、测试类指标）')
    ap.add_argument('--no-npx', action='store_true', help='禁用 npx 现取现用的回退')
    ap.add_argument('--timeout', type=float, default=600.0, help='单条命令超时（秒）')
    ap.add_argument('--since-days', type=int, default=90)
    ap.add_argument('--top-n', type=int, default=20)
    ap.add_argument('--perf-receipt', default=None,
                    help='perf_baseline.py 的采集回执路径（默认在轮次目录里找 perf/baseline.json）')
    ap.add_argument('--scratch', default=None,
                    help='工具报告写入的临时目录（默认每次新建；固定它可让两次运行逐字段一致）')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return _selftest()

    cfg = load_json(a.config, {}) if a.config else {}
    import external_inputs as inputs
    inputs.require_target(cfg, a.config)
    qc = (cfg.get('codeQuality') or {})
    paths = [os.path.abspath(p.strip()) for p in a.paths.split(',') if p.strip()] or [os.getcwd()]
    for p in paths:
        if not os.path.isdir(p):
            print('需要目录（不存在）: %s' % p, file=sys.stderr)
            return 1
    if a.list:
        for pid, desc, tool, alt in PROBES:
            have = '本机可用' if shutil.which(tool or '') else ('—' if not tool else '缺 %s' % tool)
            print('  %-12s %-52s %s（备: %s）' % (pid, desc, have, ','.join(alt) or '无'))
        return 0

    scratch = a.scratch or tempfile.mkdtemp(prefix='cqm-')
    os.makedirs(scratch, exist_ok=True)
    proot = project_root_of(paths[0])
    if a.project_root:
        proot = os.path.realpath(a.project_root)
        if not os.path.isdir(proot) or any(
                os.path.commonpath([proot, os.path.realpath(p)]) != proot for p in paths):
            ap.error('--project-root 必须是包含所有扫描路径的现有目录')
    ctx = {'paths': paths, 'cwd': paths[0], 'projectRoot': proot, 'scratch': scratch,
           'artDir': (os.path.dirname(os.path.abspath(a.out)) if a.out else None),
           'perfReceipt': (os.path.abspath(a.perf_receipt) if a.perf_receipt
                           else qc.get('perfReceipt')),
           'timeoutSec': a.timeout, 'npx': not a.no_npx, 'projectConfig': a.project_config,
           'gate': a.gate, 'sinceDays': a.since_days or qc.get('sinceDays', 90),
           'topN': a.top_n or qc.get('topN', 20),
           'ignore': qc.get('ignore', '**/node_modules/**,**/dist/**,**/build/**'),
           'thresholds': dict(DEFAULT_THRESHOLDS, **(qc.get('thresholds') or {}))}
    only = [x for x in a.only.split(',') if x] or PROBE_IDS
    bad = [x for x in only if x not in PROBE_IDS]
    if bad:
        print('未知探测项: %s（可选 %s）' % (','.join(bad), ','.join(PROBE_IDS)), file=sys.stderr)
        return 1
    doc = build(ctx, only)
    doc['projectRoot'] = proot
    if proot != paths[0]:
        doc['projectRootNote'] = '被扫目录 %s 的上溯项目根 %s（knip/eslint/tsc 需在项目根运行）' % (paths[0], proot)
    out = a.out or os.path.join(paths[0], 'receipts', 'code-quality-metrics.json')
    receipt_write(out, doc)
    for r in doc['rows']:
        print('  %-12s %-4s %s' % (r['probe'], r['status'],
                                   json.dumps(r['metrics'], ensure_ascii=False)[:150] if r['status'] == OK
                                   else r['naReason']))
    print('  probes=%d ok=%d na=%d gate=%s -> %s' % (
        doc['summary']['probes'], doc['summary']['ok'], doc['summary']['na'],
        doc['gate']['verdict'], out))
    return 2 if (a.gate and doc['gate']['blocked']) else 0


# ---------------------------------------------------------------- 自测

def _selftest():
    fails = []

    def ck(name, cond):
        print('  %s %s' % ('ok ' if cond else 'FAIL', name))
        if not cond:
            fails.append(name)

    ck('分位数', percentile([1, 2, 3, 4], 0.5) == 2.5 and percentile([], 0.9) is None)
    ck('标准输出被警告横幅污染时仍能取到 JSON（dependency-cruiser 全局安装实测会这样）',
       _json_from('WARNING: You\'re running a globally installed tool.\n\n{"modules": [1], "x": 2}\n')
       == {'modules': [1], 'x': 2} and _json_from('not json at all') is None
       and _json_from('[{"a":1}]') == [{'a': 1}])
    ck('lizard CSV 解析（带表头 → 按列名取）',
       _lizard_functions('ID,nloc,ccn,token_count,parameter_count,length,location\n'
                         '"|a|x.js",10,4,60,1,12,"x.js:3: a"\n')[0]['ccn'] == 4)
    hdrless = _lizard_functions('4,1,35,1,4,"f@17-20@/p/a.py","/p/a.py","f","f( url )",17,20\n'
                                '14,6,132,1,14,"g@23-36@/p/a.py","/p/a.py","g","g( b )",23,36\n')
    ck('lizard CSV 解析（实测 1.26 无表头 → 按列序取）',
       len(hdrless) == 2 and hdrless[1]['ccn'] == 6 and hdrless[1]['nloc'] == 14
       and hdrless[0]['file'] == '/p/a.py' and hdrless[0]['name'] == 'f@17-20@/p/a.py')
    ck('lizard CSV 脏行不炸（列数不足/非数字跳过）', len(_lizard_functions('a,b\n1,2\n')) == 0)
    with tempfile.TemporaryDirectory() as tr:
        os.makedirs(os.path.join(tr, 'src'))
        open(os.path.join(tr, 'src', 'mod.ts'), 'w').write('export const v = 1;\n')
        open(os.path.join(tr, 'src', 'other.ts'), 'w').write('export const w = 2;\n')
        open(os.path.join(tr, 'src', 'index.ts'), 'w').write('export const i = 3;\n')
        os.makedirs(os.path.join(tr, 'src', 'dir'))
        open(os.path.join(tr, 'src', 'dir', 'index.ts'), 'w').write('export const d = 4;\n')
        t = os.path.join(tr, 'src', 't.test.ts')
        open(t, 'w').write("import { v } from './mod';\nimport { w } from './mod.js';\n"
                           "import { d } from './dir';\nconst p = 'src/other.ts';\n")
        rctx = {'paths': [os.path.join(tr, 'src')], 'projectRoot': tr, 'projectRootNote': None}
        reach = test_reachability(rctx)
        ck('可达性：无扩展名 / 写 .js 实为 .ts / 目录 index / 字符串路径引用都能解析',
           reach['testFiles'] == 1 and reach['reachableSrcFiles'] == 4
           and reach['stringPathRefs'] == 2 and reach['unreachableSample'] == ['index.ts'])
    ck('模块回退判定', _module_importable('json') and not _module_importable('no_such_module_xyz'))
    ck('没有对应语言文件时该 linter 跳过（不把「没测」记成 0 命中）',
       LANG_EXTS['ruff'] == ('.py',) and 'ruff' in LINT_CANDIDATES[1])
    with tempfile.TemporaryDirectory() as tb:
        stub_dir = os.path.join(tb, 'pip-bin')
        os.makedirs(stub_dir)
        fake = os.path.join(stub_dir, 'ruff')
        open(fake, 'w').write('#!/bin/sh\nexit 0\n')
        os.chmod(fake, 0o755)
        ck('PATH 之外的安装目录也能找到命令（pip --user 实测不在 PATH）',
           find_user_bin('ruff', extra_dirs=[stub_dir]) == fake
           and find_user_bin('definitely-not-installed-xyz', extra_dirs=[stub_dir]) is None)
    for parser, text, want in (
            (_parse_scc, '[{"Name":"JavaScript","Files":2,"Code":100,"Comment":10,"Blank":5}]', ('codeLines', 100)),
            (_parse_tokei, '{"JavaScript":{"code":100,"comments":10,"blanks":5,"reports":2,"lines":115}}', ('codeLines', 100)),
            (_parse_cloc, '{"header":{},"JavaScript":{"nFiles":2,"blank":5,"comment":10,"code":100}}', ('codeLines', 100))):
        got = parser(text)
        ck('%s 解析' % parser.__name__, got and got[want[0]] == want[1] and got['commentPerKloc'] == 100.0)

    with tempfile.TemporaryDirectory() as td:
        # 假工具目录：只放本次要用的桩，其余工具一律「不可用」→ 必须记 N-A
        bindir = os.path.join(td, 'bin')
        os.makedirs(bindir)

        def stub(name, body):
            p = os.path.join(bindir, name)
            open(p, 'w').write('#!/bin/sh\n' + body)
            os.chmod(p, 0o755)

        def fixture(name, obj):
            """桩工具的假输出：数据放文件里，脚本只 cat，避免 shell 引号把 JSON 弄坏。"""
            fp = os.path.join(td, name + '.txt')
            open(fp, 'w', encoding='utf-8').write(obj if isinstance(obj, str) else json.dumps(obj))
            return fp

        stub('scc', 'cat %s' % fixture('scc', [{'Name': 'Python', 'Count': 3, 'Files': [], 'Code': 1000,
                                                'Comment': 50, 'Blank': 10, 'Complexity': 30}]))
        stub('lizard', 'cat %s' % fixture(
            'lizard', '20,12,50,2,25,"f1@1-25@a.py","a.py","f1","f1( x )",1,25\n'
                      '5,2,10,1,6,"f2@9-14@a.py","a.py","f2","f2( )",9,14\n'))
        out_arg = ('out=""; prev=""\nfor a in "$@"; do case "$prev" in -o|--output) out="$a";; esac; prev="$a"; done\n'
                   'mkdir -p "$out"\n')
        stub('jscpd', out_arg + 'cp %s "$out/jscpd-report.json"' % fixture(
            'jscpd', {'statistics': {'total': {'percentage': 4.5, 'clones': 3,
                                               'duplicatedLines': 45, 'sources': 10}}}))
        stub('depcruise', 'cat %s' % fixture('depcruise', {
            'modules': [{'source': 'a.py', 'dependencies': [{'cycle': ['a.py', 'b.py']}]},
                        {'source': 'b.py', 'orphan': True}],
            'summary': {'error': ['cycle'], 'warn': []}}))
        stub('semgrep', 'cat %s' % fixture('semgrep', {'results': [{'severity': 'ERROR'},
                                                                   {'severity': None,
                                                                    'extra': {'severity': 'INFO'}}],
                                                        'errors': []}))
        stub('gitleaks', out_arg.replace('-o|--output', '--report-path') + 'echo [] > "$out"; exit 0')
        stub('git', 'exit 128')
        stub('knip', 'cat %s' % fixture('knip', {'issues': [{'file': 'x.ts', 'exports': [{'name': 'y'}],
                                                             'dependencies': [{'name': 'z'}]}]}))
        stub('eslint', 'cat %s' % fixture('eslint', [{'filePath': 'a.js', 'errorCount': 7, 'warningCount': 1}]))
        stub('oxlint', 'cat %s' % fixture(
            'oxlint', {'diagnostics': [{'severity': 'error'}, {'severity': 'warning'}],
                       'number_of_files': 2}))
        stub('tsc', 'cat %s; exit 2' % fixture('tsc', 'a.ts(1,2): error TS2322: bad\na.ts(3,4): error TS2345: bad\n'))
        old = os.environ['PATH']
        os.environ['PATH'] = bindir + os.pathsep + old
        src = os.path.join(td, 'src')
        os.makedirs(src)
        open(os.path.join(src, 'a.py'), 'w').write('x = 1\n')
        open(os.path.join(src, 'package.json'), 'w').write('{"name":"fixture"}')
        open(os.path.join(src, 'tsconfig.json'), 'w').write('{"compilerOptions":{}}')
        open(os.path.join(src, 'a.ts'), 'w').write('export const x = 1;\nconsole.log(x);\n')
        os.makedirs(os.path.join(src, 'tests'))
        open(os.path.join(src, 'tests', 'a.test.ts'), 'w').write("import { x } from '../a';\n")
        ctx = {'paths': [src], 'cwd': src, 'projectRoot': src, 'scratch': os.path.join(td, 'scratch'),
               'timeoutSec': 30, 'npx': False, 'onlyPathTools': True, 'projectConfig': True, 'gate': True,
               'sinceDays': 90, 'topN': 5, 'thresholds': dict(DEFAULT_THRESHOLDS)}
        os.makedirs(ctx['scratch'], exist_ok=True)
        doc = build(ctx, ['size', 'complexity', 'duplication', 'dead-code', 'lint', 'types',
                          'coverage', 'cycles', 'security', 'hotspots'])
        os.environ['PATH'] = old
        by = {r['probe']: r for r in doc['rows']}
        ck('size 走 scc（文件数取 Count，不是 Files 数组长度）',
           by['size']['status'] == OK and by['size']['metrics']['codeLines'] == 1000
           and by['size']['metrics']['files'] == 3 and by['size']['metrics']['sccComplexityPerFile'] == 10.0)
        ck('complexity 取到 P90 与超标函数',
           by['complexity']['status'] == OK and by['complexity']['metrics']['overCcn10'] == 1
           and by['complexity']['metrics']['ccn']['p90'] == 11.0)
        ck('duplication 解析 jscpd 报告', by['duplication']['metrics']['duplicatedPct'] == 4.5)
        ck('dead-code 汇总 knip 问题数', by['dead-code']['metrics']['exports'] == 1
           and by['dead-code']['metrics']['unusedPerKloc'] == 2.0)
        ck('lint 用项目 eslint 并折算密度', by['lint']['metrics']['errorsPerKloc'] == 7.0
           and by['lint']['metrics']['findings'] == 8)
        # 项目 eslint 退出码非 0/1（没有配置文件时 eslint 退 2）→ 退到零配置的 oxlint，并记规则来源
        os.environ['PATH'] = bindir + os.pathsep + old        # 桩工具重新可用
        stub('eslint', 'echo "ESLint couldn\'t find a configuration file." >&2; exit 2')
        byx = {r['probe']: r for r in build(dict(ctx, projectConfig=True), ['lint'])['rows']}
        ck('lint 兜底到零配置 linter 并标注规则来源',
           byx['lint']['status'] == OK and byx['lint']['metrics']['findings'] == 2
           and byx['lint']['metrics']['tool'] == 'oxlint'
           and byx['lint']['metrics']['files'] == 2
           and byx['lint']['evidence']['ruleset'].startswith('own-defaults')
           and any('eslint' in x for x in byx['lint']['evidence'].get('attempts') or []))
        stub('eslint', 'cat %s' % fixture('eslint2', [{'filePath': 'a.js', 'errorCount': 7, 'warningCount': 1}]))
        os.environ['PATH'] = old
        ck('types 统计 error TS 条数', by['types']['metrics']['typeErrors'] == 2)
        ck('coverage 无执行覆盖率时给静态可达性（不填 0，也不冒充执行覆盖）',
           by['coverage']['status'] == OK and by['coverage']['metrics']['testFiles'] == 1
           and by['coverage']['metrics']['reachableSrcFiles'] == 2
           and by['coverage']['metrics']['reachableSharePct'] == 66.67
           and by['coverage']['metrics']['executedCoverage'] is None
           and by['coverage']['evidence']['naExecuted'].startswith('no-coverage-report')
           and '覆盖率脚本' in by['coverage']['evidence']['entryHints'][0])
        ck('cycles 解析 dependency-cruiser', by['cycles']['metrics']['cycles'] == 1)
        ck('security 汇总 semgrep 严重度（顶层为 null 时取 extra.severity）',
           by['security']['metrics']['semgrep']['bySeverity'] == {'ERROR': 1, 'INFO': 1})
        ck('hotspots 无 git 既有时记 N-A', by['hotspots']['status'] == NA)
        ck('N-A 计入分母并留原因', doc['summary']['na'] == 1
           and doc['summary']['naProbes'] == ['hotspots'] and 'coverage' not in doc['summary']['naProbes'])
        ck('门禁只裁决有数的指标（coverage 有可达性但没有执行覆盖率数值，不参与裁决）',
           by['coverage']['status'] == OK and 'linesPct' not in by['coverage']['metrics']
           and all(c['probe'] != 'coverage' for c in doc['gate']['checks']))
        ck('门禁抓到重复率超标（4.5 > 3.0）', any('duplication' in b for b in doc['gate']['blocked']))
        ck('可用性按能否真正调起来判定（与环境无关的三态一致性）',
           doc['toolAvailability']['lizard'] == {'available': True, 'via': 'local'}
           and all(set(v) == {'available', 'via'} for v in doc['toolAvailability'].values())
           and all((v['available'] == (v['via'] is not None)) for v in doc['toolAvailability'].values())
           and set(doc['missingTools']) == {t for t, v in doc['toolAvailability'].items()
                                            if not v['available']})
        # 新探测项：产物规模 / 静态性能线索 / 工程卫生 / 运行时性能回执读取
        os.environ['PATH'] = bindir + os.pathsep + old
        proj = os.path.join(td, 'proj')
        os.makedirs(os.path.join(proj, 'src'))
        open(os.path.join(proj, 'package.json'), 'w').write(json.dumps(
            {'dependencies': {'a': '1', 'b': '2'}, 'devDependencies': {'c': '1'},
             'scripts': {'build': 'x'}}))
        open(os.path.join(proj, 'yarn.lock'), 'w').write('x\n')
        open(os.path.join(proj, 'src', 'a.ts'), 'w').write(
            '// TODO: fix\n'
            'const s = fs.readFileSync("x");\n'
            '// @ts-ignore\n'
            'console.log(s);\n'
            'async function f(items) {\n'
            '  for (const it of items) {\n'
            '    const r = await work(it);\n'
            '  }\n'
            '}\n'
            'try { f(1) } catch (e) {}\n')
        open(os.path.join(proj, 'src', 'big.ts'), 'w').write('x = 1\n' * 1200)
        pctx = {'paths': [os.path.join(proj, 'src')], 'cwd': proj, 'projectRoot': proj,
                'scratch': ctx['scratch'], 'timeoutSec': 30, 'npx': False, 'projectConfig': False,
                'sinceDays': 90, 'topN': 5, 'thresholds': dict(DEFAULT_THRESHOLDS),
                'artDir': None, 'fns': [{'name': 'huge', 'file': 'src/a.ts', 'nloc': 300,
                                         'ccn': 40, 'params': 2}]}
        da = build(pctx, ['artifacts', 'perf-hints', 'hygiene', 'runtime-perf'])
        bya = {r['probe']: r for r in da['rows']}
        ck('artifacts：依赖数/锁文件/源文件数/最大文件',
           bya['artifacts']['status'] == OK and bya['artifacts']['metrics']['deps'] == 2
           and bya['artifacts']['metrics']['lockFiles'] == ['yarn.lock']
           and bya['artifacts']['metrics']['sourceFiles'] == 2
           and bya['artifacts']['metrics']['largestFiles'][0]['file'].endswith('big.ts'))
        ck('perf-hints：大文件与超长函数（来自 complexity 的函数表）',
           bya['perf-hints']['metrics']['bigFiles'] == 1
           and bya['perf-hints']['metrics']['longFunctionsOver200'] == 1
           and bya['perf-hints']['metrics']['topCcnFunctions'][0]['name'] == 'huge')
        ck('perf-hints：同步 IO 与循环内 await 命中并标注为线索',
           bya['perf-hints']['metrics']['patternHits']['syncIo'] == 1
           and bya['perf-hints']['metrics']['patternHits']['awaitInLoop'] == 1
           and '不能当作性能结论' in bya['perf-hints']['evidence']['note'])
        ck('hygiene：ts-ignore / 调试输出 / 待办 / 空 catch 计数',
           bya['hygiene']['metrics']['tsIgnore'] == 1 and bya['hygiene']['metrics']['debugLog'] == 1
           and bya['hygiene']['metrics']['todo'] == 1 and bya['hygiene']['metrics']['emptyCatch'] == 1)
        ck('runtime-perf：没有设备侧回执时记 N-A 并给出可执行命令',
           bya['runtime-perf']['status'] == NA and 'perf_baseline.py' in bya['runtime-perf']['naReason'])
        os.makedirs(os.path.join(proj, 'perf'))
        json.dump({'source': {'coldStart': {'totalTimeMean': 812}}, 'target': {'memory': {'pssTotalKb': 400000}}},
                  open(os.path.join(proj, 'perf', 'baseline.json'), 'w'))
        r2 = build(dict(pctx, perfReceipt=os.path.join(proj, 'perf', 'baseline.json')),
                   ['runtime-perf'])['rows'][0]
        ck('runtime-perf：读到同轮回执时原样引用（不重复采集）',
           r2['status'] == OK and r2['metrics']['ends']['source']['coldStart']['totalTimeMean'] == 812)
        ck('总耗时计入分母披露', da['summary']['wallSec'] is not None
           and set(da['summary']['probeSeconds']) == {'artifacts', 'perf-hints', 'hygiene', 'runtime-perf'})
        ck('回执字段齐备', doc['contract'] == CONTRACT and 'toolAvailability' in doc
           and 'semantics' in doc and doc['semantics'].find('N-A') >= 0)
        # 工具全缺 → 全部 N-A，不产出任何数值，也不抛异常
        empty = os.path.join(td, 'empty-bin')
        os.makedirs(empty)
        os.environ['PATH'] = empty
        doc2 = build(dict(ctx, paths=[src], projectConfig=False, onlyPathTools=True),
                     ['size', 'complexity', 'duplication', 'dead-code', 'coverage'])
        os.environ['PATH'] = old
        ck('工具全缺时逐项 N-A（fail-closed，不编造）',
           [r['probe'] for r in doc2['rows'] if r['status'] == NA]
           == ['size', 'complexity', 'duplication', 'dead-code']
           and doc2['gate']['checks'] == [])
        ck('静态可达性不依赖外部工具（工具全缺时仍能给出）',
           [r for r in doc2['rows'] if r['probe'] == 'coverage'][0]['status'] == OK
           and [r for r in doc2['rows'] if r['probe'] == 'coverage'][0]['metrics']['testFiles'] == 1)
        os.environ['PATH'] = bindir + os.pathsep + old        # 桩工具重新可用
        doc3 = build(dict(ctx, paths=[src], projectConfig=True, codeLines=None, klocVia=None),
                     ['dead-code'])
        r3 = doc3['rows'][0]
        ck('密度分母缺失时自动补跑规模探测并留痕',
           r3['status'] == OK and r3['metrics']['unusedPerKloc'] == 2.0
           and 'denominatorNote' in r3['evidence'])
        ck('未授权项目配置时 knip/eslint 不跑',
           {r['probe']: r['naReason'] for r in doc2['rows']}.get('dead-code', '').startswith('needs-project-config')
           or 'tool-missing' in {r['probe']: r['naReason'] for r in doc2['rows']}.get('dead-code', ''))
        # 原子写与可复现
        p1 = os.path.join(td, 'r1.json')
        receipt_write(p1, doc)
        d1, d2 = load_json(p1), json.loads(json.dumps(doc, default=str))
        ck('回执原子写并原样读回', d1['summary'] == d2['summary'] and d1['rows'] == d2['rows'])
    print('SELF-TEST %s（%d 项失败）' % ('PASS' if not fails else 'FAIL', len(fails)))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
