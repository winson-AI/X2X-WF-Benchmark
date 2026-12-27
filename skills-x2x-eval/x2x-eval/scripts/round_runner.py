#!/usr/bin/env python3
"""轮次执行轨道（E1 → E2 → 枚举门 → 锁 → P2 → 共同核心/门禁 → P3 → 清单）。

为什么需要它：
  单点脚本各自可跑，但一轮评测的「输入冻结、阶段顺序、失败即停、产物只追加、
  双跑同摘要」没有统一约束。本脚本把一轮定义为一份可落盘的 round 配置，
  按声明顺序串行执行，任何必需阶段失败即中断；同名产物默认不可覆盖，
  只有内容一致时视为幂等重跑。最终产出 run-manifest.json（轮次哈希 + 阶段
  退出码 + 输入/输出哈希链），供跨轮比较与复核。

round 配置（JSON）：
  {
    "roundId": "round-YYYYMMDD-01",
    "description": "可选说明",
    "configDir": "相对 round 文件或绝对路径（命令中 {configDir} 解析）",
    "source": {"root": "源工程根（可选，进入输入哈希）"},
    "target": {"root": "目标工程根（可选，进入输入哈希）"},
    "inputs": ["额外的输入文件/目录（可选，进入输入哈希）"],
    "stages": [
      {"name": "census", "cmd": ["python3", "symbol_census.py", "..."],
       "required": true, "outputs": ["census/symbols.stable.jsonl"]}
    ]
  }

占位符：{out} 轮次输出目录；{round} roundId；{configDir} 配置目录；
        {stage} 阶段名。命令按 argv 数组执行，不经 shell（避免注入与引号问题）；
        Windows 以外的 shell 语义请显式写成 bash -lc "…"。

退出码：
  0 计划/执行/校验成功；非 0 表示配置非法、必需阶段失败、产物被改写
  （append-only 冲突）或双跑摘要不一致。
"""
import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

try:
    import measurement_lock as ML
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    ML = None

ROUND_SCHEMA = 'round-runner-1'
DEFAULT_EXCLUDE = {'.git', 'node_modules', '__pycache__', '.DS_Store'}


def die(msg):
    print(f'[round-runner] FAIL {msg}', file=sys.stderr)
    sys.exit(1)


def log(msg):
    print(f'[round-runner] {msg}')


def _sha_file(path):
    if ML is not None:
        return ML.sha256_file(path)
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _sha_obj(obj):
    if ML is not None:
        return ML.sha256_obj(obj)
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _tree_hash(root):
    """目录内容哈希：相对路径 + 文件字节哈希（排除 .git/node_modules 等）。"""
    if not root or not os.path.exists(root):
        return None
    if os.path.isfile(root):
        return _sha_file(root)
    rows = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in DEFAULT_EXCLUDE)
        for name in sorted(files):
            if name in DEFAULT_EXCLUDE:
                continue
            p = os.path.join(base, name)
            rel = os.path.relpath(p, root).replace(os.sep, '/')
            rows.append({'path': rel, 'sha256': _sha_file(p)})
    return _sha_obj(rows) if rows else None


def load_round(path):
    if not os.path.exists(path):
        die(f'round 配置不存在: {path}')
    try:
        cfg = json.load(open(path, encoding='utf-8'))
    except json.JSONDecodeError as e:
        die(f'round 配置不是合法 JSON: {e}')
    if not isinstance(cfg, dict):
        die('round 配置必须是 JSON 对象')
    if not cfg.get('roundId'):
        die('round 配置缺少 roundId')
    stages = cfg.get('stages')
    if not isinstance(stages, list) or not stages:
        die('round 配置缺少 stages（至少一个阶段）')
    names = set()
    for s in stages:
        if not isinstance(s, dict) or not s.get('name') or not s.get('cmd'):
            die(f'阶段必须含 name 与 cmd: {s!r}')
        if s['name'] in names:
            die(f'阶段名重复: {s["name"]}')
        names.add(s['name'])
        if not isinstance(s['cmd'], list) or not all(isinstance(x, str) for x in s['cmd']):
            die(f'阶段 {s["name"]} 的 cmd 必须是字符串数组')
    return cfg


