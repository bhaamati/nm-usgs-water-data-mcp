"""
tools.py - the logic behind each tool the agent can use.

This file has no MCP code, so every function can be run and tested directly.
server.py wraps each public function here as an MCP tool.

Two kinds of tools:
  Cache lookups (instant, no internet; read the local database):
      find_sites, list_series, lookup_parameter
  Live data (call the USGS API through client.py):
      get_daily_values, get_monthly_summary, get_latest

Every tool returns a plain dictionary, so the result is easy to turn into JSON.
"""
import datetime as dt
from collections import defaultdict

from .client import fetch_items
from .db import connect

MAX_RAW_ROWS = 1000        # most rows get_daily_values will return to the agent
MAX_SUMMARY_ROWS = 40_000  # most daily rows get_monthly_summary will download (about 110 years of days)


# ---------------------------------------------------------------------------
# Small helpers (used by the live-data tools below)
# ---------------------------------------------------------------------------

def _check_dates(start: str, end: str) -> None:
    """
    Make sure two dates are valid and in order.

    Input:  start, end - dates as text in YYYY-MM-DD format, e.g. "2024-01-31".
    Output: nothing if both are fine.
    Errors: raises ValueError if a date is badly formatted or doesn't exist,
            or if start is later than end.
    """
    try:
        start_date, end_date = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    except ValueError:
        raise ValueError("Dates must be in YYYY-MM-DD format.")
    if start_date > end_date:
        raise ValueError("start must be on or before end.")


def _normalize(feature: dict) -> dict:
    """
    Turn one API data record into a simple row.

    Input:  a record such as {"properties": {"time": "2024-01-01", "value": "12.5", ...}}
    Output: {"date": ..., "value": 12.5, "unit": ..., "approval": [...], "qualifier": ...}
            "value" is a number, or None if the API's value was blank or not numeric
            (the API sends values as text, and they can be blank or words like "Ice").
    """
    p = feature.get("properties") or {}
    try:
        value = float(p.get("value"))
    except (TypeError, ValueError):
        value = None
    return {"date": p.get("time"), "value": value, "unit": p.get("unit_of_measure"),
            "approval": p.get("approvals_status"), "qualifier": p.get("qualifier")}


def _fetch_daily(site_id, parameter_code, start, end, statistic_id, max_rows):
    """
    Download daily values from the API, cleaned up and sorted oldest-first.

    Input:  site_id        - e.g. "USGS-08279500"
            parameter_code - e.g. "00060" (discharge)
            start, end     - dates in YYYY-MM-DD format
            statistic_id   - e.g. "00003" (daily mean); None means don't filter on it
            max_rows       - stop after this many rows
    Output: a 3-part result (rows, total_matched, truncated):
              rows          - list of {"date", "value", "unit", "approval", "qualifier"}, sorted by date
              total_matched - total matching records the API reports (or None)
              truncated     - True if more data exists than was returned
    Errors: raises ValueError for bad dates (checked before any request is made).
    """
    _check_dates(start, end)
    params = {"monitoring_location_id": site_id, "parameter_code": parameter_code,
              "datetime": f"{start}/{end}"}
    if statistic_id:
        params["statistic_id"] = statistic_id
    records, total, truncated = fetch_items("daily", params, max_rows)
    rows = sorted((_normalize(r) for r in records), key=lambda row: row["date"] or "")
    return rows, total, truncated


# ---------------------------------------------------------------------------
# Cache lookups: read the local database
# ---------------------------------------------------------------------------

