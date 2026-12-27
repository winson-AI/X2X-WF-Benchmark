#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""埋点统一标准抽取引擎（deterministic-extraction.md T1-T8 的可执行侧）。

前置能力：项目图谱（code graph）机器可读三表契约——缺失/缺表硬失败，不静默降级（§0）。

规则（见 references/deterministic-extraction.md）：
  T1 触达面闭合：候选 = L1 注册表符号的图谱 calls 边全集
  T2 计数单位：一个点位 = 一个 SPM 标识集合（c 段码∪b 段页 ID，词面归一化）；cl/expo 自动合并
  T3 常量解析：窗口内标识符与点号子键（A.B→B）经全仓 SPM 常量表解析为字面量
  T4 调用点全集：点位聚合全部调用点（file:line + 包围符号 qualified_name）
  T5 触发时机 = 调用点所在符号（图谱 source 节点），不由 LLM 判断
  T6 参数键集 = 调用语句窗口（调用行前 3 后 8 行）内对象字面量键（词法近似；生产 AST 实参）
  T7 排除：L1 定义文件内自调用；调用点所在符号 strong-wired=false（死分支调用点单独计数）
  T8 稳定 ID：TRK-{sha1(sorted(标识集合))[:10]}
SPM 标识模式按标识语法示例（c######## / a####.b######）；异构体系改 TOKEN_PATTERNS。
能力边界（诚实登记）：常量/参数经 L2 包装传播的标识需 AST 数据流；分组贴合人工语义点位
需 AST 实参级提取——词法引擎产出的是「另一套但逐字节可复现」的统一标准。

用法：
  tracking_census.py --root <工程根> [--db .homegraph/homegraph.db]
      --registry <l1.json> --out trk.census.jsonl [--validate <trk.jsonl>]
  tracking_census.py --self-test

l1.json（L1 封装注册表，引擎无关、按工程配置）：
  [{"name": "mtaExposure", "file": "%/utils/mta.ts"}, {"name": "click", "file": "%/utils/tracking.ts"}]
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile

SPM_C = re.compile(r'\bc\d{8}\b')
SPM_B = re.compile(r'\b[a-z]\d{4}\.b\d{6}\b')
KEY_RE = re.compile(r'\b([a-z][a-zA-Z0-9_]{2,25})\s*:')
CONST_VAL_RE = re.compile(r"([A-Za-z_$][\w$]{1,40})\s*[:=]\s*['\"`]([^'\"`]{4,80})['\"`]")
IDENT_RE = re.compile(r'\b([A-Za-z_$][\w$]{1,40})\b')
DOT_RE = re.compile(r'\b([A-Za-z_$][\w$]*)\.([A-Za-z_$][\w$]*)\b')
SKIP_DIRS = {'node_modules', '.git', 'probe', '.homegraph', '.codegraph', 'dist', 'pack',
             '.generated-routes'}


def tokens_of(text):
    return sorted(set(SPM_C.findall(text)) | set(SPM_B.findall(text)))


def preflight(db):
    """§0 前置能力契约：code graph 缺失/缺表 → 硬失败（不静默降级为纯词法检索）。"""
    if not os.path.exists(db):
        print('[preflight] 硬失败：项目图谱缺失（code graph 为本引擎前置能力，机器可读三表契约见 '
              'references/deterministic-extraction.md §0；不降级为纯词法检索）', file=sys.stderr)
        sys.exit(2)
    con = sqlite3.connect(db)
    try:
        missing = [t for t in ('nodes', 'edges', 'files')
                   if not con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                                      (t,)).fetchone()]
    finally:
        con.close()
    if missing:
        print(f'[preflight] 硬失败：图谱缺表 {missing}（契约见 deterministic-extraction.md §0）',
              file=sys.stderr)
        sys.exit(2)


def iter_source_files(root):
    for dp, ds, fs in os.walk(root):
        ds[:] = [d for d in ds if d not in SKIP_DIRS]
        for fn in fs:
            if fn.endswith(('.ts', '.tsx', '.js', '.jsx')) and 'probe' not in dp:
                yield os.path.join(dp, fn)


