"""
Tests for the tool functions in tools.py, using the sample cache and fake API data.

Tests that take `sample_cache` read from a small test database (defined in conftest.py):
  Sites:   USGS-08279500        RIO GRANDE AT EMBUDO, NM         Stream, Rio Arriba County
           USGS-08313000        RIO GRANDE AT OTOWI BRIDGE, NM   Stream, Santa Fe County
           USGS-350138106401104 TEST WELL 1                      Well,   Bernalillo County
           AZ014-312117109023701 34S.22W.11.434                  Well,   Hidalgo County (has NO data series)
  Series:  Embudo: discharge 00060 + gage height 00065.  Otowi: discharge 00060.
           Test well: water temperature 00011.
  Parameter codes: 00060 Discharge, 00065 Gage height, 00011 Temperature water, 72019 Depth to water level

Tests that take `fake_api` get pretend data from the USGS API instead (no internet).
`daily_feature(date, value)` builds one pretend daily record.
"""
import pytest

from usgs_water_mcp import db, tools


# ---------------------------------------------------------------------------
# Early tests (from the first draft). They overlap with the more detailed tests
# further down, but they still pass and are kept as-is.
# ---------------------------------------------------------------------------

def fake_fetch(collection, params, max_rows):
    """A tiny hand-made fake of the API call: always returns two daily records, out of date order."""
    feats = [
        {"properties": {"time": "2024-01-02", "value": "12.0", "unit_of_measure": "ft^3/s",
                        "approvals_status": ["Approved"], "qualifier": None}},
        {"properties": {"time": "2024-01-01", "value": "10.0", "unit_of_measure": "ft^3/s",
                        "approvals_status": ["Approved"], "qualifier": None}},
    ]
    return feats, 2, False


def test_daily_summary_and_sorting(monkeypatch):
    """
    What it checks: daily values come back oldest-first, with a correct summary.
    Input:    fake data with two days given out of order: 2024-01-02 = 12.0 and 2024-01-01 = 10.0.
    Expected: dates ["2024-01-01", "2024-01-02"]; summary max 12.0 and mean 11.0.
    """
    monkeypatch.setattr(tools, "fetch_items", fake_fetch)  # replaces the real API call
    out = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-02")
    assert [v["date"] for v in out["values"]] == ["2024-01-01", "2024-01-02"]
    assert out["summary"]["max"] == 12.0 and out["summary"]["mean"] == 11.0


def test_bad_dates():
    """
    What it checks: a start date after the end date is rejected.
    Input:    start "2024-02-01", end "2024-01-01".
    Expected: a ValueError is raised.
    """
    with pytest.raises(ValueError):
        tools.get_daily_values("USGS-08279500", "00060", "2024-02-01", "2024-01-01")


def site_ids(result):
    """Pull just the site IDs out of a find_sites result, so tests can compare short lists."""
    return [site["site_id"] for site in result["sites"]]


# ---------- find_sites ----------

def test_find_sites_name_search_ignores_case(sample_cache):
    """
    What it checks: name search is case-insensitive and matches part of a name.
    Input:    find_sites(name_contains="embudo")  (lowercase; the stored name is upper case)
    Expected: ["USGS-08279500"]
    """
    assert site_ids(tools.find_sites(name_contains="embudo")) == ["USGS-08279500"]


def test_find_sites_by_county_partial_match(sample_cache):
    """
    What it checks: the county filter matches part of the stored county name.
    Input:    find_sites(county="santa fe")  (the stored name is "Santa Fe County")
    Expected: ["USGS-08313000"]  (Otowi)
    """
    assert site_ids(tools.find_sites(county="santa fe")) == ["USGS-08313000"]


def test_find_sites_by_site_type(sample_cache):
    """
    What it checks: the site-type filter works, and results are sorted by name.
    Input:    find_sites(site_type="stream")
    Expected: ["USGS-08279500", "USGS-08313000"]  (Embudo, then Otowi)
    """
    assert site_ids(tools.find_sites(site_type="stream")) == ["USGS-08279500", "USGS-08313000"]


