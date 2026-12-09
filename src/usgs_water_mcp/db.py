"""
db.py - the local cache database (one DuckDB file on your computer).

The cache holds *catalog* data only: which monitoring sites exist in New Mexico,
what data series each site has, and what each parameter code means.
It does NOT hold measurements (daily values, latest readings); those are
fetched live from the API each time.

What it provides:
  db_path()      where the cache file lives
  connect()      open the cache file
  init_schema()  create the three tables if they don't exist yet

Used by: ingest.py (fills the cache) and tools.py (reads it).
"""
import os
from pathlib import Path

import duckdb

# The three tables (written in SQL):
#   sites            one row per monitoring location (name, county, type, coordinates...)
#   series           one row per data series: which parameter is measured at which site, and over what dates
#   parameter_codes  one row per parameter code, e.g. 00060 = Discharge
# Each table also keeps the record's full original data in a "raw" JSON column
# (sites and series only), so new columns can be added later without re-downloading.
SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
    site_id VARCHAR PRIMARY KEY, agency_code VARCHAR, name VARCHAR,
    site_type_code VARCHAR, site_type VARCHAR, county VARCHAR, state VARCHAR,
    huc VARCHAR, drainage_area DOUBLE, altitude DOUBLE,
    lon DOUBLE, lat DOUBLE, raw JSON);
CREATE TABLE IF NOT EXISTS series (
    timeseries_id VARCHAR PRIMARY KEY, site_id VARCHAR, parameter_code VARCHAR,
    parameter_name VARCHAR, units VARCHAR, statistic_id VARCHAR,
    computation_period VARCHAR, computation VARCHAR,
    begin_date VARCHAR, end_date VARCHAR, raw JSON);
CREATE TABLE IF NOT EXISTS parameter_codes (
    code VARCHAR PRIMARY KEY, name VARCHAR, units VARCHAR,
    group_code VARCHAR, description VARCHAR);
"""


def db_path() -> Path:
    """
    Work out where the cache file is.

    Input:  none. If the USGS_DB_PATH environment variable is set, that path is used.
    Output: a Path; by default ~/.usgs_water_mcp/cache.duckdb in your home folder.
    """
    default = Path.home() / ".usgs_water_mcp" / "cache.duckdb"
    return Path(os.environ.get("USGS_DB_PATH", default))


def connect(read_only: bool = False):
    """
    Open the cache file.

    Input:  read_only - False (default) opens it for writing and creates the file if it's missing;
                        True opens it for reading only, which is what the tools use.
    Output: an open DuckDB connection. Close it when finished (or use it in a `with` block).
    Errors: raises FileNotFoundError if read_only is True and the cache hasn't been built yet.
    """
    path = db_path()
    if read_only and not path.exists():
        raise FileNotFoundError("Cache not built yet. Run `usgs-water-ingest` first.")
    path.parent.mkdir(parents=True, exist_ok=True)  # make sure the folder exists
    return duckdb.connect(str(path), read_only=read_only)


def init_schema(con) -> None:
    """
    Create the three tables if they don't exist yet (existing tables are left as they are).

    Input:  con - an open, writable connection from connect().
    Output: nothing.
    """
    con.execute(SCHEMA)