def find_sites(county=None, site_type=None, name_contains=None, agency=None,
               has_data_only=True, limit=100, offset=0) -> dict:
    """
    Search New Mexico monitoring locations in the cache.

    Input:  county, site_type, name_contains - optional text; matches any part of the
                stored value, ignoring upper/lower case (e.g. name_contains="embudo")
            agency        - optional exact agency code, e.g. "USGS"
            has_data_only - True (default) hides sites that have no data series
            limit         - sites per page; kept between 1 and 100
            offset        - number of matching sites to skip before this page (default 0)
    Output: {"count": 2, "sites": [...], "offset": 0, "limit": 100,
            "has_more": false, "next_offset": null}. Sites are sorted by name and site ID.
    Errors: raises FileNotFoundError if the cache hasn't been built.
    """
    limit = max(1, min(int(limit), 100))
    offset = int(offset)
    if offset < 0:
        raise ValueError("offset must be zero or greater")
    conditions, args = [], []  # SQL conditions, and the values that go with each "?"
    for column, value in (("county", county), ("site_type", site_type), ("name", name_contains)):
        if value:
            conditions.append(f"{column} ILIKE ?")  # ILIKE = case-insensitive match
            args.append(f"%{value}%")               # % = "any characters", so partial matches work
    if agency:
        conditions.append("agency_code = ?")        # exact text match
        args.append(agency)
    if has_data_only:
        conditions.append("EXISTS (SELECT 1 FROM series s WHERE s.site_id = sites.site_id)")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    columns = ["site_id", "agency_code", "name", "site_type", "county", "lat", "lon"]
    with connect(read_only=True) as con:
        rows = con.execute(
            f"SELECT {', '.join(columns)} FROM sites {where} "
            "ORDER BY name, site_id LIMIT ? OFFSET ?",
            args + [limit + 1, offset]).fetchall()
    has_more = len(rows) > limit
    sites = [dict(zip(columns, row)) for row in rows[:limit]]
    next_offset = offset + len(sites) if has_more else None
    return {
        "count": len(sites),
        "sites": sites,
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": next_offset,
    }


def list_series(site_id: str) -> dict:
    """
    List every data series at one site.

    Input:  site_id - e.g. "USGS-08279500".
    Output: {"site_id": ..., "series": [{"parameter_code", "parameter_name", "units",
            "statistic_id", "computation_period", "computation", "begin", "end"}, ...]},
            ordered by parameter code. If the site has no series (or doesn't exist),
            "series" is empty and a "note" explains the ID format.
    Errors: raises FileNotFoundError if the cache hasn't been built.
    """
    columns = ["parameter_code", "parameter_name", "units", "statistic_id",
               "computation_period", "computation", "begin", "end"]
    with connect(read_only=True) as con:
        rows = con.execute(
            "SELECT parameter_code, parameter_name, units, statistic_id, computation_period, "
            "computation, begin_date, end_date FROM series WHERE site_id = ? "
            "ORDER BY parameter_code, computation_period", [site_id]).fetchall()
    if not rows:
        return {"site_id": site_id, "series": [],
                "note": "No series found. Site IDs look like USGS-08279500 (agency prefix + number)."}
    return {"site_id": site_id, "series": [dict(zip(columns, row)) for row in rows]}


def lookup_parameter(query: str, limit: int = 15) -> dict:
    """
    Find parameter codes by name or by exact code.

    Input:  query - part of a name (any case), e.g. "discharge", or an exact code like "00060"
            limit - most matches to return (default 15)
    Output: {"matches": [{"code": "00060", "name": "Discharge", "units": "ft^3/s"}, ...]}
            An empty list means nothing matched.
    Errors: raises FileNotFoundError if the cache hasn't been built.
    """
    with connect(read_only=True) as con:
        rows = con.execute(
            "SELECT code, name, units FROM parameter_codes "
            "WHERE name ILIKE ? OR code = ? LIMIT ?", [f"%{query}%", query, limit]).fetchall()
    return {"matches": [{"code": code, "name": name, "units": units} for code, name, units in rows]}


# ---------------------------------------------------------------------------
# Live data: fetched from the USGS API each time
# ---------------------------------------------------------------------------

