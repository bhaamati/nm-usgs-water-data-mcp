"""
Tests for client.py (the code that talks to the USGS API).

No test here uses the real internet. Each one swaps in a fake web server
(use_fake_server) that returns whatever response the test wants.
Topics: building requests, retrying failures, error messages, pagination, flatten().
"""
import httpx
import pytest

from usgs_water_mcp import client
from usgs_water_mcp.client import USGSError


def use_fake_server(monkeypatch, handler):
    """
    Route the client's web requests to `handler` (a function we write) instead of the internet.

    Input:  handler(request) -> httpx.Response, deciding what the fake server answers.
    Also removes the real waiting between retries so the tests run instantly.
    """
    monkeypatch.setattr(client, "_http", httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(client.time, "sleep", lambda seconds: None)  # skip retry waiting


# ---------- single requests (client._get) ----------

def test_missing_api_key_is_reported(monkeypatch):
    """
    What it checks: the client refuses to run when no API key is set.
    Input:    the USGS_API_KEY environment variable is removed; _get is called.
    Expected: a USGSError whose message mentions USGS_API_KEY.
    """
    monkeypatch.delenv("USGS_API_KEY")
    with pytest.raises(USGSError, match="USGS_API_KEY"):
        client._get("https://example.org/items")


def test_request_includes_key_and_json_format(monkeypatch):
    """
    What it checks: every request carries the API key and asks for JSON, alongside the caller's own parameters.
    Input:    _get("https://example.org/items", {"limit": 5}); the fake server replies {"ok": True}.
    Expected: _get returns {"ok": True}, and the request the server saw had
              api_key=test-key-123, f=json and limit=5 (parameters travel as text, hence "5").
    """
    seen = []   # the fake server stores each request's query parameters here

    def handler(request):
        """Remember the request's query parameters and reply with a tiny JSON body."""
        seen.append(request.url.params)
        return httpx.Response(200, json={"ok": True})

    use_fake_server(monkeypatch, handler)
    assert client._get("https://example.org/items", {"limit": 5}) == {"ok": True}
    assert seen[0]["api_key"] == "test-key-123"
    assert seen[0]["f"] == "json" and seen[0]["limit"] == "5"


def test_existing_query_string_is_kept(monkeypatch):
    """
    What it checks: adding the API key must not erase parameters already in the URL.
              (Pagination "next" links arrive as full URLs with offset and limit already attached.)
    Input:    _get("https://example.org/items?offset=1000&limit=1000")
    Expected: the server sees offset=1000 AND api_key=test-key-123.
    """
    seen = []

    def handler(request):
        """Remember the query parameters."""
        seen.append(request.url.params)
        return httpx.Response(200, json={})

    use_fake_server(monkeypatch, handler)
    client._get("https://example.org/items?offset=1000&limit=1000")
    assert seen[0]["offset"] == "1000" and seen[0]["api_key"] == "test-key-123"


def test_temporary_errors_are_retried(monkeypatch):
    """
    What it checks: a "too many requests" error (HTTP 429) is retried instead of failing.
    Input:    the fake server answers 429 the first time and 200 {"ok": True} the second time.
    Expected: _get returns {"ok": True} and the server received exactly 2 requests.
    """
    calls = []

    def handler(request):
        """Fail the first time, succeed the second."""
        calls.append(request)
        return httpx.Response(429) if len(calls) == 1 else httpx.Response(200, json={"ok": True})

    use_fake_server(monkeypatch, handler)
    assert client._get("https://example.org/items") == {"ok": True}
    assert len(calls) == 2


def test_persistent_server_error_gives_up(monkeypatch):
    """
    What it checks: the client doesn't retry forever when the server keeps failing.
    Input:    the fake server always answers HTTP 500.
    Expected: a USGSError mentioning "HTTP 500", after exactly 4 attempts (1 try + 3 retries).
    """
    calls = []

    def handler(request):
        """Always fail with a 500."""
        calls.append(request)
        return httpx.Response(500)

    use_fake_server(monkeypatch, handler)
    with pytest.raises(USGSError, match="HTTP 500"):
        client._get("https://example.org/items")
    assert len(calls) == 4


def test_client_errors_are_not_retried(monkeypatch):
    """
    What it checks: errors that won't fix themselves (like 404 "not found") fail immediately.
    Input:    the fake server always answers HTTP 404.
    Expected: a USGSError mentioning "HTTP 404", after exactly 1 attempt (no retries).
    """
    calls = []

    def handler(request):
        """Always reply 404."""
        calls.append(request)
        return httpx.Response(404)

    use_fake_server(monkeypatch, handler)
    with pytest.raises(USGSError, match="HTTP 404"):
        client._get("https://example.org/items")
    assert len(calls) == 1


def test_network_error_message_does_not_leak_the_key(monkeypatch):
    """
    What it checks: if the connection fails, the error message must NOT contain the API key
              (the key is part of the request URL, and some exception messages repeat the URL).
    Input:    the fake server raises a connection error whose text includes "test-key-123".
    Expected: a USGSError is raised, and neither its message nor traceback chain contains the key.
    """
    def handler(request):
        """Simulate a dropped connection whose message includes the key."""
        raise httpx.ConnectError("could not connect, key=test-key-123")

    use_fake_server(monkeypatch, handler)
    with pytest.raises(USGSError) as problem:
        client._get("https://example.org/items")
    assert "test-key-123" not in str(problem.value)
    assert problem.value.__cause__ is None


def test_http_error_body_does_not_leak_the_key(monkeypatch):
    """
    What it checks: an HTTP error body is not copied into the exception, even if it echoes the API key.
    Input:    the fake server answers 404 with text containing "test-key-123".
    Expected: a USGSError is raised containing only the HTTP status.
    """
    def handler(request):
        """Echo the API key in an error body."""
        return httpx.Response(404, text="invalid key=test-key-123")

    use_fake_server(monkeypatch, handler)
    with pytest.raises(USGSError, match="HTTP 404") as problem:
        client._get("https://example.org/items")
    assert "test-key-123" not in str(problem.value)


# ---------- pagination (client.fetch_items) ----------

def make_two_page_server():
    """
    Build a fake server that holds 4 records split across 2 pages, linked by a "next" link.

    Page 1 (no offset in the URL): records id 1 and 2, plus a next link to offset=2.
    Page 2 (offset=2):             records id 3 and 4, and no next link.
    Output: (handler, paths); `paths` lists the URL path of every request received.
    """
    paths = []

    def handler(request):
        """Return page 2 when asked for offset=2, otherwise page 1 with a link to page 2."""
        paths.append(request.url.path)
        if request.url.params.get("offset") == "2":
            return httpx.Response(200, json={"features": [{"id": 3}, {"id": 4}],
                                             "links": [], "numberMatched": 4})
        next_link = f"{client.BASE_URL}/collections/daily/items?offset=2"
        return httpx.Response(200, json={"features": [{"id": 1}, {"id": 2}], "numberMatched": 4,
                                         "links": [{"rel": "self", "href": "https://x"},
                                                   {"rel": "next", "href": next_link}]})

    return handler, paths


def test_fetch_items_follows_next_links(monkeypatch):
    """
    What it checks: all pages are collected, in order, by following "next" links.
    Input:    fetch_items("daily", {}, max_rows=100) against the two-page fake server.
    Expected: records with ids [1, 2, 3, 4]; total = 4; truncated = False;
              the first request went to /ogcapi/v1/collections/daily/items.
    """
    handler, paths = make_two_page_server()
    use_fake_server(monkeypatch, handler)
    features, total, truncated = client.fetch_items("daily", {}, max_rows=100)
    assert [f["id"] for f in features] == [1, 2, 3, 4]
    assert total == 4 and truncated is False
    assert paths[0] == "/ogcapi/v1/collections/daily/items"


def test_fetch_items_stops_at_max_rows(monkeypatch):
    """
    What it checks: the row limit is respected, and the result is flagged as cut off.
    Input:    max_rows=3 while the server holds 4 records.
    Expected: exactly 3 records returned, truncated = True.
    """
    handler, _ = make_two_page_server()
    use_fake_server(monkeypatch, handler)
    features, _, truncated = client.fetch_items("daily", {}, max_rows=3)
    assert len(features) == 3 and truncated is True


def test_fetch_items_exact_page_boundary(monkeypatch):
    """
    What it checks: stopping exactly at the end of page 1 still reports that more data exists.
    Input:    max_rows=2, which equals the size of page 1 (page 2 still exists).
    Expected: 2 records returned, truncated = True (because a "next" link remained).
    """
    handler, _ = make_two_page_server()
    use_fake_server(monkeypatch, handler)
    features, _, truncated = client.fetch_items("daily", {}, max_rows=2)
    assert len(features) == 2 and truncated is True


def test_fetch_items_empty_result(monkeypatch):
    """
    What it checks: a search with no matching records returns an empty result, not an error.
    Input:    the fake server answers {"features": [], "links": []}.
    Expected: ([], None, False): no records, no total count given, not truncated.
    """
    use_fake_server(monkeypatch, lambda request: httpx.Response(200, json={"features": [], "links": []}))
    assert client.fetch_items("daily", {}, max_rows=10) == ([], None, False)


# ---------- flatten (client.flatten) ----------

def test_flatten_merges_properties_id_and_coordinates():
    """
    What it checks: flatten turns one API record into one plain dictionary.
    Input:    {"id": "A", "properties": {"x": 1}, "geometry": {"coordinates": [-105.9, 36.2]}}
    Expected: {"x": 1, "_id": "A", "_lon": -105.9, "_lat": 36.2}
              (the properties, plus the id and the coordinates; longitude comes first in GeoJSON)
    """
    feature = {"id": "A", "properties": {"x": 1}, "geometry": {"coordinates": [-105.9, 36.2]}}
    assert client.flatten(feature) == {"x": 1, "_id": "A", "_lon": -105.9, "_lat": 36.2}


def test_flatten_handles_missing_parts():
    """
    What it checks: a record with no properties and no location doesn't crash flatten.
    Input:    {"id": "B", "properties": None, "geometry": None}
    Expected: {"_id": "B", "_lon": None, "_lat": None}
    """
    flat = client.flatten({"id": "B", "properties": None, "geometry": None})
    assert flat == {"_id": "B", "_lon": None, "_lat": None}


def test_flatten_does_not_change_the_original():
    """
    What it checks: flatten works on a copy, so the caller's record is left untouched.
    Input:    a record whose properties are {"x": 1}; flatten is called on it.
    Expected: afterwards the original properties are still exactly {"x": 1}
              (no _id, _lon or _lat keys were added to it).
    """
    feature = {"id": "A", "properties": {"x": 1}}
    client.flatten(feature)
    assert feature["properties"] == {"x": 1}
