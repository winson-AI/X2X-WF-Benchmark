#!/usr/bin/env python3
"""双端采集驱动（config 驱动，页面 × 状态矩阵）。

用法：eval_driver.py --config eval-config.json [--ends source,target] [--states st1,st2]

职责（methodology §2 数据契约 + pitfalls B）：
  每状态：launch（config 命令模板）→ 观察期 → 截图健康校验 →
  多通道冻结采集（config.capture：2-5s <state>.mp4 录屏 + <state>.dom.json
  统一 DOM schema，经 externalInputs.captureProducer）→
  交互序列（OCR 锚点定位，回执哈希校验为证）→ 截图 + 回执留痕 → summary 落盘。

契约与防坑内建：
  - 长驻子进程生命周期：driver.serverCmd 存在时以 PIPE 持有 stdin 至状态结束
  - 状态级容错：单状态异常记录 receiptError 后继续，不拖垮整轮
  - 回执分片重组：遵循 references/external-inputs.md
    （v1 字符预算 + v2 esc:1 转义感知字节预算；count 校验/缺片披露/双通道去重；
    conflict/incomplete/unparseable 随 receiptAnomalies 落盘，不得静默）
  - 交互定位：锚点文本 OCR 定位优先，坐标带兜底；定位函数对 band 做类型断言

launch 命令模板（ends.*.driver）可用占位符：
  {state} {page} {inject} {routeParams} {initData} {schemeUrl}
端侧差异（scheme/init 通道/launch data）由 config 呈现，本驱动只做通用编排。

输出：outputRoot/<end>/<state>.png + <state>.mp4 + <state>.dom.json
       + <state>.capture.json + outputRoot/<end>/summary.json
      （summary 为 dict-by-state：state/observeMs/boot/hits/misses/hitIds/missIds/tabs）
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time

import capture_lib as C
import capture_hook
import eval_lib as L
import external_inputs as inputs
from receipts_summary import parse_events, rows_from_events


class EndDriver:
    def __init__(self, cfg, end, dirs, ocr_venv=None, config_path=None):
        self.cfg = cfg
        self.config_path = config_path
        self.end = end          # 'source' | 'target'
        self.spec = cfg['ends'][end]
        self.dev = self.spec['device']
        self.driver = self.spec.get('driver', {})
        self.dir = dirs['source' if end == 'source' else 'target']
        self.marker = self.driver.get('probeMarker')
        self.adb_path = cfg.get('adbPath', 'adb')
        self.server_proc = None
        self.ocr_venv = ocr_venv

    # ---------------- 基础通道

    def adb(self, *args, timeout=60):
        return subprocess.run([self.adb_path, '-s', self.dev, *args],
                              capture_output=True, text=True, timeout=timeout).stdout

    def screenshot(self, path):
        raw = subprocess.run([self.adb_path, '-s', self.dev, 'exec-out', 'screencap', '-p'],
                             capture_output=True, timeout=60).stdout
        with open(path, 'wb') as f:
            f.write(raw if isinstance(raw, bytes) else raw.encode('latin-1'))
        return path

    # ---------------- 长驻子进程（pitfalls B：stdin 持有）

    def start_server(self, state_cfg):
        tpl = self.driver.get('serverCmd')
        if not tpl:
            return
        cmd = tpl.format(state=state_cfg['state'], page=state_cfg.get('page', ''),
                        inject=state_cfg.get('inject') or '')
        # stdin=PIPE 且保持打开；阶段结束才 close()，防继承管道立即 EOF 自杀
        self.server_proc = subprocess.Popen(
            shlex.split(cmd), stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop_server(self):
        if self.server_proc:
            self.server_proc.stdin.close()   # 先优雅停止
            try:
                self.server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server_proc.kill()
            self.server_proc = None

    # ---------------- 回执：分片重组 + 去重（probe-transport 契约 v1+v2）

    def collect_receipts(self, state=None):
        """解析 logcat 探针 marker → hits/misses + anomalies。

        对齐 references/external-inputs.md 重组语义：
        count 一致性校验、缺片披露、双通道去重、esc:1 转义解码；
        conflict/incomplete/unparseable 一律随回执落盘，不得静默。
        """
        spec = dict(self.spec.get('receipts') or {})
        if self.marker:
            spec.setdefault('fragmentMarker', self.marker)
        anomalies = []
        events, _ = parse_events(self.adb('logcat', '-d', timeout=120), spec, anomalies)
        # Use the same boot segmentation as offline evaluation. The unscoped
        # query is retained for diagnostics, never for scoring a state.
        rows = rows_from_events(events, state, [])
        if state is not None:
            rows = [row for row in rows if row['state'] == state]
        def ids(field):
            return sorted({key for row in rows for key in row[field] if isinstance(key, str) and key})
        hits, misses = ids('hitIds'), ids('misses')
        return {'boot': rows[0]['boot'] if len(rows) == 1 else None,
                'hits': len(hits), 'misses': len(misses), 'hitIds': hits,
                'missIds': misses, 'receiptAnomalies': anomalies}

    # ---------------- 交互：锚点定位（文本优先）+ 回执校验

    def find_anchor(self, png, anchor, bands=None):
        """OCR 锚点定位：双带校验（capture_lib——锚文本必须落在预期坐标带内，
        防内容流同名文本劫持行定位；带外一律 None 走坐标带兜底）。"""
        if bands is None:
            els = L.ocr_elements(png, venv_py=self.ocr_venv)
            target = L.norm_text(anchor)
            cands = [e for e in els if e[0] == target]
            if not cands:
                return None
            _, cx, cy, _, _ = cands[0]
            return cx, cy
        els = L.ocr_elements(png, venv_py=self.ocr_venv)
        return C.find_anchor_banded(els, anchor, bands)

    def run_interactions(self, png, steps, before_hits, timeout_s=30, *, state=None):
        tabs, hits = [], set(before_hits)
        for step in steps:
            act = step.get('action', 'tap')
            pos = self.find_anchor(png, step.get('anchor', ''), step.get('bands'))
            if act == 'scroll':
                self.adb('shell', 'input', 'swipe', '540', '1600', '540', '600')
                tabs.append({'label': step.get('anchor', 'scroll'), 'ok': True})
                continue
            if act == 'pull':
                self.adb('shell', 'input', 'swipe', '540', '600', '540', '1600')
                tabs.append({'label': step.get('anchor', 'pull'), 'ok': True})
                continue
            if not pos:
                tabs.append({'label': step.get('anchor'), 'ok': False, 'error': 'ANCHOR_NOT_FOUND'})
                continue
            self.adb('shell', 'input', 'tap', str(pos[0]), str(pos[1]))
            ok = True
            expect = step.get('expectRequestId')
            expect_misses = step.get('expectMissIds') or []
            if expect:  # 回执校验为证：等待期望 requestId 出现
                ok, waited = False, 0
                while waited < timeout_s:
                    rc = self.collect_receipts(state)
                    if expect in rc['hitIds'] or expect in rc['missIds']:
                        ok = expect in rc['hitIds']
                        hits.update(rc['hitIds'])
                        break
                    time.sleep(2)
                    waited += 2
            elif expect_misses:
                # 仅对配置明确声明的预期未命中，记录操作触发证据。
                ok, waited = False, 0
                while waited < timeout_s:
                    rc = self.collect_receipts(state)
                    if set(expect_misses) & set(rc['missIds']):
                        ok = True
                        break
                    time.sleep(2)
                    waited += 2
                tabs.append(C.miss_as_receipt(
                    {'missIds': rc['missIds']}, expect_misses, step.get('anchor')))
                continue
            tabs.append({'label': step.get('anchor'), 'ok': ok, 'pos': pos})
        return tabs

    # ---------------- 多通道冻结采集（video + DOM；config.capture 驱动）

    def capture_freeze(self, state_cfg):
        """每状态产出 <state>.mp4 + <state>.dom.json（外部采集器）。

        config.capture 缺失/关闭 → DISABLED（不阻断状态）；采集器失败状态级容错，
        读 <state>.capture.json 的 video/dom 状态，DEGRADED 如实披露，绝不伪造
        空视频/空树。录屏为 net-zero 手势，采集后补 2 次 pull 复位（在 mp4 收尾
        之后执行，不进视频），保证同一默认态下后续交互锚点坐标仍然有效。
        """
        cap = self.cfg.get('capture') or {}
        if cap.get('enabled') is False:
            return {'status': 'DISABLED', 'reason': 'capture.enabled=false'}
        video = cap.get('video') or {}
        dom = cap.get('dom') or {}
        want_video, want_dom = inputs.capture_channels(self.cfg)
        if not (want_video or want_dom):
            return {'status': 'DISABLED', 'reason': 'no video/dom channel'}
        try:
            producer = inputs.resolve(self.cfg, self.config_path, 'captureProducer')
        except inputs.InputError as exc:
            return {'status': 'PRODUCER_MISSING', 'reason': str(exc)}
        st = state_cfg['state']
        seconds = video.get('seconds', 5)
        if isinstance(seconds, (list, tuple)):
            seconds = max(seconds)          # [2,5] → 上界 5
        viewport = self.spec.get('viewport') or cap.get('viewport') or '1080x2340'
        argv = [sys.executable, producer,
                '--device', self.dev, '--state', st,
                '--out', self.dir, '--end', self.end,
                '--seconds', str(seconds), '--adb', self.adb_path,
                '--viewport', str(viewport)]
        if not want_video:
            argv.append('--no-video')
        if not want_dom:
            argv.append('--no-dom')
        fmt = dom.get(self.end + 'Format')
        if want_dom and fmt:
            argv += ['--dom-format', fmt]
        tree_tpl = dom.get(self.end + 'Tree') or cap.get(self.end + 'Tree')
        if want_dom and tree_tpl:
            argv += ['--tree', str(tree_tpl).format(state=st)]
        # dom_adapter 显式路径（本技能 scripts/dom_adapter.py）
        argv += ['--dom-adapter',
                 os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'dom_adapter.py')]
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=240)
        except subprocess.TimeoutExpired:
            return {'status': 'CAPTURE_TIMEOUT', 'seconds': seconds}
        except Exception as exc:
            return {'status': 'CAPTURE_FAILED', 'error': str(exc)[:160]}
        out = {'status': 'OBSERVED' if r.returncode == 0 else 'CAPTURE_FAILED',
               'returncode': r.returncode, 'producer': os.path.basename(producer)}
        capjson = f'{self.dir}/{st}.capture.json'
        if os.path.exists(capjson):
            try:
                with open(capjson, encoding='utf-8') as f:
                    detail = json.load(f)
                vst = (detail.get('video') or {}).get('status')
                dst = (detail.get('dom') or {}).get('status')
                out['video'], out['dom'] = vst, dst
                channels = [x for x, on in ((vst, want_video), (dst, want_dom)) if on]
                if any(x != 'OBSERVED' for x in channels):
                    out['status'] = 'DEGRADED'
            except Exception:
                out['status'] = 'CAPTURE_UNREADABLE'
        out['stdoutTail'] = (r.stdout or '').strip().splitlines()[-3:]
        out['stderrTail'] = (r.stderr or '').strip().splitlines()[-3:]
        # 复位滚动到顶（录屏收尾后执行，不进 mp4）：后续交互锚点仍对默认态
        if want_video:
            for _ in range(2):
                self.adb('shell', 'input', 'swipe', '540', '600', '540', '1900', '300')
        return out

    # ---------------- 状态编排

    def run_state(self, state_cfg, healthy_retry=True):
        st = state_cfg['state']
        launch = self.driver.get('launchCmd')
        self.start_server(state_cfg)
        png_final = f'{self.dir}/{st}.png'
        png_new = f'{png_final}.new'
        try:
            if launch:
                subprocess.run(launch.format(
                    state=st, page=state_cfg.get('page', ''),
                    inject=state_cfg.get('inject') or '',
                    routeParams=json.dumps(
                        self.cfg['dataContract'].get('routeParams', {})),
                    initData=json.dumps(self.cfg['dataContract'].get('routeParams', {})),
                    schemeUrl=self.driver.get('schemeUrl', ''),
                ), shell=True, timeout=60)
            time.sleep((state_cfg.get('observeMs') or 4000) / 1000)
            rc = self.collect_receipts(st)
            # 产物原子替换：先写 .new，健康检查通过才覆盖旧产物
            # （崩溃/白屏不带走上一轮有效截图——capture_lib 契约）
            self.screenshot(png_new)
            png, screenshot_ok = C.screenshot_health(
                png_new, capture=lambda p: self.screenshot(p))
            # 多通道冻结采集：只在确认健康的默认态上执行（video + DOM）。
            # net-zero 手势 + 复位不改默认态，交互仍用本张 png 的坐标。
            cap = self.capture_freeze(state_cfg) if screenshot_ok else {}
            tabs = self.run_interactions(
                png, state_cfg.get('interactions', []), rc['hitIds'], state=st)
            anomalies = list(rc.get('receiptAnomalies', []))
            if state_cfg.get('interactions'):
                rc = self.collect_receipts(st)
                anomalies.extend(rc.get('receiptAnomalies', []))
            if screenshot_ok:
                C.promote(png_final, png_new)
            else:
                C.discard(png_new)
                if healthy_retry:
                    self.stop_server()
                    row = self.run_state(state_cfg, healthy_retry=False)
                    row.setdefault('retried', True)
                    return row
            row = {'state': st, 'observeMs': state_cfg.get('observeMs'),
                   'boot': rc['boot'], 'hits': rc['hits'], 'misses': rc['misses'],
                   'hitIds': rc['hitIds'], 'missIds': rc['missIds'],
                   'screenshotOk': screenshot_ok,
                   'receiptAnomalies': anomalies, 'tabs': tabs}
            if cap:
                row['capture'] = cap
            return row
        finally:
            self.stop_server()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--ends', default='source,target')
    ap.add_argument('--states', default=None, help='逗号分隔，缺省=stateMatrix 全集')
    ap.add_argument('--ocr-venv', default=None)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--recovery-plan', action='store_true', help='只读核验完整双端 Hook 回执，列出缺证和待复核状态')
    mode.add_argument('--plan', action='store_true', help='仅打印 Hook 采集计划，不访问设备或创建产物')
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    if args.recovery_plan:
        if args.states is not None or args.ends != 'source,target':
            ap.error('--recovery-plan 必须检查完整双端状态清单')
        try:
            jobs = capture_hook.plan(cfg, args.config, resolve_tools=False)
            report = capture_hook.recovery_plan(jobs, cfg['run']['outputRoot'])
        except (KeyError, TypeError, ValueError, OSError) as exc:
            ap.error(str(exc))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        sys.exit(2 if report['review'] or report['incompletePairs'] else 0)
    inputs.require_target(cfg, args.config)
    if args.plan or 'hook' in (cfg.get('capture') or {}):
        try:
            jobs = capture_hook.plan(cfg, args.config, args.ends.split(','),
                                     args.states.split(',') if args.states else None)
            if args.plan:
                print(json.dumps(jobs, ensure_ascii=False, indent=2))
                return
            sys.exit(capture_hook.execute(jobs, cfg['run']['outputRoot']))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            ap.error(str(exc))
    try:
        if any(inputs.capture_channels(cfg)):
            inputs.resolve(cfg, args.config, 'captureProducer')
    except inputs.InputError as exc:
        ap.error(str(exc))
    dirs = L.out_dirs(cfg)
    only = set(args.states.split(',')) if args.states else None

    for end in args.ends.split(','):
        drv = EndDriver(cfg, end, dirs, ocr_venv=args.ocr_venv, config_path=args.config)
        results = {}
        for s in cfg['stateMatrix']:
            if only and s['state'] not in only:
                continue
            print(f'[{end}] {s["state"]} start')
            try:
                results[s['state']] = drv.run_state(s)   # 状态级容错
            except C.DeviceDeath as exc:
                # 设备死亡：保留旧产物，写失败行后停止该端（需重启设备重跑）
                print(f'[{end}] {s["state"]} DEVICE_DEAD: {exc}')
                results[s['state']] = {'state': s['state'],
                                       'receiptError': f'device-death: {exc}'}
                break
            except Exception as exc:
                print(f'[{end}] {s["state"]} FAILED: {exc}')
                results[s['state']] = {'state': s['state'], 'receiptError': str(exc)}
            finally:
                drv.stop_server()
        # summary 按 state 行级合并（capture_lib）：单态/子集重采不丢既有行；
        # 坏行（回执异常）总是被新行替换
        rows = C.merge_summary(f'{drv.dir}/summary.json', list(results.values()))
        print(f'[{end}] summary merged: {drv.dir}/summary.json ({len(rows)} states)')


if __name__ == '__main__':
    main()