def test_find_sites_agency_is_matched_as_text(sample_cache):
    """
    What it checks: REGRESSION TEST for a real bug. Filtering on agency "USGS" once crashed
              because the database tried to compare the text "USGS" with a number.
    Input:    find_sites(agency="USGS", has_data_only=False)
    Expected: exactly the three USGS sites: Embudo, Otowi and the test well
              (the Arizona-run well is excluded).
    """
    result = tools.find_sites(agency="USGS", has_data_only=False)
    assert set(site_ids(result)) == {"USGS-08279500", "USGS-08313000", "USGS-350138106401104"}


def test_find_sites_hides_sites_without_data_by_default(sample_cache):
    """
    What it checks: sites with no data series are hidden unless asked for.
    Input:    find_sites(site_type="well") twice: once with the default, once with has_data_only=False.
    Expected: the Arizona-run well "AZ014-312117109023701" is missing from the first result
              and present in the second.
    """
    assert "AZ014-312117109023701" not in site_ids(tools.find_sites(site_type="well"))
    everything = tools.find_sites(site_type="well", has_data_only=False)
    assert "AZ014-312117109023701" in site_ids(everything)


def test_find_sites_combines_filters(sample_cache):
    """
    What it checks: when several filters are given, ALL of them must match.
    Input:    county "rio arriba" with site_type "stream", then with site_type "well".
    Expected: ["USGS-08279500"] for the stream; count 0 for the well
              (Rio Arriba County has no well in the sample data).
    """
    result = tools.find_sites(county="rio arriba", site_type="stream")
    assert site_ids(result) == ["USGS-08279500"]
    assert tools.find_sites(county="rio arriba", site_type="well")["count"] == 0


def test_find_sites_no_filters_returns_sorted_by_name(sample_cache):
    """
    What it checks: with no filters, every site that has data is returned, alphabetically by name.
    Input:    find_sites()  (default filters)
    Expected: ["USGS-08279500", "USGS-08313000", "USGS-350138106401104"]
              (Embudo, Otowi, Test Well; the Arizona well has no data, so it's hidden).
    """
    expected = ["USGS-08279500", "USGS-08313000", "USGS-350138106401104"]
    assert site_ids(tools.find_sites()) == expected


def test_find_sites_no_match_returns_empty(sample_cache):
    """
    What it checks: a search that matches nothing returns an empty result, not an error.
    Input:    find_sites(name_contains="no such place")
    Expected: an empty first page with no next page.
    """
    result = tools.find_sites(name_contains="no such place")
    assert result["count"] == 0
    assert result["sites"] == []
    assert result["has_more"] is False
    assert result["next_offset"] is None


def test_find_sites_paginates_without_duplicates(sample_cache):
    """Pages expose the next offset and return the remaining sorted sites."""
    first_page = tools.find_sites(limit=2)
    second_page = tools.find_sites(limit=2, offset=first_page["next_offset"])

    assert first_page["count"] == 2
    assert first_page["has_more"] is True
    assert first_page["next_offset"] == 2
    assert site_ids(second_page) == ["USGS-350138106401104"]
    assert second_page["has_more"] is False
    assert second_page["next_offset"] is None


def test_find_sites_rejects_negative_offset(sample_cache):
    with pytest.raises(ValueError, match="offset must be zero or greater"):
        tools.find_sites(offset=-1)


@pytest.mark.parametrize("limit", [0, -5])
def test_find_sites_limit_has_a_floor_of_one(sample_cache, limit):
    """
    What it checks: a zero or negative limit is raised to 1 instead of failing or returning nothing.
    Input:    find_sites(limit=0) and find_sites(limit=-5)  (one test run each)
    Expected: count == 1 in both cases.
    """
    assert tools.find_sites(limit=limit)["count"] == 1


