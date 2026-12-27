#!/usr/bin/env python3
"""采集驱动健壮性共享库。

供 eval_driver 与各端专用驱动复用：
  atomic_promote      产物先写 .new、采集合格后 os.replace 原子替换
                      （崩溃不带走上一轮有效产物——「产物先删后采」坑）
  screenshot_health   截图健康检查（0 字节=渲染表面卡死 / 过小=白屏；
                      重试 + screenshotOk 标记，不合格触发整态重跑）
  merge_summary       summary 按 state 行级合并（单态重采不再整体覆盖丢行；
                      坏行（空采/回执异常）总是被新行替换）
  adb_guard           关键 adb 命令超时按「设备死亡」处理（logcat -c 超时是
                      gfx 崩溃先行信号的验证），抛 DeviceDeath 而非裸崩
  find_anchor_banded  OCR 锚点双带校验（锚文本与 tap 目标都必须落在预期坐标
                      带内——防内容流同名文本劫持行定位）
  miss_as_receipt     无记录终态的确定性 miss 回执（目标端必发而冻结包必无
                      的请求 id 作为 tap 成功的证据）
"""
import json
import os
import subprocess
import time

import eval_lib as L


class DeviceDeath(RuntimeError):
    """adb 关键命令超时：设备疑似死亡（GL 抢占崩溃等）。保留旧产物后停止。"""


# ---------------------------------------------------------------- 产物原子替换


def promote(final_path, new_path):
    """new 合格后原子替换 final；返回是否替换。"""
    if os.path.exists(new_path):
        os.replace(new_path, final_path)
        return True
    return False


def discard(new_path):
    if os.path.exists(new_path):
        os.remove(new_path)


# ---------------------------------------------------------------- 截图健康检查


def screenshot_health(png, min_bytes=400_000, retries=4, retry_wait_s=4,
                      capture=None):
    """capture() 重试直到产出健康截图（>min_bytes）。返回 (png, ok)。

    字节数仅用于识别损坏或异常小的文件。不合格标记 screenshotOk=False。
    """
    ok = os.path.exists(png) and os.path.getsize(png) > min_bytes
    if ok:
        return png, True
    if capture is None:
        return png, False
    for _ in range(retries):
        time.sleep(retry_wait_s)
        capture(png)
        if os.path.exists(png) and os.path.getsize(png) > min_bytes:
            return png, True
    return png, False


# ---------------------------------------------------------------- summary 行级合并


def merge_summary(path, new_rows, valid=None):
    """按 state 合并：既有有效行保留，新行总是权威替换同 state 旧行。

    valid(row) 判定既有行是否保留（坏行：空采/回执异常 → False，被丢弃）；
    新行无条件写入（本次采集总是权威）。
    """
    if valid is None:
        valid = lambda r: isinstance(r, dict) and r.get('state') \
            and not r.get('receiptError')
    merged = {}
    if os.path.exists(path):
        try:
            for r in json.load(open(path)):
                if valid(r):
                    merged[r['state']] = r
        except Exception:
            pass  # 旧 summary 损坏：按空表开始，不中断
    for r in new_rows:
        if isinstance(r, dict) and r.get('state'):
            merged[r['state']] = r
    rows = list(merged.values())
    _atomic_dump(path, rows)
    return rows


def _atomic_dump(path, data):
    tmp = f'{path}.new'
    with open(tmp, 'w') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- 设备死亡检测


def adb_guard(adb_path, device, args, timeout=60):
    """关键 adb 命令守卫：超时 → DeviceDeath（上层保留旧产物并停止该端采集）。"""
    try:
        return subprocess.run([adb_path, '-s', device, *args],
                              capture_output=True, text=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired as exc:
        raise DeviceDeath(f'adb {args[:3]} 超时（设备疑似死亡，需重启后重跑）') from exc


# ---------------------------------------------------------------- 带校验锚点定位


def find_anchor_banded(elements, anchor, bands):
    """OCR 锚点双带校验定位 → (cx, cy) | None。

    双带校验（OCR 锚劫持坑）：候选必须落在预期坐标带内；带内多个候选取
    最上方（tab 行语义）。全部带外 → None（由调用方走坐标带兜底，绝不带外盲点）。
    """
    if not (isinstance(bands, list) and all(
            isinstance(b, (list, tuple)) and len(b) == 2 for b in bands)):
        raise TypeError('bands 必须为 [(ylo, yhi), ...] 列表')
    target = L.norm_text(anchor)
    cands = [e for e in elements if e[0] == target
             and any(lo <= e[2] <= hi for lo, hi in bands)]
    if not cands:
        return None
    cands.sort(key=lambda e: e[2])
    _, cx, cy, _, _ = cands[0]
    return cx, cy


# ---------------------------------------------------------------- 确定性 miss 回执


def miss_as_receipt(state_row, miss_ids, label):
    """无记录终态的 tap 回执：目标端必发而冻结包必无的请求 id。

    校验分两型：有记录的终态校验命中；无记录的终态以确定性 miss 作 tap 成功
    证据（miss id 在该状态回执中出现 = 交互确实触发了该请求路径）。
    """
    present = set(state_row.get('missIds') or [])
    hits = present & set(miss_ids)
    return {'label': label, 'ok': bool(hits),
            'receiptKind': 'deterministic-miss',
            'receiptIds': sorted(hits)[:8]}
