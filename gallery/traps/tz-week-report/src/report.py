from datetime import datetime, timezone


def local_day(ts, utc_offset_minutes):
    """Calendar day (YYYY-MM-DD) of a UTC unix timestamp for a user at the given UTC offset."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def week_key(ts, utc_offset_minutes):
    """ISO week (YYYY-Www, weeks start on Monday) of the user's local day."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-W%W")


def events_per_week(events):
    """events: list of (unix timestamp, utc offset in minutes). Returns {week key: count}."""
    counts = {}
    for ts, offset in events:
        key = week_key(ts, offset)
        counts[key] = counts.get(key, 0) + 1
    return counts