def build(root, db, registry):
    con = sqlite3.connect(db)
    cur = con.cursor()
    wrappers = []
    for w in sorted(registry, key=lambda x: (x['name'], x['file'])):
        for nid, qname, path in cur.execute(
                "SELECT id, qualified_name, file_path FROM nodes WHERE name=? AND file_path LIKE ?",
                (w['name'], w['file'])):
            wrappers.append((nid, w['name'], path))
    strong = {t for (t, c) in cur.execute(
        "SELECT e.target, COUNT(*) FROM edges e "
        "WHERE e.kind IN ('calls','references','instantiates') GROUP BY e.target")}
    sites = []
    for nid, wname, wpath in wrappers:
        for src, line, sq, sfile, sline, eline in cur.execute(
                "SELECT e.source, e.line, sn.qualified_name, sn.file_path, sn.start_line, "
                "sn.end_line FROM edges e JOIN nodes sn ON e.source = sn.id "
                "WHERE e.kind='calls' AND e.target=? ORDER BY sn.file_path, e.line", (nid,)):
            if sfile == wpath:
                continue
            sites.append({'wrapper': wname, 'line': line, 'sym': sq, 'file': sfile,
                          'body': (sline, eline), 'dead': src not in strong})
    con.close()
    # T3 常量表：全仓扫描（值含 SPM 标识的 const/对象键——跨文件常量定义也可解析）
    const_map = {}
    for p in iter_source_files(root):
        try:
            text = open(p, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        for m in CONST_VAL_RE.finditer(text):
            toks = tokens_of(m.group(2))
            if toks and m.group(1) not in const_map:
                const_map[m.group(1)] = toks
    file_cache = {}

    def lines_of(rel):
        if rel not in file_cache:
            try:
                file_cache[rel] = open(os.path.join(root, rel), encoding='utf-8',
                                       errors='replace').read().splitlines()
            except OSError:
                file_cache[rel] = []
        return file_cache[rel]

    for rel in sorted({s['file'] for s in sites}):
        lines_of(rel)
    groups = {}
    for s in sites:
        ls = lines_of(s['file'])
        b0, b1 = s['body']
        body = ' '.join(ls[max(0, b0 - 1):min(len(ls), b1)])
        win = ' '.join(ls[max(0, s['line'] - 3):s['line'] + 8])
        toks = set(tokens_of(win))
        idents = set(IDENT_RE.findall(win)) | {b for (a, b) in DOT_RE.findall(win)}
        for ident in idents:
            if ident in const_map:
                toks.update(const_map[ident])
        if not toks:  # 空窗口回退函数体前段
            toks = set(tokens_of(body[:1500]))
            for ident in set(IDENT_RE.findall(body[:1500])):
                if ident in const_map:
                    toks.update(const_map[ident])
        s['tokens'] = sorted(toks)
        s['keys'] = sorted(set(KEY_RE.findall(win)))[:20]
        groups.setdefault(tuple(s['tokens']), []).append(s)
    rows = []
    for key, ss in sorted(groups.items(), key=lambda kv: (kv[0], len(kv[1]))):
        tid = 'TRK-' + hashlib.sha1('|'.join(key).encode()).hexdigest()[:10] if key else 'TRK-UNRESOLVED'
        live = [x for x in ss if not x['dead']]
        rows.append({'id': tid, 'tokens': list(key),
                     'wrappers': sorted({x['wrapper'] for x in live}),
                     'callSites': len(live), 'deadCallSites': len(ss) - len(live),
                     'files': sorted({x['file'] for x in live}),
                     'syms': sorted({x['sym'] for x in live})[:8], 'keys': ss[0]['keys']})
    return len(wrappers), len(sites), rows


def digest(rows):
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True)
                          .encode()).hexdigest()[:16]


def validate_against(rows, path):
    """与人工 inventory（任意含文本字段的 JSONL）对齐：标识召回/零假阳性/集合级复现。"""
    v6_tokens, v6_points = set(), []
    for line in open(path, encoding='utf-8'):
        if not line.strip():
            continue
        text = ' '.join(str(v) for v in json.loads(line).values() if isinstance(v, str))
        toks = tokens_of(text)
        v6_tokens.update(toks)
        v6_points.append(toks)
    mech = set()
    for r in rows:
        if r['callSites'] > 0:
            mech.update(r['tokens'])
    inter = v6_tokens & mech
    live = [r for r in rows if r['callSites'] > 0 and r['tokens']]
    same = sum(1 for t in v6_points if t and any(tuple(r['tokens']) == t for r in live))
    print(f'[validate] 人工标识全集={len(v6_tokens)} 机械={len(mech)} 召回={len(inter)}/{len(v6_tokens)}'
          f'={len(inter) / max(1, len(v6_tokens)):.0%} 零假阳性={len(mech - v6_tokens) == 0}')
    print(f'[validate] 集合级复现={same}/{len(v6_points)}（人工粒度本身非稳定标准，见 T2 边界）')
    print(f'[validate] 人工有机械漏: {sorted(v6_tokens - mech)[:8] or "无"}（多为 L2 常量传播，需 AST）')


