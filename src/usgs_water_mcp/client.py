"""
client.py - talks to the USGS Water Data API.

This is the ONLY file that knows USGS web addresses, so if the API changes,
this is the only place to update.

What it provides to the rest of the project:
  fetch_items(...)  download records from one API collection, following "next page" links
  flatten(...)      turn one API record into a simple flat dictionary
  USGSError         the single error type raised when anything goes wrong

Used by: tools.py (live measurements) and ingest.py (building the local cache).
"""
import os
import time

import httpx

BASE_URL = "https://api.waterdata.usgs.gov/ogcapi/v1"  # start of every API address
PAGE_SIZE = 1000                                       # records requested per page (check the API docs for the maximum)
RETRY_STATUS = {429, 500, 502, 503, 504}               # temporary failures worth retrying (rate limit / server trouble)


class USGSError(Exception):
    """Raised for any failure talking to the USGS API (missing key, network trouble, error response)."""


# One shared web client for every request. It reuses connections and gives up after 30 seconds.
_http = httpx.Client(timeout=30.0)


def _get(url: str, params: dict | None = None, retries: int = 3) -> dict:
    """
    Make one web request to the API and return its JSON answer.

    Input:  url     - full web address; it may already have a query string
                      (for example a "next page" link that contains offset=1000)
            params  - extra filters to add to the request, e.g. {"limit": 1000} (optional)
            retries - how many times to retry after a temporary failure (default 3)
    Output: the API's JSON response, as a dictionary.
    Errors: raises USGSError if the API key is missing, the network fails, or the API
            answers with an error. Temporary failures are retried first, waiting
            1, 2, then 4 seconds between attempts.
    """
    key = os.environ.get("USGS_API_KEY")
    if not key:
        raise USGSError("USGS_API_KEY environment variable is not set.")

    # Add our parameters (plus the key and JSON format) to whatever the URL already has.
    # This keeps the offset/limit already present in "next page" links.
    full_url = httpx.URL(url).copy_merge_params(
        {**(params or {}), "f": "json", "api_key": key}
    )

    for attempt in range(retries + 1):
        is_last_attempt = attempt == retries
        try:
            response = _http.get(full_url)
        except httpx.TransportError as exc:
            if is_last_attempt:
                # The exception may contain the full URL, including api_key. Suppress its chain and report only the type.
                raise USGSError(f"Network error: {type(exc).__name__}") from None
        else:
            if response.status_code == 200:
                return response.json()
            # Give up now on errors that won't fix themselves (like 404), or when out of retries.
            if response.status_code not in RETRY_STATUS or is_last_attempt:
                raise USGSError(f"USGS API returned HTTP {response.status_code}")
        time.sleep(2 ** attempt)  # wait before trying again: 1s, 2s, 4s


def fetch_items(collection: str, params: dict, max_rows: int) -> tuple[list, int | None, bool]:
    """
    Download records from one API collection, following "next page" links until done.

    Input:  collection - the collection's name, e.g. "daily" or "monitoring-locations"
            params     - filters, e.g. {"monitoring_location_id": "USGS-08279500"}
            max_rows   - stop after this many records
    Output: a 3-part result (records, total_matched, truncated):
              records       - list of API records (at most max_rows)
              total_matched - how many records match in total, or None if the API doesn't say
              truncated     - True if more matching records exist than were returned
    """
    url = f"{BASE_URL}/collections/{collection}/items"
    page_params = {**params, "limit": min(PAGE_SIZE, max_rows)}  # records to ask for per page
    features, total = [], None

    while url and len(features) < max_rows:
        data = _get(url, page_params)
        total = data.get("numberMatched", total)
        page = data.get("features", [])
        if not page:        # an empty page means there is nothing more to fetch
            url = None
            break
        features.extend(page)
        # The API lists the next page's address in "links"; no such link means we are done.
        url = next((link["href"] for link in data.get("links", []) if link.get("rel") == "next"), None)
        page_params = None  # a "next page" link already contains every parameter it needs

    # More data exists if a next page remains, or if a page overshot max_rows.
    truncated = url is not None or len(features) > max_rows
    return features[:max_rows], total, truncated


def flatten(feature: dict) -> dict:
    """
    Turn one API record (GeoJSON format) into a single flat dictionary.

    Input:  a record such as {"id": "A", "properties": {"x": 1}, "geometry": {"coordinates": [-105.9, 36.2]}}
    Output: the record's properties plus three extra keys:
              _id  - the record's id
              _lon - longitude (None if the record has no location)
              _lat - latitude  (None if the record has no location)
            e.g. {"x": 1, "_id": "A", "_lon": -105.9, "_lat": 36.2}
            The original record is not modified.
    """
    flat = dict(feature.get("properties") or {})  # copy, so the original stays untouched
    coordinates = (feature.get("geometry") or {}).get("coordinates") or [None, None]
    flat["_id"] = feature.get("id")
    flat["_lon"], flat["_lat"] = coordinates[0], coordinates[1]  # GeoJSON lists longitude first
    return flat
