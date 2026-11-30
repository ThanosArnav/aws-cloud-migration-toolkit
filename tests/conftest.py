import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

import pytest

from migration_toolkit.inventory import Server


def make_server(**kw) -> Server:
    base = dict(server_id="s1", hostname="host-1", os="ubuntu-22.04", os_eol=False, role="app",
                app="demo", cpu_cores=4, mem_gb=16, avg_cpu_pct=30, avg_mem_pct=50, storage_gb=100,
                db_engine="", criticality="medium", last_active_days=0, commercial_software="",
                saas_alternative="", compliance_hold=False, hypervisor="vmware", modernise=False,
                depends_on=())
    base.update(kw)
    if isinstance(base["depends_on"], list):
        base["depends_on"] = tuple(base["depends_on"])
    return Server(**base)


@pytest.fixture
def mk():
    return make_server
