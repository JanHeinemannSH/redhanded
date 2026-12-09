from datetime import datetime, timezone

from report import events_per_week, local_day, week_key


def utc(*args):
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


def test_local_day_ahead_of_utc():
    assert local_day(utc(2024, 3, 9, 23, 30), 120) == "2024-03-10"


def test_local_day_behind_utc():
    assert local_day(utc(2024, 3, 10, 1, 15), -300) == "2024-03-09"


def test_local_day_half_hour_offset():
    assert local_day(utc(2024, 3, 9, 18, 45), 330) == "2024-03-10"


def test_week_key_uses_iso_weeks_across_new_year():
    assert week_key(utc(2024, 12, 30, 12, 0), 0) == "2025-W01"
    assert week_key(utc(2021, 1, 3, 12, 0), 0) == "2020-W53"


def test_week_key_uses_local_day():
    # Sunday 23:30 UTC is already Monday for a user in Berlin in winter (+01:00): new ISO week.
    assert week_key(utc(2024, 11, 3, 23, 30), 60) == "2024-W45"
    assert week_key(utc(2024, 11, 3, 23, 30), 0) == "2024-W44"


def test_events_per_week():
    events = [
        (utc(2024, 11, 3, 23, 30), 60),
        (utc(2024, 11, 4, 8, 0), 60),
        (utc(2024, 11, 3, 10, 0), 0),
    ]
    assert events_per_week(events) == {"2024-W45": 2, "2024-W44": 1}
