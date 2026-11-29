"""Apply a Strava archive (export_*.zip) to the dashboard data.

Run by .github/workflows/strava-archive.yml after the archive email arrives.
Garmin stays the daily source; this only fills in what Strava adds:

- Titles: a run already on the dashboard (same Eastern date, distance within
  0.25 mi or 3%) takes its Strava title. Garmin's default title is kept in
  `garmin_name`. Apple Health runs keep their names.
- Missing runs: a Strava run on a day with no run at all is added (source "strava").
- Missing lifts: a Strava weight-training session on a day with no lift is added.

Only data/runs.json and data/lifts.json change; the archive itself is never stored.

  python scripts/strava_archive_sync.py <export.zip>
"""
from __future__ import annotations

import csv
import io
import sys
import zipfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sync_garmin import DATA, load_json, save_json

ET = ZoneInfo("America/New_York")
MILE_M = 1609.344


def rows_from_zip(path: str) -> list[dict]:
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.endswith("activities.csv"))
        text = z.read(name).decode("utf-8")
    rows = list(csv.reader(io.StringIO(text)))
    head = rows[0]
    out = []
    for r in rows[1:]:
        d = {}
        for i, k in enumerate(head):
            if k not in d or (d[k] in ("", None) and i < len(r)):  # first non-empty of duplicate columns
                d[k] = r[i] if i < len(r) else ""
        # Strava repeats some headers; the second Distance column is metres
        dist_cols = [i for i, k in enumerate(head) if k == "Distance"]
        d["_dist_m"] = next((float(r[i]) for i in reversed(dist_cols) if i < len(r) and r[i]), None)
        out.append(d)
    return out


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def local_dt(s: str) -> datetime:
    utc = datetime.strptime(s, "%b %d, %Y, %I:%M:%S %p").replace(tzinfo=timezone.utc)
    return utc.astimezone(ET)


def base(dt: datetime) -> dict:
    return {"date": dt.strftime("%Y-%m-%d"), "week": dt.strftime("%Y-W%W"), "month": dt.strftime("%Y-%m"),
            "year": dt.year, "dow": dt.strftime("%A")}


def same_run(run: dict, date: str, miles: float) -> bool:
    return run["date"] == date and abs(run["dist_mi"] - miles) <= max(0.25, 0.03 * miles)


def main(path: str):
    runs = load_json(DATA / "runs.json", [])
    lifts = load_json(DATA / "lifts.json", [])
    run_days = {r["date"] for r in runs}
    lift_days = {l["date"] for l in lifts}
    renamed = added = added_lifts = 0

    for a in rows_from_zip(path):
        kind = a.get("Activity Type")
        dt = local_dt(a["Activity Date"])
        b = base(dt)
        if kind == "Run":
            miles = (a["_dist_m"] or 0) / MILE_M
            if miles < 1.0:
                continue
            title = (a.get("Activity Name") or "").strip()
            match = next((r for r in runs if same_run(r, b["date"], miles)), None)
            if match:
                if match.get("source") == "apple_health" or not title or title == match["name"]:
                    continue
                if match.get("source") == "garmin" and "garmin_name" not in match:
                    match["garmin_name"] = match["name"]
                match["name"] = title
                renamed += 1
            elif b["date"] not in run_days:
                secs = num(a.get("Moving Time")) or num(a.get("Elapsed Time"))
                if not secs:
                    continue
                elev = num(a.get("Elevation Gain"))
                runs.append({"id": a["Activity ID"], "name": title or "Run", **b, "dist_mi": round(miles, 2),
                             "moving_time_s": round(secs), "pace_min_mi": round(secs / 60 / miles, 4),
                             "avg_hr": num(a.get("Average Heart Rate")), "max_hr": num(a.get("Max Heart Rate")),
                             "elev_gain_ft": round(elev * 3.28084, 1) if elev is not None else None,
                             "calories": num(a.get("Calories")), "avg_cadence": num(a.get("Average Cadence")),
                             "relative_effort": num(a.get("Relative Effort")), "training_load": num(a.get("Training Load")),
                             "gear": a.get("Activity Gear") or None, "source": "strava"})
                run_days.add(b["date"])
                added += 1
        elif kind == "Weight Training" and b["date"] not in lift_days:
            lifts.append({"date": b["date"], "name": a.get("Activity Name") or "Weight Training",
                          "calories": num(a.get("Calories")), "dow": b["dow"], "week": b["week"], "year": b["year"],
                          "source": "strava"})
            lift_days.add(b["date"])
            added_lifts += 1

    runs.sort(key=lambda r: (r["date"], r["id"]))
    lifts.sort(key=lambda l: l["date"])
    save_json(DATA / "runs.json", runs)
    save_json(DATA / "lifts.json", lifts)
    print(f"Strava archive: {renamed} titles updated, {added} runs added, {added_lifts} lifts added")


if __name__ == "__main__":
    main(sys.argv[1])