def test_find_sites_limit_is_capped_at_100(sample_cache):
    """
    What it checks: no matter how many results are requested, at most 100 come back.
    Input:    120 extra "BULK SITE" rows are added; then pages are requested with limit=1000.
    Expected: the first page is capped at 100 and the second returns the remaining 20.
    """
    bulk_rows = [[f"USGS-9{i:07d}", "USGS", f"BULK SITE {i}", "ST", "Stream", "Bulk County",
                  "New Mexico", None, None, None, 0.0, 0.0, "{}"] for i in range(120)]
    con = db.connect()
    con.executemany("INSERT INTO sites VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", bulk_rows)
    con.close()
    first_page = tools.find_sites(name_contains="BULK SITE", has_data_only=False, limit=1000)
    second_page = tools.find_sites(name_contains="BULK SITE", has_data_only=False,
                                   limit=1000, offset=first_page["next_offset"])
    assert first_page["count"] == 100
    assert first_page["has_more"] is True
    assert second_page["count"] == 20
    assert second_page["has_more"] is False


def test_tools_report_missing_cache_clearly():
    """
    What it checks: if the cache has never been built, the error says what to do.
              (This test does NOT use sample_cache, so the cache file doesn't exist.)
    Input:    find_sites()
    Expected: a FileNotFoundError whose message mentions "usgs-water-ingest".
    """
    with pytest.raises(FileNotFoundError, match="usgs-water-ingest"):
        tools.find_sites()


# ---------- list_series ----------

def test_list_series_returns_all_series_for_a_site(sample_cache):
    """
    What it checks: list_series returns every data series at a site, ordered by parameter code.
    Input:    list_series("USGS-08279500")  (Embudo)
    Expected: parameter codes ["00060", "00065"]; the first series has units "ft^3/s"
              and begins "1889-01-01".
    """
    result = tools.list_series("USGS-08279500")
    assert [s["parameter_code"] for s in result["series"]] == ["00060", "00065"]
    first = result["series"][0]
    assert first["units"] == "ft^3/s" and first["begin"] == "1889-01-01"


def test_list_series_unknown_site_returns_note(sample_cache):
    """
    What it checks: an unknown site gives a helpful hint instead of an error.
    Input:    list_series("USGS-00000000")
    Expected: "series" is an empty list, and the result contains a "note" explaining the ID format.
    """
    result = tools.list_series("USGS-00000000")
    assert result["series"] == [] and "note" in result


# ---------- lookup_parameter ----------

def test_lookup_parameter_by_name_ignores_case(sample_cache):
    """
    What it checks: parameter names are searched without regard to upper/lower case.
    Input:    lookup_parameter("DISCHARGE")  (the stored name is "Discharge")
    Expected: the matching codes are ["00060"].
    """
    codes = [m["code"] for m in tools.lookup_parameter("DISCHARGE")["matches"]]
    assert codes == ["00060"]


def test_lookup_parameter_by_exact_code(sample_cache):
    """
    What it checks: typing a parameter code directly finds that parameter.
    Input:    lookup_parameter("00065")
    Expected: the first match has the name "Gage height".
    """
    assert tools.lookup_parameter("00065")["matches"][0]["name"] == "Gage height"


def test_lookup_parameter_no_match(sample_cache):
    """
    What it checks: a nonsense search returns an empty list, not an error.
    Input:    lookup_parameter("zzzz")
    Expected: matches == [].
    """
    assert tools.lookup_parameter("zzzz")["matches"] == []


def test_lookup_parameter_respects_limit(sample_cache):
    """
    What it checks: the limit argument caps how many matches are returned.
    Input:    lookup_parameter("water") with the default limit, then with limit=1.
              ("water" appears in two parameter names: temperature, water; depth to water level.)
    Expected: 2 matches by default, 1 match with limit=1.
    """
    assert len(tools.lookup_parameter("water")["matches"]) == 2
    assert len(tools.lookup_parameter("water", limit=1)["matches"]) == 1


