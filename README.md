# usgs-water-mcp

An [MCP](https://modelcontextprotocol.io) server that gives AI assistants access to **USGS water data for New Mexico**:
stream gauges, wells and springs, with daily streamflow, gage height, groundwater levels and more.
Some gauges have records going back to the 1800s.

It is built on USGS's modern Water Data API (`api.waterdata.usgs.gov`), because the older `waterservices.usgs.gov`
endpoints are being retired.

## How it works

```
AI assistant  <--MCP-->  usgs-water-mcp  --live requests-->  USGS Water Data API
                              |
                              +--reads-->  local cache (DuckDB file)
```

- **Local cache.** A small database of the catalog: which sites exist, what data series each has, and what parameter
  codes mean. It makes searching instant. You build it once with `usgs-water-ingest`.
- **Live data.** The actual measurements (daily values, latest readings) are fetched from USGS each time a tool is called.
  They are not stored.

## Requirements

- Python 3.11 or newer
- A free USGS Water Data API key
- Packages (installed for you): `mcp` (v2), `httpx`, `duckdb`

## Install

```bash
git clone <your repo>   # or open the project folder
cd usgs-water-mcp
python3 -m venv .venv && source .venv/bin/activate   # or use a conda environment
pip install -e ".[dev]"
```

This creates two commands: `usgs-water-ingest` (builds the cache) and `usgs-water-mcp` (runs the server).
`[dev]` adds `pytest` for the tests.

## Setup

**1. Set your API key** in the terminal where you will run things:

```bash
export USGS_API_KEY="your-key-here"
```

**2. Build the cache** (once, then occasionally to refresh):

```bash
usgs-water-ingest
```

It downloads parameter codes, then New Mexico sites, then data series. The last step can take several minutes and prints
nothing until it finishes. You should see lines like `sites: 12345 (truncated=False)` and finally `done`.
Re-running is safe; it updates rows instead of duplicating them.

## Tools

The server offers six tools. Three read the local cache (instant), and three fetch live data from USGS.

| Tool | Source | What it does |
|---|---|---|
| `find_sites` | cache | Search monitoring locations by county, type, name or agency |
| `list_series` | cache | List what data exists at a site, and over what dates |
| `lookup_parameter` | cache | Find a parameter code by name (e.g. "discharge" gives `00060`) |
| `get_daily_values` | live | Daily values for one site and parameter between two dates |
| `get_monthly_summary` | live | Monthly mean/min/max over a range of years |
| `get_latest` | live | The most recent automated reading at a site |

**Typical order:** `lookup_parameter` (find the code), `find_sites` (find the site), `list_series` (confirm the data and dates exist),
then `get_daily_values` or `get_monthly_summary`.

Site IDs look like `USGS-08279500`: an agency prefix, a hyphen, and a number. Not every site is run by USGS.

### `find_sites`

Search New Mexico monitoring locations in the cache.

| Argument | Meaning | Default |
|---|---|---|
| `county` | Part of a county name, e.g. `rio arriba` (any case) | any |
| `site_type` | Part of a site type, e.g. `stream` or `well` | any |
| `name_contains` | Part of the site name, e.g. `embudo` | any |
| `agency` | Exact agency code, e.g. `USGS` | any |
| `has_data_only` | Hide sites that have no data series | `true` |
| `limit` | Most sites to return (kept between 1 and 100) | `25` |

Returns `{"count": n, "sites": [{"site_id", "agency_code", "name", "site_type", "county", "lat", "lon"}]}`, sorted by name.

### `list_series`

List every data series at one site.

| Argument | Meaning |
|---|---|
| `site_id` | e.g. `USGS-08279500` |

Returns `{"site_id", "series": [{"parameter_code", "parameter_name", "units", "statistic_id", "computation_period", "computation", "begin", "end"}]}`.
If the site has no series (or doesn't exist), `series` is empty and a `note` explains the ID format.

### `lookup_parameter`

Find parameter codes by name or by exact code.

| Argument | Meaning |
|---|---|
| `query` | Part of a name in any case (e.g. `discharge`, `gage height`), or an exact code like `00060` |

Returns `{"matches": [{"code", "name", "units"}]}` (up to 15). An empty list means nothing matched.
Common codes: `00060` discharge, `00065` gage height, `72019` depth to water level. Confirm with this tool.

### `get_daily_values`

Daily values for one site and parameter between two dates. Best for ranges of up to a few years.

| Argument | Meaning | Default |
|---|---|---|
| `site_id` | e.g. `USGS-08279500` | required |
| `parameter_code` | e.g. `00060` | required |
| `start` | First date, `YYYY-MM-DD` | required |
| `end` | Last date, `YYYY-MM-DD` | required |
| `statistic_id` | `00003` mean, `00001` max, `00002` min | `00003` |

Returns:

```json
{
  "site_id": "USGS-08279500", "parameter_code": "00060", "statistic_id": "00003",
  "unit": "ft^3/s",
  "returned": 31, "total_matched": 31, "truncated": false,
  "summary": {"min": 0.0, "max": 0.0, "mean": 0.0},
  "values": [{"date": "2024-01-01", "value": 0.0, "unit": "ft^3/s", "approval": ["Approved"], "qualifier": null}]
}
```

(Numbers above are placeholders.) At most 1,000 rows are returned; if more exist, `truncated` is `true` and a `note` suggests
a shorter range or `get_monthly_summary`. Blank values appear as `null` and are left out of `summary`.

### `get_monthly_summary`

Monthly mean/min/max computed from daily values across whole years. It downloads up to 40,000 daily rows internally but
returns only one row per month, so long histories stay small.

| Argument | Meaning | Default |
|---|---|---|
| `site_id` | e.g. `USGS-08279500` | required |
| `parameter_code` | e.g. `00060` | required |
| `start_year` | First year, e.g. `2020` | required |
| `end_year` | Last year, e.g. `2022` | required |
| `statistic_id` | `00003` mean, `00001` max, `00002` min | `00003` |

Returns `{"site_id", "parameter_code", "statistic_id", "unit", "months": [{"month": "2024-01", "mean", "min", "max", "days"}], "truncated", "statuses_seen"}`.
`days` is how many daily values went into that month. If `truncated` is `true`, the range was too long and some months are missing.

### `get_latest`

The most recent automated (continuous) reading at a site.

| Argument | Meaning | Default |
|---|---|---|
| `site_id` | e.g. `USGS-08279500` | required |
| `parameter_code` | e.g. `00060`; leave out for every recent reading | all |

Returns `{"site_id", "observations": [{"parameter_code", "date", "value", "unit", "approval", "qualifier"}]}`.
The list is empty if the site has no recent readings. Recent readings are usually **provisional**.

### Errors

Expected problems come back as a readable result instead of a crash, for example
`{"error": "Dates must be in YYYY-MM-DD format."}`, `{"error": "Cache not built yet. Run usgs-water-ingest first."}`,
or an error from the USGS API.

## Using the server

### Try it in the MCP Inspector

```bash
npx @modelcontextprotocol/inspector -e USGS_API_KEY=$USGS_API_KEY usgs-water-mcp
```

Open the URL it prints (it includes a one-time token), connect, and open the **Tools** tab to call each tool by hand.
Needs a recent Node.js. Put `-e` before the command, and run it in the environment where you installed the project.

### VS Code (GitHub Copilot)

Create `.vscode/mcp.json` in your project, using the full path from `which usgs-water-mcp`:

```json
{
  "inputs": [
    { "type": "promptString", "id": "usgs-key", "description": "USGS API key", "password": true }
  ],
  "servers": {
    "usgs-water": {
      "type": "stdio",
      "command": "/full/path/to/usgs-water-mcp",
      "env": { "USGS_API_KEY": "${input:usgs-key}" }
    }
  }
}
```

Then run **MCP: List Servers** from the Command Palette, start `usgs-water`, open Copilot Chat in **Agent** mode, and check
**Configure Tools** to see the six tools.

### Claude Code

```bash
claude mcp add usgs-water -e USGS_API_KEY=your-key -- /full/path/to/usgs-water-mcp
```

### Claude Desktop

Add this to the app's MCP configuration (Settings, then Developer, then Edit Config), then restart it:

```json
{
  "mcpServers": {
    "usgs-water": {
      "command": "/full/path/to/usgs-water-mcp",
      "env": { "USGS_API_KEY": "your-key" }
    }
  }
}
```

### Example questions to ask

- "Find stream gauges in Rio Arriba County that have discharge data."
- "What is the average daily discharge at USGS-08279500 for January 2024?"
- "Compare monthly average flow at Embudo for 2020 to 2024 with 1990 to 2000."
- "What groundwater-level data exists near Albuquerque?"

## Configuration

| Environment variable | Meaning | Default |
|---|---|---|
| `USGS_API_KEY` | Your USGS Water Data API key (required) | none |
| `USGS_DB_PATH` | Where the cache file is stored | `~/.usgs_water_mcp/cache.duckdb` |

When a client starts the server for you, pass these through the client's `env` setting (as in the examples above).
The cache file is a single file you can delete at any time; run `usgs-water-ingest` to rebuild it.

## Testing

The tests use fake data and a fake API, so they need no internet connection and no key, and never touch your real cache.

```bash
pytest                     # run all the offline tests
pytest -v                  # one line per test, so you can see what ran
pytest tests/test_tools.py # one file only
pytest -k daily            # only tests with "daily" in their name
pytest -rs                 # also show why any tests were skipped
```

Five **live** tests call the real USGS API, so they are skipped unless you opt in:

```bash
export USGS_API_KEY="your-key"
RUN_LIVE_TESTS=1 pytest tests/test_live.py -v
```

| Test file | What it covers |
|---|---|
| `tests/test_tools.py` | Every tool: normal use, empty results, blank values, truncation, bad input, limits |
| `tests/test_client.py` | API requests, retries, error messages (the key is never leaked), pagination |
| `tests/test_ingest.py` | Records ending up in the right database columns; re-running safely |
| `tests/test_server.py` | Error handling, and that each tool wrapper matches the function behind it |
| `tests/test_live.py` | Optional checks against the real API |
| `tests/conftest.py` | Shared setup: a temporary cache, sample data, and the fake API |

After changing code, run `pytest`. Restart the server in your client to pick up changes.
You only need to re-run `usgs-water-ingest` if you changed what is stored in the cache.

## Project layout

```
usgs-water-mcp/
├── pyproject.toml
├── script.py                  prints one sample record per API collection (to see field names)
├── src/usgs_water_mcp/
│   ├── client.py              talks to the USGS API (the only file that knows its addresses)
│   ├── db.py                  the local DuckDB cache
│   ├── ingest.py              builds the cache  (usgs-water-ingest)
│   ├── tools.py               the logic behind each tool (no MCP code)
│   └── server.py              the MCP server that exposes the tools  (usgs-water-mcp)
└── tests/
```

## Troubleshooting

| Problem | Likely cause and fix |
|---|---|
| `Cache not built yet` | Run `usgs-water-ingest` (with `USGS_API_KEY` set). If it was built, check `USGS_DB_PATH` matches in the client |
| `USGS_API_KEY environment variable is not set` | Pass the key through the client's `env` setting, or export it before running |
| Server won't start in VS Code | The `command` path is probably wrong. Run `which usgs-water-mcp` in the activated environment |
| `Tool Error` with no message | Check the server's log output (the Inspector's Console tab, or VS Code's MCP output) for the traceback |
| Ingest looks stuck | The series step is slow and silent; give it several minutes |
| Ingest fails with a lock error | Another program has the cache open. Close the Inspector or stop the server, then re-run |
| Empty results for a site | Run `list_series` first: the site may not have that parameter or statistic |

## Notes and limits

- **Provisional data.** Recent values are not yet approved by USGS and can change. Every value carries its `approval` status.
- **One site is not a whole river.** Gauges and wells measure one place.
- **Scope.** New Mexico sites only; USGS water data only. No water quality, rainfall or snowpack.
- **The cache holds the catalog, not measurements.** Refresh it now and then (monthly is plenty) to pick up new sites and series.
- **API limits.** USGS rate-limits requests; the client retries temporary failures automatically.