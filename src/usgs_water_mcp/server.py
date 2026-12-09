"""
server.py - the MCP server itself. This is what the agent connects to.

It registers six tools, each a thin wrapper around a function in tools.py:
  find_sites, list_series, lookup_parameter     (read the local cache)
  get_daily_values, get_monthly_summary, get_latest   (fetch live data from USGS)

The text inside each tool's triple quotes is what the agent reads to decide
which tool to use and what to pass in, so it describes every input and output.

Run it with the command `usgs-water-mcp` (it talks to the agent over standard input/output).
"""
import logging
import sys

from mcp.server.mcpserver import MCPServer

from . import tools
from .client import USGSError

# Logs MUST go to stderr. With the stdio connection, stdout carries the protocol
# messages, so a stray print() or stdout log line would corrupt the connection.
logging.basicConfig(stream=sys.stderr, level=logging.INFO)

mcp = MCPServer("usgs-water")


def _run(fn, *args, **kwargs):
    """
    Run a tool function, turning expected failures into a readable result instead of a crash.

    Input:  fn     - the function from tools.py to run
            args, kwargs - the arguments to pass it. The tool wrappers below pass them
                     by name, so a change in argument order can't silently put a value
                     in the wrong place.
    Output: whatever fn returns; or {"error": "<message>"} if fn raises a USGSError
            (API trouble), FileNotFoundError (cache not built) or ValueError (bad input).
    """
    try:
        return fn(*args, **kwargs)
    except (USGSError, FileNotFoundError, ValueError) as exc:
        return {"error": str(exc)}


@mcp.tool()
def find_sites(county: str | None = None, site_type: str | None = None,
               name_contains: str | None = None, agency: str | None = None,
               has_data_only: bool = True, limit: int = 100, offset: int = 0) -> dict:
    """Search New Mexico monitoring locations (stream gauges, wells, springs) in the local cache.
    Start here to find the site_id the other tools need.

    Args:
        county: part of a county name, e.g. 'rio arriba' (optional)
        site_type: part of a site type, e.g. 'stream' or 'well' (optional)
        name_contains: part of the site name, e.g. 'embudo' (optional)
        agency: exact agency code, e.g. 'USGS' (optional)
        has_data_only: if true (default), hide sites that have no data series
        limit: sites per page, 1 to 100
        offset: number of matching sites to skip before this page (default 0)

    Returns: {"count", "sites", "offset", "limit", "has_more", "next_offset"}.
    Pass next_offset as offset to fetch the next page. Site IDs look like
    USGS-08279500 (agency-number)."""
    return _run(tools.find_sites, county=county, site_type=site_type,
                name_contains=name_contains, agency=agency,
                has_data_only=has_data_only, limit=limit, offset=offset)


@mcp.tool()
def list_series(site_id: str) -> dict:
    """List what data exists at a site. Call this before requesting values.

    Args:
        site_id: e.g. 'USGS-08279500'

    Returns: {"site_id": ..., "series": [{"parameter_code", "parameter_name", "units",
    "statistic_id", "computation_period", "computation", "begin", "end"}]}, one entry
    per data series, with the dates it covers. Empty (with a note) if the site has none."""
    return _run(tools.list_series, site_id=site_id)


@mcp.tool()
def lookup_parameter(query: str) -> dict:
    """Find a USGS parameter code by name, e.g. 'discharge', 'gage height', 'temperature'.

    Args:
        query: part of a parameter name (any case), or an exact code like '00060'

    Returns: {"matches": [{"code", "name", "units"}]}; empty if nothing matched."""
    return _run(tools.lookup_parameter, query=query)


@mcp.tool()
def get_daily_values(site_id: str, parameter_code: str, start: str, end: str,
                     statistic_id: str = "00003") -> dict:
    """Daily values for one site and parameter between two dates. Best for ranges of up to a
    few years; for longer periods use get_monthly_summary.

    Args:
        site_id: e.g. 'USGS-08279500'
        parameter_code: e.g. '00060' (discharge); find codes with lookup_parameter
        start: first date, YYYY-MM-DD
        end: last date, YYYY-MM-DD
        statistic_id: '00003' mean (default), '00001' max, '00002' min

    Returns: {"unit", "returned", "total_matched", "truncated", "summary": {"min", "max",
    "mean"}, "values": [{"date", "value", "unit", "approval", "qualifier"}]}, oldest first.
    "approval" shows whether data is approved or provisional (still subject to revision)."""
    return _run(tools.get_daily_values, site_id=site_id, parameter_code=parameter_code,
                start=start, end=end, statistic_id=statistic_id)


@mcp.tool()
def get_monthly_summary(site_id: str, parameter_code: str, start_year: int,
                        end_year: int, statistic_id: str = "00003") -> dict:
    """Monthly mean/min/max computed from daily values across a range of years.
    Use for long historical comparisons (e.g. this year vs. the record).

    Args:
        site_id: e.g. 'USGS-08279500'
        parameter_code: e.g. '00060' (discharge)
        start_year: first year, e.g. 2020
        end_year: last year, e.g. 2022
        statistic_id: '00003' mean (default), '00001' max, '00002' min

    Returns: {"unit", "months": [{"month": "2024-01", "mean", "min", "max", "days"}],
    "truncated", "statuses_seen"}. If "truncated" is true, the range was too long and
    some months are missing; use a shorter range."""
    return _run(tools.get_monthly_summary, site_id=site_id, parameter_code=parameter_code,
                start_year=start_year, end_year=end_year, statistic_id=statistic_id)


@mcp.tool()
def get_latest(site_id: str, parameter_code: str | None = None) -> dict:
    """Most recent automated (continuous) reading at a site. Recent readings are usually
    provisional and subject to revision.

    Args:
        site_id: e.g. 'USGS-08279500'
        parameter_code: optional, e.g. '00060'; leave out to get every recent reading

    Returns: {"site_id": ..., "observations": [{"parameter_code", "date", "value", "unit",
    "approval", "qualifier"}]}; the list is empty if the site has no recent readings."""
    return _run(tools.get_latest, site_id=site_id, parameter_code=parameter_code)


def main() -> None:
    """Start the server, talking to the agent over standard input/output. Takes and returns nothing."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
