#!/usr/bin/env python3
"""[x2x-eval] 目标源码门槛机器门禁（target-source gate）。

把「UI 评估前置设置」里的**目标源码门槛**从 agent 自觉改为脚本门禁
（契约见 references/eval-precondition.md）。

评估开工前，对源/目标两个工程做 G1–G11+G7b 机检：源项目产品源码零改动、目标仅在
eval 分支做「白名单改动」、独立探针页满足契约、同一份数据静态绑定、注入产物不入库、
生产构建不剥离消费回执（G10）、逐 fixture 独立宿主引擎修复前置（G11）。任一检查失败 →
verdict=BLOCKED、留分母、披露原因，绝不进评分、绝不编造 PASS。

判据/字段全部来自 eval-config.json 的 alignment.targetSourceGate，脚本不含任何
具体轮次的路径/哈希常量。

用法：
  target_source_gate.py --config eval-config.json --out receipts/target-source-gate.json
  target_source_gate.py --self-test

退出码：0=PASS / 2=BLOCKED / 1=运行错误（都不是分数）。
"""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


CONTRACT = 'x2x-eval/references/eval-precondition.md#target-source-gate'


def strip_code_comments(text):
    """Strip // and /* */ comments before machine-checking a build config.

    G10 机检的是「构建配置里真实生效的赋值」，不是说明文字：注释里写
    "main 应保持 drop_console: true" 不应误判为剥离，注释掉的
    "// drop_console: false" 也不应满足 requirePreservePatterns。
    这是针对 JS/TS 配置对象字面量的启发式（不解析字符串字面量，skip `://`），
    判据正则仍全部来自配置，脚本不含具体路径/关键字常量。
    """
    clean = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    clean = re.sub(r'(?<!:)//[^\n]*', ' ', clean)
    return clean


def git(repo, *args, strip=True):
    """Return (ok, stdout). Never raises; callers decide fail-closed semantics.

    strip=False 用于 git status --porcelain（前导状态列空格是格式的一部分，不能整体 strip）。
    """
    try:
        r = subprocess.run(['git', '-C', str(repo), *args],
                           capture_output=True, text=True, timeout=30)
        out = r.stdout.strip() if strip else r.stdout
        return (r.returncode == 0, out)
    except Exception as e:  # fail-closed: git 不可用即不通过
        return (False, 'GIT_ERROR: %s' % e)


def sha256_file(p):
    try:
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except Exception:
        return None


def resolve_path(p, cfg, target_project):
    """相对绑定路径按 run.outputRoot → cwd → target_project 依次解析（取首个存在者）。"""
    if os.path.isabs(p):
        return p
    roots = []
    out_root = (cfg.get('run') or {}).get('outputRoot')
    if out_root:
        roots.append(out_root)
    roots += [os.getcwd(), target_project]
    for r in roots:
        cand = os.path.join(r, p)
        if os.path.exists(cand):
            return cand
    return os.path.join(roots[0] if roots else os.getcwd(), p)


def norm(p):
    return p.strip().rstrip('/')


def under(path, allowed):
    """path 是否等于或落在某条允许路径之下（目录前缀）。"""
    for a in allowed:
        a = norm(a)
        if path == a or path.startswith(a + '/'):
            return True
    return False


def glob_any(path, patterns):
    p = norm(path)
    return any(fnmatch.fnmatch(p, g) or p.startswith(g.split('*')[0].rstrip('/') + '/')
               for g in patterns)


def porcelain_paths(target):
    """git status --porcelain 的路径集合（含 untracked 目录、rename 两侧）。"""
    ok, out = git(target, 'status', '--porcelain', strip=False)
    if not ok:
        return None, out
    paths = []
    for ln in out.splitlines():
        if not ln.strip():
            continue
        body = ln[3:] if len(ln) > 3 else ''
        for part in body.split(' -> '):
            if part.strip():
                paths.append(norm(part))
    return paths, out


def chk(cid, ok, detail, evidence=None):
    return {'id': cid, 'ok': bool(ok), 'detail': detail,
            'evidence': evidence if evidence is not None else ''}


