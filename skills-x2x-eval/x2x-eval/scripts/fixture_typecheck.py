#!/usr/bin/env python3
"""x2x-eval · fixture 数据契约类型校验（A4：采集前拦截「字段名写错/必填缺失」）。

在采集前按调用方指定的 DTO 类型验证每个输入的必填字段、嵌套结构与原始类型。

检查流程
  1. 按 dataContract.typecheck.dtoTypes 的匹配规则（fixtureId > kind > unit > 无 match=默认）
     为每个 fixture 找到 DTO 类型（module + type）；
  2. 在 <cwd>/.x2x-typecheck/ 生成检查文件：
       import type { T } from '<module>';
       type Widen<X> = ...;                                  // 深拓宽：字面量/枚举 → string/number/boolean
       export const dto_checked: Widen<T> = { ...fixture JSON... };
       export const after_checked: Widen<T2> = { ...after JSON... };
     · 拓宽字面量类型，以检查结构和字段类型。
     · 为什么用新鲜对象字面量赋值：触发 TS 的多余属性检查——可选字段名拼错（组件静默少渲染
       一个角标的典型原因）会被判为未知属性。
  3. 用一份临时 tsconfig（extends 工程 tsconfig，只 include 生成文件）跑一次 tsc --noEmit，
     只收集生成文件里的错误，逐 fixture 落回执。
  4. 判别字段一致性（可选，dataContract.typecheck.discriminant）：组件按数据内的判别字段选渲染
     分支，fixture 声明类型与该字段取值不一致时结构合法但渲染的不是声明的类型——逐项比对，
     不一致即 FAIL（有意例外须在 allow 中写明原因）。

配置（eval-config.json）：
  "dataContract": {"typecheck": {
      "enabled": true,
      "cwd": "<类型定义工程副本根（含 node_modules）>",
      "fixturesModule": "src/probe/fixtures.ts",            // 可选：宿主实际渲染的 fixture 表
      "dtoTypes": [
        {"match": {"unit": "card"}, "module": "src/types/sample", "type": "CardData"},
        {"match": {"kind": "completed"}, "module": "src/types/sample", "type": "StateData"},
        {"match": {}, "module": "src/types/sample", "type": "CardData"}   // 默认
      ],
      "afterDtoTypes": null,                                  // 可选：after 数据另给类型表（缺省同 dtoTypes）
      "requireAllMapped": false,                              // true = 有 fixture 未映射到类型也判失败
      "discriminant": {                                       // 可选：判别字段一致性（缺省不检查）
        "field": "dto.contentType", "equals": "kind",         //   数据内判别字段 ↔ fixture 声明类型
        "match": {"unit": "card"},                            //   只检查属性匹配的 fixture
        "allow": {"<fixtureId>": "有意不一致的原因"}}          //   例外须逐项写明原因
  }}

用法：
  python3 fixture_typecheck.py --config eval-config.json [--keep] [--self-test]
输出：receipts/fixture-typecheck.json（contract fixture-typecheck-v1）
退出码：0=全部通过 / 2=存在类型错误（fail-closed：不要进入采集）/ 1=运行错误（tsc 不可用等）。
live_capture_batch.py 在 typecheck.enabled 时采集前自动调用；错误即中止。
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import eval_lib as L

TC_DIR = '.x2x-typecheck'


def gen_dir(cwd, namespace=None):
    """生成目录。<cwd>/.x2x-typecheck；namespace（如端名）非空时加后缀。

    双端并行采集时两端进程都会触发本校验：共用一个目录会互相删除对方正在检查的文件
    并误报失败，因此并行的调用方必须各传自己的 namespace。"""
    return os.path.join(cwd, TC_DIR + ('-' + namespace if namespace else ''))


def _match(rule, fx):
    m = rule.get('match') or {}
    return all(fx.get(k) == v for k, v in m.items())


def resolve_type(rules, fx):
    """fixtureId > kind > unit > 默认（空 match）。返回 (rule, how) 或 (None, None)。"""
    for key in ('fixtureId', 'kind', 'unit'):
        for rule in rules or []:
            m = (rule.get('match') or {}).get(key)
            if m is not None and fx.get(key) == m:
                return rule, key
    for rule in rules or []:
        if not rule.get('match'):
            return rule, 'default'
    return None, None


def load_fixtures(cfg):
    dc = cfg.get('dataContract') or {}
    d = dc.get('mockSet') or ''
    fdir = dc.get('fixturesDir') or os.path.join(d, 'fixtures')
    if not os.path.isabs(fdir):
        base = os.path.dirname(os.path.abspath(_CONFIG_PATH[0])) if _CONFIG_PATH[0] else os.getcwd()
        fdir = os.path.join(base, fdir)
    out = {}
    for fp in sorted(glob.glob(os.path.join(fdir, '*.json'))):
        try:
            with open(fp, encoding='utf-8') as f:
                doc = json.load(f)
        except Exception:
            continue
        if isinstance(doc, dict) and doc.get('id'):
            out[doc['id']] = dict(doc, _file=fp)
    return out


_CONFIG_PATH = [None]


WIDEN_TS = """type Widen<X> = X extends string ? string : X extends number ? number
  : X extends boolean ? boolean : X extends readonly (infer U)[] ? Widen<U>[]
  : X extends object ? { [K in keyof X]: Widen<X[K]> } : X;
