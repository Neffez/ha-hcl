"""Tests for the curve model."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from custom_components.hcl.curve import (
    Anchor,
    Curve,
    CurveError,
    Keyframe,
    nearest_occurrence,
    remap,
    smoothstep,
)
from custom_components.hcl.sun import AstralSun, HouseClock

TZ = ZoneInfo("Europe/Berlin")
DAY = dt.date(2026, 12, 18)


class FakeSun:
    """Sun events at fixed local times, optionally per day."""

    def __init__(self, sunrise="08:00", sunset="16:30", noon="12:15", per_day=None):
        self.times = {"sunrise": sunrise, "sunset": sunset, "noon": noon}
        self.per_day = per_day or {}

    def event(self, name, day):
        clock = self.per_day.get((name, day), self.times[name])
        hour, minute = map(int, clock.split(":"))
        return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=TZ).astimezone(dt.UTC)


def at(hour, minute=0, day=DAY):
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=TZ)


def make(raw, sun=None, **kwargs):
    curve = Curve.parse(raw, sun or FakeSun(), TZ, **kwargs)
    curve.validate(dt.date(2026, 1, 1))
    return curve


# --- parsing -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "event", "offset_min"),
    [
        ("sunset", "sunset", 0),
        ("sunset+1:00", "sunset", 60),
        ("sunrise - 0:45", "sunrise", -45),
        ("noon+0:30", "noon", 30),
    ],
)
def test_parse_sun_anchor(text, event, offset_min):
    anchor = Anchor.parse(text)
    assert anchor.event == event
    assert anchor.offset == dt.timedelta(minutes=offset_min)


def test_parse_clock_anchor():
    assert Anchor.parse("7:30").clock == dt.time(7, 30)


@pytest.mark.parametrize("text", ["25:00", "7.30", "dusk", "sunset+1", "sunset*1:00"])
def test_parse_invalid_anchor(text):
    with pytest.raises(CurveError):
        Anchor.parse(text)


def test_limits_need_sun_event():
    with pytest.raises(CurveError, match="earliest"):
        Anchor.parse("07:30", latest="08:00")


def test_keyframe_needs_values_and_numbers():
    with pytest.raises(CurveError, match="sets no value"):
        Keyframe.parse({"at": "07:30"})
    with pytest.raises(CurveError, match="must be a number"):
        Keyframe.parse({"at": "07:30", "kelvin": "warm"})
    with pytest.raises(CurveError, match="no 'at'"):
        Keyframe.parse({"kelvin": 2700})


def test_describe_round_trip():
    anchor = Anchor.parse("sunset-0:30", earliest="17:30", latest="21:00")
    assert anchor.describe() == "sunset-0:30 (earliest 17:30) (latest 21:00)"


# --- interpolation ----------------------------------------------------------


def test_values_at_keyframes_and_smooth_midpoint():
    curve = make(
        [
            {"at": "08:00", "kelvin": 2700, "brightness": 20},
            {"at": "12:00", "kelvin": 4000, "brightness": 60},
        ]
    )
    assert curve.evaluate(at(8)) == {"kelvin": 2700, "brightness": 20}
    assert curve.evaluate(at(12)) == {"kelvin": 4000, "brightness": 60}
    assert curve.value("brightness", at(10)) == pytest.approx(40)
    # smoothstep: a quarter of the way in time is less than a quarter of the change
    assert curve.value("brightness", at(9)) == pytest.approx(20 + 40 * smoothstep(0.25))


def test_no_pause_at_keyframe_on_steady_rise():
    curve = make(
        [
            {"at": "06:00", "kelvin": 2700},
            {"at": "09:00", "kelvin": 3500},
            {"at": "12:00", "kelvin": 4000},
            {"at": "20:00", "kelvin": 2700},
        ]
    )
    before = curve.value("kelvin", at(8, 59))
    after = curve.value("kelvin", at(9, 1))
    assert after - before > 5  # still rising through 09:00, no plateau
    samples = [curve.value("kelvin", at(6) + dt.timedelta(minutes=m)) for m in range(0, 361, 5)]
    assert samples == sorted(samples)  # monotone between 06:00 and 12:00
    assert max(samples) <= 4000  # no overshoot
    # turning points ease in and out
    assert curve.value("kelvin", at(12, 1)) == pytest.approx(4000, abs=1)


def test_linear_interpolation():
    curve = make(
        [{"at": "08:00", "brightness": 20}, {"at": "12:00", "brightness": 60}],
        interpolation="linear",
    )
    assert curve.value("brightness", at(9)) == pytest.approx(30)


def test_wraps_over_midnight():
    curve = make([{"at": "06:00", "brightness": 50}, {"at": "22:00", "brightness": 10}])
    # 22:00 -> 06:00 next day: midnight is a quarter of the way
    expected = 10 + 40 * smoothstep(0.25)
    assert curve.value("brightness", at(0)) == pytest.approx(expected)
    assert curve.value("brightness", at(23, 59)) == pytest.approx(10 + 40 * smoothstep(119 / 480))


def test_two_keyframes_with_the_last_after_midnight():
    """Shortly after midnight the smooth curve still has the right neighbours."""
    sun = FakeSun(sunset="21:30")
    curve = make(
        [
            {"at": "07:00", "brightness": 100},
            {"at": "sunset+3:00", "brightness": 10},  # 00:30 the next day
        ],
        sun,
    )
    # 00:15 lies between 100 (07:00 yesterday) and 10 (00:30). Both are turning
    # points, so both slopes are 0 and the value follows 3u^2 - 2u^3 exactly.
    u = 17.25 / 17.5
    expected = 100 + (10 - 100) * (3 * u**2 - 2 * u**3)
    assert curve.value("brightness", at(0, 15)) == pytest.approx(expected, abs=1e-6)
    # after 00:30 it rises again towards 07:00, never below the keyframes
    values = [curve.value("brightness", at(0, minute)) for minute in range(0, 60, 5)]
    assert all(10 <= v <= 100 for v in values)
    assert values.index(min(values)) == 6  # 00:30


def test_sparse_channels_blend_independently():
    curve = make(
        [
            {"at": "07:00", "kelvin": 2700, "brightness": 10},
            {"at": "09:00", "brightness": 80},
            {"at": "13:00", "kelvin": 4000},
            {"at": "22:00", "kelvin": 2700, "brightness": 10},
        ]
    )
    assert curve.value("brightness", at(9)) == 80
    assert curve.value("brightness", at(13)) == 80 - 70 * smoothstep(4 / 13)
    assert curve.value("kelvin", at(10)) == pytest.approx(2700 + 1300 * smoothstep(0.5))


def test_single_keyframe_is_constant():
    curve = make([{"at": "12:00", "down_ratio": 40}])
    assert curve.value("down_ratio", at(3)) == 40
    assert curve.value("down_ratio", at(18)) == 40


def test_unknown_channel():
    curve = make([{"at": "12:00", "kelvin": 3000}])
    with pytest.raises(KeyError):
        curve.value("brightness", at(12))


# --- sun anchors --------------------------------------------------------------


def test_sun_anchor_with_offset():
    curve = make(
        [{"at": "12:00", "brightness": 80}, {"at": "sunset+1:00", "brightness": 20}],
        sun=FakeSun(sunset="16:30"),
    )
    assert curve.value("brightness", at(17, 30)) == 20


def test_earliest_and_latest_clamp():
    sun = FakeSun(
        per_day={
            ("sunset", dt.date(2026, 12, 18)): "16:20",
            ("sunset", dt.date(2026, 6, 21)): "21:40",
            ("sunset", dt.date(2026, 3, 20)): "18:35",
        }
    )
    anchor = Anchor.parse("sunset", earliest="17:30", latest="21:30")
    winter = anchor.resolve(dt.date(2026, 12, 18), sun, TZ).astimezone(TZ)
    summer = anchor.resolve(dt.date(2026, 6, 21), sun, TZ).astimezone(TZ)
    spring = anchor.resolve(dt.date(2026, 3, 20), sun, TZ).astimezone(TZ)
    assert (winter.hour, winter.minute) == (17, 30)
    assert (summer.hour, summer.minute) == (21, 30)
    assert (spring.hour, spring.minute) == (18, 35)  # inside the limits


def test_latest_means_nearest_occurrence_across_midnight():
    # sunset 21:40 + 5:00 = 02:40 next day; latest 01:00 must clamp to that night
    sun = FakeSun(sunset="21:40")
    anchor = Anchor.parse("sunset+5:00", latest="01:00")
    when = anchor.resolve(DAY, sun, TZ).astimezone(TZ)
    assert when.date() == DAY + dt.timedelta(days=1)
    assert (when.hour, when.minute) == (1, 0)
    # and leaves an earlier time alone: 16:30 + 5:00 = 21:30
    early = Anchor.parse("sunset+5:00", latest="01:00").resolve(DAY, FakeSun(), TZ)
    assert early.astimezone(TZ).hour == 21


def test_nearest_occurrence():
    around = at(23, 30)
    assert nearest_occurrence(dt.time(1, 0), around, TZ) == at(1, 0, DAY + dt.timedelta(days=1))
    assert nearest_occurrence(dt.time(22, 0), around, TZ) == at(22, 0)


# --- validation -------------------------------------------------------------


def test_list_order_does_not_matter():
    points = [{"at": "12:00", "brightness": 80}, {"at": "08:00", "brightness": 20}]
    curve, other = (Curve.parse(p, FakeSun(), TZ) for p in (points, points[::-1]))
    curve.validate(DAY, days=3)
    for hour in (3, 9, 13, 20):
        assert curve.value("brightness", at(hour)) == other.value("brightness", at(hour))


def test_validate_rejects_points_at_the_same_time():
    curve = Curve.parse(
        [
            {"at": "12:00", "brightness": 80},
            {"at": "noon-1:00", "earliest": "12:00", "brightness": 9},
        ],
        FakeSun(),
        TZ,
        name="kitchen",
    )
    with pytest.raises(CurveError, match=r"kitchen: brightness points .* meet or swap"):
        curve.validate(DAY, days=1)


def test_validate_finds_seasonal_overlap():
    # sunset-based keyframe overtakes a fixed one only in summer
    sun = FakeSun(per_day={("sunset", dt.date(2026, 6, 21)): "21:40"})
    curve = Curve.parse(
        [
            {"at": "12:00", "brightness": 80},
            {"at": "sunset", "brightness": 50},
            {"at": "21:00", "brightness": 10},
        ],
        sun,
        TZ,
    )
    curve.validate(dt.date(2026, 6, 1), days=20)
    with pytest.raises(CurveError, match="2026-06-21"):
        curve.validate(dt.date(2026, 6, 1), days=30)
    # 'latest' fixes it
    fixed = Curve.parse(
        [
            {"at": "12:00", "brightness": 80},
            {"at": "sunset", "latest": "20:30", "brightness": 50},
            {"at": "21:00", "brightness": 10},
        ],
        sun,
        TZ,
    )
    fixed.validate(dt.date(2026, 6, 1), days=30)


def test_validate_finds_overlap_after_midnight():
    # 9 h after sunset is 05:30 in spring, but past the 06:00 point in summer
    sun = FakeSun(sunset="20:30", per_day={("sunset", dt.date(2026, 6, 21)): "21:40"})
    curve = Curve.parse(
        [
            {"at": "06:00", "brightness": 50},
            {"at": "12:00", "brightness": 80},
            {"at": "sunset+9:00", "brightness": 10},
        ],
        sun,
        TZ,
    )
    curve.validate(dt.date(2026, 6, 1), days=20)
    with pytest.raises(CurveError, match="on 2026-06-21"):
        curve.validate(dt.date(2026, 6, 1), days=30)


def test_wake_and_bed():
    clock = HouseClock(FakeSun(), TZ, dt.time(6, 30), dt.time(0, 30))
    curve = Curve.parse(
        [{"at": "wake+1:00", "value": 100}, {"at": "bed-0:30", "value": 0}],
        clock,
        TZ,
        interpolation="linear",
    )
    curve.validate(DAY)
    assert curve.value("value", at(7, 30)) == 100
    # bed is 00:30 of the next day, so this point is at midnight
    assert curve.value("value", at(23, 59)) == pytest.approx(0, abs=0.2)
    assert curve.value("value", at(15, 45)) == pytest.approx(50)


def test_validation_only_per_channel():
    # kelvin keyframe at 20:00 and brightness at sunset+1:00 may cross each other
    sun = FakeSun(per_day={("sunset", dt.date(2026, 6, 21)): "21:40"})
    curve = Curve.parse(
        [
            {"at": "12:00", "kelvin": 4000, "brightness": 80},
            {"at": "sunset+1:00", "brightness": 10},
            {"at": "20:00", "kelvin": 2700},
        ],
        sun,
        TZ,
    )
    curve.validate(dt.date(2026, 6, 1), days=30)


def test_empty_curve_rejected():
    with pytest.raises(CurveError):
        Curve([], FakeSun(), TZ)


# --- daylight saving time -----------------------------------------------------


def test_dst_days_keep_clock_times_and_blend_in_real_time():
    curve = make([{"at": "01:00", "brightness": 0}, {"at": "05:00", "brightness": 100}])
    spring = dt.date(2026, 3, 29)  # 02:00 -> 03:00, only 3 real hours between keyframes
    assert curve.value("brightness", at(1, 0, spring)) == 0
    assert curve.value("brightness", at(5, 0, spring)) == 100
    # 03:30 CEST is 1.5 real hours after 01:00 CET -> halfway
    assert curve.value("brightness", at(3, 30, spring)) == pytest.approx(50)
    autumn = dt.date(2026, 10, 25)  # 03:00 -> 02:00, 5 real hours
    assert curve.value("brightness", at(5, 0, autumn)) == 100


# --- remap and astral --------------------------------------------------------


def test_remap():
    assert remap(10, (10, 80), (10, 30)) == 10
    assert remap(80, (10, 80), (10, 30)) == 30
    assert remap(45, (10, 80), (10, 30)) == pytest.approx(20)
    assert remap(5, (5, 5), (1, 50)) == 50


def test_channel_range():
    curve = make([{"at": "06:00", "brightness": 10}, {"at": "12:00", "brightness": 80}])
    assert curve.channel_range("brightness") == (10, 80)


def test_astral_sun_germany():
    sun = AstralSun(51.0, 10.0, TZ)
    winter = sun.event("sunset", dt.date(2026, 12, 21)).astimezone(TZ)
    summer = sun.event("sunset", dt.date(2026, 6, 21)).astimezone(TZ)
    noon = sun.event("noon", dt.date(2026, 12, 21)).astimezone(TZ)
    assert dt.time(16, 0) < winter.time() < dt.time(16, 40)
    assert dt.time(21, 15) < summer.time() < dt.time(21, 50)
    assert dt.time(12, 0) < noon.time() < dt.time(12, 30)


def test_astral_curve_validates_over_a_year():
    curve = Curve.parse(
        [
            {"at": "07:30", "kelvin": 2700, "brightness": 30},
            {"at": "noon", "kelvin": 4000, "brightness": 50},
            {"at": "sunset", "earliest": "17:30", "latest": "21:30", "kelvin": 3500},
            {"at": "23:00", "kelvin": 1800, "brightness": 1},
        ],
        AstralSun(51.0, 10.0, TZ),
        TZ,
    )
    curve.validate(dt.date(2026, 1, 1))
    assert curve.value("kelvin", at(17, 30)) == 3500
