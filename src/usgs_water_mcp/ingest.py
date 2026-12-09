"""
ingest.py - builds (or refreshes) the local cache. Run it with the command `usgs-water-ingest`.

It downloads the catalog data from the USGS API and saves it in the cache database:
  1. parameter codes   what each code means (e.g. 00060 = Discharge)
  2. sites             every monitoring location in New Mexico
  3. series            which parameters are measured at which sites, and over what dates

The MCP server never runs this file; it only reads what this file saves.
Re-running is safe: existing rows are replaced, not duplicated.
Run it again after changing what gets stored, or now and then to pick up new sites.

Uses: client.py (to call the API) and db.py (to write the cache).
"""
import json
import sys

from .client import fetch_items, flatten
from .db import connect, init_schema

STATE_CODE = "35"                        # New Mexico's state code (ANSI/FIPS)
NM_BBOX = "-109.05,31.33,-103.00,37.00"  # a rectangle around New Mexico (west, south, east, north)


def _log(message: str) -> None:
    """Print a progress message to stderr (stdout is reserved for other uses)."""
    print(message, file=sys.stderr)


def save_rows(con, sql: str, rows: list) -> None:
    """
    Save a list of rows into the database, doing nothing if the list is empty.

    Input:  con  - an open, writable database connection
            sql  - an INSERT statement with one "?" per column, e.g. "INSERT ... VALUES (?,?,?)"
            rows - a list of rows, each row being a list of values in column order
    Output: nothing. (DuckDB raises an error on an empty list, so we skip it.)
    """
    if rows:
        con.executemany(sql, rows)


def ingest_parameter_codes(con) -> None:
    """
    Download all parameter codes (about 20,000) and save them.

    Input:  con - an open, writable database connection.
    Output: nothing; fills the parameter_codes table and logs how many were saved.
    """
    records, _, _ = fetch_items("parameter-codes", {}, max_rows=50_000)
    rows = []
    for record in records:
        p = flatten(record)  # p is a flat dictionary of the record's fields; p["_id"] is the code
        rows.append([p["_id"], p.get("parameter_name"), p.get("unit_of_measure"),
                     p.get("parameter_group_code"), p.get("parameter_description")])
    save_rows(con, "INSERT OR REPLACE INTO parameter_codes VALUES (?,?,?,?,?)", rows)
    _log(f"parameter codes: {len(rows)}")


def ingest_sites(con) -> None:
    """
    Download every monitoring location in New Mexico and save it.

    Input:  con - an open, writable database connection.
    Output: nothing; fills the sites table and logs how many were saved
            (and whether the download hit its row limit).
    """
    records, _, truncated = fetch_items("monitoring-locations",
                                        {"state_code": STATE_CODE}, max_rows=200_000)
    rows = []
    for record in records:
        p = flatten(record)  # p["_id"] is the site ID, e.g. "USGS-08279500"
        rows.append([p["_id"], p.get("agency_code"), p.get("monitoring_location_name"),
                     p.get("site_type_code"), p.get("site_type"), p.get("county_name"),
                     p.get("state_name"), p.get("hydrologic_unit_code"),
                     p.get("drainage_area"), p.get("altitude"),
                     p["_lon"], p["_lat"], json.dumps(p, default=str)])  # last item: the full original record
    save_rows(con, "INSERT OR REPLACE INTO sites VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    _log(f"sites: {len(rows)} (truncated={truncated})")


def ingest_series(con) -> None:
    """
    Download the data series in and around New Mexico, and save those at New Mexico sites.

    Input:  con - an open, writable database connection. The sites table must already
            be filled, because series at sites we don't know about are discarded.
    Output: nothing; fills the series table and logs how many were fetched and kept.
    """
    records, _, truncated = fetch_items("time-series-metadata",
                                        {"bbox": NM_BBOX}, max_rows=500_000)
    rows = []
    for record in records:
        p = flatten(record)  # p["_id"] is the series ID
        rows.append([p["_id"], p.get("monitoring_location_id"), p.get("parameter_code"),
                     p.get("parameter_name"), p.get("unit_of_measure"), p.get("statistic_id"),
                     p.get("computation_period_identifier"), p.get("computation_identifier"),
                     str(p.get("begin") or ""), str(p.get("end") or ""),  # missing dates become "" (not "None")
                     json.dumps(p, default=str)])
    save_rows(con, "INSERT OR REPLACE INTO series VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)

    # The rectangle also catches neighboring states, so delete series at sites we didn't save.
    con.execute("DELETE FROM series WHERE site_id NOT IN (SELECT site_id FROM sites)")
    kept = con.execute("SELECT count(*) FROM series").fetchone()[0]
    _log(f"series: fetched {len(rows)}, kept {kept} (truncated={truncated})")


def main() -> None:
    """
    Build the whole cache: parameter codes, then sites, then series.

    Input:  none (the `usgs-water-ingest` command runs this). Needs USGS_API_KEY set.
    Output: nothing; the cache file is created or updated, and progress is printed.
            The series step can take several minutes and prints nothing until it finishes.
    """
    con = connect()
    init_schema(con)
    ingest_parameter_codes(con)
    ingest_sites(con)   # must come before series, which are trimmed to match these sites
    ingest_series(con)
    con.close()
    _log("done")