def resolve(cfg, out_dir, config_dir):
    """解析占位符，返回执行计划（不改动文件系统）。"""
    mapping = {'{out}': out_dir, '{round}': cfg['roundId'],
               '{configDir}': config_dir}
    plan = []
    for s in cfg['stages']:
        cmd = []
        for token in s['cmd']:
            for k, v in mapping.items():
                token = token.replace(k, v)
            token = token.replace('{stage}', s['name'])
            cmd.append(token)
        outputs = []
        for o in s.get('outputs') or []:
            for k, v in mapping.items():
                o = o.replace(k, v)
            o = o.replace('{stage}', s['name'])
            outputs.append(o)
        plan.append({'name': s['name'], 'cmd': cmd,
                     'required': bool(s.get('required', True)),
                     'outputs': outputs})
    return plan


def _graph_contract(root, spec, config_dir):
    """把图谱契约摘要放进输入哈希：同一棵码树必须用同一套分析逻辑。"""
    if not root:
        return None
    spec = spec or {}
    db_rel = spec.get('db') or '.homegraph/homegraph.db'
    db_path = db_rel if os.path.isabs(db_rel) else os.path.join(root, db_rel)
    if not os.path.exists(db_path):
        return {'present': False, 'dbRelPath': db_rel}
    mmap = None
    mmp = spec.get('moduleMap')
    if mmp:
        p = mmp if os.path.isabs(mmp) else os.path.join(config_dir or '.', mmp)
        if os.path.exists(p):
            mmap = [tuple(x) for x in json.load(open(p, encoding='utf-8'))]
    try:
        import code_graph_contract as CGC
        c = CGC.build_contract(root, db_rel, mmap,
                               lexical_fallback=not spec.get('noLexical'),
                               with_analysis=False)
    except SystemExit:
        return {'present': True, 'error': '图谱契约构建失败'}
    return {'present': True,
            'contractDigest': c['contractDigest'],
            'analyzerProfileSha256': c['analyzerProfileSha256'],
            'snapshotDigest': c['snapshot']['snapshotDigest'],
            'treeHash': c['source']['treeHash'],
            'consistent': c['consistency']['ok'],
            'missingInGraphCount': c['consistency']['missingInGraphCount'],
            'staleFilesCount': c['consistency']['staleFilesCount']}


def input_hashes(cfg, config_dir=None):
    """输入哈希：配置本身 + 源/目标根树哈希 + 代码图谱契约 + 显式输入。"""
    src = cfg.get('source') or {}
    tgt = cfg.get('target') or {}
    src_hash = _tree_hash(src.get('root'))
    tgt_hash = _tree_hash(tgt.get('root'))
    out = {'roundConfig': None,
           # 规范键（跨轮 scope 解析用）；旧键保留为别名
           'sourceTreeHash': src_hash, 'targetTreeHash': tgt_hash,
           'sourceTree': src_hash, 'targetTree': tgt_hash,
           'sourceGraph': _graph_contract(src.get('root'), src, config_dir),
           'targetGraph': _graph_contract(tgt.get('root'), tgt, config_dir),
           'extra': []}
    for p in cfg.get('inputs') or []:
        if not os.path.exists(p):
            die(f'输入不存在: {p}')
        out['extra'].append({'path': p, 'sha256': _tree_hash(p)})
    return out


def _write_if_same_or_new(path, data, manifest_owned):
    """append-only：已存在则要求内容一致；不一致即失败（不静默覆盖）。"""
    if os.path.exists(path):
        old = open(path, 'rb').read()
        if old != data:
            if manifest_owned:
                return 'rewritten'
            die(f'产物已存在且内容不同（append-only 冲突）: {path}')
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    return 'written'


