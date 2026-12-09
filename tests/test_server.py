"""
Tests for server.py (the layer that exposes the tools to the agent).

Two things are checked:
  1. _run turns expected errors into readable {"error": ...} results instead of crashes.
  2. Each tool wrapper in server.py lists its arguments in the same order as the real
     function in tools.py (a mismatch once scrambled find_sites' inputs).
"""
import inspect
import runpy
import sys

import pytest

from usgs_water_mcp import server, tools
from usgs_water_mcp.client import USGSError

# The six tools the server exposes.
TOOL_NAMES = ["find_sites", "list_series", "lookup_parameter",
              "get_daily_values", "get_monthly_summary", "get_latest"]


def test_run_passes_results_through():
    """
    What it checks: when the wrapped function works, _run returns its result unchanged.
    Input:    _run(lambda x: {"x": x}, 5)  (a function that returns {"x": 5})
    Expected: {"x": 5}
    """
    assert server._run(lambda x: {"x": x}, 5) == {"x": 5}


@pytest.mark.parametrize("error", [USGSError("api down"), ValueError("bad date"),
                                   FileNotFoundError("no cache")])
def test_run_turns_expected_errors_into_messages(error):
    """
    What it checks: known error types become a readable result instead of crashing the tool.
    Input:    a function that raises each of these in turn:
              USGSError("api down"), ValueError("bad date"), FileNotFoundError("no cache").
    Expected: _run returns {"error": "<the error's message>"}, e.g. {"error": "api down"}.
    """
    def failing():
        """Always raise the error being tested."""
        raise error

    assert server._run(failing) == {"error": str(error)}


@pytest.mark.parametrize("name", TOOL_NAMES)
def test_wrapper_arguments_match_tool_function(name):
    """
    What it checks: a wrapper in server.py and its function in tools.py take the same arguments
              in the same order (the wrapper's list must match the start of the function's list).
              This matters because the wrapper passes values along by position, so a mismatch
              silently puts a value in the wrong slot. That caused a real bug with find_sites.
    Input:    each of the six tool names, one test run per name.
    Expected: the wrapper's argument names equal the first N argument names of tools.<name>.
    """
    wrapper = getattr(server, name)
    if not callable(wrapper):
        pytest.skip("The SDK replaced this function with a non-callable object")
    wrapper_args = list(inspect.signature(wrapper).parameters)               # e.g. ["site_id", "parameter_code", ...]
    tool_args = list(inspect.signature(getattr(tools, name)).parameters)
    assert tool_args[:len(wrapper_args)] == wrapper_args


def test_server_wrappers_forward_arguments(monkeypatch):
    """Each MCP wrapper passes its public inputs to the matching tools function."""
    calls = {}

    def recording(name):
        def fn(*args, **kwargs):
            calls[name] = (args, kwargs)
            return {"tool": name}
        return fn

    for name in TOOL_NAMES:
        monkeypatch.setattr(tools, name, recording(name))

    assert server.find_sites(county="Rio Arriba", limit=5, offset=2) == {"tool": "find_sites"}
    assert server.list_series("USGS-08279500") == {"tool": "list_series"}
    assert server.lookup_parameter("discharge") == {"tool": "lookup_parameter"}
    assert server.get_daily_values("USGS-08279500", "00060", "2024-01-01", "2024-01-31") == {"tool": "get_daily_values"}
    assert server.get_monthly_summary("USGS-08279500", "00060", 2020, 2022) == {"tool": "get_monthly_summary"}
    assert server.get_latest("USGS-08279500", "00060") == {"tool": "get_latest"}

    assert calls["find_sites"][1] == {
        "county": "Rio Arriba", "site_type": None, "name_contains": None,
        "agency": None, "has_data_only": True, "limit": 5, "offset": 2,
    }
    assert calls["list_series"][1] == {"site_id": "USGS-08279500"}
    assert calls["lookup_parameter"][1] == {"query": "discharge"}
    assert calls["get_daily_values"][1]["statistic_id"] == "00003"
    assert calls["get_monthly_summary"][1]["end_year"] == 2022
    assert calls["get_latest"][1] == {"site_id": "USGS-08279500", "parameter_code": "00060"}


def test_server_main_starts_stdio_transport(monkeypatch):
    """The server entry point starts MCP with the stdio transport."""
    calls = []
    monkeypatch.setattr(server.mcp, "run", lambda **kwargs: calls.append(kwargs))
    server.main()
    assert calls == [{"transport": "stdio"}]


def test_server_module_entry_point(monkeypatch):
    """Running server.py as a module reaches the stdio entry point."""
    calls = []
    monkeypatch.setattr(server.MCPServer, "run", lambda self, **kwargs: calls.append(kwargs))
    sys.modules.pop("usgs_water_mcp.server", None)
    runpy.run_module("usgs_water_mcp.server", run_name="__main__")
    assert calls == [{"transport": "stdio"}]
