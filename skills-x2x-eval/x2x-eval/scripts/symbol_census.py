#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""符号普查与稳定 ID 引擎（deterministic-extraction.md G1-G6 的可执行侧）。

前置能力：项目图谱（code graph）机器可读三表契约——缺失/缺表硬失败，不静默降级（§0）。

规则（见 references/deterministic-extraction.md）：
  G1 分母唯一来源：本引擎输出；LLM 只能给清单内符号补语义
  G2 规范符号键 = (file_path, qualified_name, kind)
  G3 可达性两层：strong=图谱 calls/references/instantiates 入边；local=同文件名出现≥2
     （JSX/模板接线不产生调用边的词法回退）；语义死代码由 LLM 显式降级（可审计表）
  G4 图谱指纹绑定：files/nodes/edges 计数 + content_hash 聚合，指纹不符则 ID 域作废
  G5 稳定 ID：FP-{sha1(module|qualified_name|file_path)[:10]}；模块=有序最长前缀映射表
  G6 图谱完备性交叉校验：词法补齐清单即「图谱缺失报告」，回流索引器

用法：
  symbol_census.py --root <工程根> [--db .homegraph/homegraph.db]
      --module-map <map.json> --out symbols.stable.jsonl
  symbol_census.py --self-test

module-map.json 格式（有序最长前缀匹配，引擎无关、按工程配置；未映射前缀=范围外排除）：
  [["src/components/nav/pop/", "POP"], ["src/", "CORE"]]
输出：首行 JSON 头（fingerprint/outputDigest/counts），其后每行一个符号
  {id,module,symbol,qualified,path,line,kind,exported,strongRefs,importRefs,wired,localOcc}
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile

ARROW_RE = re.compile(r'\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*'
                      r'(?:async\s*)?(?:\([^)]*\)\s*=>|function\b|[A-Za-z_$][\w$]*\s*=>)')
OBJ_RE = re.compile(r'\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*\{')
METHOD_RE = re.compile(r'^\s+([A-Za-z_$][\w$]*)\s*:\s*(?:\(|function\b|async\b)')
DEFAULT_DECL_RE = re.compile(
    r'export\s+default\s+(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)'
    r'|export\s+default\s+([A-Za-z_$][\w$]*)\s*;?\s*$', re.M)
DEFAULT_IMPORT_RE = re.compile(
    r"import\s+([A-Za-z_$][\w$]*)\s*(?:,\s*\{[^}]*\})?\s*from\s*['\"]([^'\"]+)['\"]")
SKIP_DIRS = {'node_modules', '.git', 'probe', '.homegraph', '.codegraph', 'dist', 'pack',
             '.generated-routes'}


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


def stable_id(module, qualified, path):
    return 'FP-' + hashlib.sha1(f'{module}|{qualified}|{path}'.encode()).hexdigest()[:10]


def module_of(path, module_map):
    """有序最长前缀匹配。模块映射表同时定义产品范围：未映射前缀 → None（范围外，
    如 docs/scripts/测试工装——图谱索引范围大于产品面时的 scope 过滤）。"""
    for prefix, mod in module_map:
        if path.startswith(prefix):
            return mod
    return None


def graph_fingerprint(cur):
    n_files, _ = cur.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM files").fetchone()
    h = hashlib.sha1()
    for (ch,) in cur.execute("SELECT content_hash FROM files ORDER BY path"):
        h.update((ch or '').encode())
    n_nodes, = cur.execute("SELECT COUNT(*) FROM nodes").fetchone()
    n_edges, = cur.execute("SELECT COUNT(*) FROM edges").fetchone()
    return {'files': n_files, 'nodes': n_nodes, 'edges': n_edges, 'contentHash': h.hexdigest()[:12]}


def graph_rows(db_path):
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    strong = {t: c for t, c in cur.execute(
        "SELECT e.target, COUNT(*) FROM edges e "
        "WHERE e.kind IN ('calls','references','instantiates') GROUP BY e.target")}
    weak = {t: c for t, c in cur.execute(
        "SELECT e.target, COUNT(*) FROM edges e WHERE e.kind = 'imports' GROUP BY e.target")}
    rows = []
    for nid, kind, name, qname, path, line, exported in cur.execute(
            "SELECT id, kind, name, qualified_name, file_path, start_line, is_exported "
            "FROM nodes WHERE kind IN ('function','method','class','constant') "
            "ORDER BY file_path, start_line, qualified_name"):
        if 'probe' in path:
            continue
        rows.append({'symbol': name, 'qualified': qname, 'path': path, 'line': line,
                     'kind': kind, 'exported': bool(exported),
                     'strongRefs': strong.get(nid, 0), 'importRefs': weak.get(nid, 0),
                     'wired': strong.get(nid, 0) > 0})
    con.close()
    return rows


