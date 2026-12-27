#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""代码图谱契约（code-graph contract）· 固化「同一棵源码树用同一套分析逻辑」。

问题：两轮评测指向同一棵 `src` 树，不代表图谱相同。图谱库可能用不同版本的
分析器重建（节点/边规则、跳过目录、词法补齐开关、模块映射都变了），于是
「同一份代码」被解析成不同的符号集合，下游 FP/TC/TRK 指标随之漂移，却被
误读成「实现变了」。

本脚本把 code graph 的构造条件与产物固化为可复核契约：

  - analyzerProfile：分析器名/版本、图谱 schema 版本、必需表、使用的
    节点/边类型、跳过目录、词法补齐开关、模块映射摘要 —— 决定「用什么逻辑」；
  - snapshot：files/nodes/edges 计数与各自的确定性摘要，以及 snapshotDigest；
  - source：源码树的路径+字节摘要（treeHash），独立于图谱库；
  - consistency：图谱 `files` 表与实际源码树对齐（缺文件/多文件/内容过期），
    并校验 `content_hash` 算法（sha1/sha256）是否可逐文件复核；
  - analysis（可选，给 --module-map 时）：符号行数与 rowsDigest，证明同一套
    逻辑产出同一批符号。

契约本身 `contractDigest` 覆盖以上全部字段。两份契约比对即可区分：

  ANALYZER_PROFILE_DRIFT  分析逻辑不同（版本/规则/映射），指标不可比
  GRAPH_SCHEMA_DRIFT      图谱库 schema 不同
  SOURCE_TREE_DRIFT       源码树不同（不是同一基线）
  GRAPH_SNAPSHOT_DRIFT    同一源码树 + 同一逻辑，图谱产物却不同（非确定性）
  ANALYSIS_DRIFT          图谱相同，符号分析输出不同（下游逻辑漂移）
  GRAPH_STALE             图谱库落后于源码树
  GRAPH_STABLE            全部一致

用法：
  code_graph_contract.py build   --root PROJ [--db .homegraph/homegraph.db]
                                 [--module-map map.json] --out contract.json
  code_graph_contract.py verify  --contract contract.json --root PROJ [...]
  code_graph_contract.py compare --a A.json --b B.json [--out cmp.json]
  code_graph_contract.py --self-test
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys

GRAPH_SCHEMA_VERSION = 'hg-1'
CONTRACT_SCHEMA = 'code-graph-contract-1'
ANALYZER_NAME = 'symbol_census'
ANALYZER_VERSION = 'sc-1'
DEFAULT_SKIP_DIRS = sorted({'node_modules', '.git', 'probe', '.homegraph', '.codegraph',
                            'dist', 'pack', '.generated-routes', '__pycache__'})
DEFAULT_TABLES = ('nodes', 'edges', 'files')
GRAPH_NODE_KINDS = ('function', 'method', 'class', 'constant')
GRAPH_EDGE_KINDS = ('calls', 'references', 'instantiates', 'imports')
SOURCE_EXTS = ('.ts', '.tsx', '.js', '.jsx')


