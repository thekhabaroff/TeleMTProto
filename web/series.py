"""Minute buckets retain the observations needed for local-calendar reports."""
import datetime as dt
import time
from zoneinfo import ZoneInfo

from database import db


def record_sample(conn, delta_bytes, online_ips, now):
    """Call in the same transaction that advances the cumulative key counters."""
    if delta_bytes is None and online_ips is None:
        return
    minute = int(now) // 60
    conn.execute("""
        INSERT INTO report_minutes(minute, traffic, online) VALUES (?,?,?)
        ON CONFLICT(minute) DO UPDATE SET
          traffic=CASE WHEN excluded.traffic IS NULL THEN traffic
                       ELSE COALESCE(traffic,0)+excluded.traffic END,
          online=CASE WHEN excluded.online IS NULL THEN online
                      ELSE MAX(COALESCE(online,0),excluded.online) END
    """, (minute, delta_bytes, online_ips))
    conn.execute("DELETE FROM report_minutes WHERE minute < ?", (minute - 92*1440,))


def daily_series(metric: str, days: int, timezone: str) -> list[dict]:
    if days not in (7, 30, 90) or metric not in ("traffic", "online"):
        raise ValueError("Недопустимый период или показатель")
    zone = None if timezone == "local" else ZoneInfo(timezone)
    today = dt.datetime.fromtimestamp(time.time(), zone).date()
    dates = [today + dt.timedelta(days=i-days+1) for i in range(days+1)]
    boundaries = [int(dt.datetime.combine(date, dt.time.min, zone).timestamp()) // 60
                  for date in dates]
    aggregate = "SUM(traffic)" if metric == "traffic" else "MAX(online)"
    points = []
    with db() as conn:
        conn.execute("BEGIN")
        for date, start, end in zip(dates, boundaries, boundaries[1:]):
            value, count = conn.execute(
                f"SELECT {aggregate}, COUNT({metric}) FROM report_minutes "
                "WHERE minute>=? AND minute<?", (start, end)).fetchone()
            points.append({"day": date.isoformat(), "value": value,
                           "partial": bool(count and (date == today or count < end-start))})
    return points