# ---------- value conversion (tools._normalize) ----------

@pytest.mark.parametrize("raw, expected", [
    ("12.5", 12.5), ("0", 0.0), ("-3", -3.0),   # normal numbers arrive as text
    (None, None), ("", None), ("Ice", None),    # blanks and words become None
])
def test_normalize_converts_values(raw, expected):
    """
    What it checks: values from the API (which arrive as text) are converted to numbers safely.
    Input:    one record per row of the table above, with "value" set to `raw`.
    Expected: "12.5" -> 12.5, "0" -> 0.0, "-3" -> -3.0; None, "" and "Ice" -> None.
    """
    assert tools._normalize({"properties": {"time": "2024-01-01", "value": raw}})["value"] == expected


def test_normalize_survives_empty_record():
    """
    What it checks: a record with no properties at all doesn't crash.
    Input:    _normalize({})
    Expected: the value is None.
    """
    assert tools._normalize({})["value"] is None


# ---------- get_daily_values ----------

@pytest.mark.parametrize("start, end", [
    ("01/01/2024", "2024-01-31"),   # wrong format
    ("2024-01-01", "Jan 31"),       # wrong format
    ("2024-02-30", "2024-03-01"),   # day that does not exist
    ("", "2024-01-31"),             # empty
])
def test_daily_rejects_bad_dates(start, end):
    """
    What it checks: badly formatted or impossible dates are rejected before any API call is made.
    Input:    each (start, end) pair in the table above.
    Expected: a ValueError whose message mentions "YYYY-MM-DD".
    """
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        tools.get_daily_values("USGS-08279500", "00060", start, end)


def test_daily_rejects_start_after_end():
    """
    What it checks: a start date later than the end date is an error.
    Input:    start "2024-02-01", end "2024-01-01".
    Expected: a ValueError whose message mentions "on or before".
    """
    with pytest.raises(ValueError, match="on or before"):
        tools.get_daily_values("USGS-08279500", "00060", "2024-02-01", "2024-01-01")


def test_daily_sorts_dates_and_summarizes(fake_api, daily_feature):
    """
    What it checks: rows are sorted oldest-first and the summary and counts are right.
    Input:    fake data given out of order: Jan 3 = 30, Jan 1 = 10, Jan 2 = 20.
    Expected: dates in order Jan 1, Jan 2, Jan 3; summary min 10.0 / max 30.0 / mean 20.0;
              unit "ft^3/s"; returned 3 and total_matched 3; truncated False; no "note".
    """
    fake_api.data["daily"] = [daily_feature("2024-01-03", "30"),
                              daily_feature("2024-01-01", "10"),
                              daily_feature("2024-01-02", "20")]
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-03")
    assert [row["date"] for row in result["values"]] == ["2024-01-01", "2024-01-02", "2024-01-03"]
    assert result["summary"] == {"min": 10.0, "max": 30.0, "mean": 20.0}
    assert result["unit"] == "ft^3/s"
    assert result["returned"] == 3 and result["total_matched"] == 3
    assert result["truncated"] is False and "note" not in result


def test_daily_ignores_blank_values_in_summary(fake_api, daily_feature):
    """
    What it checks: blank or non-numeric values stay in the list (as None) but don't affect the summary.
    Input:    four days: 10, None, "" (empty), "abc".
    Expected: returned 4; values [10.0, None, None, None]; summary uses only the 10
              (min = max = mean = 10.0).
    """
    fake_api.data["daily"] = [daily_feature("2024-01-01", "10"),
                              daily_feature("2024-01-02", None),
                              daily_feature("2024-01-03", ""),
                              daily_feature("2024-01-04", "abc")]
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-04")
    assert result["returned"] == 4
    assert result["summary"] == {"min": 10.0, "max": 10.0, "mean": 10.0}
    assert [row["value"] for row in result["values"]] == [10.0, None, None, None]


