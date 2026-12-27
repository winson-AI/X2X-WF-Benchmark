#!/usr/bin/env python3
"""P2/P3 采集共享契约工具（纯本地、确定性，不产生任何"证据"）。

锁定 ui_scores.py / functional_rates.py / build_report_parity.py 的证据路径契约，
避免三类命名错误：
  - SAFE_CID : componentId 里 "/" ":" 中文 → "_"
  - variant  : 目录/文件名用【原始字符串】，保留 "×"（如 default×longText），不做 SAFE
  - SAFE_EVENT: event 名做 SAFE（"-" 保留，如 pull-down 不变）

纪律：本模块只计算路径与批次清单。所有 PNG/MP4/回执必须由【双端隔离宿主真实渲染】
产生；禁止页面截图裁剪、禁止旧全页图改标为独立组件图、禁止编造回执或分数。
"""
import hashlib
import json
import os
import re

C = os.environ.get("X2X_EVAL_ART") or os.getcwd()  # 证据产物根目录（由环境/运行目录注入，不硬编码具体轮次）
CAPS = os.path.join(C, "captures")
MOCKSET = os.path.join(C, "mock-set")
FD = os.path.join(C, "eval-run", "functional")
MD = os.path.join(C, "eval-run", "metrics")


def SAFE(s):
    """与 ui_scores.sid_safe / mock_factory.sid_safe 完全一致。"""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", s or "")


# ---- 组件双端独立图（决定 S_pixel / N/A→SCORED_STATIC_ONLY）----
def comp_dir(cid, variant):
    return os.path.join(CAPS, "components", SAFE(cid), variant)


def comp_pngs(cid, variant):
    d = comp_dir(cid, variant)
    return {"source": os.path.join(d, "source.png"),
            "target": os.path.join(d, "target.png")}


# ---- 事件前后四图（决定 SCORED / S_state / S_pixel_state）----
def event_dir(cid, event):
    return os.path.join(CAPS, "events", SAFE(cid), SAFE(event))


def event_pngs(cid, event):
    d = event_dir(cid, event)
    return {n: os.path.join(d, n + ".png")
            for n in ("before_a", "after_a", "before_b", "after_b")}


# ---- 动态视频（按组件，非 variant）----
def video_paths(cid):
    d = os.path.join(CAPS, "video", SAFE(cid))
    return {"source": os.path.join(d, "source.mp4"),
            "target": os.path.join(d, "target.mp4")}


# ---- 楼层（图 + 回填 floor-units.json 才会显示分数）----
def floor_paths(function_id):
    d = os.path.join(CAPS, "floors", function_id)
    return {"source": os.path.join(d, "source.png"),
            "target": os.path.join(d, "target.png")}


# ---- 回执 ----
def receipt_paths():
    d = os.path.join(C, "receipts")
    return {"dir": d,
            "injections": os.path.join(d, "injections.json"),
            "events": os.path.join(d, "events.json")}


def lj(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def dump(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, indent=1)


def load_manifest():
    return lj(os.path.join(MOCKSET, "manifest.json"))


def load_component_map():
    return lj(os.path.join(C, "component-map.json"))


def mapped_ids():
    cm = load_component_map()
    return {c["componentId"] for c in cm["correspondence"]
            if c.get("status") == "MAPPED"}


def all_bundle_paths():
    """全部 scenario bundles 的真实磁盘路径（<SAFE_CID>/<variant>.json）。"""
    m = load_manifest()
    out = []
    for u in m["units"]:
        cid = u["componentId"]
        for v in u["variants"]:
            out.append({
                "componentId": cid, "variant": v["variant"],
                "scenarioId": v["scenarioId"], "fromFrozen": v["fromFrozen"],
                "provenance": v["provenance"], "mockHash": v["mockHash"],
                "dynamicClass": u.get("dynamicClass", "static"),
                "bundle": os.path.join(MOCKSET, "bundles", SAFE(cid), v["variant"] + ".json"),
                **{"comp_" + k: val for k, val in comp_pngs(cid, v["variant"]).items()},
            })
    return out


def first_batch():
    """首批：MAPPED ∧ 有真实冻结 default 变体 的交集组件，取 default 场景。

    这些是双端都有对应组件、且有真实冻结数据的场景，最可能产出"非空·真实·同数据"
    的双端独立渲染证据。实际能否独立渲染由运行时隔离宿主决定（P0 Go/No-Go）。
    """
    m = load_manifest()
    mapped = mapped_ids()
    out = []
    for u in m["units"]:
        cid = u["componentId"]
        if cid not in mapped:
            continue
        for v in u["variants"]:
            if v["variant"] == "default" and v.get("fromFrozen"):
                paths = comp_pngs(cid, "default")
                bundle = os.path.join(MOCKSET, "bundles", SAFE(cid), "default.json")
                spec = lj(bundle).get("injectionSpec") or {}
                out.append({
                    "componentId": cid,
                    "variant": "default",
                    "scenarioId": v["scenarioId"],
                    "mockHash": v["mockHash"],
                    "provenance": v["provenance"],
                    "dynamicClass": u.get("dynamicClass", "static"),
                    "correspondence": u.get("correspondence"),
                    "sourceEvidence": u.get("sourceEvidence"),
                    "bundle": os.path.join(MOCKSET, "bundles", SAFE(cid), "default.json"),
                    "sourceHost": spec.get("sourceHost"),
                    "targetHost": spec.get("targetHost"),
                    "capture": paths,
                    "eventPngDirs": {
                        e["event"]: event_dir(cid, e["event"])
                        for e in u.get("eventResults", [])
                    },
                })
    return out


if __name__ == "__main__":
    batch = first_batch()
    outp = os.path.join(C, "p2-batch.json")
    dump(outp, {
        "version": 1, "round": os.environ.get("X2X_EVAL_ROUND", ""), "phase": "P2/P3",
        "selection": "MAPPED ∧ frozen-default (双端对齐且真实数据)",
        "denominatorLabel": "无人工输入·程序分析分母",
        "note": ("首批仅作为隔离宿主闭环验证批次；实际独立渲染结果由运行时证据决定，"
                 "不可独立渲染者留分母待验证，禁止页面裁剪替代。"),
        "count": len(batch), "batch": batch,
    })
    print(json.dumps({
        "wrote": outp, "firstBatchCount": len(batch),
        "allScenarioCount": len(all_bundle_paths()),
        "samplePaths": batch[0]["capture"] if batch else None,
    }, ensure_ascii=False))
