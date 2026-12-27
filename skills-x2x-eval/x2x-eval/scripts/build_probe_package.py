#!/usr/bin/env python3
"""在隔离工作目录执行外部构建和打包命令，校验回执标记、产物时间与归档哈希。

--build-cmd 和 --pack-cmd 必填，仅使用可信命令。--pack-pattern 用于匹配包文件。
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ANSI = re.compile(r'\x1b\[[0-9;]*m')


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _run(cmd, cwd, log_path):
    """执行一条构建命令，输出追加到日志。返回退出码。"""
    with open(log_path, 'a', encoding='utf-8', errors='replace') as log:
        log.write('\n$ %s\n' % cmd)
        log.flush()
        return subprocess.call(cmd, shell=True, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)


def verify(cwd, log_text, markers, artifact, src_dir, pack_dir, started, archive_dir, template_id, pack_pattern='{templateId}-*', log_marker='dropConsole: false'):
    """构建后的逐项核对（纯函数，可脱离真实构建自测）。返回 (checks, detail)。"""
    log = ANSI.sub('', log_text or '')
    packs = sorted(glob.glob(os.path.join(pack_dir, pack_pattern.format(templateId=template_id))))
    js = open(artifact, encoding='utf-8', errors='ignore').read() if os.path.exists(artifact) else ''
    newest_src = 0
    for root, _dirs, files in os.walk(src_dir):
        for name in files:
            newest_src = max(newest_src, os.path.getmtime(os.path.join(root, name)))
    archived = ''
    archive_sha = ''
    if len(packs) == 1 and archive_dir:
        os.makedirs(archive_dir, exist_ok=True)
        archived = os.path.join(archive_dir, os.path.basename(packs[0]))
        if os.path.abspath(archived) != os.path.abspath(packs[0]):
            with open(archived, 'wb') as out, open(packs[0], 'rb') as src:
                out.write(src.read())
        archive_sha = _sha(archived) if os.path.exists(archived) else ''
    checks = {
        'consoleKept': bool(log_marker) and log_marker in log,
        'artifactMarkers': bool(markers) and all(m in js for m in markers),
        'artifactFresh': bool(js) and os.path.getmtime(artifact) >= newest_src,
        'singleFreshPack': len(packs) == 1 and os.path.getmtime(packs[0]) >= started,
        'archived': (bool(archived) and archive_sha == _sha(packs[0])) if len(packs) == 1 else False,
    }
    return checks, {'packPath': packs[0] if len(packs) == 1 else None, 'packsFound': len(packs),
                    'archivePath': archived or None, 'packSha256': _sha(packs[0]) if len(packs) == 1 else None,
                    'archiveSha256': archive_sha or None}


def build(cwd, template_id, markers, out, artifact='dist/index.js', src_dir='src', pack_dir='pack',
          archive_dir='pack-archive', build_cmd=None, pack_cmd=None, runner=None, log_path=None,
          pack_pattern='{templateId}-*', log_marker='dropConsole: false'):
    """执行构建 + 打包 + 核对 + 存档，写回执。返回 (receipt, exit_code)。"""
    if not (build_cmd and pack_cmd):
        raise ValueError('需要提供构建和打包命令')
    runner = runner or _run
    artifact, src_dir, pack_dir = (os.path.join(cwd, x) for x in (artifact, src_dir, pack_dir))
    archive_dir = os.path.join(cwd, archive_dir) if archive_dir else None
    started = time.time()
    log_path = log_path or os.path.join(cwd, 'devpack-build.log')
    open(log_path, 'w').close()
    rec = {'contract': 'devpack-build-v1', 'templateId': template_id,
           'buildCommand': build_cmd,
           'packCommand': pack_cmd.format(templateId=template_id),
           'markers': markers, 'log': log_path,
           'builtAt': datetime.datetime.now().astimezone().isoformat(timespec='seconds')}
    rc = runner(rec['buildCommand'], cwd, log_path) or runner(rec['packCommand'], cwd, log_path)
    if rc:
        rec.update(status='FAIL', failedStep='command', commandExit=rc, checks={})
        _write(out, rec)
        return rec, 3
    checks, detail = verify(cwd, open(log_path, encoding='utf-8', errors='ignore').read(), markers,
                            artifact, src_dir, pack_dir, started, archive_dir, template_id, pack_pattern, log_marker)
    ok = all(checks.values())
    rec.update(status='PASS' if ok else 'FAIL', checks=checks, **detail,
               version=(os.path.splitext(os.path.basename(detail['packPath']))[0].removeprefix(template_id + '-')
                        if detail.get('packPath') else None))
    _write(out, rec)
    return rec, (0 if ok else 4)


def _write(out, rec):
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        tmp = out + '.tmp'
        json.dump(rec, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        os.replace(tmp, out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cwd', help='隔离调试副本根（含 node_modules）')
    ap.add_argument('--template-id', help='探针模板ID（与包下载平台一致；工程默认 projectId 通常指向业务工程）')
    ap.add_argument('--markers', default='EVAL_INPUT,EVAL_READY,FIXTURE_BOUND',
                    help='产物中必须存在的回执标识，逗号分隔')
    ap.add_argument('--out', default=None)
    ap.add_argument('--artifact', default='dist/index.js')
    ap.add_argument('--src-dir', default='src')
    ap.add_argument('--pack-dir', default='pack')
    ap.add_argument('--archive-dir', default='pack-archive')
    ap.add_argument('--build-cmd', default=None)
    ap.add_argument('--pack-cmd', default=None)
    ap.add_argument('--pack-pattern', default='{templateId}-*')
    ap.add_argument('--log-marker', help='构建日志中必须出现的标记')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if not all((args.cwd, args.template_id, args.build_cmd, args.pack_cmd, args.log_marker)):
        print('需要 --cwd、--template-id、--build-cmd、--pack-cmd 和 --log-marker（或 --self-test）', file=sys.stderr)
        return 1
    out = args.out or os.path.join(os.getcwd(), 'receipts', 'devpack-build.json')
    rec, rc = build(args.cwd, args.template_id, [m for m in args.markers.split(',') if m], out,
                    args.artifact, args.src_dir, args.pack_dir, args.archive_dir,
                    args.build_cmd, args.pack_cmd, pack_pattern=args.pack_pattern, log_marker=args.log_marker)
    print(json.dumps({'status': rec['status'], 'version': rec.get('version'),
                      'packSha256': rec.get('packSha256')}, ensure_ascii=False))
    print('  checks:', rec.get('checks'))
    if rc:
        bad = [k for k, v in (rec.get('checks') or {}).items() if not v]
        print('  构建核对未通过（%s）：不得部署该产物。常见原因：构建命令未保留 console；'
              '打包了磁盘上的旧产物；回执标识不在产物中。' % (bad or rec.get('failedStep')))
    return rc


def _selftest():
    fails = []

    def ck(name, cond):
        print('  %s %s' % ('ok ' if cond else 'FAIL', name))
        if not cond:
            fails.append(name)

    import tempfile
    good_log = 'build options {\n  dropConsole: false,\n  bytecode: true\n}\ncompiled successfully'

    def scenario(log_text=good_log, artifact=True, packs=('T-1.zip',), stale_pack=False):
        """用假命令搭一次构建：假命令像真实构建一样在运行时产出 dist 与 pack；
        按参数制造各种缺陷（丢弃 console / 产物缺回执标识 / 多个包 / 只剩旧包）。"""
        td = tempfile.mkdtemp(prefix='devpack-')
        proj = os.path.join(td, 'proj')
        for d in ('src', 'dist', 'pack'):
            os.makedirs(os.path.join(proj, d))
        open(os.path.join(proj, 'src', 'a.ts'), 'w').write('x')
        if stale_pack:   # 磁盘上残留的旧包（早于本次构建开始）
            open(os.path.join(proj, 'pack', 'T-0.zip'), 'wb').write(b'old')
        time.sleep(0.02)

        def runner(cmd, cwd, log_path):
            open(log_path, 'a').write(log_text)
            if artifact:
                open(os.path.join(cwd, 'dist', 'index.js'), 'w').write('console.log("READY")')
            for name in packs:
                open(os.path.join(cwd, 'pack', name), 'wb').write(b'pack')
            return 0
        rec, rc = build(proj, 'T', ['READY'], os.path.join(td, 'r', 'b.json'), archive_dir='pack-archive',
                        build_cmd='compile', pack_cmd='package', runner=runner, log_path=os.path.join(td, 'build.log'))
        return td, rec, rc

    td, rec, rc = scenario()
    ck('保留 console + 产物含回执标识 + 单一新包 → PASS/0', rec['status'] == 'PASS' and rc == 0)
    ck('回执含包校验值，且包已存档到存档目录', len(rec['packSha256']) == 64
       and os.path.exists(os.path.join(td, 'proj', 'pack-archive', 'T-1.zip'))
       and rec['archiveSha256'] == rec['packSha256'])
    _td, rec, rc = scenario(log_text=good_log.replace('false', 'true'))
    ck('构建丢弃 console → FAIL/4（该产物在宿主内不启动，不得部署）', rc == 4 and not rec['checks']['consoleKept'])
    _td, rec, rc = scenario(artifact=False)
    ck('产物缺回执标识 → FAIL/4', rc == 4 and not rec['checks']['artifactMarkers'])
    _td, rec, rc = scenario(packs=('T-1.zip', 'T-2.zip'))
    ck('产物目录多于一个包 → FAIL/4（无法确认部署的是哪一个）', rc == 4 and not rec['checks']['singleFreshPack'])
    _td, rec, rc = scenario(packs=(), stale_pack=True)
    ck('只打包了磁盘上的旧产物（没有新包）→ FAIL/4', rc == 4 and not rec['checks']['singleFreshPack'])

    # 命令失败：不产出可用回执
    td = tempfile.mkdtemp(prefix='devpack-')
    os.makedirs(os.path.join(td, 'proj'))
    rec, rc = build(os.path.join(td, 'proj'), 'T', ['READY'], os.path.join(td, 'b.json'),
                    build_cmd="compile", pack_cmd="package", runner=lambda c, w, l: 1, log_path=os.path.join(td, 'build.log'))
    ck('构建命令失败 → FAIL/3', rc == 3 and rec['status'] == 'FAIL' and rec['failedStep'] == 'command')
    print('SELF-TEST %s（%d 项失败）' % ('PASS' if not fails else 'FAIL', len(fails)))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