def die(msg):
    print(f'[code-graph] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[code-graph] {msg}', file=sys.stderr)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha_obj(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 分析器画像

def graph_build_metadata(db_path):
    """读取图谱库自带的构建元数据：索引器版本、抽取版本、schema 迁移。

    这些字段决定「图谱是谁、用什么版本建出来的」。只比较我们自己的脚本版本
    不足以发现「换了索引器重建同一棵树」；把库内元数据纳入画像，版本一变即漂移。
    """
    meta = {'available': False}
    if not db_path or not os.path.exists(db_path):
        return meta
    con = None
    try:
        con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        cur = con.cursor()
        tables = {r[0] for r in cur.execute(
            "select name from sqlite_master where type='table'")}
        info = {}
        if 'project_metadata' in tables:
            keys = ('indexed_with_version', 'indexed_with_extraction_version',
                    'index_state', 'index_files_discovered',
                    'index_files_accounted')
            for k, v in cur.execute('select key, value from project_metadata'):
                if k in keys:
                    info[k] = v
        schema = []
        if 'schema_versions' in tables:
            schema = sorted(int(r[0]) for r in cur.execute(
                'select version from schema_versions'))
        meta.update({
            'available': True,
            'graphToolVersion': info.get('indexed_with_version'),
            'graphExtractionVersion': info.get('indexed_with_extraction_version'),
            'indexState': info.get('index_state'),
            'dbSchemaMigrations': schema,
            'indexFilesDiscovered': info.get('index_files_discovered'),
            'indexFilesAccounted': info.get('index_files_accounted'),
        })
    except (sqlite3.Error, ValueError) as e:
        meta['error'] = str(e)
    finally:
        if con is not None:
            con.close()
    # 摘要只覆盖「构建逻辑」字段；文件计数属于产物快照，不进入画像。
    meta['metadataSha256'] = sha_obj({k: meta.get(k) for k in
                                      ('available', 'graphToolVersion',
                                       'graphExtractionVersion', 'indexState',
                                       'dbSchemaMigrations')})
    return meta


def analyzer_profile(module_map=None, db_rel='.homegraph/homegraph.db',
                     skip_dirs=None, lexical_fallback=True, build_meta=None):
    """决定「用什么逻辑分析代码」的全部参数；任何一项变化都必须改变摘要。"""
    bm = build_meta or {}
    prof = {
        'analyzer': ANALYZER_NAME,
        'analyzerVersion': ANALYZER_VERSION,
        'graphSchemaVersion': GRAPH_SCHEMA_VERSION,
        'dbRelPath': (db_rel or '').replace(os.sep, '/'),
        'requiredTables': list(DEFAULT_TABLES),
        'nodeKinds': list(GRAPH_NODE_KINDS),
        'edgeKinds': list(GRAPH_EDGE_KINDS),
        'skipDirs': sorted(skip_dirs if skip_dirs is not None else DEFAULT_SKIP_DIRS),
        'lexicalFallback': bool(lexical_fallback),
        'moduleMapSha256': (sha_obj(module_map) if module_map is not None else None),
        'moduleMapEntries': (len(module_map) if module_map is not None else None),
        'graphToolVersion': bm.get('graphToolVersion'),
        'graphExtractionVersion': bm.get('graphExtractionVersion'),
        'indexState': bm.get('indexState'),
        'dbSchemaMigrations': bm.get('dbSchemaMigrations') or [],
        'graphBuildMetadataSha256': bm.get('metadataSha256'),
    }
    prof['profileSha256'] = sha_obj(prof)
    return prof


# ---------------------------------------------------------------- 源码树

def source_tree(root, skip_dirs=None):
    """源码树摘要：相对路径 + 字节 sha256（排除跳过目录与非源码扩展名）。"""
    skip = set(skip_dirs if skip_dirs is not None else DEFAULT_SKIP_DIRS)
    rows = []
    for base, dirs, files in os.walk(root):
        # 点目录（.git/.homegraph…）是工具/元数据，不属于产品源码
        dirs[:] = sorted(d for d in dirs
                         if d not in skip and not d.startswith('.'))
        for name in sorted(files):
            if not name.endswith(SOURCE_EXTS):
                continue
            p = os.path.join(base, name)
            rel = os.path.relpath(p, root).replace(os.sep, '/')
            rows.append({'path': rel, 'sha256': sha_file(p)})
    # 同一内容指纹既保留有序列表摘要，也保留仅路径集合（用于对齐图谱 files 表）
    return {'root': os.path.abspath(root), 'fileCount': len(rows),
            'files': rows, 'treeHash': sha_obj(rows)}


# ---------------------------------------------------------------- 图谱快照

def _table_exists(cur, name):
    return cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                       (name,)).fetchone() is not None


