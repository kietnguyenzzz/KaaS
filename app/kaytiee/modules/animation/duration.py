"""Duration planning, language-specific narration pacing, and drift-free timeline allocation.

Ensures requested video duration (`target_duration_seconds`) flows end-to-end:
UI/API -> Storyboard prompt & scene count -> Narration word budget -> Timeline allocation
-> Audio sync -> Final ffprobe duration validation & transparent mismatch reporting.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

DURATION_PRESETS_SECONDS: tuple[int, ...] = (15, 30, 45, 60, 90, 180, 300, 480, 600)
MIN_TARGET_DURATION = 10.0
MAX_TARGET_DURATION = 600.0
DEFAULT_SCENE_MIN = 2.0
DEFAULT_SCENE_MAX = 15.0  # Safe upper bound matching external AI clip limits (e.g. Omni 15s)

# Configurable words-per-second speaking rates by language and speaking speed.
_WORDS_PER_SECOND: dict[str, dict[str, float]] = {
    "vi": {"slow": 2.1, "normal": 2.6, "brisk": 3.1},
    "en": {"slow": 2.0, "normal": 2.4, "brisk": 2.9},
}


@dataclass(frozen=True)
class DurationPlan:
    target_duration_seconds: float
    format_category: Literal["short_form", "long_form"]
    recommended_scenes: int
    min_scenes: int
    max_scenes: int
    avg_scene_seconds: float
    target_words: int
    min_words: int
    max_words: int
    words_per_second: float
    tolerance_seconds: float
    provider_clip_limit_seconds: float


def compute_duration_tolerance(target_duration_seconds: float) -> float:
    """Short-form (<= 90s): +/- 2.0s; Long-form (> 90s): max(3.0s, 5% of target)."""
    if target_duration_seconds <= 90.0:
        return 2.0
    return round(max(3.0, target_duration_seconds * 0.05), 2)


def plan_duration(
    target_duration_seconds: float,
    *,
    language: str = "vi",
    speaking_rate: str = "normal",
    provider_clip_limit_seconds: float = 10.0,
) -> DurationPlan:
    """Compute realistic scene count, narration word budget, and tolerance for a target duration."""
    clamped = max(MIN_TARGET_DURATION, min(MAX_TARGET_DURATION, float(target_duration_seconds)))
    lang = "en" if str(language).lower().startswith("en") else "vi"
    rate = speaking_rate if speaking_rate in {"slow", "normal", "brisk"} else "normal"
    wps = _WORDS_PER_SECOND[lang][rate]
    clip_limit = max(4.0, min(DEFAULT_SCENE_MAX, float(provider_clip_limit_seconds)))

    if clamped <= 20.0:
        ideal_shot = 4.0
    elif clamped <= 60.0:
        ideal_shot = 5.5
    elif clamped <= 120.0:
        ideal_shot = 7.0
    else:
        ideal_shot = min(clip_limit, 10.0)

    # Guarantee enough scenes so no single scene has to exceed provider_clip_limit_seconds.
    min_required_by_clip = max(2, int((clamped + clip_limit - 0.01) // clip_limit))
    recommended = max(min_required_by_clip, round(clamped / ideal_shot))
    recommended = max(2, min(60, recommended))
    min_scenes = max(min_required_by_clip, max(2, recommended - max(1, recommended // 5)))
    max_scenes = min(60, max(recommended + 2, round(recommended * 1.25)))

    # Account for ~12% natural pauses / transitions / visual breathing moments.
    effective_speech_seconds = clamped * 0.88
    target_words = max(12, round(effective_speech_seconds * wps))
    min_words = max(10, round(target_words * 0.85))
    max_words = round(target_words * 1.15)

    return DurationPlan(
        target_duration_seconds=round(clamped, 2),
        format_category="short_form" if clamped <= 90.0 else "long_form",
        recommended_scenes=recommended,
        min_scenes=min_scenes,
        max_scenes=max_scenes,
        avg_scene_seconds=round(clamped / recommended, 2),
        target_words=target_words,
        min_words=min_words,
        max_words=max_words,
        words_per_second=wps,
        tolerance_seconds=compute_duration_tolerance(clamped),
        provider_clip_limit_seconds=clip_limit,
    )


def allocate_scene_durations(
    raw_durations: list[float],
    target_total_seconds: float,
    *,
    min_scene: float = 1.5,
    max_scene: float = DEFAULT_SCENE_MAX,
) -> list[float]:
    """Allocate scene durations so their sum matches `target_total_seconds` without clamping drift.

    Uses iterative water-filling projection onto `[min_scene, max_scene]` while preserving the
    exact proportional weights of unpinned scenes and matching the exact target total whenever
    feasible within `[n * min_scene, n * max_scene]`.
    """
    n = len(raw_durations)
    if n == 0:
        return []
    weights = [max(0.1, float(d)) for d in raw_durations]
    lower_bound = n * min_scene
    upper_bound = n * max_scene
    goal = max(lower_bound, min(upper_bound, float(target_total_seconds)))

    allocated: list[float | None] = [None] * n
    free_indices = list(range(n))
    remaining = goal

    for _ in range(n + 2):
        if not free_indices:
            break
        free_weight = sum(weights[i] for i in free_indices)
        if free_weight <= 0:
            free_weight = float(len(free_indices))
        pinned_any = False
        next_free: list[int] = []
        for i in free_indices:
            share = remaining * (weights[i] / free_weight)
            if share < min_scene:
                allocated[i] = min_scene
                remaining -= min_scene
                pinned_any = True
            elif share > max_scene:
                allocated[i] = max_scene
                remaining -= max_scene
                pinned_any = True
            else:
                next_free.append(i)
        if not pinned_any:
            for i in next_free:
                allocated[i] = remaining * (weights[i] / free_weight)
            break
        free_indices = next_free

    rounded = [round(v if v is not None else min_scene, 2) for v in allocated]
    # Absorb tiny rounding residual (+/- 0.01s * n) on the longest unpinned scene.
    residual = round(goal - sum(rounded), 2)
    if abs(residual) >= 0.01:
        for idx in sorted(range(n), key=lambda k: rounded[k], reverse=True):
            candidate = round(rounded[idx] + residual, 2)
            if min_scene <= candidate <= max_scene:
                rounded[idx] = candidate
                break
    return rounded


def evaluate_duration_accuracy(
    *,
    actual_duration_seconds: float,
    target_duration_seconds: float | None,
) -> dict[str, object]:
    """Return truthful comparison between actual rendered duration and user's requested target."""
    actual = round(float(actual_duration_seconds), 2)
    if target_duration_seconds is None or target_duration_seconds <= 0:
        return {
            "target_duration_seconds": None,
            "actual_duration_seconds": actual,
            "duration_delta_seconds": None,
            "tolerance_seconds": None,
            "within_tolerance": None,
        }
    target = round(float(target_duration_seconds), 2)
    delta = round(actual - target, 2)
    tol = compute_duration_tolerance(target)
    return {
        "target_duration_seconds": target,
        "actual_duration_seconds": actual,
        "duration_delta_seconds": delta,
        "tolerance_seconds": tol,
        "within_tolerance": abs(delta) <= tol,
    }
