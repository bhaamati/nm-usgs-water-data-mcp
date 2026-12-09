"""
script.py - a one-off helper that shows what the USGS API really returns.

It fetches ONE sample record from each of the three collections the ingest uses
and prints it, so you can see the exact field names (useful when the API changes
or when adding a new column to the cache).

Run it from the project folder (with USGS_API_KEY exported):
    python script.py

It is not part of the MCP server and nothing else depends on it.
"""
import json

from usgs_water_mcp.client import fetch_items, flatten
from usgs_water_mcp.ingest import NM_BBOX  # reuse the rectangle around New Mexico

# For each collection: the filter to use. parameter-codes isn't location-based, so it has none.
COLLECTIONS = {
    "monitoring-locations": {"bbox": NM_BBOX},
    "time-series-metadata": {"bbox": NM_BBOX},
    "parameter-codes": {},
}


def main() -> None:
    """Fetch and print one sample record from each catalog collection."""
    for collection, filters in COLLECTIONS.items():
        records, total, _ = fetch_items(collection, filters, max_rows=1)
        print(collection, "total:", total)
        print(json.dumps(flatten(records[0]), indent=2, default=str))


if __name__ == "__main__":
    main()