def test_daily_with_no_numeric_values_has_no_summary(fake_api, daily_feature):
    """
    What it checks: if no value is a number, the summary is None instead of crashing on an empty list.
    Input:    one day whose value is None.
    Expected: summary is None.
    """
    fake_api.data["daily"] = [daily_feature("2024-01-01", None)]
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-01")
    assert result["summary"] is None


def test_daily_with_no_records(fake_api):
    """
    What it checks: a range with no data gives an empty result, not an error.
    Input:    the fake API has no daily records at all.
    Expected: returned 0; values []; summary None; unit None.
    """
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-31")
    assert result["returned"] == 0 and result["values"] == []
    assert result["summary"] is None and result["unit"] is None


def test_daily_flags_truncated_results(fake_api, daily_feature):
    """
    What it checks: when the data was cut off, the result says so and tells the agent what to do.
    Input:    the fake API reports truncated=True; one record is returned.
    Expected: truncated is True and the result contains a "note".
    """
    fake_api.data["daily"] = [daily_feature("2024-01-01", "10")]
    fake_api.truncated = True
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-12-31")
    assert result["truncated"] is True and "note" in result


def test_daily_keeps_approval_status(fake_api, daily_feature):
    """
    What it checks: the approval status (approved vs. provisional "Working" data) reaches the caller unchanged.
    Input:    one record whose approval is "Working".
    Expected: the returned row's approval is ["Working"].
    """
    fake_api.data["daily"] = [daily_feature("2024-01-01", "10", approval="Working")]
    result = tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-01")
    assert result["values"][0]["approval"] == ["Working"]


def test_daily_sends_the_right_request(fake_api):
    """
    What it checks: the API is asked for the right collection with exactly the right filters.
    Input:    get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-31").
    Expected: collection "daily"; row limit tools.MAX_RAW_ROWS; filters:
              monitoring_location_id "USGS-08279500", parameter_code "00060",
              datetime "2024-01-01/2024-01-31", statistic_id "00003" (the default: daily mean).
    """
    tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-31")
    call = fake_api.calls[0]
    assert call["collection"] == "daily"
    assert call["max_rows"] == tools.MAX_RAW_ROWS
    assert call["params"] == {"monitoring_location_id": "USGS-08279500", "parameter_code": "00060",
                              "datetime": "2024-01-01/2024-01-31", "statistic_id": "00003"}


def test_daily_omits_statistic_when_none(fake_api):
    """
    What it checks: passing statistic_id=None leaves that filter out of the request.
    Input:    get_daily_values(..., statistic_id=None).
    Expected: the request parameters do not contain "statistic_id".
    """
    tools.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-31", statistic_id=None)
    assert "statistic_id" not in fake_api.calls[0]["params"]


# ---------- get_monthly_summary ----------

def test_monthly_groups_days_by_month(fake_api, daily_feature):
    """
    What it checks: daily values are grouped into months, with correct mean, min, max and day count.
    Input:    Feb 1 = 40; Jan 2 = 20; Jan 1 = 10; Jan 3 = blank (ignored). Years 2024 to 2024.
    Expected: two months, in order:
              2024-01 -> mean 15.0, min 10.0, max 20.0, days 2 (the blank day isn't counted)
              2024-02 -> mean 40.0, min 40.0, max 40.0, days 1
    """
    fake_api.data["daily"] = [daily_feature("2024-02-01", "40"),
                              daily_feature("2024-01-02", "20"),
                              daily_feature("2024-01-01", "10"),
                              daily_feature("2024-01-03", None)]   # blank: ignored
    result = tools.get_monthly_summary("USGS-08279500", "00060", 2024, 2024)
    assert result["months"] == [
        {"month": "2024-01", "mean": 15.0, "min": 10.0, "max": 20.0, "days": 2},
        {"month": "2024-02", "mean": 40.0, "min": 40.0, "max": 40.0, "days": 1},
    ]