def graph_snapshot(db_path):
    if not os.path.exists(db_path):
        die(f'图谱库不存在: {db_path}')
    con = sqlite3.connect(db_path)
    try:
        cur = con.cursor()
        missing = [t for t in DEFAULT_TABLES if not _table_exists(cur, t)]
        if missing:
            die(f'图谱缺表 {missing}（契约见 deterministic-extraction.md §0）')
        files = [{'path': p, 'contentHash': ch or '', 'size': int(sz or 0)}
                 for p, ch, sz in cur.execute(
                     'SELECT path, content_hash, size FROM files ORDER BY path')]
        nodes = cur.execute('SELECT COUNT(*) FROM nodes').fetchone()[0]
        edges = cur.execute('SELECT COUNT(*) FROM edges').fetchone()[0]
        node_rows = [[k, q, p, int(l or 0)] for k, q, p, l in cur.execute(
            'SELECT kind, qualified_name, file_path, start_line FROM nodes '
            'ORDER BY file_path, start_line, qualified_name')]
        edge_rows = [[s, t, k] for s, t, k in cur.execute(
            'SELECT source, target, kind FROM edges ORDER BY source, target, kind')]
    finally:
        con.close()

    def _digest(rows):
        return sha_obj(rows)

    snap = {
        'files': len(files), 'nodes': nodes, 'edges': edges,
        'filesDigest': _digest(files),
        'nodesDigest': _digest(node_rows),
        'edgesDigest': _digest(edge_rows),
        'contentHashAlgo': _hash_algo(files),
    }
    snap['snapshotDigest'] = sha_obj({k: v for k, v in snap.items()
                                      if k != 'snapshotDigest'})
    return snap, files


def _hash_algo(files):
    lens = {len(f['contentHash']) for f in files if f['contentHash']}
    if not lens:
        return 'unknown'
    if lens == {40}:
        return 'sha1'
    if lens == {64}:
        return 'sha256'
    return 'mixed'


# ---------------------------------------------------------------- 图谱 vs 源码一致性

def consistency(files, source, module_map=None, skip_dirs=None):
    """图谱 `files` 表与真实源码树对齐，并尽可能逐文件复核内容哈希。

    比较范围 = 分析范围（提供模块映射时仅比较其前缀覆盖的源码），避免把
    工具目录/构建配置误判为图谱过期；分析器主动跳过的目录（如 probe）从
    「图谱多出文件」中剔除。
    """
    skip = set(skip_dirs if skip_dirs is not None else DEFAULT_SKIP_DIRS)
    graph_map = {f['path']: f for f in files}
    src_map = {r['path']: r for r in source['files']}

    def in_scope(p):
        if module_map is None:
            return True
        return any(p.startswith(str(prefix)) for prefix, _ in module_map)

    def analyzer_skipped(p):
        return any(seg in skip for seg in p.split('/')[:-1])

    src_scoped = {p: r for p, r in src_map.items() if in_scope(p)}
    graph_scoped = {p: f for p, f in graph_map.items()
                    if p.endswith(SOURCE_EXTS) and in_scope(p)}
    missing = sorted(set(src_scoped) - set(graph_map))
    extra = sorted(p for p in set(graph_scoped) - set(src_scoped)
                   if not analyzer_skipped(p))
    algo = _hash_algo(files)
    stale, unverified = [], []
    for p in sorted(set(src_scoped) & set(graph_map)):
        ch = (graph_map[p].get('contentHash') or '').lower()
        if algo == 'sha1':
            got = hashlib.sha1(open(os.path.join(source['root'], p), 'rb')
                               .read()).hexdigest()
        elif algo == 'sha256':
            got = src_scoped[p]['sha256']
        else:
            unverified.append(p)
            continue
        if ch != got:
            stale.append(p)
    out_of_scope = None
    if module_map is not None:
        out_of_scope = len(src_map) - len(src_scoped)
    return {
        'scope': ('module-map' if module_map is not None else 'all-source'),
        'sameFileSet': not missing and not extra,
        'missingInGraph': missing[:50], 'missingInGraphCount': len(missing),
        'extraInGraph': extra[:50], 'extraInGraphCount': len(extra),
        'staleFiles': stale[:50], 'staleFilesCount': len(stale),
        'unverifiedFilesCount': len(unverified),
        'contentHashAlgo': algo,
        'outOfScopeSourceFiles': out_of_scope,
        'ok': (not missing and not stale and not extra),
    }


# ---------------------------------------------------------------- 符号分析（可选）