def run_round(cfg, out_dir, config_dir, dry_run=False, allow_manifest_rewrite=False):
    plan = resolve(cfg, out_dir, config_dir)
    # 计划摘要用「未解析模板」，避免输出目录绝对路径进入跨跑摘要
    plan_digest = _sha_obj([{'name': s['name'], 'cmd': s['cmd'],
                             'required': bool(s.get('required', True)),
                             'outputs': s.get('outputs') or []}
                            for s in cfg['stages']])

    def _templated(tokens):
        return [t.replace(out_dir, '{out}') for t in tokens]

    manifest_path = os.path.join(out_dir, 'run-manifest.json')
    if os.path.exists(manifest_path) and not allow_manifest_rewrite:
        die(f'轮次产物已存在（append-only；换 roundId 或显式 --allow-manifest-rewrite）: '
            f'{manifest_path}')
    os.makedirs(out_dir, exist_ok=True)
    logs = os.path.join(out_dir, 'logs')
    os.makedirs(logs, exist_ok=True)
    stages = []
    failed = False
    aborted = False
    for st in plan:
        entry = {'name': st['name'], 'cmd': _templated(st['cmd']),
                 'required': st['required']}
        if dry_run:
            entry['status'] = 'planned'
            stages.append(entry)
            continue
        proc = subprocess.run(st['cmd'], capture_output=True, text=True)
        log_path = os.path.join(logs, st['name'] + '.log')
        _write_if_same_or_new(log_path, (proc.stdout + proc.stderr).encode('utf-8'),
                              manifest_owned=False)
        entry.update({'status': 'ok' if proc.returncode == 0 else 'failed',
                      'exitCode': proc.returncode,
                      'log': os.path.relpath(log_path, out_dir).replace(os.sep, '/')})
        outs = []
        for o in st['outputs']:
            outs.append({'path': os.path.relpath(o, out_dir).replace(os.sep, '/'),
                         'exists': os.path.exists(o),
                         'sha256': _sha_file(o) if os.path.exists(o) else None})
        entry['outputs'] = outs
        stages.append(entry)
        if proc.returncode != 0:
            failed = True
            if st['required']:
                entry['aborted'] = '必需阶段失败，后续阶段未执行'
                aborted = True
                break
    manifest = {
        'schema': ROUND_SCHEMA,
        'roundId': cfg['roundId'],
        'description': cfg.get('description'),
        'configDir': config_dir,
        'inputs': input_hashes(cfg, config_dir),
        'planDigest': plan_digest,
        'stages': stages,
        'summary': {
            'total': len(plan),
            'ok': sum(1 for s in stages if s.get('status') == 'ok'),
            'failed': sum(1 for s in stages if s.get('status') == 'failed'),
            'planned': sum(1 for s in stages if s.get('status') == 'planned'),
            'aborted': aborted,
        },
    }
    manifest['manifestDigest'] = _sha_obj({k: v for k, v in manifest.items()
                                           if k != 'manifestDigest'})
    if not dry_run:
        data = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True).encode()
        _write_if_same_or_new(manifest_path, data, manifest_owned=True)
    return manifest


def verify_round(out_dir):
    """校验清单：重算输入/输出哈希，任何漂移即失败。"""
    mp = os.path.join(out_dir, 'run-manifest.json')
    if not os.path.exists(mp):
        die(f'清单不存在: {mp}')
    m = json.load(open(mp, encoding='utf-8'))
    drifts = []
    if _sha_obj({k: v for k, v in m.items() if k != 'manifestDigest'}) != m.get('manifestDigest'):
        drifts.append({'check': 'manifestDigest', 'detail': '清单自身被改写'})
    for s in m.get('stages') or []:
        for o in s.get('outputs') or []:
            p = os.path.join(out_dir, o['path'])
            if not os.path.exists(p):
                drifts.append({'check': 'output-missing', 'stage': s['name'],
                               'path': o['path']})
            elif _sha_file(p) != o['sha256']:
                drifts.append({'check': 'output-drift', 'stage': s['name'],
                               'path': o['path'],
                               'expected': o['sha256'], 'actual': _sha_file(p)})
    return {'ok': not drifts, 'drifts': drifts,
            'roundId': m.get('roundId'), 'digest': m.get('manifestDigest')}


def double_run(cfg, config_dir, work_root):
    """双跑：两个隔离目录执行同一计划，比较 manifestDigest（证明确定性）。"""
    digests = []
    results = []
    for tag in ('a', 'b'):
        out = os.path.join(work_root, tag)
        os.makedirs(out, exist_ok=True)
        m = run_round(cfg, out, config_dir)
        digests.append(m['manifestDigest'])
        results.append(m)
    return {'ok': digests[0] == digests[1], 'digests': digests,
            'stages': [r['summary'] for r in results]}