def run_gate(cfg):
    """cfg = 完整 eval-config dict。返回 receipt dict。"""
    checks = []
    gcfg = (cfg.get('alignment') or {}).get('targetSourceGate')

    if not isinstance(gcfg, dict):
        return {
            'contract': CONTRACT,
            'verdict': 'BLOCKED', 'failedChecks': ['CONFIG'],
            'checks': [chk('CONFIG', False, '缺少 alignment.targetSourceGate 配置块（fail-closed，不猜测默认）')],
            'note': '门槛配置缺失：不进评估、保留分母、披露原因。',
        }

    src = gcfg.get('sourceImmutable') or {}
    tgt = gcfg.get('target') or {}
    ends = cfg.get('ends') or {}
    source_project = src.get('project') or (ends.get('source') or {}).get('project')
    target_project = tgt.get('project') or (ends.get('target') or {}).get('project')

    # ---- G1 源项目产品源码零改动 ----
    product_globs = src.get('productGlobs') or ['src/**', 'app/**', 'pages/**']
    if not source_project or not os.path.isdir(source_project):
        checks.append(chk('G1-source-immutable', False,
                          '源项目路径未配置或不存在：%r' % source_project))
    else:
        ok, out = git(source_project, 'diff', 'HEAD', '--name-only')
        changed = [norm(p) for p in out.splitlines() if p.strip()] if ok else []
        bad = [p for p in changed if glob_any(p, product_globs)]
        checks.append(chk('G1-source-immutable', ok and not bad,
                          '源产品源码 glob 内改动 = %d（应为 0）' % len(bad),
                          evidence='; '.join(bad) or ('git 不可用: ' + out if not ok else 'clean')))

    # ---- G2 eval 分支纪律 ----
    if not target_project or not os.path.isdir(target_project):
        checks.append(chk('G2-eval-branch', False,
                          '目标项目路径未配置或不存在：%r' % target_project))
    else:
        eval_branch = tgt.get('evalBranch') or 'eval/*'
        okc, cur = git(target_project, 'rev-parse', '--abbrev-ref', 'HEAD')
        if okc and eval_branch.endswith('*'):
            branch_ok = cur.startswith(eval_branch[:-1])
        else:
            branch_ok = okc and cur == eval_branch
        not_on_main = okc and cur != 'main'
        remote_ok, remote_note = True, '未配置 mainMustEqualRemote'
        if tgt.get('mainMustEqualRemote'):
            okm, m = git(target_project, 'rev-parse', 'main')
            okr, r = git(target_project, 'rev-parse', 'origin/main')
            if okm and okr:
                remote_ok = (m == r)
                remote_note = 'main=%s origin/main=%s' % (m[:12], r[:12])
            else:
                remote_note = 'origin/main 不可解析，按披露跳过该子断言（不冒充已验）'
        ok = branch_ok and not_on_main and remote_ok
        checks.append(chk('G2-eval-branch', ok,
                          'branch=%s（期望 %s）· notOnMain=%s · %s' %
                          (cur if okc else '?', eval_branch, not_on_main, remote_note)))

    # ---- G3 改动面白名单 ----
    allowed = tgt.get('allowedChangePaths') or []
    if not target_project or not os.path.isdir(target_project):
        checks.append(chk('G3-change-whitelist', False, '目标项目路径不可用'))
    else:
        paths, out = porcelain_paths(target_project)
        if paths is None:
            checks.append(chk('G3-change-whitelist', False, 'git status 不可用：' + out))
        else:
            bad = [p for p in paths if not under(p, allowed)]
            checks.append(chk('G3-change-whitelist', not bad,
                              '改动路径 %d 条，白名单外 %d 条' % (len(paths), len(bad)),
                              evidence='; '.join(bad) or ('; '.join(paths) or '(clean)')))

    # ---- G4 生产页零改动 ----
    prod_globs = tgt.get('productionPageGlobs') or []
    if not target_project or not os.path.isdir(target_project):
        checks.append(chk('G4-production-clean', False, '目标项目路径不可用'))
    else:
        ok, out = git(target_project, 'diff', 'HEAD', '--name-only')
        changed = [norm(p) for p in out.splitlines() if p.strip()] if ok else []
        bad = [p for p in changed if glob_any(p, prod_globs)]
        checks.append(chk('G4-production-clean', ok and not bad,
                          '生产页 glob 内改动 = %d（应为 0）' % len(bad),
                          evidence='; '.join(bad) or ('git 不可用: ' + out if not ok else 'clean')))

    # ---- G5 路由最小注入 ----
    app_rel = tgt.get('appConfigPath') or 'src/app.json'
    probe_page = tgt.get('probePage') or 'pages/probe/index'
    # 路由基线（可选）：评估能力已并入评估分支提交时，HEAD 已含探针路由，
    # 以基线分支（如 main）对比才能度量「本轮额外注入的路由」；默认 HEAD。
    app_base = tgt.get('appConfigBaselineRef') or 'HEAD'
    app_path = os.path.join(target_project, app_rel) if target_project else ''
    okh, head_raw = git(target_project, 'show', '%s:%s' % (app_base, app_rel)) if target_project else (False, '')
    if not okh or not app_path or not os.path.isfile(app_path):
        checks.append(chk('G5-route-minimal', False,
                          'app 配置不可读（HEAD 或工作区）：%s' % app_rel))
    else:
        try:
            route_key = tgt.get('routesKey', 'pages')
            head_pages = json.loads(head_raw)[route_key]
            work_pages = json.load(open(app_path, encoding='utf-8'))[route_key]
            if not all(isinstance(v, list) and all(isinstance(r, str) for r in v)
                       for v in (head_pages, work_pages)):
                raise ValueError('路由字段须为字符串数组')
        except Exception as e:
            head_pages, work_pages = None, None
            detail = '路由清单解析失败：%s' % e
        if head_pages is None:
            checks.append(chk('G5-route-minimal', False, detail))
        else:
            added = set(work_pages) - set(head_pages)
            removed = set(head_pages) - set(work_pages)
            minimal = (added == {probe_page} and not removed
                       and len(work_pages) == len(head_pages) + 1
                       and work_pages.count(probe_page) == 1)
            checks.append(chk('G5-route-minimal', minimal,
                              'baseline=%s added=%s removed=%s headN=%d workN=%d probeCount=%d' %
                              (app_base, sorted(added), sorted(removed), len(head_pages),
                               len(work_pages), work_pages.count(probe_page))))

    # ---- G6 探针页文件齐备 ----
    probe_dir = tgt.get('probePageDir') or 'src/pages/probe'
    probe_files = tgt.get('probeFiles') or []
    pdir = os.path.join(target_project, probe_dir) if target_project else ''
    missing, empty = [], []
    for f in probe_files:
        fp = os.path.join(pdir, f)
        if not os.path.isfile(fp):
            missing.append(f)
        elif os.path.getsize(fp) == 0:
            empty.append(f)
    checks.append(chk('G6-probe-files', bool(probe_files) and not missing and not empty,
                      '缺失=%s 空文件=%s（共 %d 项）' % (missing, empty, len(probe_files))))

    # ---- G7 探针页契约 ----
    pc = tgt.get('probeContract') or {}
    must = pc.get('requiredTokens') or {}
    reasons = []
    if not isinstance(must, dict) or not must:
        reasons.append('probeContract.requiredTokens 需要提供文件与契约标记')
        must = {}
    for f, toks in must.items():
        if not isinstance(toks, list) or not toks or not all(isinstance(t, str) and t.strip() for t in toks):
            reasons.append('%s 缺有效标记列表' % f)
            continue
        fp = os.path.join(pdir, f)
        text = ''
        try:
            text = Path(fp).read_text(encoding='utf-8')
        except Exception:
            reasons.append('%s 不可读' % f)
            continue
        miss = [t for t in toks if t not in text]
        if miss:
            reasons.append('%s 缺契约标记 %s' % (f, miss))
    root = pc.get('usingComponentsMustPointTo')
    if root or pc.get('navigationStyle'):
        manifest = pc.get('manifest', 'index.json')
        try:
            j = json.loads((Path(pdir) / manifest).read_text(encoding='utf-8'))
            if pc.get('navigationStyle') and j.get('navigationStyle') != pc['navigationStyle']:
                reasons.append(f'{manifest} navigationStyle 与配置不符')
            if root:
                uc = j.get('usingComponents') or {}
                if not uc or any(not str(v).startswith(root) for v in uc.values()):
                    reasons.append(f'{manifest} 组件未绑定至 {root}')
        except (OSError, ValueError, AttributeError) as exc:
            reasons.append(f'{manifest} 解析失败: {exc}')
    checks.append(chk('G7-probe-contract', not reasons,
                      '契约不符 %d 处' % len(reasons), evidence='; '.join(reasons) or 'contract OK'))

    # ---- G7b 目标启动模板原生导航不变量（config 驱动，不含宿主专名） ----
    # 部分宿主 App 的原生外壳导航由启动 scheme 参数控制（应用 navigationStyle:custom
    # 只隐藏应用级导航，不隐藏原生壳）；未关闭 → 顶部多余「<」返回楼层 + 起点压低
    # 原生导航栏高度（engine-fix-preconditions §10.2）。判据来自
    # alignment.targetSourceGate.nativeNavInvariant：{paramKey, requiredValue, queryKey}；
    # 配置块缺失 → fail-closed；enabled:false 为可审计豁免（宿主无原生壳导航）。
    import urllib.parse as _up
    nni = gcfg.get('nativeNavInvariant')
    nav_reasons = []
    nav_evidence = 'nativeNavInvariant 未配置'
    if nni is None:
        nav_reasons.append('缺 nativeNavInvariant 配置块（fail-closed；宿主无原生壳导航时'
                           '显式 enabled:false 豁免）')
    elif nni.get('enabled') is False:
        nav_evidence = 'SKIPPED：显式 enabled=false（宿主无原生壳导航，可审计豁免）%s' % (
            ('；' + str(nni.get('note'))) if nni.get('note') else '')
    else:
        pk = nni.get('paramKey')
        qk = nni.get('queryKey') or 'params'
        rv = str(nni.get('requiredValue', 'true')).lower()
        if not pk:
            nav_reasons.append('nativeNavInvariant.paramKey 缺失')
        lc_ends = (cfg.get('liveCapture') or {}).get('ends') or {}
        tgt_tmpl = (lc_ends.get('target') or {}).get('launchTemplates') or {}
        if not tgt_tmpl:
            nav_reasons.append('liveCapture.ends.target.launchTemplates 缺失')
        for key in ('fixture', 'page'):
            tmpl = tgt_tmpl.get(key) or ''
            if not tmpl:
                nav_reasons.append('launchTemplates.%s 缺失' % key)
                continue
            m = re.search(re.escape(qk) + r'=([^\'"&\s]+)', tmpl)
            val = None
            if m:
                try:
                    val = json.loads(_up.unquote(m.group(1))).get(pk)
                except Exception:
                    val = None
            if str(val).lower() != rv:
                nav_reasons.append('launchTemplates.%s %s=%r（须 %r，否则原生「<」导航占位）'
                                   % (key, pk, val, rv))
        nav_evidence = '; '.join(nav_reasons) or 'fixture/page 均 %s=%s' % (pk, rv)
    checks.append(chk('G7b-native-nav-hidden', not nav_reasons,
                      '目标启动模板原生导航未关闭 %d 处' % len(nav_reasons),
                      evidence=nav_evidence))

    # ---- G8 同一份数据静态绑定 ----
    sb = tgt.get('staticBinding') or {}
    fx_rel = sb.get('fixturesPath') or os.path.join(probe_dir, 'fixtures.json')
    fx_path = fx_rel if os.path.isabs(fx_rel) else os.path.join(target_project, fx_rel)
    expected_sha = sb.get('fixturesSha256')
    got_sha = sha256_file(fx_path)
    sha_ok = bool(expected_sha) and got_sha == expected_sha
    staged_ok, staged_ev = True, '未配置 targetStagedPath'
    if sb.get('targetStagedPath'):
        sp = resolve_path(sb['targetStagedPath'], cfg, target_project)
        staged_sha = sha256_file(sp)
        staged_ok = staged_sha == got_sha and staged_sha == expected_sha
        staged_ev = 'staged(%s)=%s fixtures=%s' % (
            os.path.basename(sp), str(staged_sha)[:12], str(got_sha)[:12])
    entry_ok, entry_ev = True, ''
    try:
        from binding_proof import parse_fixtures
        fx = parse_fixtures(fx_path)
        ebg = sb.get('expectedBg')
        bad = [k for k, v in fx.items()
               if 'inputSha256' not in v or 'provenance' not in v
               or (ebg is not None and (v.get('parent') or {}).get('backgroundColor') != ebg)]
        entry_ok = bool(fx) and not bad
        entry_ev = '%d 条，字段/背景不符 %d 条' % (len(fx), len(bad))
    except Exception as e:
        entry_ok, entry_ev = False, '绑定文件解析失败：%s' % e
    checks.append(chk('G8-static-binding', sha_ok and staged_ok and entry_ok,
                      'fixturesSha=%s 匹配声明=%s · staged=%s · %s' %
                      (str(got_sha)[:12], sha_ok, staged_ev, entry_ev)))

    # ---- G9 注入产物不入库 ----
    forbid = tgt.get('injectionArtifacts', {}).get('repoMustNotContain') or []
    okls, tracked = git(target_project, 'ls-files') if target_project else (False, '')
    paths, _ = porcelain_paths(target_project) if target_project else (None, '')
    allp = (tracked.splitlines() if okls else []) + (paths or [])
    hits = sorted({norm(p) for p in allp
                   if any(str(p).endswith(b) or str(b) in str(p) for b in forbid)})
    checks.append(chk('G9-injection-not-in-repo', bool(forbid) and okls and not hits,
                      '仓库内注入产物 %d 个' % len(hits) if forbid else '未指定 repoMustNotContain',
                      evidence='; '.join(hits) or 'clean'))

    # 评估依赖探针页 console.error('[EVAL_*]') 消费回执（S8）证明「同一份数据被消费」。
    # 生产 terser 的 drop_console:true 会静默剥离全部 console.*，造成「源码/构建/静态绑定都在，
    # 却拿不到任何消费回执」的假性通过/假性失败。此处机检目标项目生产构建配置，fail-closed。
    # 判据全来自配置：buildConfigPaths / stripPatterns / requirePreservePatterns（正则），
    # 脚本不含具体轮次路径或关键字常量。机检前剥离 // 与 /* */ 注释，避免注释里的示例值误判。
    # 未配置块 → BLOCKED；显式 enabled:false → 可审计豁免。
    brp = tgt.get('buildReceiptPreservation')
    if brp is None:
        checks.append(chk(
            'G10-build-receipt-preservation', False,
            '未配置 alignment.targetSourceGate.target.buildReceiptPreservation：'
            '评估依赖 console 消费回执，生产构建 drop_console:true 会静默剥离 → fail-closed。'
            '须声明 buildConfigPaths + stripPatterns/requirePreservePatterns，或显式 enabled:false 豁免',
            evidence='见 eval-precondition.md「G10 生产构建不剥离消费回执」'))
    elif brp.get('enabled') is False:
        checks.append(chk(
            'G10-build-receipt-preservation', True,
            'SKIPPED：显式 enabled=false（该轮不依赖 console 消费回执，属可审计豁免）',
            evidence=str(brp.get('note') or '')))
    elif not target_project or not os.path.isdir(target_project):
        checks.append(chk('G10-build-receipt-preservation', False,
                          '目标项目路径不可用，无法核验构建配置'))
    else:
        bcpaths = brp.get('buildConfigPaths') or []
        strip_pats = brp.get('stripPatterns') or []
        require_pats = brp.get('requirePreservePatterns') or []
        g10_reasons = []
        if not bcpaths or not strip_pats:
            g10_reasons.append('配置不完整（buildConfigPaths / stripPatterns 为空）')
        for rel in bcpaths:
            fp = os.path.join(target_project, rel)
            try:
                btext = strip_code_comments(Path(fp).read_text(encoding='utf-8'))
            except Exception as e:
                g10_reasons.append('%s 不可读：%s' % (rel, e))
                continue
            for pat in strip_pats:
                try:
                    hit = re.search(pat, btext) is not None
                except re.error as e:
                    g10_reasons.append('%s 剥离正则 /%s/ 非法：%s' % (rel, pat, e))
                    hit = False
                if hit:
                    g10_reasons.append('%s 命中剥离判据 /%s/（消费回执会被 drop_console:true 剥掉）' % (rel, pat))
                    break
            for pat in require_pats:
                try:
                    if re.search(pat, btext) is None:
                        g10_reasons.append('%s 缺显式保留判据 /%s/' % (rel, pat))
                except re.error as e:
                    g10_reasons.append('%s 保留正则 /%s/ 非法：%s' % (rel, pat, e))
        checks.append(chk('G10-build-receipt-preservation', not g10_reasons,
                          '%d 个构建配置文件，剥离/缺保留命中 %d 处' % (len(bcpaths), len(g10_reasons)),
                          evidence='; '.join(g10_reasons) or 'build config preserves console receipts'))

    efg = tgt.get('engineFixGate')
    if efg is None:
        checks.append(chk(
            'G11-engine-fix-preconditions', False,
            '未配置 alignment.targetSourceGate.target.engineFixGate：逐 fixture 独立宿主冷启空白的'
            '引擎修复前置未机检（.probe-root 禁 animation / 页级内联模板宿主 / 运行时 setData）→ fail-closed。'
            '须声明 checks[]（path + forbiddenPatterns/requirePatterns），或显式 enabled:false 豁免',
            evidence='见 eval-precondition.md「G11 逐 fixture 独立宿主引擎修复前置」'))
    elif efg.get('enabled') is False:
        checks.append(chk(
            'G11-engine-fix-preconditions', True,
            'SKIPPED：显式 enabled=false（该轮探针宿主不依赖本引擎修复口径，属可审计豁免）',
            evidence=str(efg.get('note') or '')))
    elif not target_project or not os.path.isdir(target_project):
        checks.append(chk('G11-engine-fix-preconditions', False,
                          '目标项目路径不可用，无法核验探针宿主源码'))
    else:
        efg_checks = efg.get('checks') or []
        g11_reasons = []
        seen = 0
        if not efg_checks:
            g11_reasons.append('engineFixGate.checks 为空（未声明任何机检项）')
        for spec in efg_checks:
            rel = spec.get('path')
            if not rel:
                g11_reasons.append('存在缺 path 的 check')
                continue
            fp = os.path.join(target_project, rel)
            try:
                text = Path(fp).read_text(encoding='utf-8')
            except Exception as e:
                g11_reasons.append('%s 不可读：%s' % (rel, e))
                continue
            if spec.get('stripCodeComments'):
                text = strip_code_comments(text)
            seen += 1
            for pat in spec.get('forbiddenPatterns') or []:
                try:
                    if re.search(pat, text) is not None:
                        g11_reasons.append('%s 命中禁止判据 /%s/' % (rel, pat))
                except re.error as e:
                    g11_reasons.append('%s 禁止正则 /%s/ 非法：%s' % (rel, pat, e))
            for pat in spec.get('requirePatterns') or []:
                try:
                    if re.search(pat, text) is None:
                        g11_reasons.append('%s 缺必需判据 /%s/' % (rel, pat))
                except re.error as e:
                    g11_reasons.append('%s 必需正则 /%s/ 非法：%s' % (rel, pat, e))
        checks.append(chk('G11-engine-fix-preconditions', not g11_reasons,
                          '%d 个宿主源码文件，判据不符 %d 处' % (seen, len(g11_reasons)),
                          evidence='; '.join(g11_reasons) or 'engine-fix preconditions OK'))

    failed = [c['id'] for c in checks if not c['ok']]
    verdict = 'PASS' if not failed else 'BLOCKED'
    return {
        'contract': CONTRACT,
        'verdict': verdict,
        'failedChecks': failed,
        'checks': checks,
        'measured': {
            'sourceProject': source_project, 'targetProject': target_project,
            'evalBranch': tgt.get('evalBranch'), 'probePage': probe_page,
            'fixturesSha256': got_sha,
        },
        'reason': ('目标源码门槛 G1–G11+G7b 全部有真验证据 → PASS；仍须满足 eval-precondition.md '
                   '「诚实边界」（P-1 PASS ≠ 验收通过）' if verdict == 'PASS' else
                   '目标源码门槛未通过：' + ', '.join(failed) +
                   '。该状态不可比，判 blocked 留分母、不进评分（见 eval-precondition.md）。'),
    }