def analysis_rows(root, db_path, module_map):
    try:
        import symbol_census as SC
    except ImportError:
        return {'available': False, 'reason': 'symbol_census 不可导入'}
    fp, rows, extra = SC.build(db_path, root, module_map)
    return {'available': True, 'symbolCount': len(rows),
            'rowsDigest': SC.digest(rows),
            'graphFingerprint': fp,
            'lexicalOnly': extra.get('lexicalOnly'),
            'outOfScope': extra.get('outOfScope')}


# ---------------------------------------------------------------- 契约构造

def build_contract(root, db_rel='.homegraph/homegraph.db', module_map=None,
                   skip_dirs=None, lexical_fallback=True, with_analysis=True):
    if not root or not os.path.isdir(root):
        die(f'源码根不存在: {root!r}')
    db_path = db_rel if os.path.isabs(db_rel) else os.path.join(root, db_rel)
    build_meta = graph_build_metadata(db_path)
    prof = analyzer_profile(module_map, db_rel, skip_dirs, lexical_fallback,
                            build_meta)
    src = source_tree(root, skip_dirs)
    snap, files = graph_snapshot(db_path)
    consist = consistency(files, src, module_map, skip_dirs)
    c = {
        'schema': CONTRACT_SCHEMA,
        'graphSchemaVersion': GRAPH_SCHEMA_VERSION,
        'analyzerProfile': prof,
        'analyzerProfileSha256': prof['profileSha256'],
        'graphBuild': build_meta,
        'db': {'relPath': prof['dbRelPath'], 'present': True},
        'snapshot': snap,
        'source': {'root': src['root'], 'treeHash': src['treeHash'],
                   'fileCount': src['fileCount']},
        'consistency': consist,
    }
    if with_analysis and module_map is not None:
        c['analysis'] = analysis_rows(root, db_path, module_map)
    c['contractDigest'] = sha_obj({k: v for k, v in c.items()
                                   if k != 'contractDigest'})
    return c


# ---------------------------------------------------------------- 校验 / 比对

def verify(contract, fresh):
    drifts = []

    def cmp(section, a, b, field):
        if (a or {}).get(field) != (b or {}).get(field):
            drifts.append({'check': f'{section}.{field}',
                           'expected': (a or {}).get(field),
                           'actual': (b or {}).get(field)})

    cmp('profile', contract.get('analyzerProfile'),
        fresh.get('analyzerProfile'), 'profileSha256')
    cmp('graphBuild', contract.get('graphBuild'),
        fresh.get('graphBuild'), 'metadataSha256')
    for field in ('graphSchemaVersion',):
        cmp('root', contract, fresh, field)
    for field in ('filesDigest', 'nodesDigest', 'edgesDigest', 'snapshotDigest'):
        cmp('snapshot', contract.get('snapshot'), fresh.get('snapshot'), field)
    cmp('source', contract.get('source'), fresh.get('source'), 'treeHash')
    if (contract.get('analysis') or {}).get('available'):
        cmp('analysis', contract.get('analysis'), fresh.get('analysis'), 'rowsDigest')
    if contract.get('contractDigest') and fresh.get('contractDigest') != \
            contract.get('contractDigest'):
        drifts.append({'check': 'contractDigest',
                       'expected': contract.get('contractDigest'),
                       'actual': fresh.get('contractDigest')})
    if not (fresh.get('consistency') or {}).get('ok'):
        drifts.append({'check': 'consistency',
                       'expected': '图谱与源码树对齐',
                       'actual': {k: fresh['consistency'].get(k)
                                  for k in ('missingInGraphCount', 'staleFilesCount')}})
    return {'ok': not drifts, 'drifts': drifts,
            'contractDigest': fresh.get('contractDigest'),
            'consistency': fresh.get('consistency')}


