"""
Optional tests that call the REAL USGS API.

They are skipped unless you opt in, because they need the internet and your
API key, they are slower, and they can fail for reasons outside your code
(the API being down, rate limits, or data changing). To run them:

    export USGS_API_KEY="your-key"
    RUN_LIVE_TESTS=1 pytest tests/test_live.py -v
"""
import os

import pytest

from usgs_water_mcp import client, tools
from usgs_water_mcp.client import USGSError, fetch_items

# Read the real key now, at import time, before conftest.py swaps in a fake one for each test.
REAL_KEY = os.environ.get("USGS_API_KEY")

# Skip every test in this file unless RUN_LIVE_TESTS=1 AND a real key is set.
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_LIVE_TESTS") != "1" or not REAL_KEY,
    reason="Set RUN_LIVE_TESTS=1 and USGS_API_KEY to run live tests")


@pytest.fixture(autouse=True)
def use_real_key(monkeypatch, fake_environment):
    """Put the real API key back for these tests (it runs after conftest.py's fake key is set)."""
    monkeypatch.setenv("USGS_API_KEY", REAL_KEY)


def test_state_filter_returns_only_new_mexico_sites():
    """
    What it checks: the state_code=35 filter really returns New Mexico sites.
    Input:    the first 5 monitoring locations with state_code "35".
    Expected: 5 records came back, and every one has state_name "New Mexico".
    """
    features, _, _ = fetch_items("monitoring-locations", {"state_code": "35"}, max_rows=5)
    assert len(features) == 5
    assert all(f["properties"]["state_name"] == "New Mexico" for f in features)


def test_embudo_daily_values_for_january_2024():
    """
    What it checks: real daily discharge data for Embudo comes back in good shape.
    Input:    get_daily_values for site USGS-08279500, parameter 00060 (discharge),
              2024-01-01 to 2024-01-31.
    Expected: between 1 and 31 rows; dates in ascending order and all in January 2024;
              a unit is present; every value is a number (float) or None if blank.
    """
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-31")
    dates = [row["date"] for row in result["values"]]
    assert 1 <= result["returned"] <= 31
    assert dates == sorted(dates) and all(d.startswith("2024-01") for d in dates)
    assert result["unit"] is not None
    assert all(row["value"] is None or isinstance(row["value"], float) for row in result["values"])


def test_pagination_returns_every_row_once(monkeypatch):
    """
    What it checks: following "next" links across many pages returns each day exactly once.
    Input:    the page size is forced down to 50 rows; Embudo discharge from 2024-01-01 to 2024-06-30
              (roughly 180 days, so several pages).
    Expected: more than 100 rows returned, and no duplicate dates.
    """
    monkeypatch.setattr(client, "PAGE_SIZE", 50)
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-06-30")
    dates = [row["date"] for row in result["values"]]
    assert result["returned"] > 100          # more than two pages' worth
    assert len(dates) == len(set(dates))     # no duplicates from repeated pages


def test_unknown_site_is_handled():
    """
    What it checks: asking for a site that doesn't exist doesn't crash the tool.
    Input:    get_daily_values for the made-up site USGS-00000000.
    Expected: either 0 rows returned, or a clear USGSError from the API. Both are acceptable.
    """
    try:
        result = tools.get_daily_values("USGS-00000000", "00060", "2024-01-01", "2024-01-31")
        assert result["returned"] == 0
    except USGSError:
        pass   # an error from the API is also acceptable


def test_latest_returns_a_list():
    """
    What it checks: get_latest always returns its readings as a list.
    Input:    get_latest for Embudo, parameter 00060.
    Expected: result["observations"] is a list (it may be empty if the site has no sensor data).
    """
    assert isinstance(tools.get_latest("USGS-08279500", "00060")["observations"], list)
