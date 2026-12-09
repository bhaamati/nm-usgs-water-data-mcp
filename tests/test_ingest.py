"""
Tests for ingest.py (the script that builds the local cache).

Each test gives the ingest a fake API (the fake_api fixture from conftest.py),
runs ingest.main(), then reads the temporary database to check that records
landed in the right tables and columns.
"""
from usgs_water_mcp import db, ingest

# ---------------------------------------------------------------------------
# Fake API records, shaped like the real ones you pasted from the API.
# ---------------------------------------------------------------------------

# One parameter code: 00011 = water temperature in degrees F.
PARAMETER = {"id": "00011", "properties": {
    "parameter_name": "Temperature, water", "unit_of_measure": "degF",
    "parameter_group_code": "PHY", "parameter_description": "Temperature, water, degrees Fahrenheit"}}

# One New Mexico well run by an Arizona agency (AZ014), with coordinates.
AZ_WELL = {"id": "AZ014-312117109023701",
           "geometry": {"coordinates": [-109.044220462647, 31.3548274172536]},
           "properties": {"agency_code": "AZ014", "monitoring_location_name": "34S.22W.11.434",
                          "state_name": "New Mexico", "county_name": "Hidalgo County",
                          "site_type_code": "GW", "site_type": "Well",
                          "hydrologic_unit_code": "15080302", "altitude": 4385.0}}

# A series that belongs to the well above (a site the ingest knows about).
SERIES_AT_KNOWN_SITE = {"id": "ts-1", "properties": {
    "monitoring_location_id": "AZ014-312117109023701", "parameter_code": "00011",
    "parameter_name": "Temperature, water", "unit_of_measure": "degF", "statistic_id": "00011",
    "computation_period_identifier": "Points", "computation_identifier": "Instantaneous",
    "begin": "2010-05-18T06:00:00+00:00", "end": "2011-09-26T05:00:00+00:00"}}

# A series at a site that is NOT in the sites list; the ingest should throw it away.
SERIES_AT_UNKNOWN_SITE = {"id": "ts-2", "properties": {
    "monitoring_location_id": "USGS-999", "parameter_code": "00060"}}


def load_fake_data(fake_api):
    """Fill the fake API with 1 parameter, 1 site and 2 series (one of which belongs to an unknown site)."""
    fake_api.data["parameter-codes"] = [PARAMETER]
    fake_api.data["monitoring-locations"] = [AZ_WELL]
    fake_api.data["time-series-metadata"] = [SERIES_AT_KNOWN_SITE, SERIES_AT_UNKNOWN_SITE]


def count_rows(table):
    """Return how many rows the named table in the test cache holds."""
    con = db.connect(read_only=True)
    count = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    con.close()
    return count


def test_ingest_fills_all_three_tables(fake_api):
    """
    What it checks: a normal ingest fills all three tables, and drops series at unknown sites.
    Input:    fake API with 1 parameter, 1 site, 2 series (one at the unknown site USGS-999).
    Expected: parameter_codes has 1 row, sites has 1 row, series has 1 row
              (the USGS-999 series was trimmed away).
    """
    load_fake_data(fake_api)
    ingest.main()
    assert count_rows("parameter_codes") == 1
    assert count_rows("sites") == 1
    assert count_rows("series") == 1   # the series at USGS-999 was trimmed away


def test_ingest_maps_site_fields_to_columns(fake_api):
    """
    What it checks: each field of a site record lands in the matching database column.
    Input:    the Arizona-run well record (AZ_WELL above).
    Expected: site_id "AZ014-312117109023701", agency "AZ014", name "34S.22W.11.434",
              type "Well", county "Hidalgo County", state "New Mexico", huc "15080302",
              altitude 4385.0, longitude about -109.044, latitude about 31.355.
    """
    load_fake_data(fake_api)
    ingest.main()
    con = db.connect(read_only=True)
    row = con.execute("SELECT site_id, agency_code, name, site_type, county, state, huc, altitude, lon, lat "
                      "FROM sites").fetchone()
    con.close()
    assert row[:8] == ("AZ014-312117109023701", "AZ014", "34S.22W.11.434", "Well",
                       "Hidalgo County", "New Mexico", "15080302", 4385.0)
    assert round(row[8], 3) == -109.044 and round(row[9], 3) == 31.355   # coordinates, rounded


def test_ingest_maps_series_fields_to_columns(fake_api):
    """
    What it checks: each field of a series record lands in the matching database column.
    Input:    SERIES_AT_KNOWN_SITE (water temperature at the Arizona-run well).
    Expected: parameter "00011", units "degF", statistic "00011", period "Points",
              computation "Instantaneous", begin "2010-05-18T06:00:00+00:00",
              end "2011-09-26T05:00:00+00:00".
    """
    load_fake_data(fake_api)
    ingest.main()
    con = db.connect(read_only=True)
    row = con.execute("SELECT parameter_code, units, statistic_id, computation_period, computation, "
                      "begin_date, end_date FROM series").fetchone()
    con.close()
    assert row == ("00011", "degF", "00011", "Points", "Instantaneous",
                   "2010-05-18T06:00:00+00:00", "2011-09-26T05:00:00+00:00")


def test_ingest_stores_missing_dates_as_empty_text(fake_api):
    """
    What it checks: a series with no begin/end date is stored as empty text, not as the word "None".
    Input:    a series record that has a site ID but no "begin" or "end" fields.
    Expected: begin_date == "" and end_date == "" in the database.
    """
    series = {"id": "ts-3", "properties": {"monitoring_location_id": "AZ014-312117109023701"}}
    fake_api.data["monitoring-locations"] = [AZ_WELL]
    fake_api.data["time-series-metadata"] = [series]
    ingest.main()
    con = db.connect(read_only=True)
    assert con.execute("SELECT begin_date, end_date FROM series").fetchone() == ("", "")
    con.close()


def test_ingest_asks_for_new_mexico_sites_only(fake_api):
    """
    What it checks: the request for sites is filtered to New Mexico.
    Input:    a normal ingest run; we inspect the requests the fake API received.
    Expected: the "monitoring-locations" request used exactly {"state_code": "35"}
              (35 is New Mexico's state code).
    """
    load_fake_data(fake_api)
    ingest.main()
    site_calls = [c for c in fake_api.calls if c["collection"] == "monitoring-locations"]
    assert site_calls[0]["params"] == {"state_code": "35"}


def test_ingest_can_be_run_twice(fake_api):
    """
    What it checks: running the ingest again replaces rows instead of duplicating them.
    Input:    ingest.main() is called twice with the same fake data.
    Expected: still 1 site and 1 series afterwards (not 2 of each).
    """
    load_fake_data(fake_api)
    ingest.main()
    ingest.main()
    assert count_rows("sites") == 1 and count_rows("series") == 1


def test_ingest_handles_empty_api_results(fake_api):
    """
    What it checks: if the API returns nothing at all, the ingest finishes without crashing.
              (This protects against DuckDB rejecting an empty list of rows.)
    Input:    a fake API with no records in any collection.
    Expected: ingest.main() completes, and the sites table has 0 rows.
    """
    ingest.main()
    assert count_rows("sites") == 0
