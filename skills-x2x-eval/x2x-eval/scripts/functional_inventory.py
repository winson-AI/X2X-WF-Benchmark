#!/usr/bin/env python3
"""功能资产静态盘点 CLI（methodology §4 的程序分析分母来源）。

用法：functional_inventory.py --config eval-config.json
      [--source-project <path>] [--target-project <path>]
      [--manual functional-manual.json]
      [--provider static|homegraph] [--hg-chain-limit N] [--hg-sync]
      [--hg-init-timeout S]

从源/目标工程只读抽取四类功能资产，归一 ID 后双端比对：
  1. routes     页面/路由入口（目录约定 + 注册配置）
  2. network    网络接口（functionId/API 字面量；请求层调用点）
  3. events     交互事件处理器（tap/click/press 等绑定）
  4. tracking   埋点调用（SPM 常量 / track·report 调用）

分母口径：无人工输入时 = 源端程序分析全集合（分母全集合，缺输入不缩分母）；
manual.json 可增删改（{category: {add: [id], remove: [id], note: {id: reason}}}）。
代码级"目标存在"仅是 implemented 的必要条件，可达性仍由回执证明
（functional_coverage.py 覆盖率口径不变）。

provider：
  static    内置静态分析（正则扫描，file:line 证据）
  homegraph 外部代码图 CLI。需要严格检查时使用 --strict-graph。
            - 索引生命周期：status 检测 → 未索引 init（长任务后台 + 心跳）；
              indexStats 去千分位逗号取真实规模
            - 抽取与 static 同口径（公平性：分母不因 provider 而变）；
              functionId 键大小写兼容，避免目标端 network=0 抽取缺口
            - 增值一：调用链 grounding——网络调用点的 callers/callees 链路证据
              （handler → requestFn → functionId），供覆盖率归因；覆盖率口径
              仍以回执为准，调用链只是必要条件的证据增强
            - 增值二：graphEvidence——对双端**实跑** homegraph query/files 做真实
              符号枚举（symbol→file:line 来自图输出，非正则造证），进库存证据
            - 回退：CLI 不可达/索引失败 → static 全量 + provider 字段显式披露
              （不冒充 homegraph）；--strict-graph 下回退直接非零退出

输出：outputRoot/functional/inventory.json（含 file:line 证据 + callChains + graphEvidence）
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

import eval_lib as L

# ---------------------------------------------------------------- 抽取模式（跨端同法）

SCAN_EXTS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.html', '.xml', '.json')

NETWORK_PATTERNS = [
    # functionID: 'x' / functionId: 'x' / functionId = 'x'（键大小写双兼容）
    re.compile(r"functionId['\"]?\s*[:=]\s*['\"]([A-Za-z0-9_./:-]{2,120})['\"]", re.I),
    # gateway('x', ...) / gateway<Type>('x', ...) 泛型调用形态
    re.compile(r"gateway(?:<[^>(]{0,80}>)?\(\s*['\"]([A-Za-z0-9_./:-]{2,120})['\"]"),
    # request('x') / fetchData('x') / request<T>('x') 常见请求封装调用
    re.compile(r"(?:request|fetchData|callApi)(?:<[^>(]{0,80}>)?\(\s*['\"]([A-Za-z0-9_./:-]{2,120})['\"]"),
]

TRACKING_PATTERNS = [
    # SPM 常量与字面量（a0132.b002119[.c00016467] 形态：b/c 段带字母前缀）
    re.compile(r"['\"]([ab]\d{3,8}\.[a-z]\d{3,12}(?:\.[a-z]\d{2,12}){0,3})['\"]"),
    # report*/track* 调用函数名（含 MTA 风格）
    re.compile(r"\b((?:report|track|mta|buried)\w{2,40})\s*\("),
]

EVENT_PATTERNS = [
    # onXxx={fn} / bindtap / onClick 等事件绑定（取处理器名或绑定键）
    re.compile(r"\b((?:on|bind)[A-Z][A-Za-z]{1,30})\s*[={]"),
    re.compile(r"\b((?:handle|tap|press|click)\w{2,30})\s*(?:\(|=\s*(?:\(|\w+\s*=>))"),
]

PAGE_DIR = 'src/pages'
CONFIG_PAGES = re.compile(r"['\"]?pages?['\"]?\s*[:=]\s*\[([^\]]+)\]", re.S)


def _iter_files(project):
    """只读遍历源码文件（跳过依赖/产物/调试探针副本）。"""
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in (
            'node_modules', 'dist', 'build', '.git', 'pack', 'generated-assets')]
        for name in files:
            if name.endswith(SCAN_EXTS) and not name.endswith('.d.ts'):
                yield os.path.join(root, name)


def _rel(project, path):
    return os.path.relpath(path, project).replace(os.sep, '/')


def _line_of(text, pos):
    """命中点行号（file:line 证据用）。"""
    return text.count('\n', 0, pos) + 1


def extract_network(project):
    found = {}
    for path in _iter_files(project):
        with open(path, errors='replace') as _f:
            text = _f.read()
        for pat in NETWORK_PATTERNS:
            for m in pat.finditer(text):
                fid = m.group(1)
                if fid.startswith(('http', 'data:')) or '.' in fid and fid.count('/') == 2:
                    continue  # URL/路径误报剔除
                found.setdefault(fid, []).append(
                    f'{_rel(project, path)}:{_line_of(text, m.start())}')
    return {k: sorted(set(v)) for k, v in sorted(found.items())}


def extract_tracking(project):
    found = {}
    for path in _iter_files(project):
        with open(path, errors='replace') as _f:
            text = _f.read()
        for pat in TRACKING_PATTERNS:
            for m in pat.finditer(text):
                found.setdefault(m.group(1), []).append(
                    f'{_rel(project, path)}:{_line_of(text, m.start())}')
    return {k: sorted(set(v)) for k, v in sorted(found.items())}


def extract_events(project):
    found = {}
    for path in _iter_files(project):
        with open(path, errors='replace') as _f:
            text = _f.read()
        for pat in EVENT_PATTERNS:
            for m in pat.finditer(text):
                found.setdefault(m.group(1), []).append(
                    f'{_rel(project, path)}:{_line_of(text, m.start())}')
    return {k: sorted(set(v)) for k, v in sorted(found.items())}


def extract_routes(project):
    """页面/入口：src/pages 目录约定 + 注册配置数组。"""
    routes = {}
    pages_dir = os.path.join(project, PAGE_DIR)
    if os.path.isdir(pages_dir):
        for root, dirs, files in os.walk(pages_dir):
            dirs[:] = [d for d in dirs if d != 'components']
            for name in files:
                if re.match(r'index\.(tsx?|jsx?|html)$', name):
                    rid = 'pages/' + _rel(project, root).replace(PAGE_DIR + '/', '')
                    routes.setdefault(rid, []).append(_rel(project, os.path.join(root, name)))
    for path in _iter_files(project):
        if os.path.basename(path) not in ('app.config.ts', 'app.config.js',
                                          'app.json', 'app.config.js'):
            continue
        with open(path, errors='replace') as _f:
            text = _f.read()
        m = CONFIG_PAGES.search(text)
        if m:
            for item in re.findall(r"['\"]([^'\"{}\[\]]+)['\"]", m.group(1)):
                routes.setdefault(item.strip('/'), []).append(
                    f'{_rel(project, path)}:{m.start() and _line_of(text, m.start())}')
    return {k: sorted(set(v)) for k, v in sorted(routes.items())}


EXTRACTORS = {'routes': extract_routes, 'network': extract_network,
              'events': extract_events, 'tracking': extract_tracking}


# ---------------------------------------------------------------- homegraph provider（code graph CLI 融合）

HG_BIN = ['npx', '--yes', 'homegraph']
HG_HEARTBEAT_S = 30
ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')

# 函数/方法/常量定义形态（向上找最近定义名；证据级启发式）
ENCLOSING_RE = re.compile(
    r'function\s+([A-Za-z_$][\w$]*)'
    r'|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*='
    r'|(?:async\s+)?([A-Za-z_$][\w$]*)\s*\([^;{}]*\)\s*\{')
CONTROL_KW = {'if', 'for', 'while', 'switch', 'catch', 'function', 'return',
              'constructor', 'super', 'typeof', 'await', 'new'}


def _hg_short(project, args, timeout=150):
    """短查询（status/sync/callers/callees）：同步执行，输出剥 ANSI。失败抛 RuntimeError。"""
    try:
        r = subprocess.run(HG_BIN + args, cwd=project, capture_output=True,
                           text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'homegraph {args[0]} 不可用: {exc}') from exc
    out = ANSI_RE.sub('', (r.stdout or '') + (r.stderr or ''))
    if r.returncode != 0:
        raise RuntimeError(f'homegraph {" ".join(args)} 退出码 {r.returncode}: {out[:200]}')
    return out


def _hg_init(project, timeout, heartbeat=HG_HEARTBEAT_S):
    """全量索引（可能数分钟）：后台进程 + 心跳监测。"""
    print(f'[homegraph] init -i（心跳 {heartbeat}s，超时 {timeout}s）', file=sys.stderr, flush=True)
    proc = subprocess.Popen(HG_BIN + ['init', '-i', project], cwd=project,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    start, last = time.time(), time.time()
    while proc.poll() is None:
        time.sleep(0.5)
        now = time.time()
        if now - last >= heartbeat:
            print(f'[homegraph] init 运行中 {int(now - start)}s（心跳）',
                  file=sys.stderr, flush=True)
            last = now
        if now - start > timeout:
            proc.kill()
            raise RuntimeError(f'homegraph init 超时（{timeout}s）')
    out = ANSI_RE.sub('', proc.stdout.read() or '') if proc.stdout else ''
    if proc.returncode != 0:
        raise RuntimeError(f'homegraph init 失败: {out[:300]}')


def _hg_ensure_index(project, sync=False, timeout=900):
    """索引生命周期：status → 未索引 init / 可选 sync。返回 {files, nodes, edges}。"""
    text = _hg_short(project, ['status'])
    if 'Not initialized' in text:
        _hg_init(project, timeout=timeout)
        text = _hg_short(project, ['status'])
    elif sync:
        _hg_short(project, ['sync'], timeout=timeout)
        text = _hg_short(project, ['status'])
    stats = {}
    for key in ('Files', 'Nodes', 'Edges'):
        m = re.search(rf'{key}:\s*([\d,]+)', text)
        if m:
            # homegraph status 用 toLocaleString()（Nodes: 4,119）；去逗号取真实规模
            stats[key.lower()] = int(m.group(1).replace(',', ''))
    if not stats.get('files'):
        raise RuntimeError(f'homegraph 索引为空（files=0）——工程语言可能不被支持')
    return stats


def _hg_parse_symbol_list(text):
    """callers/callees 输出 → [{symbol, loc}]。容忍格式漂移（证据级解析）。"""
    entries, pending = [], None
    for ln in (text or '').splitlines():
        m = re.match(r'^(?:async\s+)?(?:function|method|class|struct|interface|trait|'
                     r'protocol|const|let|var|variable|constant|property|field|enum|'
                     r'enum_member|type_alias|namespace|parameter|import|export|route|'
                     r'component|file|module|arrow)\s+([A-Za-z_$][\w$]*)', ln.strip())
        if m:
            pending = m.group(1)
            continue
        lm = re.match(r'^([A-Za-z0-9_./$-]+\.[A-Za-z0-9]+):(\d+)\s*$', ln.strip())
        if lm and pending:
            entries.append({'symbol': pending, 'loc': f'{lm.group(1)}:{lm.group(2)}'})
            pending = None
    return entries


def _enclosing_fn(text, pos):
    """命中点向上最近定义名（启发式；调用链 grounding 用，不作口径）。"""
    best = None
    for m in ENCLOSING_RE.finditer(text, 0, pos):
        name = m.group(1) or m.group(2) or m.group(3)
        if name and name not in CONTROL_KW:
            best = name
    return best


def _network_fn_map(project):
    """网络调用点 → 请求函数映射 {fn: {file, line, functionIds[]}}（homegraph 增值用）。"""
    fn_map = {}
    for path in _iter_files(project):
        with open(path, errors='replace') as _f:
            text = _f.read()
        hits = []
        for pat in NETWORK_PATTERNS:
            for m in pat.finditer(text):
                fid = m.group(1)
                if fid.startswith(('http', 'data:')) or '.' in fid and fid.count('/') == 2:
                    continue
                hits.append((m.start(), fid))
        if not hits:
            continue
        for pos, fid in hits:
            fn = _enclosing_fn(text, pos) or '(top-level)'
            entry = fn_map.setdefault(fn, {'file': _rel(project, path),
                                           'line': _line_of(text, pos), 'functionIds': set()})
            entry['functionIds'].add(fid)
    for v in fn_map.values():
        v['functionIds'] = sorted(v['functionIds'])
    return fn_map


def _hg_call_chains(project, fn_map, limit):
    """调用链 grounding：每个请求函数 callers/callees（符号预算内）。覆盖率口径不变。"""
    chains, done = {}, 0
    for fn, info in sorted(fn_map.items()):
        if fn == '(top-level)' or done >= limit:
            continue
        try:
            callers = _hg_parse_symbol_list(_hg_short(project, ['callers', fn]))
            callees = _hg_parse_symbol_list(_hg_short(project, ['callees', fn]))
        except RuntimeError as exc:
            chains[fn] = {**{k: v for k, v in info.items()}, 'error': str(exc)[:160]}
            continue
        chains[fn] = {'file': info['file'], 'line': info['line'],
                      'functionIds': info['functionIds'],
                      'callers': callers[:10], 'callees': callees[:10]}
        done += 1
    return {'symbolBudget': limit, 'grounded': done, 'functions': chains}


def _hg_symbol_terms(categories, limit=20):
    """从静态盘点派生 code graph 查询词（有界、去重）。

    静态分母不变（公平性：分母不因 provider 而变）；这些词仅用于驱动
    code graph 的**真实符号枚举**，使 --provider homegraph 的源码分析确实
    经图查询（query/files），而非只跑 status/init/callers/callees。"""
    terms = []
    for fid in list(categories.get('network', {}).get('source', {}))[:10]:
        terms.append(str(fid))
    for cat in ('routes', 'events', 'tracking'):
        for k in list(categories.get(cat, {}).get('source', {}))[:5]:
            terms.append(str(k).split('/')[-1])
    seen, out = set(), []
    for t in terms:
        t = t.strip()
        if t and t not in seen and re.match(r'^[A-Za-z_$][\w$./-]{1,80}$', t):
            seen.add(t)
            out.append(t)
        if len(out) >= limit:
            break
    return out


def _hg_graph_evidence(project, terms, per_term_limit=5):
    """code graph 真实符号枚举：homegraph query <term> + files（逐项目实跑）。

    产出 graphEvidence：{engine, commands, termCount, symbols{term:[{symbol,loc}],
    symbolHitTerms, filesListed, filesPreview, queryErrors}。
    符号与 file:line 全部来自图查询输出（_hg_parse_symbol_list），不经正则造证；
    单项失败逐条披露，不翻转 provider、不编造符号。"""
    ev = {'engine': 'homegraph', 'commands': ['query <term> -l N', 'files'],
          'termCount': len(terms), 'symbols': {}, 'queryErrors': [],
          'filesPreview': [], 'filesListed': 0}
    for t in terms:
        try:
            txt = _hg_short(project, ['query', t, '-l', str(per_term_limit)])
            syms = _hg_parse_symbol_list(txt)
            if syms:
                ev['symbols'][t] = syms[:per_term_limit]
        except RuntimeError as exc:
            ev['queryErrors'].append({'term': t, 'error': str(exc)[:160]})
    try:
        ftxt = _hg_short(project, ['files', '--format', 'flat'])
        paths = []
        for ln in ftxt.splitlines():
            m = re.match(r'^\s*([A-Za-z0-9_./-]+\.(?:tsx?|jsx?|html|json|mjs))\b', ln)
            if m:
                paths.append(m.group(1))
        ev['filesPreview'] = paths[:20]
        ev['filesListed'] = len(paths)
    except RuntimeError as exc:
        ev['queryErrors'].append({'term': '<files>', 'error': str(exc)[:160]})
    ev['symbolHitTerms'] = len(ev['symbols'])
    return ev


# ---------------------------------------------------------------- 比对与人工输入


def apply_manual(entries, manual_cat):
    """人工输入增删改：remove 剔除分母需给理由；add 补程序分析盲区。"""
    entries = {k: v for k, v in entries.items() if k not in set(manual_cat.get('remove', []))}
    for rid in manual_cat.get('add', []):
        entries.setdefault(rid, ['manual'])
    notes = manual_cat.get('note', {})
    for rid in list(entries):
        if rid in notes:
            entries[rid] = sorted(set(entries[rid] + [f'manual:{notes[rid]}']))
    return entries


def compare(source, target):
    src_set, tgt_set = set(source), set(target)
    return {
        'denominator': len(src_set),
        'implementedInTarget': len(src_set & tgt_set),
        'missing': sorted(src_set - tgt_set),
        'extraInTarget': sorted(tgt_set - src_set)[:200],
        'ratio': round(len(src_set & tgt_set) / len(src_set), 5) if src_set else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--source-project', default=None, help='覆盖 config ends.source.project')
    ap.add_argument('--target-project', default=None, help='覆盖 config ends.target.project')
    ap.add_argument('--manual', default=None, help='人工输入 JSON（增删改 + 理由）')
    ap.add_argument('--provider', default='static', choices=['static', 'homegraph'],
                    help='抽取 provider：static=内置静态分析；homegraph=外部 code graph CLI'
                         '（索引生命周期 + 调用链 grounding；不可达自动回退 static 并披露）')
    ap.add_argument('--hg-chain-limit', type=int, default=25,
                    help='调用链 grounding 符号预算（0=关闭；homegraph provider）')
    ap.add_argument('--hg-sync', action='store_true',
                    help='索引已存在时强制增量 sync（默认只用已有索引）')
    ap.add_argument('--hg-init-timeout', type=int, default=900,
                    help='homegraph init 超时秒数（长索引任务）')
    ap.add_argument('--hg-graph-evidence', action='store_true', default=True,
                    help='homegraph provider 时对双端实跑 query/files 符号枚举（默认开）')
    ap.add_argument('--no-hg-graph-evidence', dest='hg_graph_evidence',
                    action='store_false', help='关闭 graph 符号枚举（仅调试）')
    ap.add_argument('--strict-graph', action='store_true',
                    help='provider=homegraph 但发生 static 回退时非零退出（杜绝静默冒充）')
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    src = args.source_project or cfg['ends']['source']['project']
    tgt = args.target_project or cfg['ends']['target']['project']
    for path in (src, tgt):
        if not os.path.isdir(path):
            raise SystemExit(f'工程目录不存在: {path}')
    manual = json.load(open(args.manual)) if args.manual and os.path.exists(args.manual) else {}

    # homegraph 索引生命周期（失败 → static 全量回退 + 显式披露）
    provider_used = args.provider
    hg_meta = {}
    if args.provider == 'homegraph':
        try:
            for tag, proj in (('source', src), ('target', tgt)):
                stats = _hg_ensure_index(proj, sync=args.hg_sync,
                                         timeout=args.hg_init_timeout)
                hg_meta[tag] = {'indexStats': stats, 'project': proj}
                print(f'[homegraph] {tag} 索引就绪: {stats}', file=sys.stderr)
        except RuntimeError as exc:
            provider_used = f'static(fallback: {str(exc)[:160]})'
            print(f'WARN: homegraph 不可用，回退 static provider —— {exc}', file=sys.stderr)

    out = {'provider': provider_used, 'sourceProject': src, 'targetProject': tgt,
           'sourceEngine': cfg['ends']['source'].get('engine'),
           'targetContainer': cfg['ends']['target'].get('container'),
           'homegraph': hg_meta, 'categories': {}}
    for cat, fn in EXTRACTORS.items():
        a = apply_manual(fn(src), manual.get(cat, {}))
        b = fn(tgt)
        out['categories'][cat] = {
            'source': a, 'target': b, **compare(a, b),
            'note': '分母=源端程序分析全集合（无人工输入时）；代码级存在≠可达，'
                    '可达性由回执证明（functional_coverage 覆盖率口径）；'
                    '证据 file:line（审计用，不入口径）',
        }
        print(f'{cat}: source={len(a)} target={len(b)} '
              f"implemented={out['categories'][cat]['implementedInTarget']}")

    # code graph 真实符号枚举（query/files 实跑，双端）：源码分析确实经图
    if (args.provider == 'homegraph' and provider_used == args.provider
            and args.hg_graph_evidence):
        out['graphEvidence'] = {}
        terms = _hg_symbol_terms(out['categories'])
        for tag, proj in (('source', src), ('target', tgt)):
            try:
                ev = _hg_graph_evidence(proj, terms)
            except Exception as exc:  # 图证据失败不冒充、不翻转 provider
                ev = {'engine': 'homegraph', 'error': str(exc)[:200],
                      'symbolHitTerms': 0}
            out['graphEvidence'][tag] = ev
            print(f'[homegraph] {tag} graph 符号枚举: '
                  f'terms={len(terms)} hitTerms={ev.get("symbolHitTerms")} '
                  f'filesListed={ev.get("filesListed")}', file=sys.stderr)

    # 调用链 grounding（仅 homegraph provider；覆盖率口径不变，纯归因证据）
    if args.provider == 'homegraph' and provider_used == args.provider and args.hg_chain_limit > 0:
        out['callChains'] = {}
        for tag, proj in (('source', src), ('target', tgt)):
            fn_map = _network_fn_map(proj)
            out['callChains'][tag] = _hg_call_chains(proj, fn_map, args.hg_chain_limit)
            grounded = out['callChains'][tag]['grounded']
            print(f'[homegraph] {tag} 调用链 grounding: {grounded} 个请求函数',
                  file=sys.stderr)

    path = f'{dirs["functional"]}/inventory.json'
    json.dump(out, open(path, 'w'), ensure_ascii=False, indent=1)
    print(f'wrote {path}')
    if args.strict_graph and args.provider == 'homegraph' and provider_used != args.provider:
        print(f'STRICT_GRAPH_FAIL: provider 回退为 {provider_used}（图未真正使用）',
              file=sys.stderr)
        raise SystemExit(3)


if __name__ == '__main__':
    main()