def compare(a, b, labels=('a', 'b')):
    reasons = []

    def field(o, *path):
        node = o
        for p in path:
            if not isinstance(node, dict):
                return None
            node = node.get(p)
        return node

    checks = {}
    pa = field(a, 'analyzerProfile', 'profileSha256')
    pb = field(b, 'analyzerProfile', 'profileSha256')
    checks['sameAnalyzerProfile'] = pa is not None and pa == pb
    prof_a = field(a, 'analyzerProfile') or {}
    prof_b = field(b, 'analyzerProfile') or {}
    profile_diffs = sorted(
        k for k in (set(prof_a) | set(prof_b))
        if k != 'profileSha256' and prof_a.get(k) != prof_b.get(k))
    checks['sameGraphSchema'] = (field(a, 'graphSchemaVersion')
                                 == field(b, 'graphSchemaVersion'))
    checks['sameSourceTree'] = (field(a, 'source', 'treeHash')
                                == field(b, 'source', 'treeHash'))
    checks['sameSnapshot'] = (field(a, 'snapshot', 'snapshotDigest')
                              == field(b, 'snapshot', 'snapshotDigest'))
    ra = field(a, 'analysis', 'rowsDigest')
    rb = field(b, 'analysis', 'rowsDigest')
    checks['sameAnalysisRows'] = (None if ra is None or rb is None else ra == rb)
    checks['bothConsistent'] = (bool(field(a, 'consistency', 'ok'))
                                and bool(field(b, 'consistency', 'ok')))

    if not checks['sameGraphSchema']:
        verdict = 'GRAPH_SCHEMA_DRIFT'
        reasons.append('图谱 schema 版本不同')
    elif not checks['sameSourceTree']:
        verdict = 'SOURCE_TREE_DRIFT'
        reasons.append('源码树不同，不是同一基线')
    elif not checks['sameAnalyzerProfile']:
        verdict = 'ANALYZER_PROFILE_DRIFT'
        reasons.append('分析器画像不同（版本/规则/跳过目录/模块映射），指标不可比')
        if profile_diffs:
            reasons.append('不同字段: ' + ', '.join(profile_diffs))
    elif not checks['bothConsistent']:
        verdict = 'GRAPH_STALE'
        reasons.append('至少一方图谱库落后于源码树')
    elif not checks['sameSnapshot']:
        verdict = 'GRAPH_SNAPSHOT_DRIFT'
        reasons.append('同源码树 + 同逻辑，图谱产物不同（重建非确定性）')
    elif checks['sameAnalysisRows'] is False:
        verdict = 'ANALYSIS_DRIFT'
        reasons.append('图谱相同但符号分析输出不同')
    else:
        verdict = 'GRAPH_STABLE'
        reasons.append('分析逻辑、源码树、图谱产物与符号输出一致')

    return {
        'a': labels[0], 'b': labels[1], 'verdict': verdict,
        'comparableForMetrics': verdict == 'GRAPH_STABLE',
        'checks': checks, 'reasons': reasons,
        'profileDiffs': profile_diffs,
        'profileDigests': [pa, pb],
        'snapshotDigests': [field(a, 'snapshot', 'snapshotDigest'),
                            field(b, 'snapshot', 'snapshotDigest')],
        'sourceTreeHashes': [field(a, 'source', 'treeHash'),
                             field(b, 'source', 'treeHash')],
        'contractDigests': [a.get('contractDigest'), b.get('contractDigest')],
    }


# ---------------------------------------------------------------- 自验证

def _make_db(path, root):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    for t in ('files', 'nodes', 'edges'):
        con.execute(f'DROP TABLE IF EXISTS {t}')
    con.execute("CREATE TABLE files (path TEXT PRIMARY KEY, content_hash TEXT, "
                "language TEXT, size INTEGER)")
    con.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, kind TEXT, name TEXT, "
                "qualified_name TEXT, file_path TEXT, language TEXT, "
                "start_line INTEGER, is_exported INTEGER DEFAULT 1)")
    con.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "source TEXT, target TEXT, kind TEXT)")
    files = {}
    for rel in ('src/a.ts', 'src/b.ts'):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            f.write(f'export const {os.path.basename(rel)[0]} = 1;\n')
        files[rel] = hashlib.sha1(open(p, 'rb').read()).hexdigest()
    for rel, ch in files.items():
        con.execute('INSERT INTO files VALUES (?,?,?,?)', (rel, ch, 'ts', 10))
    con.execute("INSERT INTO nodes (id,kind,name,qualified_name,file_path,language,"
                "start_line,is_exported) VALUES "
                "('n1','function','a','a','src/a.ts','ts',1,1)")
    con.execute("INSERT INTO nodes (id,kind,name,qualified_name,file_path,language,"
                "start_line,is_exported) VALUES "
                "('n2','function','b','b','src/b.ts','ts',1,1)")
    con.execute("INSERT INTO edges (source,target,kind) VALUES ('n2','n1','calls')")
    con.commit()
    con.close()