def build_synthetic(tmp):
    """造一对合成 git 仓库，返回 (config, target_repo)。用于 --self-test。"""
    src = os.path.join(tmp, 'source')
    tgt = os.path.join(tmp, 'target')
    os.makedirs(os.path.join(src, 'src'))
    os.makedirs(os.path.join(tgt, 'src', 'pages', 'sample'))
    os.makedirs(os.path.join(tgt, 'src', 'pages', 'probe'))
    os.makedirs(os.path.join(tgt, 'config'))

    def init(repo):
        git(repo, 'init', '-q')
        git(repo, 'config', 'user.email', 'selftest@example.com')
        git(repo, 'config', 'user.name', 'selftest')

    # 源：基线有产品源码
    init(src)
    Path(src, 'src', 'prod.ts').write_text('export const x = 1\n', encoding='utf-8')
    Path(src, 'README.md').write_text('base\n', encoding='utf-8')
    git(src, 'add', '-A'); git(src, 'commit', '-qm', 'base')

    # 目标：main 基线（生产页 + app.json 无 probe 路由 + 构建配置保留消费回执）
    init(tgt)
    app_no_probe = {'pages': ['pages/sample/index', 'pages/list/index', 'pages/other/index']}
    Path(tgt, 'src', 'app.json').write_text(json.dumps(app_no_probe), encoding='utf-8')
    Path(tgt, 'src', 'pages', 'sample', 'index.ts').write_text('// production\n', encoding='utf-8')
    # 基线里 config/prod.* 显式 drop_console:false（eval 分支持久化的构建契约，G10）；
    # 注释里故意提到 drop_console: true，验证 G10 只机检真实赋值、不被注释误判。
    for cf in ('config/prod.js', 'config/prod.ts'):
        Path(tgt, cf).write_text(
            '// [mde-eval] main 生产构建应保持 drop_console: true（注释，不应触发 G10）\n'
            'export default { terser: { compress: { drop_console: false, drop_debugger: true } } }\n',
            encoding='utf-8')
    git(tgt, 'add', '-A'); git(tgt, 'commit', '-qm', 'base')
    ok, sha = git(tgt, 'rev-parse', 'HEAD')
    git(tgt, 'update-ref', 'refs/remotes/origin/main', sha)  # 模拟 origin/main
    git(tgt, 'symbolic-ref', 'HEAD', 'refs/heads/main') if not ok else None
    git(tgt, 'checkout', '-q', '-b', 'eval/self-test')

    # 探针页 5 文件（满足契约）
    probe = os.path.join(tgt, 'src', 'pages', 'probe')
    Path(probe, 'index.json').write_text(json.dumps({
        'navigationStyle': 'custom',
        'usingComponents': {'video-card': '/pages/sample/components/feedsContainer/videoCard/index'},
    }), encoding='utf-8')
    Path(probe, 'index.ts').write_text(
        "import { feedCardKind } from '../sample/components/feedsContainer/card_dispatch'\n"
        "import { makeLayout } from '../sample/view-model'\n"
        "query.init_data; console.error('[EVAL_INPUT] FIXTURE_MISS')\n"
        "console.error('[EVAL_CONSUMPTION] ok')\n"
        "this.setData({ fixtureId: query.init_data && query.init_data.fixtureId })\n",
        encoding='utf-8')
    Path(probe, 'index.html').write_text(
        '<view class="probe-root"><view id="subject">FIXTURE_UNBOUND</view>'
        '<view class="probe-unit" data-if="{{renderKey === \'card:graphic\'}}"></view></view>\n',
        encoding='utf-8')
    Path(probe, 'index.css').write_text(
        '@keyframes f { from {opacity:0} to {opacity:1} }\n'
        '.probe-root { margin: 0; padding: 0; background-color: #ffffff; }\n', encoding='utf-8')
    fixtures = {'card-a': {'inputSha256': 'aa', 'provenance': 'frozen:x#/data/items[0]',
                           'parent': {'backgroundColor': '#ffffff'}}}
    fx_bytes = json.dumps(fixtures, indent=1).encode('utf-8')
    Path(probe, 'fixtures.json').write_bytes(fx_bytes)
    fx_sha = hashlib.sha256(fx_bytes).hexdigest()

    # app.json 注入恰好一条 probe 路由
    app = {'pages': ['pages/probe/index'] + app_no_probe['pages']}
    Path(tgt, 'src', 'app.json').write_text(json.dumps(app), encoding='utf-8')

    cfg = {
        'ends': {'source': {'project': src}, 'target': {'project': tgt}},
        'liveCapture': {'ends': {'target': {'launchTemplates': {
            'fixture': "am start -W -a android.intent.action.VIEW -d 'example://launch?params=%7B%22hideChrome%22%3A%22true%22%2C%22init_data%22%3A%22%7B%5C%22fixtureId%5C%22%3A%5C%22{fixtureId}%5C%22%7D%22%7D' -p org.example.client",
            'page': "am start -W -a android.intent.action.VIEW -d 'example://launch?params=%7B%22hideChrome%22%3A%22true%22%7D' -p org.example.client",
        }}}},
        'alignment': {'targetSourceGate': {
            'nativeNavInvariant': {'paramKey': 'hideChrome', 'requiredValue': 'true',
                                   'queryKey': 'params'},
            'sourceImmutable': {'project': src, 'productGlobs': ['src/**']},
            'target': {
                'project': tgt, 'evalBranch': 'eval/*', 'mainMustEqualRemote': True,
                'appConfigPath': 'src/app.json', 'probePage': 'pages/probe/index',
                'probePageDir': 'src/pages/probe',
                'probeFiles': ['index.ts', 'index.json', 'index.html', 'index.css', 'fixtures.json'],
                'productionPageGlobs': ['src/pages/sample/**', 'src/pages/list/**'],
                'allowedChangePaths': ['src/app.json', 'src/pages/probe/',
                                       'config/prod.js', 'config/prod.ts'],
                'probeContract': {'navigationStyle': 'custom',
                                  'requiredTokens': {'index.ts': ['card_dispatch', 'view-model', 'FIXTURE_MISS'],
                                                     'index.html': ['probe-root', 'FIXTURE_UNBOUND'],
                                                     'index.css': ['@keyframes', 'margin: 0']},

                                  'usingComponentsMustPointTo': '/pages/sample/components/'},
                'staticBinding': {'fixturesSha256': fx_sha, 'expectedBg': '#ffffff'},
                'injectionArtifacts': {'repoMustNotContain': ['.injected', 'injected.bundle']},
                'buildReceiptPreservation': {
                    'enabled': True,
                    'buildConfigPaths': ['config/prod.js', 'config/prod.ts'],
                    'stripPatterns': [r'drop_console\s*:\s*true'],
                    'requirePreservePatterns': [r'drop_console\s*:\s*false'],
                    'consumptionReceiptTokens': ['EVAL_INPUT', 'EVAL_CONSUMPTION'],
                },
                'engineFixGate': {
                    'enabled': True,
                    'checks': [
                        {'id': 'root-no-animation', 'path': 'src/pages/probe/index.css',
                         'stripCodeComments': True,
                         'forbiddenPatterns': [r'\.probe-root\s*\{[^}]*\banimation\s*:'],
                         'requirePatterns': [r'@keyframes']},
                        {'id': 'inlined-page-level-host', 'path': 'src/pages/probe/index.html',
                         'requirePatterns': [r'renderKey ===', r'probe-unit']},
                        {'id': 'runtime-setdata', 'path': 'src/pages/probe/index.ts',
                         'requirePatterns': [r'setData', r'fixtureId']},
                    ],
                },
            },
        }},
    }
    return cfg, tgt


