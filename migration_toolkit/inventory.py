"""Server inventory loading and validation."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

REQUIRED_COLUMNS = [
    "server_id", "hostname", "os", "os_eol", "role", "app", "cpu_cores", "mem_gb",
    "avg_cpu_pct", "avg_mem_pct", "storage_gb", "db_engine", "criticality",
    "last_active_days", "commercial_software", "saas_alternative",
    "compliance_hold", "hypervisor", "modernise", "depends_on",
]
CRITICALITY_LEVELS = ("low", "medium", "high")


class InventoryError(ValueError):
    """Raised when an inventory file is malformed. Message lists every problem found."""


@dataclass(frozen=True)
class Server:
    server_id: str
    hostname: str
    os: str
    os_eol: bool
    role: str                      # web | app | db | cache | batch | file | vdi | ...
    app: str
    cpu_cores: int
    mem_gb: float
    avg_cpu_pct: float
    avg_mem_pct: float
    storage_gb: int
    db_engine: str                 # mysql | postgres | mssql | "" ...
    criticality: str               # low | medium | high
    last_active_days: int          # days since last meaningful activity
    commercial_software: str
    saas_alternative: str          # name of a SaaS product that replaces this server
    compliance_hold: bool          # must stay on-prem (regulatory / data residency)
    hypervisor: str                # vmware | vmware-cloud-ready | hyperv | kvm | ...
    modernise: bool                # owners have approved re-architecture
    depends_on: tuple[str, ...] = ()


def _flag(value: str) -> bool:
    return str(value).strip().lower() in {"yes", "y", "true", "1"}


def _clean(value: str) -> str:
    v = (value or "").strip()
    return "" if v == "-" else v


def parse_rows(rows: Iterable[dict]) -> list[Server]:
    """Validate and convert raw CSV rows. Collects all errors before raising."""
    servers: list[Server] = []
    errors: list[str] = []
    seen: set[str] = set()

    for line, row in enumerate(rows, start=2):  # line 1 is the header
        try:
            sid = _clean(row["server_id"])
            if not sid:
                raise ValueError("server_id is empty")
            if sid in seen:
                raise ValueError(f"duplicate server_id '{sid}'")
            seen.add(sid)

            cpu_cores = int(row["cpu_cores"])
            mem_gb = float(row["mem_gb"])
            cpu = float(row["avg_cpu_pct"])
            mem = float(row["avg_mem_pct"])
            storage = int(row["storage_gb"])
            if cpu_cores <= 0 or mem_gb <= 0 or storage < 0:
                raise ValueError("cpu_cores and mem_gb must be > 0, storage_gb >= 0")
            if not (0 <= cpu <= 100 and 0 <= mem <= 100):
                raise ValueError("avg_cpu_pct / avg_mem_pct must be between 0 and 100")
            crit = _clean(row["criticality"]).lower()
            if crit not in CRITICALITY_LEVELS:
                raise ValueError(f"criticality must be one of {CRITICALITY_LEVELS}, got '{crit}'")

            deps = tuple(d.strip() for d in _clean(row["depends_on"]).split(";") if d.strip())
            servers.append(Server(
                server_id=sid, hostname=_clean(row["hostname"]), os=_clean(row["os"]),
                os_eol=_flag(row["os_eol"]), role=_clean(row["role"]).lower(),
                app=_clean(row["app"]), cpu_cores=cpu_cores, mem_gb=mem_gb,
                avg_cpu_pct=cpu, avg_mem_pct=mem, storage_gb=storage,
                db_engine=_clean(row["db_engine"]).lower(), criticality=crit,
                last_active_days=int(row["last_active_days"]),
                commercial_software=_clean(row["commercial_software"]),
                saas_alternative=_clean(row["saas_alternative"]),
                compliance_hold=_flag(row["compliance_hold"]),
                hypervisor=_clean(row["hypervisor"]).lower(),
                modernise=_flag(row["modernise"]), depends_on=deps,
            ))
        except (ValueError, KeyError) as exc:
            errors.append(f"line {line}: {exc}")

    if errors:
        raise InventoryError("Invalid inventory:\n  " + "\n  ".join(errors))
    return servers


def load_inventory(path: str | Path) -> list[Server]:
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise InventoryError(f"Missing required column(s): {', '.join(missing)}")
        return parse_rows(reader)
