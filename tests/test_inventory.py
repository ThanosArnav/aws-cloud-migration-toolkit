from pathlib import Path

import pytest

from migration_toolkit.inventory import InventoryError, REQUIRED_COLUMNS, load_inventory, parse_rows

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample_inventory.csv"


def _row(**kw):
    row = {c: "" for c in REQUIRED_COLUMNS}
    row.update(server_id="a", hostname="h", cpu_cores="2", mem_gb="4", avg_cpu_pct="10",
               avg_mem_pct="20", storage_gb="50", criticality="low", last_active_days="0",
               os_eol="no", compliance_hold="no", modernise="no", depends_on="-")
    row.update(kw)
    return row


def test_sample_inventory_loads_and_parses_dependencies():
    servers = load_inventory(SAMPLE)
    assert len(servers) == 20
    web = next(s for s in servers if s.server_id == "srv-001")
    assert web.depends_on == ("srv-010", "srv-011")


def test_missing_column_is_rejected(tmp_path):
    f = tmp_path / "bad.csv"
    f.write_text("server_id,hostname\ns1,h1\n")
    with pytest.raises(InventoryError, match="Missing required column"):
        load_inventory(f)


def test_all_row_errors_reported_together():
    rows = [_row(server_id="a"), _row(server_id="a"), _row(server_id="b", avg_cpu_pct="140")]
    with pytest.raises(InventoryError) as exc:
        parse_rows(rows)
    msg = str(exc.value)
    assert "duplicate server_id" in msg and "between 0 and 100" in msg