def get_daily_values(site_id, parameter_code, start, end, statistic_id="00003") -> dict:
    """
    Get daily values for one site and parameter between two dates.

    Input:  site_id        - e.g. "USGS-08279500"
            parameter_code - e.g. "00060" (discharge)
            start, end     - dates in YYYY-MM-DD format
            statistic_id   - "00003" mean (default), "00001" max, "00002" min; None for no filter
    Output: {"site_id", "parameter_code", "statistic_id",
             "unit"           - units of the values, e.g. "ft^3/s" (None if no data),
             "returned"       - number of rows in "values",
             "total_matched"  - total matching rows the API reports (or None),
             "truncated"      - True if results were cut off at MAX_RAW_ROWS,
             "summary"        - {"min", "max", "mean"} of the numeric values (None if there are none),
             "values"         - list of {"date", "value", "unit", "approval", "qualifier"}, oldest first,
             "note"           - only present when truncated, suggesting what to do}
    Errors: raises ValueError for bad dates; raises USGSError if the API call fails.
    """
    rows, total, truncated = _fetch_daily(site_id, parameter_code, start, end,
                                          statistic_id, MAX_RAW_ROWS)
    numbers = [row["value"] for row in rows if row["value"] is not None]  # skip blank values
    result = {
        "site_id": site_id, "parameter_code": parameter_code, "statistic_id": statistic_id,
        "unit": rows[0]["unit"] if rows else None,
        "returned": len(rows), "total_matched": total, "truncated": truncated,
        "summary": ({"min": min(numbers), "max": max(numbers), "mean": sum(numbers) / len(numbers)}
                    if numbers else None),
        "values": rows,
    }
    if truncated:
        result["note"] = ("Results were cut off. Narrow the date range or use "
                          "get_monthly_summary for long periods.")
    return result


def get_monthly_summary(site_id, parameter_code, start_year, end_year, statistic_id="00003") -> dict:
    """
    Summarize daily values month by month over a range of whole years.

    Downloads the daily values internally (up to MAX_SUMMARY_ROWS) but returns only
    one row per month, which keeps long histories small enough for the agent.

    Input:  site_id        - e.g. "USGS-08279500"
            parameter_code - e.g. "00060" (discharge)
            start_year, end_year - e.g. 2020 and 2022 (covers 2020-01-01 to 2022-12-31)
            statistic_id   - "00003" mean (default), "00001" max, "00002" min
    Output: {"site_id", "parameter_code", "statistic_id",
             "unit"          - units of the values (None if no data),
             "months"        - [{"month": "2024-01", "mean", "min", "max", "days"}, ...], oldest first,
                               where "days" is how many daily values went into that month,
             "truncated"     - True if the download hit MAX_SUMMARY_ROWS (so early or late months may be missing),
             "statuses_seen" - the approval statuses found, e.g. ["Approved", "Working"]}
    Errors: raises ValueError if the years are out of order; raises USGSError if the API call fails.
    """
    rows, _, truncated = _fetch_daily(site_id, parameter_code, f"{int(start_year)}-01-01",
                                      f"{int(end_year)}-12-31", statistic_id, MAX_SUMMARY_ROWS)

    # Group the numeric daily values by month ("YYYY-MM" is the first 7 characters of the date).
    values_by_month = defaultdict(list)
    for row in rows:
        if row["value"] is not None and row["date"]:
            values_by_month[row["date"][:7]].append(row["value"])

    months = [{"month": month, "mean": sum(v) / len(v), "min": min(v), "max": max(v), "days": len(v)}
              for month, v in sorted(values_by_month.items())]
    return {"site_id": site_id, "parameter_code": parameter_code, "statistic_id": statistic_id,
            "unit": rows[0]["unit"] if rows else None, "months": months, "truncated": truncated,
            "statuses_seen": sorted({status for row in rows for status in (row["approval"] or [])})}


def get_latest(site_id: str, parameter_code: str | None = None) -> dict:
    """
    Get the most recent automated (continuous) reading at a site.

    Input:  site_id        - e.g. "USGS-08279500"
            parameter_code - optional, e.g. "00060"; None returns every parameter that has a recent reading
    Output: {"site_id": ..., "observations": [{"parameter_code", "date", "value", "unit",
            "approval", "qualifier"}, ...]}. The list is empty if the site has no recent readings.
            Recent readings are usually provisional (not yet approved).
    Errors: raises USGSError if the API call fails.
    """
    params = {"monitoring_location_id": site_id}
    if parameter_code:
        params["parameter_code"] = parameter_code
    records, _, _ = fetch_items("latest-continuous", params, 50)
    return {"site_id": site_id, "observations": [
        {"parameter_code": (record["properties"] or {}).get("parameter_code"), **_normalize(record)}
        for record in records]}
