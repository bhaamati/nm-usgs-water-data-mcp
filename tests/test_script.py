import runpy
import sys

from usgs_water_mcp import script


def test_script_prints_one_flattened_record_per_collection(monkeypatch, capsys):
    """The diagnostic script fetches one record and prints each collection's flattened JSON."""
    def fake_fetch(collection, filters, max_rows):
        assert max_rows == 1
        assert collection in script.COLLECTIONS
        assert filters == script.COLLECTIONS[collection]
        return [{"id": collection, "properties": {"name": "sample"}}], 42, False

    monkeypatch.setattr(script, "fetch_items", fake_fetch)

    script.main()
    output = capsys.readouterr().out
    for collection in script.COLLECTIONS:
        assert f"{collection} total: 42" in output
        assert '"name": "sample"' in output


def test_script_module_entry_point(monkeypatch, capsys):
    """Running script.py as a module uses the same sample-fetching entry point."""
    monkeypatch.setattr(
        "usgs_water_mcp.client.fetch_items",
        lambda collection, filters, max_rows: ([{"properties": {"name": "sample"}}], 1, False),
    )

    sys.modules.pop("usgs_water_mcp.script", None)
    runpy.run_module("usgs_water_mcp.script", run_name="__main__")
    assert "monitoring-locations total: 1" in capsys.readouterr().out
