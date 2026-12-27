from datetime import UTC, date, datetime

import pytest

from app.services.daily_plan import debt_balance, estimate_finish_date, get_local_day_bounds
from app.services.lesson_titles import make_short_title
from app.services.watch_segments import (
    close_finished_tail,
    coverage_ratio,
    covered_seconds,
    find_first_gap,
    merge_segments,
    normalize_segments,
)
from app.templating import plural_uk


class TestWatchSegments:
    def test_overlapping_segments_are_counted_once(self) -> None:
        assert covered_seconds([(0, 100), (50, 150), (140, 200)]) == 200

    def test_rewatching_does_not_inflate_coverage(self) -> None:
        assert covered_seconds([(0, 60)] * 10) == 60

    def test_small_gaps_are_glued(self) -> None:
        assert merge_segments([(0, 10), (10.5, 20)]) == [(0, 20)]

    def test_big_gaps_are_kept(self) -> None:
        assert merge_segments([(30, 40), (0, 10)]) == [(0, 10), (30, 40)]

    def test_normalize_clamps_and_drops_invalid(self) -> None:
        assert normalize_segments([(-5, 10), (590, 700), (20, 20), (1,)], duration=600) == [
            (0, 10),
            (590, 600),
        ]

    @pytest.mark.parametrize(
        ("segments", "expected"),
        [([], 0), ([[0, 30], [500, 600]], 30), ([[100, 200]], 0), ([[0.5, 40], [40.4, 90]], 90)],
    )
    def test_first_gap(self, segments: list[list[float]], expected: float) -> None:
        assert find_first_gap(segments) == expected

    @pytest.mark.parametrize(
        ("watched", "duration", "expected"),
        [(570, 600, 0.95), (700, 600, 1.0), (10, None, 0.0), (10, 0, 0.0)],
    )
    def test_coverage_ratio(self, watched: float, duration: float | None, expected: float) -> None:
        assert coverage_ratio(watched, duration) == pytest.approx(expected)

    def test_finished_video_absorbs_a_short_catalog_tail(self) -> None:
        # 15:31 catalog duration, player stopped 9 seconds earlier.
        assert close_finished_tail([(0, 922)], 931) == [(0, 931)]

    def test_a_middle_gap_is_not_filled_in(self) -> None:
        assert close_finished_tail([(0, 400), (800, 922)], 931) == [(0, 400), (800, 922)]

    def test_seeking_to_the_end_does_not_count_as_finishing(self) -> None:
        assert close_finished_tail([(900, 922)], 931) == [(900, 922)]

    def test_a_long_unwatched_tail_stays_unwatched(self) -> None:
        assert close_finished_tail([(0, 500)], 600) == [(0, 500)]


class TestDailyPlanHelpers:
    def test_local_day_bounds_respect_timezone(self) -> None:
        now = datetime(2026, 12, 18, 20, 0, tzinfo=UTC)  # 03:00 next day in Bangkok
        local_date, start, end = get_local_day_bounds("Asia/Bangkok", now)
        assert local_date == date(2026, 12, 19)
        assert start.astimezone(UTC) == datetime(2026, 12, 18, 17, 0, tzinfo=UTC)
        assert (end - start).total_seconds() == 24 * 3600

    def test_a_day_without_lessons_adds_the_daily_quota(self) -> None:
        today = date(2026, 12, 20)
        completed = {date(2026, 12, 18): 3}
        assert debt_balance(completed, start=date(2026, 12, 18), today=today, quota=3) == 3

    def test_today_does_not_add_debt_before_the_day_ends(self) -> None:
        today = date(2026, 12, 20)
        assert debt_balance({}, start=today, today=today, quota=3) == 0

    def test_extra_lessons_pay_the_debt_down(self) -> None:
        completed = {
            date(2026, 12, 18): 3,
            date(2026, 12, 20): 5,
        }
        balance = debt_balance(
            completed, start=date(2026, 12, 18), today=date(2026, 12, 20), quota=3
        )
        assert balance == 1

    def test_debt_does_not_go_below_zero(self) -> None:
        completed = {date(2026, 12, 18): 8}
        balance = debt_balance(
            completed, start=date(2026, 12, 18), today=date(2026, 12, 19), quota=3
        )
        assert balance == 0

    def test_a_partial_day_does_not_add_debt(self) -> None:
        completed = {date(2026, 12, 18): 1}
        balance = debt_balance(
            completed, start=date(2026, 12, 18), today=date(2026, 12, 19), quota=3
        )
        assert balance == 0

    def test_estimate_finish(self) -> None:
        today = date(2026, 12, 18)
        assert estimate_finish_date(0, 3, 3, today) is None
        assert estimate_finish_date(2, 3, 3, today) == today
        assert estimate_finish_date(10, 3, 3, today) == date(2026, 12, 21)


class TestLessonTitles:
    @pytest.mark.parametrize(
        ("title", "expected"),
        [
            (
                "КОНТРОЛЬНАЯ 131 АНГЛИЙСКИЙ ЯЗЫК ДО АВТОМАТИЗМА УРОК 124 3 Уроки английского языка",
                "Контрольная 131 · урок 124.3",
            ),
            (
                "АНГЛИЙСКИЙ ЯЗЫК С НУЛЯ ДО АВТОМАТИЗМА - УРОК 1 УРОКИ АНГЛИЙСКОГО ЯЗЫКА. "
                "АНГЛИЙСКИЙ ДЛЯ НАЧИНАЮЩИХ",
                "Урок 1",
            ),
            (
                "АНГЛИЙСКИЙ ЯЗЫК ДО АВТОМАТИЗМА УРОК 97 "
                "Время Past Simple was were в английском языке",
                "Урок 97 Время Past Simple was were в английском языке",
            ),
        ],
    )
    def test_short_title(self, title: str, expected: str) -> None:
        assert make_short_title(title) == expected


@pytest.mark.parametrize(
    ("count", "expected"),
    [(1, "урок"), (2, "уроки"), (5, "уроків"), (11, "уроків"), (21, "урок"), (24, "уроки")],
)
def test_plural_uk(count: int, expected: str) -> None:
    assert plural_uk(count, ("урок", "уроки", "уроків")) == expected
