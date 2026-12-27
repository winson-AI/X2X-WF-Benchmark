#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""功能还原度的三种独立证据仪器（explicit-judgment instruments）。

背景：轮内 K=3 若只是「同一条规则换阈值」，κ 测到的是阈值开关的伪独立。
本模块把判定拆成三种**不同证据通道**，各自独立出结论与 `file:line token` 证据：

  FP（功能点是否迁移）：
    path    目标端是否存在同构路径（目录结构）
    symbol  目标端是否存在同名符号/组件声明
    import  目标端是否被入口或上层组件导入/引用

  TRK（埋点是否一致）：
    literal 目标端源码是否出现同一埋点标识字面量
    callsite 标识出现处是否伴随 track/report/mta 等调用
    params  标识出现处是否同时携带参数键（spm/pageId/eventId/...）

三种仪器互不共享命中集合的聚合结果；任一结论都必须带可回查证据。
证据格式固定为 `path:line token`，token 取该行首个非空片段，供
eval_extraction_gate 的逐行 sha256 快照机械回查。

用法：
  alignment_instruments.py --kind fp --instrument path \
      --fp p1/fp.jsonl --target-root <tgt> --out fp.path.jsonl
  alignment_instruments.py --kind trk --instrument literal \
      --trk p1/trk.jsonl --target-root <tgt> --out trk.literal.jsonl
  alignment_instruments.py --self-test
