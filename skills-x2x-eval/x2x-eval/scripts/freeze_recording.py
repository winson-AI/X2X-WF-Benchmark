#!/usr/bin/env python3
"""将录制日志转换为冻结包，校验通过后生成回放模块。

通过 --config 或 --source-request-record 和 --replay-bundle 显式提供工具。
要求工作目录为空，输入日志来自同一 runId 与状态。分片缺失或冻结包未就绪时停止。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

import external_inputs as inputs

HERE = os.path.dirname(os.path.abspath(__file__))
REVISION_RE = __import__('re').compile(r'^[\w./:-]{1,160}$')


def run(cmd, timeout=180):
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return cp.returncode, cp.stdout.strip(), cp.stderr.strip()
    except FileNotFoundError as exc:
        return 127, '', str(exc)
    except subprocess.TimeoutExpired as exc:
        return 124, exc.stdout or '', 'timeout after %ss' % timeout


def must(rc, out, err, stage):
    if rc != 0:
        raise SystemExit('阶段失败[%s] rc=%s\n%s\n%s' % (stage, rc, out, err))
    return out


def main():
    ap = argparse.ArgumentParser(description='录制日志冻结与回放数据生成')
    ap.add_argument('--log', required=True, help='单次录制日志')
    ap.add_argument('--run-id', required=True)
    ap.add_argument('--state-id', required=True)
    ap.add_argument('--revision', required=True, help='短 commit sha；正则 ^[\\w./:-]{1,160}$，不含 @/空格')
    ap.add_argument('--workdir', required=True, help='中间产物根目录（已存在且非空会报错，防覆盖）')
    ap.add_argument('--out-ts', required=True, help='生成的回放 frozenData.ts 路径')
    ap.add_argument('--config', help='eval-config.json（externalInputs）')
    ap.add_argument('--source-request-record', help='显式指定 source_request_record.mjs')
    ap.add_argument('--replay-bundle', help='显式指定 replay_bundle.py')
    ap.add_argument('--normalizations', help='归一化规则 JSON 文件（可选，注入 freeze-input）')
    ap.add_argument('--python3', default=sys.executable)
    ap.add_argument('--node', default=shutil.which('node') or 'node')
    args = ap.parse_args()

    if not REVISION_RE.match(args.revision):
        ap.error('--revision 非法：仅允许 [\\w./:-]，1-160 字符（勿传 name@sha）')
    if not os.path.exists(args.log):
        ap.error('日志不存在: %s' % args.log)
    if os.path.isdir(args.workdir) and os.listdir(args.workdir):
        ap.error('workdir 非空，拒绝覆盖: %s（请用新目录或先清理）' % args.workdir)
    try:
        cfg = inputs.read_config(args.config)
        srr = inputs.resolve(cfg, args.config, 'sourceRequestRecord', args.source_request_record)
        replay_bundle = inputs.resolve(cfg, args.config, 'replayBundle', args.replay_bundle)
    except inputs.InputError as exc:
        ap.error(str(exc))
    gen = os.path.join(HERE, 'gen_frozen_data.py')
    if not os.path.isfile(gen):
        ap.error(f'技能内置生成器缺失: {gen}')
    os.makedirs(args.workdir, exist_ok=True)

    decoded = os.path.join(args.workdir, 'decoded')
    freeze_input = os.path.join(args.workdir, 'freeze-input')
    frozen_bundle = os.path.join(args.workdir, 'frozen-bundle')
    receipt = {'contract': 'freeze-orchestration-v1', 'runId': args.run_id,
               'stateId': args.state_id, 'revision': args.revision, 'workdir': args.workdir,
               'generatedAt': __import__('time').strftime('%Y-%m-%dT%H:%M:%S'), 'stages': []}

    def stage(name, ok, detail=''):
        receipt['stages'].append({'stage': name, 'ok': bool(ok), 'detail': detail})
        print(('PASS ' if ok else 'FAIL ') + name + ((' — ' + detail) if detail else ''))

    # 1) decode（node）。partial/truncated 时工具退出码 2，按硬失败处理，不静默继续。
    rc, out, err = run([args.node, srr, 'decode', '--log', args.log,
                        '--run-id', args.run_id, '--output', decoded,
                        '--state-id', args.state_id, '--revision', args.revision])
    stage('decode', rc == 0, (err or out)[:120])
    if rc != 0:
        _write_receipt(args, receipt, ok=False)
        return 2
    dec_meta = json.loads(out) if out.startswith('{') else {}
    record_count = dec_meta.get('recordCount')

    # 2) freeze-input（node）
    cmd = [args.node, srr, 'freeze-input', '--recording', decoded,
           '--source-revision', args.revision, '--output', freeze_input,
           '--state-id', args.state_id]
    if args.normalizations:
        cmd += ['--normalizations', args.normalizations]
    rc, out, err = run(cmd)
    stage('freeze-input', rc == 0, (err or out)[:120])
    if rc != 0:
        _write_receipt(args, receipt, ok=False)
        return 2
    input_manifest = os.path.join(freeze_input, 'input.json')
    if not os.path.exists(input_manifest):
        _write_receipt(args, receipt, ok=False)
        raise SystemExit('freeze-input 未产出 input.json')

    # 3) replay_bundle freeze（python）
    rc, out, err = run([args.python3, replay_bundle, 'freeze',
                        '--manifest', input_manifest, '--output', frozen_bundle])
    stage('freeze-bundle', rc == 0, (err or out)[:120])
    if rc != 0:
        _write_receipt(args, receipt, ok=False)
        return 2
    frozen = json.loads(out) if out.strip().startswith('{') else {}

    # 4) verify（硬门槛：READY + 0 pending）
    rc, out, err = run([args.python3, replay_bundle, 'verify', '--bundle', frozen_bundle])
    verified = json.loads(out) if out.strip().startswith('{') else {}
    ready = rc == 0 and verified.get('readiness') == 'READY' and int(verified.get('pendingCount', 1)) == 0 \
        and verified.get('valid') is True
    stage('verify-ready', ready, out[:120])
    if not ready:
        receipt['verification'] = verified
        _write_receipt(args, receipt, ok=False)
        return 2

    # 5) 生成回放 frozenData.ts（内含 sha256 入网自检，RECORDER_MODE=false）
    rc, out, err = run([args.python3, gen, '--bundle', frozen_bundle,
                        '--state-id', args.state_id, '--out', args.out_ts])
    stage('gen-replay-ts', rc == 0, (err or out)[:120])
    if rc != 0 or not os.path.exists(args.out_ts):
        _write_receipt(args, receipt, ok=False)
        return 2
    gen_meta = json.loads(out) if out.strip().startswith('{') else {}
    if int(gen_meta.get('records', 0)) <= 0:
        stage('gen-replay-ts', False, '0 records，拒绝空回放网')
        _write_receipt(args, receipt, ok=False)
        return 2

    receipt['verification'] = verified
    receipt['gen'] = gen_meta
    receipt['frozenBundle'] = frozen_bundle
    receipt['replayTs'] = os.path.abspath(args.out_ts)
    receipt['recordCount'] = record_count
    receipt['verdict'] = 'FROZEN_READY_REPLAY_TS_GENERATED'
    _write_receipt(args, receipt, ok=True)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


def _write_receipt(args, receipt, ok):
    receipt['verdict'] = 'OK' if ok else 'FAILED'
    path = os.path.join(args.workdir, 'freeze-orchestration.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2)
    print('回执 -> %s' % path)


if __name__ == '__main__':
    sys.exit(main())
