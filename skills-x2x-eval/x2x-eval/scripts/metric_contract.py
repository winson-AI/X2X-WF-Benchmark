"""Portable metric semantics. Both packages ship this module without a runtime dependency."""
from fractions import Fraction
import operator
from numbers import Real

_COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
_DEFAULTS = dict(ssim=0.95, lpips=0.05, text=0.99, dom=0.99, layout=0.98,
                 style=0.98, interaction=0.97, keyPath=1.0, pixelmatch=0.1,
                 pixelmatchWarnRatio=0.005, pixelmatchFailRatio=0.008)


def number(value):
    """Compare finite decimal inputs and integer counts without report rounding."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError("expected finite metric number")
    try:
        return value if isinstance(value, Fraction) else Fraction(str(value))
    except (ValueError, OverflowError) as exc:
        raise ValueError("expected finite metric number") from exc


def component_delta(metric, points, viewport):
    """Recover exact native integers only when they round-trip to the reported ratio."""
    def px(ratio, span):
        scaled = number(ratio) * span
        integer = round(scaled)
        return Fraction(integer) if integer / span == ratio else scaled

    axes = (0, 1) if metric == "maxPositionDelta" else (2, 3)
    left, right = points
    return max(abs(px(left[i], viewport[i % 2]) - px(right[i], viewport[i % 2])) for i in axes)


def higher(op):
    if not isinstance(op, str) or op not in _COMPARE:
        raise ValueError("unknown metric operator")
    return op in (">", ">=")


def passes(value, operator, threshold):
    higher(operator)
    return _COMPARE[operator](number(value), number(threshold))


def gap(value, operator, threshold):
    """Magnitude only. For strict boundaries always test passes() separately."""
    delta = number(value) - number(threshold)
    return float(max(0, -delta if higher(operator) else delta))


def tighter(operator, threshold, old_operator, old_threshold):
    """True iff the new acceptance set is a subset of the original one."""
    if higher(operator) != higher(old_operator):
        return False
    if number(threshold) == number(old_threshold):
        return operator == old_operator or operator in ("<", ">")
    return passes(threshold, old_operator, old_threshold)


def worst(values, operator):
    return (min if higher(operator) else max)(values, key=number)


def thresholds(cfg):
    """Acceptance thresholds only. Report filters and score scales are independent."""
    supplied = cfg.get("thresholds", {})
    if not isinstance(supplied, dict):
        raise ValueError("thresholds must be an object")
    result = {**_DEFAULTS, **supplied}
    for key, alias in (("text", "textCharF1"), ("keyPath", "keyPathPass")):
        if alias in supplied:
            if key in supplied and number(supplied[key]) != number(supplied[alias]):
                raise ValueError(f"conflicting {key} and {alias} thresholds")
            result[key] = result.pop(alias)
    result["textCharF1"] = result["text"]
    for name in _DEFAULTS:
        if not name.startswith("pixelmatch"):
            validate_bound(canonical(name), operator_for(name), result[name])
    if result["keyPath"] == 0:
        raise ValueError("keyPath requires all states")
    if number(result["pixelmatch"]) < 0:
        raise ValueError("invalid PixelMatch distance")
    if not 0 <= number(result["pixelmatchWarnRatio"]) < number(result["pixelmatchFailRatio"]) <= 1:
        raise ValueError("invalid PixelMatch warning and failure thresholds")
    return result


def pixel_verdict(ratio, ssim, ssim_thr=0.95, warn_ratio=0.005, fail_ratio=0.008):
    if ratio is None or ssim is None:
        return None, None
    if not 0 <= number(ratio) <= 1 or not 0 <= number(warn_ratio) < number(fail_ratio) <= 1:
        raise ValueError("invalid PixelMatch ratio or band")
    checked_value("ssim", ssim)
    checked_value("ssim", ssim_thr)
    if ratio == 0:
        return "PASS", "P1"
    if passes(ratio, ">=", fail_ratio):
        return "FAIL", "P2"
    if passes(ratio, ">=", warn_ratio):
        return ("FAIL", "P3") if passes(ssim, "<", ssim_thr) else ("WARN", "P4")
    return "PASS", "P5"


def _metric(dimension, unit, algorithm, operator, limits, scope, evidence, role="diagnostic"):
    return dict(dimension=dimension, unit=unit, algorithm=algorithm, operator=operator,
                direction="higher" if higher(operator) else "lower", range=limits,
                scope=scope, evidence=evidence, role=role)


# An algorithm change needs a different identity, even if the output unit is unchanged.
# One measurement per selector. Only raw samples with the same basis are comparable.
COUNT_RATIOS = frozenset(("pixelmatch.ratio", "changedPixelRatio", "pixelAgreementRatio", "boundsMatchRatio"))
_RATIO = (0, 1)
_ERROR = (0, None)
_ROI = "frame/region"
METRICS = {
    "changedPixelRatio": _metric("UI", "ratio", "rgba-max-above-cutoff/checked", "<=", _RATIO, _ROI, "screenshot", "goal"),
    "pixelAgreementRatio": _metric("UI", "ratio", "rgba-within-cutoff/checked", ">=", _RATIO, _ROI, "screenshot", "goal"),
    "maxDelta": _metric("UI", "channel", "max-abs-rgba", "<=", (0, 255), _ROI, "screenshot", "goal"),
    "maxPositionDelta": _metric("DOM", "px", "max-abs-xy", "<=", _ERROR, "component", "dom", "goal"),
    "maxSizeDelta": _metric("DOM", "px", "max-abs-wh", "<=", _ERROR, "component", "dom", "goal"),
    "checkpointDeltaMs": _metric("Path", "ms", "abs-trigger-to-checkpoint-difference", "<=", _ERROR,
                                 "step", "captureReceipt", "goal"),
    "pixelmatch.ratio": _metric("UI", "ratio", "oklab-hyab-aa/checked+ssim", "<", _RATIO,
                                "state", "screenshot", "joint"),
    "ssim": _metric("UI", "index", "ssim-gaussian-13-sigma1.5", ">", (-1, 1), "state", "screenshot"),
    "lpips": _metric("UI", "distance", "lpips-alex", "<", _ERROR, "state", "screenshot"),
    "psnr": _metric("UI", "dB", "rgb-peak255-psnr", ">=", _ERROR, "state", "screenshot"),
    "mse": _metric("UI", "channel²", "mean-rgb-squared-error", "<=", _ERROR, "state", "screenshot"),
    "boundsMatchRatio": _metric("DOM", "ratio", "same-role-greedy-iou>=0.3/source", ">=", _RATIO, "state", "dom"),
    "matchedIoUMean": _metric("DOM", "ratio", "iou-mean-over-matches", ">=", _RATIO, "state", "dom"),
    "textDomF1": _metric("DOM", "ratio", "dom-text-f1-by-mode", ">=", _RATIO, "state", "dom"),
    "stepEffect": _metric("Path", "binary", "source-visible-effect-reproduced", ">=", _RATIO, "step", "video"),
    "motionDeltaMs": _metric("Path", "ms", "abs-moving-frames-duration-difference", "<=", _ERROR, "step", "video"),
    "dom": _metric("DOM", "ratio", "ocr-element-f1", ">=", _RATIO, "state", "ocr"),
    "textCharF1": _metric("DOM", "ratio", "ocr-bigram-f1", ">=", _RATIO, "state", "ocr"),
    "layout": _metric("DOM", "ratio", "ocr-strict-layout", ">=", _RATIO, "state", "ocr"),
    "style": _metric("UI", "ratio", "ocr-style-parity", ">=", _RATIO, "state", "ocr"),
    "interaction": _metric("Path", "ratio", "interaction-outcome-and-request-parity", ">=", _RATIO, "state", "functional"),
    "keyPath": _metric("Path", "ratio", "key-path-pass", ">=", _RATIO, "state", "functional"),
}


def canonical(name):
    if not isinstance(name, str):
        raise ValueError("expected metric name")
    name = {"text": "textCharF1", "keyPathPass": "keyPath"}.get(name, name)
    if name not in METRICS:
        raise ValueError("unknown metric: " + str(name))
    return name


def operator_for(name):
    return METRICS[canonical(name)]["operator"]


def checked_value(name, value):
    low, high = METRICS[canonical(name)]["range"]
    measured = number(value)
    if measured < low or (high is not None and measured > high):
        raise ValueError("out of range: " + name)
    return value


def validate_bound(name, operator, threshold):
    """Check the direction and reject an empty acceptance set, including strict endpoints."""
    name = canonical(name)
    checked_value(name, threshold)
    low, high = METRICS[name]["range"]
    if higher(operator) != higher(operator_for(name)):
        raise ValueError("wrong metric direction: " + name)
    if (operator == "<" and threshold == low) or (operator == ">" and threshold == high):
        raise ValueError("unreachable threshold: " + name)