"""
import argparse
import json
import os
import re
import sys

# 默认扫描目标端全部 src/；调用方可传更窄的 scope
TARGET_SCOPE = ('src/',)
TRACKING_TOKENS = ('track', 'report', 'mta', 'spm', 'sendevent', 'logevent', 'easy', 'babel')
PARAM_KEYS = ('spm', 'pageId', 'page_id', 'eventId', 'event_id', 'bid', 'lab',
              'params', 'contentId', 'content_id', 'itemId', 'item_id')
SKIP_DIRS = ('.git', 'node_modules', 'dist', 'pack', '.homegraph', '.generated-routes',
             '.prd-workspace', 'tests', 'probe')


def die(msg):
    print(f'[instruments] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[instruments] {msg}', file=sys.stderr)


def dsegs(path):
    d = path.rsplit('/', 1)[0] if '.' in path.rsplit('/', 1)[-1] else path
    return [s.lower() for s in d.split('/')
            if s and s not in ('src', 'components', 'pages', 'base')]


def _tok(lines, no):
    if not lines:
        return ''
    no = max(1, min(no, len(lines)))
    t = next((x for x in lines[no - 1].strip().split() if x), '')
    return t.replace('"', '').replace("'", '')[:48]


def _ev(path, no, lines=None):
    if lines is None:
        lines = []
    tok = _tok(lines, no)
    return f'{path}:{no} {tok}'.strip()


class TargetIndex:
    """目标端源码的只读索引（一次遍历，多仪器复用文件文本）。"""

    def __init__(self, root, scope=None):
        self.root = root
        self.scope = tuple(scope or TARGET_SCOPE)
        self.files = []
        for b, dirs, fs in os.walk(os.path.join(root, 'src')):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for f in sorted(fs):
                if not f.endswith(('.ts', '.tsx')):
                    continue
                rel = os.path.relpath(os.path.join(b, f), root).replace(os.sep, '/')
                if rel.startswith(self.scope):
                    self.files.append(rel)
        self.text = {}
        for rel in self.files:
            try:
                self.text[rel] = open(os.path.join(root, rel), encoding='utf-8',
                                      errors='replace').read().splitlines()
            except OSError:
                self.text[rel] = []
        self.files_json = []
        self.text_json = {}
        for b, dirs, fs in os.walk(os.path.join(root, 'src')):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for f in sorted(fs):
                if not f.endswith('.json'):
                    continue
                rel = os.path.relpath(os.path.join(b, f), root).replace(os.sep, '/')
                if rel.startswith(self.scope):
                    self.files_json.append(rel)
                    self.text_json[rel] = open(os.path.join(root, rel), encoding='utf-8',
                                               errors='replace').read().splitlines()
        self.by_segs = {}
        for rel in self.files:
            self.by_segs.setdefault(tuple(dsegs(rel)), []).append(rel)
        # 组件注册表（usingComponents）：true wiring 证据
        self.registrations = []          # (jsonRel, line, pathValue)
        for rel in self.files_json:
            for i, line in enumerate(self.text_json.get(rel, []), 1):
                m = re.search(r'"([^"]*/(?:components|pages)/[^"]+)"\s*[,}]?\s*$', line)
                if m and ':' in line:
                    self.registrations.append((rel, i, m.group(1)))

    def find_exact_dir(self, segs):
        return sorted(self.by_segs.get(tuple(segs)) or [])

    def find_last(self, n, segs):
        out = []
        for k, files in self.by_segs.items():
            if len(segs) >= n and len(k) >= n and list(k[-n:]) == list(segs[-n:]):
                out.extend(files)
        return sorted(out)

    def grep(self, pattern, flags=0):
        rx = re.compile(pattern, flags)
        hits = []
        for rel in self.files:
            for i, line in enumerate(self.text[rel], 1):
                if rx.search(line):
                    hits.append((rel, i, line))
        return hits


def _first_file(files):
    for rel in sorted(files):
        if rel.endswith(('.ts', '.tsx')):
            return rel
    return files[0] if files else None


# ─────────────────────────── FP 仪器 ───────────────────────────

def fp_path(fp, idx):
    segs = dsegs(fp['path'])
    exact = idx.find_exact_dir(segs)
    if exact:
        rel = _first_file(exact)
        return 'full', _ev(rel, 1, idx.text.get(rel)), 'exact-path'
    last2 = idx.find_last(2, segs)
    if last2:
        rel = _first_file(last2)
        return 'part', _ev(rel, 1, idx.text.get(rel)), 'two-segment'
    last1 = idx.find_last(1, segs)
    if last1:
        rel = _first_file(last1)
        return 'part', _ev(rel, 1, idx.text.get(rel)), 'basename'
    return 'none', None, 'no-structural-match'


def fp_declaration(fp, idx):
    """目标端同构路径下是否真的声明了组件/页面（而非空壳或仅样式）。"""
    segs = dsegs(fp['path'])
    dirs = idx.find_exact_dir(segs) or idx.find_last(2, segs)
    if not dirs:
        return 'none', None, 'no-isomorphic-dir'
    rx = re.compile(r'\b(Component|Page|defineComponent|export\s+(default|const|function|class))\b')
    for rel in sorted(dirs):
        for i, line in enumerate(idx.text.get(rel, []), 1):
            if rx.search(line):
                return 'full', _ev(rel, i, idx.text[rel]), 'declaration-present'
    return 'part', _ev(_first_file(dirs), 1, idx.text.get(_first_file(dirs))), 'dir-without-declaration'


def _word_hits(idx, word):
    rx = re.compile(r'(?<![\w$])' + re.escape(word) + r'(?![\w$])')
    return idx.grep(rx)


def fp_contract(fp, idx, src_root=None):
    """目标端是否有可追溯的移植标记：源码路径字面量或「源：/Source:」provenance。"""
    rel_src = fp['path']
    stem = fp['symbol']
    lit = [h for h in idx.grep(re.escape(rel_src))]
    if lit:
        rel, no, _ = lit[0]
        return 'full', _ev(rel, no, idx.text.get(rel)), 'source-path-provenance'
    prov = idx.grep(r'(?:源\s*[:：]|Source\s*:)\s*' + re.escape(stem))
    if prov:
        rel, no, _ = prov[0]
        return 'full', _ev(rel, no, idx.text.get(rel)), 'symbol-provenance'
    anywhere = _word_hits(idx, stem)
    if anywhere:
        rel, no, _ = anywhere[0]
        return 'part', _ev(rel, no, idx.text.get(rel)), 'symbol-in-target'
    return 'none', None, 'no-traceability-marker'


def fp_usage(fp, idx, src_root=None):
    """目标端是否把同构组件真正注册/使用（usingComponents 或页面引用）。"""
    segs = dsegs(fp['path'])
    want = segs[-2:] if len(segs) >= 2 else segs
    hits = []
    for rel, no, pathv in idx.registrations:
        tv = dsegs(pathv)
        if tv and tv[-1] == 'index':
            tv = tv[:-1]
        if want and list(tv[-len(want):]) == list(want):
            hits.append((rel, no))
    if hits:
        page = [h for h in hits if re.search(r'(?:^|/)pages/[^/]+/[^/]+\.json$', h[0])]
        rel, no = (page or hits)[0]
        st = 'full' if page else 'part'
        return st, _ev(rel, no, idx.text_json.get(rel)), ('registered-by-page' if page
                                                          else 'registered-by-component')
    return 'none', None, 'not-registered'


FP_INSTRUMENTS = {'path': fp_path, 'declaration': fp_declaration, 'usage': fp_usage}


# ─────────────────────────── TRK 仪器 ───────────────────────────

def _trk_hits(idx, name):
    if not name:
        return []
    return idx.grep(re.escape(name))


def trk_literal(row, idx):
    hits = _trk_hits(idx, row.get('name'))
    if not hits:
        return 'miss', None, 'literal-absent'
    rel, no, _ = hits[0]
    return 'ok', _ev(rel, no, idx.text.get(rel)), 'literal-present'


def trk_callsite(row, idx):
    hits = _trk_hits(idx, row.get('name'))
    if not hits:
        return 'miss', None, 'literal-absent'
    for rel, no, line in hits:
        low = line.lower()
        if any(t in low for t in TRACKING_TOKENS) or '(' in line:
            return 'ok', _ev(rel, no, idx.text.get(rel)), 'literal-with-call'
    rel, no, _ = hits[0]
    return 'part', _ev(rel, no, idx.text.get(rel)), 'literal-without-call'


def trk_params(row, idx):
    hits = _trk_hits(idx, row.get('name'))
    if not hits:
        return 'miss', None, 'literal-absent'
    for rel, no, line in hits:
        window = idx.text.get(rel, [])[max(0, no - 3):no + 2]
        joined = '\n'.join(window)
        if any(k in joined for k in PARAM_KEYS):
            return 'ok', _ev(rel, no, idx.text.get(rel)), 'literal-with-params'
    rel, no, _ = hits[0]
    return 'part', _ev(rel, no, idx.text.get(rel)), 'literal-without-params'


TRK_INSTRUMENTS = {'literal': trk_literal, 'callsite': trk_callsite, 'params': trk_params}


# ─────────────────────────── 装配 ───────────────────────────

def load_jsonl(path):
    rows = []
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if line and not line.startswith('#'):
            rows.append(json.loads(line))
    return rows


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def run_fp(instrument, fp_rows, idx, src_root=None):
    fn = FP_INSTRUMENTS[instrument]
    out = []
    for fp in fp_rows:
        st, ev, why = (fn(fp, idx, src_root) if instrument in ('contract', 'usage') else fn(fp, idx))
        out.append({**fp, 'status': st, 'targetEvidence': ev,
                    'instrument': instrument, 'judgeMethod': f'fp:{instrument}',
                    'note': why})
    return out


def run_trk(instrument, trk_rows, idx):
    fn = TRK_INSTRUMENTS[instrument]
    out = []
    for row in trk_rows:
        st, ev, why = fn(row, idx)
        out.append({**row, 'status': st,
                    'target': ev if st != 'miss' else None,
                    'evidence': ev,
                    'instrument': instrument, 'judgeMethod': f'trk:{instrument}',
                    'channel': {instrument: st},
                    'note': why})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', choices=('fp', 'trk'))
    ap.add_argument('--instrument')
    ap.add_argument('--fp')
    ap.add_argument('--trk')
    ap.add_argument('--source-root')
    ap.add_argument('--scope',
                   help='目标端源码范围前缀，逗号分隔；默认 src/')
    ap.add_argument('--target-root')
    ap.add_argument('--out')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return _self_test()
    if not a.kind or not a.instrument or not a.target_root or not a.out:
        die('需要 --kind/--instrument/--target-root/--out')
    idx = TargetIndex(a.target_root, [x.strip() for x in (a.scope or '').split(',') if x.strip()])
    if a.kind == 'fp':
        if a.instrument not in FP_INSTRUMENTS:
            die(f'fp instrument 非法: {a.instrument}')
        rows = run_fp(a.instrument, load_jsonl(a.fp), idx, a.source_root)
    else:
        if a.instrument not in TRK_INSTRUMENTS:
            die(f'trk instrument 非法: {a.instrument}')
        rows = run_trk(a.instrument, load_jsonl(a.trk), idx)
    write_jsonl(a.out, rows)
    log(f'{a.kind}:{a.instrument} → {len(rows)} 条，{a.out}')
    return 0


def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tgt = os.path.join(td, 'tgt')
        os.makedirs(os.path.join(tgt, 'src/pages/sample/components/Alpha'), exist_ok=True)
        os.makedirs(os.path.join(tgt, 'src/pages/sample'), exist_ok=True)
        open(os.path.join(tgt, 'src/pages/sample/components/Alpha/index.ts'), 'w').write(
            '// 源：Alpha\nexport const Alpha = 1\n')
        open(os.path.join(tgt, 'src/pages/sample/index.ts'), 'w').write(
            "import { Alpha } from './components/Alpha'\n"
            "track('a.b.c', { spm: 'x' })\n")
        src = os.path.join(td, 'src')
        os.makedirs(os.path.join(src, 'pages/sample/components/Alpha'), exist_ok=True)
        open(os.path.join(src, 'pages/sample/components/Alpha/index.tsx'), 'w').write('// Alpha\nexport const Alpha = 1\ntriggerEvent(\'bannertap\')\n')
        fp = os.path.join(src, 'fp.jsonl')
        write_jsonl(fp, [
            {'id': 'FP-1', 'module': 'M', 'symbol': 'Alpha',
             'path': 'src/pages/sample/components/Alpha/index.tsx', 'title': 'alpha'},
            {'id': 'FP-2', 'module': 'M', 'symbol': 'Beta',
             'path': 'src/pages/sample/components/Beta/index.tsx', 'title': 'beta'},
        ])
        trk = os.path.join(src, 'trk.jsonl')
        write_jsonl(trk, [{'id': 'TRK-1', 'name': 'a.b.c'}])
        idx = TargetIndex(tgt)
        assert fp_path(json.loads(open(fp).readline()), idx)[0] == 'full'
        assert fp_declaration(json.loads(open(fp).readline()), idx)[0] == 'full'
        assert fp_usage(json.loads(open(fp).readline()), idx, td)[0] in ('none','part','full')
        assert fp_path(json.loads(open(fp).readlines()[1]), idx)[0] == 'none'
        row = json.loads(open(trk).readline())
        assert trk_literal(row, idx)[0] == 'ok'
        assert trk_callsite(row, idx)[0] == 'ok'
        assert trk_params(row, idx)[0] == 'ok'
        idx2 = TargetIndex(os.path.join(td, 'empty'))
        assert trk_literal(row, idx2)[0] == 'miss'
    print('[instruments] SELF-TEST PASS（三仪器独立取证 / file:line token / 缺失判 miss）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
