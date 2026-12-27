#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""证据生成期校验器（deterministic-extraction.md R4 的可执行侧）。

校验项（机械）：
  E1 路径形态：仓库根完整相对路径（禁裸文件名/绝对路径）
  E2 存在性：文件必须存在；target 模式探测路由别名（pages/X → src/pages/X）
  E3 行界：行号（含区间上界）必须在文件范围内
  E4 脆弱锚：命中行超长或文件行数过少 → 警告（建议片段锚）
  E5 scope：target 模式引用评估工装目录（--exclude，默认 probe/）一律违规
  E6 注释区间锚：引用行落在注释内（块注释 /*…*/ 含 JSX {/*…*/}、整行 //）→ 违规

用法：
  evidence_lint.py --root <工程根> --jsonl <file> [--field targetEvidence]
      [--mode target|source] [--exclude probe] [--out lint-report.json]
  evidence_lint.py --self-test
退出码：0=干净（警告允许）；1=有违规（生成期必须修复后再返回）
"""
import argparse
import json
import os
import re
import sys
import tempfile

LOC = re.compile(r'([\w./\\-]+\.(?:ts|tsx|js|jsx|html|css|json|swift|kt))[:：](\d+)(?:-(\d+))?')
FRAGILE_LINE_CHARS = 600
FRAGILE_FILE_LINES = 10


def _scan_comment_lines(text):
    """词法状态机：返回「整行处于注释内」的行号集合（1-based）。

  规则（避免误报真锚）：
  - 块注释 /*…*/：内部行全部计入；起始行仅当前缀只含空白或 '{'（JSX 注释形态
    `{/* … */}`）时计入；结束行仅当其后缀只含空白或 '}'（`*/}`）时计入。
  - 行注释 //：仅当整行注释（前缀只含空白）时计入；行尾注释不掩盖行内代码。
  - 字符串字面量（'/'/'/`，含转义）内的 // 与 /* 不计注释。
  """
    covered = set()
    i, n, line = 0, len(text), 1
    state = None                     # None | 'line' | 'block' | 引号字符
    prefix = ''                      # 当前行注释开始前的非空白字符（用于整行判定）
    block_start, block_clean = 0, False
    line_comment_clean = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ''
        if state is None:
            if ch in ('"', "'", '`'):
                state = ch
                prefix += 'q'
            elif ch == '/' and nxt == '/':
                state = 'line'
                line_comment_clean = prefix == ''
                i += 1
            elif ch == '/' and nxt == '*':
                state = 'block'
                block_start, block_clean = line, prefix in ('', '{')
                i += 1
            elif not ch.isspace():
                prefix += ch
        elif state in ('"', "'", '`'):
            if ch == '\\':
                i += 1
            elif ch == state:
                state = None
        elif state == 'line':
            if ch == '\n':
                if line_comment_clean:
                    covered.add(line)
                state = None
        elif state == 'block':
            if ch == '*' and nxt == '/':
                j = i + 2
                suffix_clean = True
                while j < n and text[j] != '\n':
                    if not text[j].isspace() and text[j] != '}':
                        suffix_clean = False
                        break
                    j += 1
                if block_clean:
                    covered.add(block_start)
                if suffix_clean:
                    covered.add(line)
                covered.update(range(block_start + 1, line))
                state = None
                i += 1
        if ch == '\n':
            line += 1
            prefix = ''
        i += 1
    if state == 'block':             # 未闭合块注释（异常源码）：保守整段计入
        if block_clean:
            covered.add(block_start)
        covered.update(range(block_start + 1, line + 1))
    if state == 'line' and line_comment_clean:
        covered.add(line)
    return covered


def lint(root, jsonl_path, field='targetEvidence', mode='target', exclude='probe'):
    rows = [json.loads(l) for l in open(jsonl_path, encoding='utf-8') if l.strip()]
    violations, warnings = [], []
    seen = 0
    comment_cache = {}
    for row in rows:
        rid = row.get('id', '?')
        text = row.get(field) or row.get('source') or ''
        if not text:
            continue
        for m in LOC.finditer(text):
            seen += 1
            rel, ln = m.group(1).replace('\\', '/'), int(m.group(2))
            if '/' not in rel:
                violations.append({'id': rid, 'kind': 'BARE_FILENAME', 'loc': f'{rel}:{ln}'})
                continue
            if rel.startswith('/'):
                violations.append({'id': rid, 'kind': 'ABSOLUTE_PATH', 'loc': f'{rel}:{ln}'})
                continue
            if mode == 'target' and exclude in rel:
                violations.append({'id': rid, 'kind': 'SCOPE_PROBE', 'loc': f'{rel}:{ln}'})
                continue
            full = os.path.join(root, rel)
            if not os.path.exists(full):
                alias = None
                if mode == 'target' and rel.startswith('pages/'):
                    cand = 'src/pages/' + rel[len('pages/'):]
                    if os.path.exists(os.path.join(root, cand)):
                        alias = cand
                violations.append({'id': rid, 'kind': 'FILE_MISSING' + ('|alias=' + alias if alias else ''),
                                   'loc': f'{rel}:{ln}'})
                continue
            lines = open(full, encoding='utf-8', errors='replace').read().splitlines()
            hi = int(m.group(3) or ln)
            if ln < 1 or hi > len(lines):
                violations.append({'id': rid, 'kind': 'LINE_OUT_OF_RANGE',
                                   'loc': f'{rel}:{ln}', 'fileLines': len(lines)})
                continue
            # E6 注释区间锚：引用区间整段落入注释 → 违规（部分命中不判，交语义裁量）
            if full not in comment_cache:
                comment_cache[full] = _scan_comment_lines('\n'.join(lines))
            covered = comment_cache[full]
            if all(l in covered for l in range(ln, hi + 1)):
                violations.append({'id': rid, 'kind': 'COMMENT_ANCHOR',
                                   'loc': f'{rel}:{ln}' + (f'-{hi}' if hi > ln else '')})
                continue
            frag = None
            if len(lines) < FRAGILE_FILE_LINES:
                frag = f'file<{FRAGILE_FILE_LINES}L'
            elif max((len(x) for x in lines[max(0, ln - 2):ln]), default=0) > FRAGILE_LINE_CHARS:
                frag = 'line>600ch'
            if frag:
                warnings.append({'id': rid, 'kind': 'FRAGILE_ANCHOR(' + frag + ')', 'loc': f'{rel}:{ln}'})
    return rows, seen, violations, warnings


def self_test():
    with tempfile.TemporaryDirectory() as td:
        root = os.path.join(td, 'proj')
        os.makedirs(os.path.join(root, 'src', 'pages'))
        open(os.path.join(root, 'src', 'pages', 'ok.ts'), 'w', encoding='utf-8').write(
            'a\nb\nc\nd\ne\nf\ng\nh\ni\nj\nk\nl\n')
        open(os.path.join(root, 'src', 'pages', 'tiny.ts'), 'w', encoding='utf-8').write(
            'Component({})\n')
        long_line = 'x' * 700 + '\n'
        open(os.path.join(root, 'src', 'pages', 'min.ts'), 'w', encoding='utf-8').write(
            '\n'.join(['a', 'b', long_line] + ['c'] * 10) + '\n')
        j = os.path.join(td, 'p2.jsonl')
        # E6：JSX 注释块（{/* ... */}）+ 整行 // + 行尾注释 + 字符串 URL
        open(os.path.join(root, 'src', 'pages', 'cmt.tsx'), 'w', encoding='utf-8').write(
            'const a = 1;\n'
            '        {/* <FlexView\n'
            '          onClick={throttle(onLike)}\n'
            '        /> */}\n'
            'const b = 2;\n'
            '    // 整行注释\n'
            "const c = 'https://x.y/z'; // 行尾注释\n")
        rows = [
            {'id': 'FP-01', 'targetEvidence': 'src/pages/ok.ts:3-5'},
            {'id': 'FP-02', 'targetEvidence': 'ok.ts:4'},                       # E1 裸文件名
            {'id': 'FP-03', 'targetEvidence': 'src/pages/none.ts:1'},           # E2 缺失
            {'id': 'FP-04', 'targetEvidence': 'src/pages/ok.ts:99'},            # E3 越界
            {'id': 'FP-05', 'targetEvidence': 'src/pages/tiny.ts:1'},           # E4 脆弱(文件<10行)
            {'id': 'FP-06', 'targetEvidence': 'src/pages/min.ts:3'},            # E4 脆弱(行>600)
            {'id': 'FP-07', 'targetEvidence': 'src/pages/probe/x.ts:1'},        # E5 scope
            {'id': 'FP-08', 'targetEvidence': 'src/pages/cmt.tsx:2-4'},         # E6 JSX 注释块
            {'id': 'FP-09', 'targetEvidence': 'src/pages/cmt.tsx:6'},           # E6 整行注释
            {'id': 'FP-10', 'targetEvidence': 'src/pages/cmt.tsx:1'},           # 干净（代码行）
            {'id': 'FP-11', 'targetEvidence': 'src/pages/cmt.tsx:7'},           # 干净（行尾注释不掩盖代码）
        ]
        with open(j, 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        _, seen, violations, warnings = lint(root, j)
        kinds = sorted(v['kind'].split('|')[0] for v in violations)
        assert kinds == ['BARE_FILENAME', 'COMMENT_ANCHOR', 'COMMENT_ANCHOR',
                         'FILE_MISSING', 'LINE_OUT_OF_RANGE', 'SCOPE_PROBE'], kinds
        cmt_ids = sorted(v['id'] for v in violations if v['kind'] == 'COMMENT_ANCHOR')
        assert cmt_ids == ['FP-08', 'FP-09'], cmt_ids
        clean = [r['id'] for r in rows
                 if r['id'] not in {v['id'] for v in violations}]
        assert 'FP-10' in clean and 'FP-11' in clean      # 代码行/行尾注释行放行
        assert seen == 11
        _, _, v0, w0 = lint(root, j)
        assert not [v for v in v0 if v['id'] == 'FP-01']
        print('[evidence_lint] self-test PASS（六类校验/注释区间锚/脆弱锚警告/干净条目放行）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root')
    ap.add_argument('--jsonl')
    ap.add_argument('--field', default='targetEvidence')
    ap.add_argument('--mode', default='target', choices=['target', 'source'])
    ap.add_argument('--exclude', default='probe', help='E5 scope 排除的评估工装目录名')
    ap.add_argument('--out')
    ap.add_argument('--self-test', action='store_true', help='合成数据全链路自验证')
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    if not (a.root and a.jsonl):
        print('需要 --root 与 --jsonl（或 --self-test）', file=sys.stderr)
        sys.exit(2)
    rows, seen, violations, warnings = lint(a.root, a.jsonl, a.field, a.mode, a.exclude)
    rep = {'file': a.jsonl, 'field': a.field, 'entries': len(rows), 'locs': seen,
           'violations': violations, 'warnings': warnings,
           'violationIds': sorted({v['id'] for v in violations})}
    print(f'[evidence_lint] entries={len(rows)} locs={seen} 违规={len(violations)} 警告={len(warnings)}')
    for v in violations[:10]:
        print('  ✗', v['id'], v['kind'], v['loc'])
    for w in warnings[:5]:
        print('  ⚠', w['id'], w['kind'], w['loc'])
    if a.out:
        json.dump(rep, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    sys.exit(1 if violations else 0)


if __name__ == '__main__':
    main()