"""


def _lit(v):
    """JSON 值 → 可直接放进 TS 源码的对象字面量（JSON 是合法 TS 表达式）。"""
    return json.dumps(v, ensure_ascii=False)


def generate(cfg, fixtures, namespace=None):
    """生成检查文件；返回 (tc_dir, files{fid: path}, plan{fid: {...}})。"""
    tc = (cfg.get('dataContract') or {}).get('typecheck') or {}
    cwd = tc.get('cwd') or os.getcwd()
    if not os.path.isabs(cwd):
        cwd = os.path.join(os.path.dirname(os.path.abspath(_CONFIG_PATH[0] or '')), cwd)
    rules = tc.get('dtoTypes') or []
    after_rules = tc.get('afterDtoTypes') or rules
    adir = (cfg.get('dataContract') or {}).get('afterDir') or ''
    if adir and not os.path.isabs(adir):
        adir = os.path.join(os.path.dirname(os.path.abspath(_CONFIG_PATH[0] or '')), adir)
    gen = gen_dir(cwd, namespace)
    shutil.rmtree(gen, ignore_errors=True)
    os.makedirs(gen)
    files, plan = {}, {}
    for fid in sorted(fixtures):
        fx = fixtures[fid]
        rule, how = resolve_type(rules, fx)
        after_file = os.path.join(adir, fid + '.json') if adir else None
        has_after = bool(after_file and os.path.exists(after_file))
        arule, ahow = resolve_type(after_rules, fx) if has_after else (None, None)
        plan[fid] = {'type': rule and {'module': rule['module'], 'type': rule['type'], 'matchedBy': how},
                     'afterType': arule and {'module': arule['module'], 'type': arule['type'],
                                             'matchedBy': ahow},
                     'afterChecked': bool(has_after and arule)}
        lines = []
        if rule:
            lines += ["import type { %s } from '../%s';" % (rule['type'], rule['module']),
                      "export const dto_checked: Widen<%s> = %s;" % (rule['type'], _lit(fx.get('dto')))]
        if has_after and arule:
            after_doc = json.load(open(after_file, encoding='utf-8'))
            lines += ["import type { %s as After_%s } from '../%s';" % (arule['type'], arule['type'],
                                                                      arule['module']),
                      "export const after_checked: Widen<After_%s> = %s;"
                      % (arule['type'], _lit(after_doc.get('dto')))]
        if any(l.startswith('export const') for l in lines):
            lines.insert(0, WIDEN_TS)              # 每个文件只声明一次 Widen
        if not lines:
            lines = ['export const unchecked = true;']
        path = os.path.join(gen, fid.replace('#', '_') + '.ts')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        files[fid] = path
    # 临时 tsconfig：继承工程配置，只检查生成文件（不把工程自身的既有错误混进来）
    tsc_cfg = {'compilerOptions': {'noEmit': True, 'resolveJsonModule': True, 'esModuleInterop': True,
                                   'skipLibCheck': True},
               # include 路径相对于 tsconfig 所在目录（= gen），不是 cwd
               'include': [os.path.relpath(p, gen) for p in files.values()]}
    base = tc.get('tsconfig')
    if base and os.path.exists(os.path.join(cwd, base)):
        tsc_cfg = {'extends': base, 'compilerOptions': tsc_cfg['compilerOptions'],
                   'include': tsc_cfg['include']}
    cfg_path = os.path.join(gen, 'tsconfig.check.json')
    with open(cfg_path, 'w', encoding='utf-8') as f:
        json.dump(tsc_cfg, f, indent=1)
    return cwd, gen, files, plan, cfg_path


def find_tsc(cwd, override=None):
    if override and os.path.exists(override):
        return override
    local = os.path.join(cwd, 'node_modules', '.bin', 'tsc')
    if os.path.exists(local):
        return local
    w = shutil.which('tsc')
    return w


def _dig(doc, path):
    """按点路径取嵌套字段；返回 (值, 是否存在)。"""
    cur = doc
    for part in (path or '').split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


def discriminant_check(fixtures, spec, after_docs=None):
    """判别字段一致性检查（纯函数）。返回逐条结果列表，每条含 status ∈ mismatch / allowed / ok。

    为什么结构类型检查不够：源组件常按 dto 内的判别字段（如卡片的 contentType）选择渲染
    分支。fixture 声明的类型与判别字段的取值不一致时，宿主按声明类型挂载、组件却按判别字段
    走另一条分支——数据结构完全合法，渲染结果却不是声明的类型。这类缺陷在结构检查下通过，
    采集时表现为该项不稳定或画面异常，容易被当成宿主或迁移差异去排查。

    spec（dataContract.typecheck.discriminant，缺省不检查）：
      {"field": "dto.contentType",        被检查的字段路径；after 数据按同名字段一并检查
       "equals": "kind",                  期望值取自 fixture 的哪个顶层字段
       "match": {"unit": "card"},         只检查属性匹配的 fixture（缺省=全部）
       "allow": {"<fixtureId>": "原因"}}  有意不一致的例外（如兜底分支），必须写明原因}
    字段不存在的 fixture 记 not-checked（如以容器组件为宿主的 fixture 没有卡片类型字段）。"""
    field, equals = spec.get('field') or '', spec.get('equals') or 'kind'
    match, allow = spec.get('match') or {}, spec.get('allow') or {}
    out = []
    for fid in sorted(fixtures):
        fx = fixtures[fid]
        if not all(fx.get(k) == v for k, v in match.items()):
            continue
        expected = fx.get(equals)
        docs = [('dto', fx)]
        if after_docs and (after_docs.get(fid) or {}).get('dto') is not None:
            docs.append(('after.dto', after_docs[fid]))
        for label, doc in docs:
            value, present = _dig(doc, field)
            row = {'fixtureId': fid, 'field': label, 'value': value, 'expected': expected}
            if not present:
                row['status'] = 'not-checked'
            elif fid in allow:
                row.update(status='allowed', allowReason=allow[fid])
            elif value != expected:
                row['status'] = 'mismatch'
            else:
                row['status'] = 'ok'
            out.append(row)
    return out


def run(cfg, quiet=False, namespace=None):
    """返回 (receipt, exit_code)。exit 0=通过 / 2=类型错误 / 1=运行错误。

    namespace：并行调用方（如双端批量采集）传入各自的标识，生成目录互不干扰。"""
    tc = (cfg.get('dataContract') or {}).get('typecheck') or {}
    fixtures = load_fixtures(cfg)
    if not fixtures:
        return {'contract': 'fixture-typecheck-v1', 'verdict': 'ERROR',
                'reason': 'mock-set/fixtures 下没有可读 fixture'}, 1
    cwd, gen, files, plan, cfg_path = generate(cfg, fixtures, namespace)
    tsc = find_tsc(cwd, tc.get('tscBin'))
    if not tsc:
        return {'contract': 'fixture-typecheck-v1', 'verdict': 'ERROR', 'cwd': cwd,
                'reason': '找不到 tsc（<cwd>/node_modules/.bin/tsc 或 PATH）'}, 1
    try:
        r = subprocess.run([tsc, '-p', cfg_path, '--pretty', 'false'], cwd=cwd,
                           capture_output=True, text=True, timeout=int(tc.get('timeoutSec', 300)))
    except subprocess.TimeoutExpired:
        return {'contract': 'fixture-typecheck-v1', 'verdict': 'ERROR', 'cwd': cwd,
                'reason': 'tsc 超时'}, 1
    errs = {}
    for line in (r.stdout + '\n' + r.stderr).splitlines():
        m = re.match(r'^(.+?)\((\d+),(\d+)\): error (TS\d+): (.*)$', line)
        if not m:
            continue
        f = os.path.abspath(os.path.join(cwd, m.group(1)))
        for fid, path in files.items():
            if os.path.abspath(path) == f:
                errs.setdefault(fid, []).append({'line': int(m.group(2)), 'code': m.group(4),
                                                 'message': m.group(5)[:300]})
    rows = []
    for fid in sorted(fixtures):
        rows.append({'fixtureId': fid, 'unit': fixtures[fid].get('unit'), 'kind': fixtures[fid].get('kind'),
                     **plan[fid],
                     'status': ('error' if fid in errs else
                                'ok' if plan[fid]['type'] else 'unmapped'),
                     'errors': errs.get(fid, [])})
    bad = [x for x in rows if x['status'] == 'error']
    # 判别字段一致性（配置了才检查）：声明类型与数据内判别字段不一致 → 该 fixture 判失败
    dspec = tc.get('discriminant') or {}
    drows = []
    if dspec:
        _adir = (cfg.get('dataContract') or {}).get('afterDir') or ''
        _after = {}
        if os.path.isabs(_adir) and os.path.isdir(_adir):
            for _f in glob.glob(os.path.join(_adir, '*.json')):
                try:
                    _d = json.load(open(_f, encoding='utf-8'))
                    _after[_d.get('id') or os.path.basename(_f)[:-5]] = _d
                except Exception:
                    continue
        drows = discriminant_check(fixtures, dspec, _after)
        _bad_ids = {x['fixtureId'] for x in drows if x['status'] == 'mismatch'}
        for x in rows:
            if x['fixtureId'] in _bad_ids:
                x['status'] = 'discriminant-mismatch'
        bad = [x for x in rows if x['status'] in ('error', 'discriminant-mismatch')]
    unmapped = [x['fixtureId'] for x in rows if x['status'] == 'unmapped']
    crash = (r.returncode != 0 and not bad)
    verdict = 'ERROR' if crash else ('FAIL' if (bad or (unmapped and tc.get('requireAllMapped')))
                                     else 'PASS')
    receipt = {
        'contract': 'fixture-typecheck-v1', 'verdict': verdict, 'cwd': cwd, 'genDir': gen,
        'tscExit': r.returncode, 'fixtures': len(rows), 'typed': sum(1 for x in rows if x['type']),
        'ok': sum(1 for x in rows if x['status'] == 'ok'), 'failed': [x['fixtureId'] for x in bad],
        'unmapped': unmapped,
        'discriminant': (dict(dspec, checked=sum(1 for x in drows if x['status'] != 'not-checked'),
                              mismatch=[x for x in drows if x['status'] == 'mismatch'],
                              allowed=[x for x in drows if x['status'] == 'allowed'])
                         if dspec else None),
        'rows': rows,
        'tscRawTail': ((r.stdout + r.stderr)[-2000:] if (crash or not quiet and bad) else ''),
        'semantics': '按源工程 DTO 类型（深拓宽：字面量/枚举→string/number/boolean）结构化校验 '
                     'fixture.dto / after.dto：必填缺失、原始类型不符、嵌套形状不符、未知属性'
                     '（可选字段拼错）均 FAIL，fail-closed：修复 mock 后再采集；'
                     '不校验：自由文本取值；判别字段取值（如 contentType）只按 dataContract.typecheck.'
                     'discriminant 声明与 fixture 声明类型比对，未声明则不校验；'
                     'unmapped = 该 fixture 未配置 DTO 类型（未校验，不等于通过）',
    }
    if not quiet:
        for x in bad:
            for e in x['errors'][:3]:
                print('  [typecheck] %s L%s %s %s' % (x['fixtureId'], e['line'], e['code'], e['message']),
                      file=sys.stderr)
        for x in (receipt['discriminant'] or {}).get('mismatch', []):
            print('  [typecheck] %s %s=%r 与声明的 %s=%r 不一致（组件会按判别字段走别的渲染分支）'
                  % (x['fixtureId'], x['field'], x['value'], dspec.get('equals', 'kind'), x['expected']),
                  file=sys.stderr)
        print('  [typecheck] verdict=%s typed=%d/%d ok=%d failed=%d unmapped=%d'
              % (verdict, receipt['typed'], len(rows), receipt['ok'], len(bad), len(unmapped)))
    return receipt, (0 if verdict == 'PASS' else 2 if verdict == 'FAIL' else 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--keep', action='store_true', help='保留生成的检查文件便于排查')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if not args.config:
        print('需要 --config（或 --self-test）', file=sys.stderr)
        return 1
    _CONFIG_PATH[0] = os.path.abspath(args.config)
    import live_capture_lib as LC
    cfg = LC.load_json(args.config)
    receipt, rc = run(cfg)
    out = os.path.join(LC.RoundPaths(cfg, args.config).receipts, 'fixture-typecheck.json')
    LC.receipt_write(out, receipt)
    print('-> %s' % out)
    if not args.keep:
        shutil.rmtree(receipt.get('genDir') or gen_dir(receipt.get('cwd') or ''), ignore_errors=True)
    return rc


# ---------------- self-test ----------------
DTO_TS = """export interface Item {
  id: string;
  title: string;
  score: number;
  tags?: string[];
}
export type Union = { kind: 'a'; a: string } | { kind: 'b'; b: number };
"""


def _selftest():
    tmp = tempfile.mkdtemp(prefix='fx-tc-')
    proj = os.path.join(tmp, 'proj')
    os.makedirs(os.path.join(proj, 'types'))
    os.makedirs(os.path.join(proj, 'node_modules', '.bin'))
    open(os.path.join(proj, 'types', 'dto.ts'), 'w', encoding='utf-8').write(DTO_TS)
    open(os.path.join(proj, 'tsconfig.json'), 'w').write(json.dumps(
        {'compilerOptions': {'target': 'ES2020', 'strict': True}}))
    fd = os.path.join(tmp, 'mock-set', 'fixtures')
    ad = os.path.join(tmp, 'mock-set', 'after')
    os.makedirs(fd)
    os.makedirs(ad)
    good = {'id': 'good', 'unit': 'card', 'kind': 'x',
            'dto': {'id': '1', 'title': 't', 'score': 3}}
    typo = {'id': 'typo', 'unit': 'card', 'kind': 'x', 'dto': {'id': '1', 'titel': 't', 'score': 3}}
    wrong_type = {'id': 'wrong', 'unit': 'card', 'kind': 'x', 'dto': {'id': '1', 'title': 't', 'score': '3'}}
    missing = {'id': 'missing', 'unit': 'card', 'kind': 'x', 'dto': {'id': '1', 'title': 't'}}
    other = {'id': 'other', 'unit': 'floor', 'kind': 'y', 'dto': {'kind': 'a', 'a': 'ok'}}
    opt_typo = {'id': 'opt_typo', 'unit': 'card', 'kind': 'x',
                'dto': {'id': '1', 'title': 't', 'score': 3, 'tagz': ['x']}}   # 可选字段 tags 拼错
    nested = {'id': 'nested', 'unit': 'card', 'kind': 'x',
              'dto': {'id': '1', 'title': 't', 'score': 3, 'tags': 'oops'}}     # 数组字段给了字符串
    extra = {'id': 'extra', 'unit': 'card', 'kind': 'x',
             'dto': {'id': '1', 'title': 't', 'score': 3, 'extra': True}}      # 顶层未知字段
    for fx in (good, typo, wrong_type, missing, other):
        json.dump(fx, open(os.path.join(fd, fx['id'] + '.json'), 'w'))
    afterbad = {'id': 'afterbad', 'unit': 'card', 'kind': 'x',
                'dto': {'id': '1', 'title': 't', 'score': 3}}
    for fx in (good, typo, wrong_type, missing, other, afterbad, opt_typo, nested, extra):
        json.dump(fx, open(os.path.join(fd, fx['id'] + '.json'), 'w'))
    json.dump({'id': 'good', 'afterInputSha256': 'a' * 64, 'dto': {'id': '1', 'title': 't', 'score': 4}},
              open(os.path.join(ad, 'good.json'), 'w'))
    json.dump({'id': 'afterbad', 'afterInputSha256': 'b' * 64, 'dto': {'id': '1', 'titel': 'bad'}},
              open(os.path.join(ad, 'afterbad.json'), 'w'))
    # 真实 tsc 可用时做端到端（X2X_EVAL_TSC=<tsc 路径> 或 PATH 上的 tsc）；否则只测映射逻辑并说明
    tsc = os.environ.get('X2X_EVAL_TSC') or shutil.which('tsc')
    cfg = {'dataContract': {'mockSet': os.path.join(tmp, 'mock-set'),
                            'fixturesDir': os.path.join(tmp, 'mock-set', 'fixtures'),
                            'afterDir': os.path.join(tmp, 'mock-set', 'after'),
                            'typecheck': {'enabled': True, 'cwd': proj,
                                          'dtoTypes': [
                                              {'match': {'unit': 'card'}, 'module': 'types/dto', 'type': 'Item'},
                                              {'match': {'kind': 'y'}, 'module': 'types/dto', 'type': 'Union'},
                                              {'match': {}, 'module': 'types/dto', 'type': 'Item'}]}}}
    fixtures = load_fixtures(cfg)
    assert set(fixtures) == {'good', 'typo', 'wrong', 'missing', 'other', 'afterbad',
                             'opt_typo', 'nested', 'extra'}, fixtures
    r_, how = resolve_type(cfg['dataContract']['typecheck']['dtoTypes'], fixtures['other'])
    assert r_['type'] == 'Union' and how == 'kind', (r_, how)
    # 判别字段一致性：声明类型 ≠ 数据内判别字段 → mismatch；声明的例外 → allowed；无字段 → not-checked
    _dfx = {'a': {'id': 'a', 'unit': 'card', 'kind': 'k1', 'dto': {'contentType': 'k1'}},
            'b': {'id': 'b', 'unit': 'card', 'kind': 'k1', 'dto': {'contentType': 'k2'}},
            'c': {'id': 'c', 'unit': 'card', 'kind': 'k1', 'dto': {'contentType': 'unknown'}},
            'd': {'id': 'd', 'unit': 'floor', 'kind': 'k1', 'dto': {'contentType': 'other'}},
            'e': {'id': 'e', 'unit': 'card', 'kind': 'k1', 'dto': {'title': 'x'}}}
    _dspec = {'field': 'dto.contentType', 'equals': 'kind', 'match': {'unit': 'card'},
              'allow': {'c': '兜底分支 fixture 有意使用未知类型'}}
    _dr = {x['fixtureId']: x for x in discriminant_check(_dfx, _dspec, {'a': {'dto': {'contentType': 'k9'}}})}
    assert _dr['a']['status'] == 'mismatch' and _dr['a']['field'] == 'after.dto', _dr['a']   # after 数据同查
    assert _dr['b']['status'] == 'mismatch' and _dr['b']['value'] == 'k2', _dr['b']
    assert _dr['c']['status'] == 'allowed' and _dr['c']['allowReason'], _dr['c']
    assert 'd' not in _dr, '不匹配 match 属性的 fixture 不检查'
    assert _dr['e']['status'] == 'not-checked', _dr['e']
    _CONFIG_PATH[0] = os.path.join(tmp, 'eval-config.json')
    # 生成目录按 namespace 隔离：并行调用方各自生成/清理，互不删除对方的检查文件
    ns_gens = [generate(cfg, fixtures, namespace=e)[1] for e in ('source', 'target')]
    ns_files_ok = all(len(os.listdir(g)) == len(fixtures) + 1 for g in ns_gens)  # 每 fixture 一份 + tsconfig
    ns_distinct = len(set(ns_gens)) == 2 and os.path.dirname(ns_gens[0]) == proj \
        and generate(cfg, fixtures)[1] not in ns_gens
    for g in ns_gens:
        shutil.rmtree(g, ignore_errors=True)
    if not tsc:
        assert ns_distinct and ns_files_ok, 'namespace 生成目录未隔离'
        print('SELF-TEST PASS（映射逻辑 + 生成目录隔离；本机无 tsc，端到端类型检查未执行）')
        return 0
    cfg['dataContract']['typecheck']['tscBin'] = os.path.abspath(tsc)
    cwd, gen, files, plan, cfg_path = generate(cfg, fixtures)
    receipt, rc = run(cfg, quiet=True)
    by = {x['fixtureId']: x for x in receipt['rows']}
    problems = []
    if receipt['verdict'] != 'FAIL' or rc != 2:
        problems.append('应 FAIL/2：%s/%s %s' % (receipt['verdict'], rc, receipt.get('tscRawTail', '')[-400:]))
    for fid in ('good', 'other'):
        if by[fid]['status'] != 'ok':
            problems.append('%s 应 ok：%s' % (fid, by[fid]['errors'][:1]))
    for fid in ('typo', 'wrong', 'missing', 'afterbad', 'opt_typo', 'nested', 'extra'):
        if by[fid]['status'] != 'error':
            problems.append('%s 应 error' % fid)
    if not (ns_distinct and ns_files_ok):
        problems.append('namespace 生成目录未隔离')
    if problems:
        print('SELF-TEST FAILED')
        for x in problems:
            print(' -', x)
        return 1
    shutil.rmtree(gen, ignore_errors=True)
    print('SELF-TEST PASS（fixtureId/kind/unit/默认映射 + DTO 结构类型检查：拼写错误/可选字段拼错/类型不符/'
          '嵌套形状/必填缺失/未知字段/after 数据错误均拦截，合法数据与判别联合通过）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