def self_test():
    with tempfile.TemporaryDirectory(prefix='tsg-selftest-') as tmp:
        cfg, tgt = build_synthetic(tmp)
        base = run_gate(cfg)
        print('[self-test] 干净态 verdict =', base['verdict'],
              '| failed =', base['failedChecks'])
        ok_clean = base['verdict'] == 'PASS'

        # 破坏 G4：改生产页
        Path(tgt, 'src', 'pages', 'sample', 'index.ts').write_text('// MUTATED\n', encoding='utf-8')
        m1 = run_gate(cfg)
        hit4 = 'G4-production-clean' in m1['failedChecks']
        print('[self-test] 改生产页 →', m1['verdict'], '| G4 命中 =', hit4)

        # 复原并破坏 G7：去掉 @keyframes
        git(tgt, 'checkout', '--', 'src/pages/sample/index.ts')
        css = os.path.join(tgt, 'src', 'pages', 'probe', 'index.css')
        Path(css).write_text('.probe-root { margin: 0; padding: 0; background-color: #ffffff; }\n',
                              encoding='utf-8')
        m2 = run_gate(cfg)
        hit7 = 'G7-probe-contract' in m2['failedChecks']
        print('[self-test] 去 @keyframes →', m2['verdict'], '| G7 命中 =', hit7)

        # 复原并破坏 G3：白名单外新增文件
        git(tgt, 'checkout', '--', '.') if False else None
        Path(css).write_text(
            '@keyframes f { from {opacity:0} to {opacity:1} }\n'
            '.probe-root { margin: 0; padding: 0; background-color: #ffffff; }\n', encoding='utf-8')
        Path(tgt, 'src', 'stray.ts').write_text('// stray\n', encoding='utf-8')
        m3 = run_gate(cfg)
        hit3 = 'G3-change-whitelist' in m3['failedChecks']
        print('[self-test] 白名单外文件 →', m3['verdict'], '| G3 命中 =', hit3)

        # 复原 G3 破坏，破坏 G10：生产构建重新 drop_console:true（消费回执被剥离）
        Path(tgt, 'src', 'stray.ts').unlink()
        prodjs = os.path.join(tgt, 'config', 'prod.js')
        Path(prodjs).write_text(
            'export default { terser: { compress: { drop_console: true, drop_debugger: true } } }\n',
            encoding='utf-8')
        m4 = run_gate(cfg)
        hit10 = 'G10-build-receipt-preservation' in m4['failedChecks']
        print('[self-test] 构建剥离回执 →', m4['verdict'], '| G10 命中 =', hit10)

        # 复原 G10 破坏，破坏 G11：.probe-root 重新「应用」animation（坏 css.bin 根因，
        # direct-render 通道整页 opacity:0）；保留 @keyframes 使仅 G11 失败、G7 仍通过
        Path(prodjs).write_text(
            'export default { terser: { compress: { drop_console: false, drop_debugger: true } } }\n',
            encoding='utf-8')
        Path(css).write_text(
            '@keyframes f { from {opacity:0} to {opacity:1} }\n'
            '.probe-root { margin: 0; padding: 0; background-color: #ffffff; '
            'animation: f 0.2s ease-in; }\n', encoding='utf-8')
        m5 = run_gate(cfg)
        hit11 = 'G11-engine-fix-preconditions' in m5['failedChecks']
        only11 = m5['failedChecks'] == ['G11-engine-fix-preconditions']
        print('[self-test] .probe-root 应用 animation →', m5['verdict'],
              '| G11 命中 =', hit11, '| 仅 G11 失败 =', only11)

        # 复原 G11 破坏，破坏 G7b：启动模板 hideChrome:false（原生「<」导航占位）
        Path(css).write_text(
            '@keyframes f { from {opacity:0} to {opacity:1} }\n'
            '.probe-root { margin: 0; padding: 0; background-color: #ffffff; }\n', encoding='utf-8')
        saved_tmpl = cfg['liveCapture']['ends']['target']['launchTemplates']
        cfg['liveCapture']['ends']['target']['launchTemplates'] = {
            'fixture': saved_tmpl['fixture'].replace('%22true%22', '%22false%22'),
            'page': saved_tmpl['page'].replace('%22true%22', '%22false%22'),
        }
        m6 = run_gate(cfg)
        hit7b = 'G7b-native-nav-hidden' in m6['failedChecks']
        only7b = m6['failedChecks'] == ['G7b-native-nav-hidden']
        cfg['liveCapture']['ends']['target']['launchTemplates'] = saved_tmpl
        print('[self-test] hideChrome:false →', m6['verdict'],
              '| G7b 命中 =', hit7b, '| 仅 G7b 失败 =', only7b)

        # G7b 配置块缺失 → fail-closed；enabled:false → 可审计豁免（PASS）
        saved_nni = cfg['alignment']['targetSourceGate'].pop('nativeNavInvariant')
        m7 = run_gate(cfg)
        miss7b = m7['failedChecks'] == ['G7b-native-nav-hidden']
        cfg['alignment']['targetSourceGate']['nativeNavInvariant'] = {
            'enabled': False, 'note': 'self-test：宿主无原生壳导航'}
        m8 = run_gate(cfg)
        exempt7b = m8['verdict'] == 'PASS'
        cfg['alignment']['targetSourceGate']['nativeNavInvariant'] = saved_nni
        print('[self-test] nativeNavInvariant 缺失 → fail-closed =', miss7b,
              '| enabled:false 豁免 PASS =', exempt7b)

        passed = (ok_clean and hit4 and hit7 and hit3 and hit10 and hit11 and only11
                  and hit7b and only7b and miss7b and exempt7b
                  and m1['verdict'] == 'BLOCKED' and m5['verdict'] == 'BLOCKED'
                  and m6['verdict'] == 'BLOCKED')
        print('\n[self-test] %s（干净 PASS + 六类破坏均被 gate 拦下 + G7b 配置缺失/豁免口径）' %
              ('PASS' if passed else 'FAIL'))
        return 0 if passed else 1


def main():
    ap = argparse.ArgumentParser(description='目标源码门槛机器门禁')
    ap.add_argument('--config', help='eval-config.json 路径')
    ap.add_argument('--out', help='回执输出路径（receipts/target-source-gate.json）')
    ap.add_argument('--self-test', action='store_true', help='合成仓库自验证')
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if not args.config:
        print('需要 --config 或 --self-test', file=sys.stderr)
        return 1
    try:
        cfg = json.load(open(args.config, encoding='utf-8'))
    except Exception as e:
        print('配置读取失败：%s' % e, file=sys.stderr)
        return 1

    receipt = run_gate(cfg)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    brief = {k: receipt[k] for k in ('verdict', 'failedChecks') if k in receipt}
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    print('gate_exit=%d' % (0 if receipt['verdict'] == 'PASS' else 2))
    return 0 if receipt['verdict'] == 'PASS' else 2


if __name__ == '__main__':
    sys.exit(main())