def _self_test():
    td = tempfile.mkdtemp(prefix='round-runner-')
    try:
        def stage(name, text, sub):
            code = ('import pathlib,sys; p=pathlib.Path(sys.argv[1]); '
                    f'p.mkdir(parents=True,exist_ok=True); (p/"{sub}").write_text("{text}")')
            return {'name': name,
                    'cmd': [sys.executable, '-c', code, '{out}/' + name],
                    'outputs': ['{out}/' + name + '/' + sub]}
        cfg = {
            'roundId': 'round-selftest-01',
            'description': '自检：确定性阶段 + 失败即停 + 产物只追加',
            'stages': [stage('e1', 'census', 'census.json'),
                       stage('e2', 'inv', 'inventory.json')],
        }

        d1 = double_run(cfg, td, os.path.join(td, 'run'))
        assert d1['ok'], d1

        out = os.path.join(td, 'single')
        m = run_round(cfg, out, td)
        assert m['summary']['ok'] == 2 and not m['summary']['aborted'], m['summary']
        v = verify_round(out)
        assert v['ok'], v

        # 重跑同一轮：清单已存在 → 拒绝覆盖
        try:
            run_round(cfg, out, td)
            raise AssertionError('应拒绝覆盖已存在轮次')
        except SystemExit:
            pass

        # 必需阶段失败 → 后续阶段不执行
        bad = dict(cfg)
        bad['roundId'] = 'round-selftest-bad'
        bad['stages'] = [{'name': 'boom',
                          'cmd': [sys.executable, '-c', 'import sys; sys.exit(3)'],
                          'required': True}]
        mb = run_round(bad, os.path.join(td, 'bad'), td)
        assert mb['summary']['failed'] == 1 and mb['summary']['aborted']

        # 非必需失败 → 不中断
        soft = dict(cfg)
        soft['roundId'] = 'round-selftest-soft'
        soft['stages'] = [{'name': 'soft',
                           'cmd': [sys.executable, '-c', 'import sys; sys.exit(3)'],
                           'required': False},
                          {'name': 'after',
                           'cmd': [sys.executable, '-c', 'print(1)']}]
        ms = run_round(soft, os.path.join(td, 'soft'), td)
        assert ms['summary']['failed'] == 1 and not ms['summary']['aborted'], ms['summary']
        print('[round-runner] SELF-TEST PASS（双跑同 digest / 产物只追加 / '
              '必需失败即停 / 非必需失败继续 / 清单自校验）')
    finally:
        shutil.rmtree(td, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description='轮次执行轨道（E1→E2→…→P3）')
    sub = ap.add_subparsers(dest='cmd')

    p = sub.add_parser('plan', help='解析并打印执行计划（不执行）')
    p.add_argument('--round', required=True)
    p.add_argument('--out', required=True)

    r = sub.add_parser('run', help='按计划执行并产出 run-manifest.json')
    r.add_argument('--round', required=True)
    r.add_argument('--out', required=True)
    r.add_argument('--allow-manifest-rewrite', action='store_true',
                   help='允许覆盖已存在的 run-manifest.json（默认 append-only）')

    d = sub.add_parser('double-run', help='隔离双跑并比较 manifestDigest')
    d.add_argument('--round', required=True)
    d.add_argument('--work', required=True)

    v = sub.add_parser('verify', help='校验清单与产物哈希')
    v.add_argument('--out', required=True)

    sub.add_parser('--self-test', help=argparse.SUPPRESS)
    ap.add_argument('--self-test', action='store_true', help=argparse.SUPPRESS)

    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if a.cmd == 'plan':
        cfg = load_round(a.round)
        config_dir = os.path.abspath(os.path.dirname(a.round))
        out_dir = os.path.abspath(a.out)
        plan = resolve(cfg, out_dir, config_dir)
        print(json.dumps({'roundId': cfg['roundId'], 'stages': plan},
                         ensure_ascii=False, indent=1))
    elif a.cmd == 'run':
        cfg = load_round(a.round)
        config_dir = os.path.abspath(os.path.dirname(a.round))
        m = run_round(cfg, os.path.abspath(a.out), config_dir,
                      allow_manifest_rewrite=a.allow_manifest_rewrite)
        log(f"round={m['roundId']} digest={m['manifestDigest'][:16]}… "
            f"ok={m['summary']['ok']} failed={m['summary']['failed']} "
            f"aborted={m['summary']['aborted']}")
        if m['summary']['aborted']:
            sys.exit(1)
    elif a.cmd == 'double-run':
        cfg = load_round(a.round)
        config_dir = os.path.abspath(os.path.dirname(a.round))
        r = double_run(cfg, config_dir, os.path.abspath(a.work))
        log(f"double-run ok={r['ok']} digests={[d[:12] for d in r['digests']]}")
        if not r['ok']:
            sys.exit(1)
    elif a.cmd == 'verify':
        r = verify_round(a.out)
        log(f"verify ok={r['ok']} round={r['roundId']} "
            f"drifts={len(r['drifts'])}")
        if not r['ok']:
            for d in r['drifts'][:10]:
                log(f"  drift {d}")
            sys.exit(1)
    else:
        ap.print_help()


if __name__ == '__main__':
    main()
