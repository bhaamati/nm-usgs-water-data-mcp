"""
Shared test setup. pytest loads this file automatically; you never import it.

It gives the other test files four things:
  1. fake_environment - a temporary cache file and a fake API key (applied to EVERY test)
  2. sample_cache     - a small database filled with known sites, series and parameters
  3. fake_api         - a stand-in for the USGS API, so tests never touch the internet
  4. daily_feature    - a helper that builds one fake "daily" record like the API returns

How fixtures work: a test asks for a fixture by naming it as an argument,
e.g. `def test_x(sample_cache):`. pytest runs the fixture first and hands the
result (if any) to the test.
"""
import pytest

from usgs_water_mcp import db, ingest, tools


@pytest.fixture(autouse=True)
def fake_environment(tmp_path, monkeypatch):
    """
    Point every test at its own empty, temporary cache file and a fake API key.

    autouse=True means this runs before every test without being named.
    Effect: no test can touch your real cache (~/.usgs_water_mcp/cache.duckdb)
    or use your real API key, and tmp_path is deleted afterwards.
    """
    monkeypatch.setenv("USGS_DB_PATH", str(tmp_path / "test_cache.duckdb"))
    monkeypatch.setenv("USGS_API_KEY", "test-key-123")


# ---------------------------------------------------------------------------
# Sample data used to fill the test cache.
# ---------------------------------------------------------------------------

# The four sites, and what each one is for in the tests:
#   USGS-08279500          Embudo gauge  - stream with TWO daily series (discharge, gage height)
#   USGS-08313000          Otowi gauge   - stream with ONE daily series (discharge)
#   USGS-350138106401104   Test well     - well with one continuous ("Points") temperature series
#   AZ014-312117109023701  Arizona well  - run by a non-USGS agency and has NO series,
#                                          so it is hidden when has_data_only=True
# Columns: site_id, agency, name, type_code, type, county, state, huc, drainage, altitude, lon, lat, raw
SAMPLE_SITES = [
    ["USGS-08279500", "USGS", "RIO GRANDE AT EMBUDO, NM", "ST", "Stream",
     "Rio Arriba County", "New Mexico", None, None, None, -105.96, 36.21, "{}"],
    ["USGS-08313000", "USGS", "RIO GRANDE AT OTOWI BRIDGE, NM", "ST", "Stream",
     "Santa Fe County", "New Mexico", None, None, None, -106.14, 35.87, "{}"],
    ["USGS-350138106401104", "USGS", "TEST WELL 1", "GW", "Well",
     "Bernalillo County", "New Mexico", None, None, None, -106.67, 35.03, "{}"],
    # This AZ014 well has NO series, so it is hidden when has_data_only=True.
    ["AZ014-312117109023701", "AZ014", "34S.22W.11.434", "GW", "Well",
     "Hidalgo County", "New Mexico", "15080302", None, 4385.0, -109.04, 31.35, "{}"],
]

# The four data series ("what is measured where"):
#   Embudo: discharge (00060) and gage height (00065), both daily means
#   Otowi:  discharge (00060), daily mean
#   Test well: water temperature (00011), continuous "Points" readings
# Columns: timeseries_id, site_id, param_code, param_name, units, statistic, period, computation, begin, end, raw
SAMPLE_SERIES = [
    ["ts-embudo-q", "USGS-08279500", "00060", "Discharge", "ft^3/s", "00003",
     "Daily", "Mean", "1889-01-01", "2026-12-06", "{}"],
    ["ts-embudo-gh", "USGS-08279500", "00065", "Gage height", "ft", "00003",
     "Daily", "Mean", "1990-01-01", "2026-12-06", "{}"],
    ["ts-otowi-q", "USGS-08313000", "00060", "Discharge", "ft^3/s", "00003",
     "Daily", "Mean", "1895-01-01", "2026-12-06", "{}"],
    ["000179819a984a43ab09149759af57c6", "USGS-350138106401104", "00011",
     "Temperature, water", "degF", "00011", "Points", "Instantaneous",
     "2010-05-18T06:00:00+00:00", "2011-09-26T05:00:00+00:00", "{}"],
]

# The parameter-code lookup table (code -> name and units).
# Note: "water" appears in exactly two NAMES (00011 and 72019); tests rely on that.
# Columns: code, name, units, group_code, description
SAMPLE_PARAMETERS = [
    ["00060", "Discharge", "ft^3/s", "PHY", "Discharge, cubic feet per second"],
    ["00065", "Gage height", "ft", "PHY", "Gage height, feet"],
    ["00011", "Temperature, water", "degF", "PHY", "Temperature, water, degrees Fahrenheit"],
    ["72019", "Depth to water level, feet below land surface", "ft", "INF", "Depth to water level"],
]


@pytest.fixture
def sample_cache():
    """
    Build a small cache database containing the SAMPLE_* data above.

    Use it by naming it in a test: `def test_x(sample_cache):`.
    Returns nothing; afterwards, tools like find_sites read the sample data
    from the temporary cache file set up by fake_environment.
    """
    con = db.connect()                  # opens (and creates) the temporary cache file
    db.init_schema(con)                 # creates the three empty tables
    con.executemany("INSERT INTO sites VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", SAMPLE_SITES)
    con.executemany("INSERT INTO series VALUES (?,?,?,?,?,?,?,?,?,?,?)", SAMPLE_SERIES)
    con.executemany("INSERT INTO parameter_codes VALUES (?,?,?,?,?)", SAMPLE_PARAMETERS)
    con.close()


class FakeAPI:
    """
    A stand-in for client.fetch_items that never touches the network.

    A test puts fake records into `.data` (keyed by collection name, e.g. "daily"),
    runs the code under test, then looks at `.calls` to see what was requested.
    """

    def __init__(self):
        """Start with no fake records, truncated=False, and no recorded calls."""
        self.data = {}          # collection name -> list of fake API records
        self.truncated = False  # the "results were cut off" flag the fake will report
        self.calls = []         # every request made, so tests can check the parameters

    def __call__(self, collection, params, max_rows, progress=False):
        """
        Act like fetch_items: record the request, then return the canned records.

        Input:  collection name, filter parameters, row limit (progress is ignored).
        Output: (list of records, total count, truncated flag), the same 3-part
                result the real fetch_items returns.
        """
        self.calls.append({"collection": collection, "params": params, "max_rows": max_rows})
        features = self.data.get(collection, [])   # unknown collections return an empty list
        return features, len(features), self.truncated


@pytest.fixture
def fake_api(monkeypatch):
    """
    Swap the real API call for a FakeAPI during one test, and hand the fake to the test.

    The swap happens in tools.py and ingest.py (the two modules that fetch data).
    monkeypatch undoes the swap automatically when the test ends.
    """
    api = FakeAPI()
    monkeypatch.setattr(tools, "fetch_items", api)
    monkeypatch.setattr(ingest, "fetch_items", api)
    return api


@pytest.fixture
def daily_feature():
    """
    Give the test a function that builds one fake 'daily' record.

    Usage in a test: daily_feature("2024-01-01", "10") builds a record for
    that date with the value "10" (values arrive as text from the real API).
    """
    def build(date, value, approval="Approved", unit="ft^3/s", qualifier=None):
        """Build one fake daily record shaped like the API's response."""
        return {"properties": {"time": date, "value": value, "unit_of_measure": unit,
                               "approvals_status": [approval], "qualifier": qualifier}}
    return build