def iter_source_files(root):
    for dp, ds, fs in os.walk(root):
        ds[:] = [d for d in ds if d not in SKIP_DIRS]
        for fn in fs:
            if fn.endswith(('.ts', '.tsx', '.js', '.jsx')) and 'probe' not in dp:
                yield os.path.join(dp, fn)


def lexical_rows(root, graph, module_map):
    """G6 词法补齐：图谱不索引的箭头函数 const 与对象字面量方法（生产可换 AST 精确实现）。"""
    known = {(r['path'], r['symbol']) for r in graph}
    known_q = {(r['path'], r['qualified']) for r in graph}
    texts = {}
    word_files = {}
    for p in iter_source_files(root):
        rel = os.path.relpath(p, root)
        try:
            text = open(p, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        texts[rel] = text
        for w in set(re.findall(r'\b[A-Za-z_$][\w$]{2,}\b', text)):
            word_files.setdefault(w, set()).add(rel)
    out = []
    for rel in sorted(texts):
        if module_of(rel, module_map) is None:
            continue  # 范围外（模块映射表未覆盖的目录）
        owner = None
        for i, line in enumerate(texts[rel].splitlines(), 1):
            m = OBJ_RE.search(line)
            if m:
                owner = m.group(1)
            mm = METHOD_RE.match(line)
            if mm and owner:
                q = f'{owner}.{mm.group(1)}'
                if (rel, mm.group(1)) not in known and (rel, q) not in known_q:
                    out.append((mm.group(1), q, rel, i, 'method'))
                continue
            ma = ARROW_RE.search(line)
            if ma and (rel, ma.group(1)) not in known:
                out.append((ma.group(1), ma.group(1), rel, i, 'function'))
    rows = []
    for name, q, rel, i, kind in out:
        cross = len(word_files.get(name, set()) - {rel})
        local = len(re.findall(r'\b' + re.escape(name) + r'\b', texts[rel]))
        mod = module_of(rel, module_map)
        rows.append({'symbol': name, 'qualified': q, 'path': rel, 'line': i,
                     'kind': 'lexical-' + kind, 'exported': False, 'strongRefs': 0,
                     'importRefs': 0, 'wired': cross > 0 or local >= 2, 'localOcc': local})
    return rows


def _resolve_relative(root, importer, spec):
    if not spec.startswith('.'):
        return None
    p = os.path.normpath(os.path.join(os.path.dirname(importer), spec))
    for cand in (p, p + '.ts', p + '.tsx', p + '.js', p + '.jsx',
                 p + '/index.ts', p + '/index.tsx', p + '/index.js', p + '/index.jsx'):
        if os.path.isfile(os.path.join(root, cand)):
            return cand.replace(os.sep, '/')
    return None


def default_export_refs(root, rows):
    """G3 词法补齐（默认导出组件）：图谱常把 `import X from` / `<X/>` 记在文件节点
    或完全不记，导致默认导出 JSX 组件 importRefs/strongRefs=0、被三视角交集误排除。
    这里按「默认导入解析到该文件」+「JSX 标签使用」补 refs；只补零值，不覆盖图谱边。"""
    texts, word_jsx = {}, {}
    for p in iter_source_files(root):
        rel = os.path.relpath(p, root).replace(os.sep, '/')
        try:
            texts[rel] = open(p, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        for m in re.finditer(r'<([A-Z][A-Za-z0-9_$]*)\b', texts[rel]):
            word_jsx.setdefault(m.group(1), set()).add(rel)
    imports = []
    for rel, text in texts.items():
        for m in DEFAULT_IMPORT_RE.finditer(text):
            tgt = _resolve_relative(root, rel, m.group(2))
            if tgt:
                imports.append((rel, tgt))
    by_path = {}
    for r in rows:
        by_path.setdefault(r['path'], []).append(r)
    for rel, text in texts.items():
        if not rel.endswith(('.tsx', '.jsx', '.ts', '.js')):
            continue
        dname = next((next(g for g in m.groups() if g) for m in DEFAULT_DECL_RE.finditer(text)), None)
        if not dname:
            continue
        for r in by_path.get(rel, []):
            if r['symbol'] != dname and r.get('qualified') != dname:
                continue
            importers = sorted({src for src, tgt in imports if tgt == rel and src != rel})
            jsx_users = sorted(word_jsx.get(dname, set()) - {rel})
            if not r.get('importRefs'):
                r['importRefs'] = len(importers)
            if not r.get('strongRefs') and jsx_users:
                r['strongRefs'] = len(jsx_users)
            r['jsxRefs'] = len(jsx_users)
            if r['importRefs'] or r['strongRefs']:
                r['wired'] = True
    return rows


def build(db_path, root, module_map):
    graph = graph_rows(db_path)
    rows, out_scope = [], 0
    for r in graph:
        m = module_of(r['path'], module_map)
        if m is None:
            out_scope += 1
            continue
        r['module'] = m
        rows.append(r)
    file_cache = {}

    def text_of(rel):
        if rel not in file_cache:
            try:
                file_cache[rel] = open(os.path.join(root, rel), encoding='utf-8',
                                       errors='replace').read()
            except OSError:
                file_cache[rel] = ''
        return file_cache[rel]

    for r in rows:
        occ = len(re.findall(r'\b' + re.escape(r['symbol']) + r'\b', text_of(r['path']))) \
            if r['symbol'] else 0
        r['localOcc'] = occ
        if occ >= 2:
            r['wired'] = True
    lex = lexical_rows(root, rows, module_map)
    for r in lex:
        r['module'] = module_of(r['path'], module_map)
    rows = rows + lex
    default_export_refs(root, rows)
    for r in rows:
        r['id'] = stable_id(r['module'], r['qualified'], r['path'])
        r.setdefault('localOcc', 0)
    rows.sort(key=lambda r: (r['path'], r['line'], r['qualified']))
    con = sqlite3.connect(db_path)
    fp = graph_fingerprint(con.cursor())
    con.close()
    return fp, rows, {'lexicalOnly': len(lex), 'outOfScope': out_scope}


def digest(rows):
    h = hashlib.sha256()
    for r in rows:
        h.update(json.dumps(r, ensure_ascii=False, sort_keys=True).encode())
    return h.hexdigest()[:16]


def write_out(path, fp, rows, extra):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'fingerprint': fp, 'outputDigest': digest(rows),
                   'symbolCount': len(rows), **extra}, f, ensure_ascii=False)
        f.write('\n')
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def self_test():
    with tempfile.TemporaryDirectory() as td:
        root = os.path.join(td, 'proj')
        os.makedirs(os.path.join(root, 'src'))
        open(os.path.join(root, 'src', 'a.ts'), 'w', encoding='utf-8').write(
            "export function foo(x: number) { return x }\n"
            "const handler = (_e: any) => { foo(1) }\n"      # localOcc=2 → wired(local)
            "const reg = { onClick: handler }\n"
            "const deadOne = () => { foo(2) }\n"             # localOcc=1 → dead
            "export const obj = {\n"
            "  methodA: (p: string) => { return p },\n"       # 对象字面量方法：图谱盲区
            "}\n"
            "const x = obj.methodA('q')\n")
        open(os.path.join(root, 'src', 'b.ts'), 'w', encoding='utf-8').write(
            "import { foo } from './a'\nexport function caller() { return foo(3) }\n")
        os.makedirs(os.path.join(root, 'src', 'widgets'))
        open(os.path.join(root, 'src', 'widgets', 'Widget.tsx'), 'w', encoding='utf-8').write(
            "export default function Widget() { return null }\n")
        open(os.path.join(root, 'src', 'widgets', 'User.tsx'), 'w', encoding='utf-8').write(
            "import Widget from './Widget'\n"
            "export default function User() { return <Widget /> }\n")
        os.makedirs(os.path.join(root, 'scripts'))
        open(os.path.join(root, 'scripts', 'tool.ts'), 'w', encoding='utf-8').write(
            "export function toolUtil() { return 1 }\n")  # 范围外（模块映射表未覆盖）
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
        CREATE TABLE files (path TEXT PRIMARY KEY, content_hash TEXT NOT NULL,
            language TEXT NOT NULL, size INTEGER, modified_at INTEGER, indexed_at INTEGER,
            node_count INTEGER);
        """)
        con.execute("INSERT INTO nodes VALUES ('n1','function','foo','foo','src/a.ts','ts',1,1,0,0,NULL,NULL,NULL,1,0,0,0,NULL,NULL)")
        con.execute("INSERT INTO nodes VALUES ('n2','function','caller','caller','src/b.ts','ts',2,2,0,0,NULL,NULL,NULL,1,0,0,0,NULL,NULL)")
        con.execute("INSERT INTO nodes VALUES ('n4','function','toolUtil','toolUtil','scripts/tool.ts','ts',1,1,0,0,NULL,NULL,NULL,1,0,0,0,NULL,NULL)")
        con.execute("INSERT INTO nodes VALUES ('n5','function','Widget','Widget','src/widgets/Widget.tsx','ts',1,1,0,0,NULL,NULL,NULL,1,0,0,0,NULL,NULL)")
        con.execute("INSERT INTO nodes VALUES ('n6','function','User','User','src/widgets/User.tsx','ts',2,2,0,0,NULL,NULL,NULL,1,0,0,0,NULL,NULL)")
        con.execute("INSERT INTO edges (source,target,kind) VALUES ('n2','n1','calls')")
        for p in ('src/a.ts', 'src/b.ts', 'scripts/tool.ts',
                  'src/widgets/Widget.tsx', 'src/widgets/User.tsx'):
            con.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?)", (p, hashlib.sha1(p.encode()).hexdigest(), 'ts', 10, 0, 0, 1))
        con.commit()
        con.close()
        mmap = os.path.join(td, 'map.json')
        json.dump([['src/', 'CORE']], open(mmap, 'w', encoding='utf-8'))
        fp1, rows1, extra1 = build(db, root, [['src/', 'CORE']])
        fp2, rows2, _ = build(db, root, [['src/', 'CORE']])
        assert digest(rows1) == digest(rows2), '确定性失败'
        by = {r['symbol']: r for r in rows1}
        assert by['foo']['wired'] and by['foo']['strongRefs'] == 1, '跨文件 calls 未生效'
        assert by['handler']['wired'], 'local 层（同文件≥2 次）未生效'
        assert not by['deadOne']['wired'], '死符号误判 wired'
        assert by['methodA']['kind'] == 'lexical-method' and by['methodA']['wired'], 'G6 词法补齐失败'
        assert by['Widget']['importRefs'] >= 1 and by['Widget']['strongRefs'] >= 1 \
            and by['Widget']['wired'], '默认导出 JSX 组件 import/strong refs 未补齐'
        assert extra1['lexicalOnly'] >= 3 and all(r['module'] == 'CORE' for r in rows1)
        assert extra1['outOfScope'] == 1 and 'toolUtil' not in by, '范围过滤失败'
        assert all(r['id'].startswith('FP-') and len(r['id']) == 13 for r in rows1)
        out = os.path.join(td, 'out.jsonl')
        write_out(out, fp1, rows1, extra1)
        lines = open(out, encoding='utf-8').read().splitlines()
        assert len(lines) == len(rows1) + 1 and 'fingerprint' in lines[0]
        print('[symbol_census] self-test PASS（图谱∪词法/两层可达/确定性/稳定 ID）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', help='工程根目录')
    ap.add_argument('--db', default='.homegraph/homegraph.db', help='图谱 SQLite 相对路径')
    ap.add_argument('--module-map', help='有序最长前缀模块映射 JSON')
    ap.add_argument('--out', default='symbols.stable.jsonl')
    ap.add_argument('--self-test', action='store_true', help='合成数据全链路自验证')
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    if not (a.root and a.module_map):
        print('需要 --root 与 --module-map（或 --self-test）', file=sys.stderr)
        sys.exit(2)
    module_map = [tuple(x) for x in json.load(open(a.module_map, encoding='utf-8'))]
    db = os.path.join(a.root, a.db)
    preflight(db)
    fp, rows, extra = build(db, a.root, module_map)
    fp2, rows2, _ = build(db, a.root, module_map)
    assert digest(rows) == digest(rows2), '非确定性！双跑摘要不一致'
    write_out(a.out, fp, rows, extra)
    wired = [r for r in rows if r['wired']]
    print(f'[symbol_census] 指纹={fp}')
    print(f'[symbol_census] 双跑摘要一致={digest(rows)}（确定性自证）')
    print(f'[symbol_census] 符号={len(rows)}（图谱缺失→词法补齐 {extra["lexicalOnly"]}，G6 报告）'
          f' wired={len(wired)} dead={len(rows) - len(wired)}')
    print(f'[symbol_census] 范围外符号（模块映射表未覆盖）={extra["outOfScope"]}'
          f'（docs/scripts/测试工装等由映射表定义产品范围）')


if __name__ == '__main__':
    main()