def self_test():
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix='code-graph-')
    root = os.path.join(tmp, 'proj')
    db = os.path.join(root, '.homegraph', 'homegraph.db')
    _make_db(db, root)
    mmap = [['src/', 'CORE']]

    a = build_contract(root, with_analysis=False)
    assert a['consistency']['ok'], a['consistency']
    assert a['consistency']['contentHashAlgo'] == 'sha1'
    assert a['source']['fileCount'] == 2 and a['snapshot']['files'] == 2
    a2 = build_contract(root, with_analysis=False)
    assert a2['contractDigest'] == a['contractDigest'], '契约非确定性'
    assert verify(a, a2)['ok']

    # 同源码 + 同逻辑 → GRAPH_STABLE
    assert compare(a, a2)['verdict'] == 'GRAPH_STABLE'

    # 改分析逻辑（词法补齐关闭）→ ANALYZER_PROFILE_DRIFT
    b = build_contract(root, lexical_fallback=False, with_analysis=False)
    assert compare(a, b)['verdict'] == 'ANALYZER_PROFILE_DRIFT'

    # 改模块映射 → ANALYZER_PROFILE_DRIFT
    c = build_contract(root, module_map=mmap, with_analysis=False)
    assert compare(a, c)['verdict'] == 'ANALYZER_PROFILE_DRIFT'

    # 换索引器版本（图谱库自带元数据）→ ANALYZER_PROFILE_DRIFT
    root2 = os.path.join(tmp, 'meta')
    db2 = os.path.join(root2, '.homegraph', 'homegraph.db')
    _make_db(db2, root2)
    before = build_contract(root2, with_analysis=False)
    con = sqlite3.connect(db2)
    con.execute('CREATE TABLE project_metadata (key TEXT PRIMARY KEY, '
                'value TEXT, updated_at INTEGER)')
    con.execute('CREATE TABLE schema_versions (version INTEGER PRIMARY KEY, '
                'applied_at INTEGER, description TEXT)')
    con.execute("INSERT INTO project_metadata VALUES "
                "('indexed_with_version','1.5.3',0)")
    con.execute("INSERT INTO project_metadata VALUES "
                "('indexed_with_extraction_version','24',0)")
    con.execute("INSERT INTO project_metadata VALUES ('index_state','complete',0)")
    con.execute("INSERT INTO schema_versions VALUES (1,0,'Initial schema')")
    con.execute("INSERT INTO schema_versions VALUES (9,0,'All migrations')")
    con.commit()
    con.close()
    after = build_contract(root2, with_analysis=False)
    cmp_meta = compare(before, after)
    assert cmp_meta['verdict'] == 'ANALYZER_PROFILE_DRIFT', cmp_meta
    assert 'graphToolVersion' in cmp_meta['profileDiffs'], cmp_meta
    assert after['analyzerProfile']['graphToolVersion'] == '1.5.3'
    assert after['analyzerProfile']['graphExtractionVersion'] == '24'
    assert after['analyzerProfile']['dbSchemaMigrations'] == [1, 9]

    # 改源码 → SOURCE_TREE_DRIFT
    with open(os.path.join(root, 'src/a.ts'), 'a', encoding='utf-8') as f:
        f.write('// changed\n')
    # 图谱未重建 → 一致性失败 + 源码树不同
    d = build_contract(root, with_analysis=False)
    assert d['consistency']['staleFilesCount'] == 1, d['consistency']
    assert compare(a, d)['verdict'] in ('SOURCE_TREE_DRIFT', 'GRAPH_STALE'), \
        compare(a, d)

    # 重建图谱（更新哈希）→ 同源但图谱不同 vs a：源码树已变，先回滚源码
    with open(os.path.join(root, 'src/a.ts'), 'w', encoding='utf-8') as f:
        f.write('export const a = 1;\n')
    _make_db(db, root)
    e = build_contract(root, with_analysis=False)
    # 人为制造「同源码同逻辑但图谱不同」：加一个节点
    con = sqlite3.connect(db)
    con.execute("INSERT INTO nodes (id,kind,name,qualified_name,file_path,language,"
                "start_line,is_exported) VALUES "
                "('n3','function','z','z','src/a.ts','ts',1,1)")
    con.commit()
    con.close()
    f = build_contract(root, with_analysis=False)
    assert compare(e, f)['verdict'] == 'GRAPH_SNAPSHOT_DRIFT', compare(e, f)

    # 篡改契约 → verify 失败
    bad = json.loads(json.dumps(a))
    bad['snapshot']['snapshotDigest'] = 'tampered'
    v = verify(bad, a2)
    assert not v['ok'] and any(x['check'] == 'snapshot.snapshotDigest'
                               for x in v['drifts']), v

    # 符号分析行摘要：同一逻辑重复 → 同摘要
    g = build_contract(root, module_map=mmap)
    h = build_contract(root, module_map=mmap)
    if g.get('analysis', {}).get('available'):
        assert g['analysis']['rowsDigest'] == h['analysis']['rowsDigest']
        assert compare(g, h)['verdict'] == 'GRAPH_STABLE', compare(g, h)

    shutil.rmtree(tmp)
    print('[code-graph] SELF-TEST PASS（契约确定/画像漂移/索引器版本漂移/源码漂移/图谱漂移/过期/篡改）')


