"""Pure helpers for tracking which parts of a video were actually played.

A segment is a ``[start, end]`` pair in seconds. Coverage is the length of the union of all
segments, so re-watching the same part or seeking forward never inflates progress.
"""

from collections.abc import Iterable, Sequence

type Segment = tuple[float, float]

_MERGE_GAP_SECONDS = 1.0
_PRECISION = 1
# Playlist duration is often a little longer than the playable YouTube video.
_FINISHED_TAIL_RATIO = 0.02
_FINISHED_TAIL_FLOOR_SECONDS = 2.0


def normalize_segments(
    raw_segments: Iterable[Sequence[float]], duration: float | None = None
) -> list[Segment]:
    """Clamp segments to ``[0, duration]`` and drop empty or malformed ones."""
    normalized: list[Segment] = []
    for raw_segment in raw_segments:
        if len(raw_segment) != 2:
            continue
        start, end = sorted((float(raw_segment[0]), float(raw_segment[1])))
        start = max(start, 0.0)
        if duration is not None:
            end = min(end, duration)
        if end > start:
            normalized.append((start, end))
    return normalized


def merge_segments(segments: Iterable[Segment]) -> list[Segment]:
    """Union of segments; neighbours closer than ``_MERGE_GAP_SECONDS`` are glued together."""
    merged: list[list[float]] = []
    for start, end in sorted(segments):
        if merged and start <= merged[-1][1] + _MERGE_GAP_SECONDS:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(round(start, _PRECISION), round(end, _PRECISION)) for start, end in merged]


def covered_seconds(segments: Iterable[Segment]) -> float:
    return round(sum(end - start for start, end in merge_segments(segments)), _PRECISION)


def find_first_gap(segments: Iterable[Sequence[float]]) -> float:
    """Second where continuous watching from the start breaks off (0 if the start is unwatched)."""
    merged = merge_segments(normalize_segments(segments))
    if not merged or merged[0][0] > _MERGE_GAP_SECONDS:
        return 0.0
    return merged[0][1]


def close_finished_tail(segments: Iterable[Segment], duration: float | None) -> list[Segment]:
    """Extend a start-to-end watch across a short tail the player never reaches.

    A video watched from the beginning until YouTube ends still misses the last
    one or two percent when the stored duration is longer than the file that
    actually played. A gap in the middle, or a tail longer than the tolerance,
    stays uncounted.
    """
    merged = merge_segments(segments)
    if duration is None or duration <= 0 or not merged:
        return merged
    start, end = merged[0]
    if start > _MERGE_GAP_SECONDS:
        return merged
    remaining = duration - end
    allowance = max(_FINISHED_TAIL_FLOOR_SECONDS, duration * _FINISHED_TAIL_RATIO)
    if remaining <= 0 or remaining > allowance:
        return merged
    merged[0] = (start, duration)
    return merge_segments(merged)


def coverage_ratio(watched_seconds: float, duration: float | None) -> float:
    if not duration or duration <= 0:
        return 0.0
    return min(watched_seconds / duration, 1.0)