def test_monthly_reports_statuses_seen(fake_api, daily_feature):
    """
    What it checks: the result lists each distinct approval status found, so provisional data is visible.
    Input:    one "Approved" day (Jan) and one "Working" day (Feb).
    Expected: statuses_seen == ["Approved", "Working"] (alphabetical).
    """
    fake_api.data["daily"] = [daily_feature("2024-01-01", "10", approval="Approved"),
                              daily_feature("2024-02-01", "20", approval="Working")]
    result = tools.get_monthly_summary("USGS-08279500", "00060", 2024, 2024)
    assert result["statuses_seen"] == ["Approved", "Working"]


def test_monthly_requests_whole_years(fake_api):
    """
    What it checks: a range of years is turned into a full date range, with the larger row limit.
    Input:    get_monthly_summary(..., start_year=2020, end_year=2022).
    Expected: the API request uses datetime "2020-01-01/2022-12-31" and row limit tools.MAX_SUMMARY_ROWS.
    """
    tools.get_monthly_summary("USGS-08279500", "00060", 2020, 2022)
    call = fake_api.calls[0]
    assert call["params"]["datetime"] == "2020-01-01/2022-12-31"
    assert call["max_rows"] == tools.MAX_SUMMARY_ROWS


def test_monthly_rejects_backwards_years():
    """
    What it checks: an end year before the start year is an error.
    Input:    start_year 2022, end_year 2020.
    Expected: a ValueError whose message mentions "on or before".
    """
    with pytest.raises(ValueError, match="on or before"):
        tools.get_monthly_summary("USGS-08279500", "00060", 2022, 2020)


def test_monthly_with_no_records(fake_api):
    """
    What it checks: no data gives an empty month list, not an error.
    Input:    the fake API has no daily records; years 2020 to 2021.
    Expected: months == [].
    """
    assert tools.get_monthly_summary("USGS-08279500", "00060", 2020, 2021)["months"] == []


# ---------- get_latest ----------

def test_latest_returns_converted_observations(fake_api):
    """
    What it checks: a latest reading comes back with its parameter code, a numeric value and its approval status.
    Input:    one fake record: parameter 00060, value "123", approval "Provisional".
    Expected: parameter_code "00060"; value 123.0 (a number, not text); approval ["Provisional"].
    """
    fake_api.data["latest-continuous"] = [{"properties": {
        "parameter_code": "00060", "time": "2024-05-01T12:00:00+00:00", "value": "123",
        "unit_of_measure": "ft^3/s", "approvals_status": ["Provisional"], "qualifier": None}}]
    obs = tools.get_latest("USGS-08279500", "00060")["observations"][0]
    assert obs["parameter_code"] == "00060" and obs["value"] == 123.0
    assert obs["approval"] == ["Provisional"]


def test_latest_request_filters(fake_api):
    """
    What it checks: the parameter filter is sent only when a parameter was given.
    Input:    get_latest("USGS-08279500") then get_latest("USGS-08279500", "00060").
    Expected: the first request has only {"monitoring_location_id": "USGS-08279500"};
              the second adds parameter_code "00060" and goes to the "latest-continuous" collection.
    """
    tools.get_latest("USGS-08279500")
    assert fake_api.calls[0]["params"] == {"monitoring_location_id": "USGS-08279500"}
    tools.get_latest("USGS-08279500", "00060")
    assert fake_api.calls[1]["params"]["parameter_code"] == "00060"
    assert fake_api.calls[1]["collection"] == "latest-continuous"


def test_latest_with_no_data(fake_api):
    """
    What it checks: a site with no recent readings gives an empty list, not an error.
    Input:    the fake API has no "latest-continuous" records.
    Expected: observations == [].
    """
    assert tools.get_latest("USGS-08279500")["observations"] == []