# ---------------------------------------------------------------- CLI

def _load_json(path, what):
    if not os.path.exists(path):
        die(f'{what} 不存在: {path}')
    try:
        return json.load(open(path, encoding='utf-8'))
    except json.JSONDecodeError as e:
        die(f'{what} JSON 解析失败: {e}')


def _module_map(path):
    if not path:
        return None
    return [tuple(x) for x in _load_json(path, '模块映射')]


def _write(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def main():
    ap = argparse.ArgumentParser(description='代码图谱契约：构造/校验/比对')
    sub = ap.add_subparsers(dest='cmd')
    b = sub.add_parser('build', help='生成图谱契约')
    b.add_argument('--root', required=True)
    b.add_argument('--db', default='.homegraph/homegraph.db')
    b.add_argument('--module-map')
    b.add_argument('--no-lexical', action='store_true')
    b.add_argument('--out', required=True)
    v = sub.add_parser('verify', help='从源码/图谱重建并核对契约')
    v.add_argument('--contract', required=True)
    v.add_argument('--root', required=True)
    v.add_argument('--db', default='.homegraph/homegraph.db')
    v.add_argument('--module-map')
    v.add_argument('--no-lexical', action='store_true')
    c = sub.add_parser('compare', help='比较两份契约')
    c.add_argument('--a', required=True)
    c.add_argument('--b', required=True)
    c.add_argument('--out')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()

    if a.self_test:
        self_test()
        return 0

    mmap = _module_map(getattr(a, 'module_map', None))
    if a.cmd == 'build':
        c = build_contract(a.root, a.db, mmap,
                           lexical_fallback=not a.no_lexical)
        _write(a.out, c)
        log(f"契约 {a.out} · digest={c['contractDigest'][:16]}… · "
            f"files/nodes/edges={c['snapshot']['files']}/{c['snapshot']['nodes']}/"
            f"{c['snapshot']['edges']} · consistency={c['consistency']['ok']}")
        return 0 if c['consistency']['ok'] else 3

    if a.cmd == 'verify':
        want = _load_json(a.contract, '契约')
        fresh = build_contract(a.root, a.db, mmap,
                               lexical_fallback=not a.no_lexical)
        r = verify(want, fresh)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        if not r['ok']:
            die('契约与重建结果不一致')
        log('契约与重建结果逐位一致')
        return 0

    if a.cmd == 'compare':
        r = compare(_load_json(a.a, '契约 A'), _load_json(a.b, '契约 B'))
        if a.out:
            _write(a.out, r)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        log(f"裁决 {r['verdict']}（comparableForMetrics={r['comparableForMetrics']}）")
        return 0 if r['comparableForMetrics'] else 3

    die('需要 build / verify / compare 之一，或 --self-test')
    return 2


if __name__ == '__main__':
    sys.exit(main())