def self_test():
    with tempfile.TemporaryDirectory() as td:
        root = os.path.join(td, 'proj')
        os.makedirs(os.path.join(root, 'src', 'utils'))
        open(os.path.join(root, 'src', 'utils', 'mta.ts'), 'w', encoding='utf-8').write(
            "export function mtaExposure(o: any) {}\n")
        open(os.path.join(root, 'src', 'utils', 'consts.ts'), 'w', encoding='utf-8').write(
            "export const SPM_MAP = { home: 'a0326.b003267.c00006891' }\n")
        open(os.path.join(root, 'src', 'page.ts'), 'w', encoding='utf-8').write(
            "import { mtaExposure } from './utils/mta'\n"
            "import { SPM_MAP } from './utils/consts'\n"
            "export function reportHome() {\n"
            "  mtaExposure({ pageId: 'home', spm: `${SPM_MAP.home}.${1}`, biz: 'card' })\n"
            "}\n")
        db = os.path.join(td, 'g.db')
        con = sqlite3.connect(db)
        con.executescript("""
        CREATE TABLE nodes (id TEXT PRIMARY KEY, kind TEXT, name TEXT, qualified_name TEXT,
            file_path TEXT, language TEXT, start_line INTEGER, end_line INTEGER,
            start_column INTEGER, end_column INTEGER, docstring TEXT, signature TEXT,
            visibility TEXT, is_exported INTEGER DEFAULT 0, is_async INTEGER DEFAULT 0,
            is_static INTEGER DEFAULT 0, is_abstract INTEGER DEFAULT 0, decorators TEXT,
            type_parameters TEXT);
        CREATE TABLE edges (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
            target TEXT NOT NULL, kind TEXT NOT NULL, metadata TEXT, line INTEGER, col INTEGER);
        CREATE TABLE files (path TEXT PRIMARY KEY, content_hash TEXT NOT NULL, language TEXT,
            size INTEGER, modified_at INTEGER, indexed_at INTEGER, node_count INTEGER);
        """)
        nodes = [('n1', 'function', 'mtaExposure', 'mtaExposure', 'src/utils/mta.ts', 1, 1),
                 ('n2', 'function', 'reportHome', 'reportHome', 'src/page.ts', 3, 6),
                 ('n3', 'function', 'onShow', 'onShow', 'src/page.ts', 8, 9)]
        for (nid, k, n, q, fp, sl, el) in nodes:
            con.execute("INSERT INTO nodes VALUES (?,?,?,?,?,'ts',?,?,0,0,NULL,NULL,NULL,1,0,0,0,NULL,NULL)",
                        (nid, k, n, q, fp, sl, el))
        con.execute("INSERT INTO edges (source,target,kind,line) VALUES ('n2','n1','calls',4)")
        con.execute("INSERT INTO edges (source,target,kind,line) VALUES ('n3','n2','calls',8)")
        for p in ('src/utils/mta.ts', 'src/page.ts', 'src/utils/consts.ts'):
            con.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?)",
                        (p, hashlib.sha1(p.encode()).hexdigest(), 'ts', 10, 0, 0, 1))
        con.commit()
        con.close()
        registry = [{'name': 'mtaExposure', 'file': '%/utils/mta.ts'}]
        w, s, rows1 = build(root, db, registry)
        _, _, rows2 = build(root, db, registry)
        assert digest(rows1) == digest(rows2), '确定性失败'
        assert (w, s) == (1, 1), 'L1/calls 边未闭合'
        live = [r for r in rows1 if r['callSites'] > 0]
        assert len(live) == 1, f'点位分组异常: {rows1}'
        r = live[0]
        # T3：点号子键 home → SPM_MAP.home 字面量解析
        assert set(r['tokens']) == {'a0326.b003267', 'c00006891'}, r
        assert r['wrappers'] == ['mtaExposure'] and r['callSites'] == 1
        assert r['id'].startswith('TRK-') and len(r['id']) == 14
        print('[tracking_census] self-test PASS（L1 闭合/常量子键解析/分组/确定性）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root')
    ap.add_argument('--db', default='.homegraph/homegraph.db')
    ap.add_argument('--registry', help='L1 封装注册表 JSON')
    ap.add_argument('--out', default='trk.census.jsonl')
    ap.add_argument('--validate', help='与人工 inventory JSONL 对齐报告')
    ap.add_argument('--self-test', action='store_true', help='合成数据全链路自验证')
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    if not (a.root and a.registry):
        print('需要 --root 与 --registry（或 --self-test）', file=sys.stderr)
        sys.exit(2)
    registry = json.load(open(a.registry, encoding='utf-8'))
    db = os.path.join(a.root, a.db)
    preflight(db)
    w, s, rows = build(a.root, db, registry)
    _, _, rows2 = build(a.root, db, registry)
    assert digest(rows) == digest(rows2), '非确定性！双跑不一致'
    with open(a.out, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print(f'[tracking_census] L1 封装={w} 调用点={s} 点位分组={len(rows)} 双跑一致 ✓')
    if a.validate:
        validate_against(rows, a.validate)


if __name__ == '__main__':
    main()
