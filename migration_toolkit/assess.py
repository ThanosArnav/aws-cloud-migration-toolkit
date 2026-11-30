"""Migration strategy (the 7 Rs), right-sizing and monthly cost estimation.

Pricing figures are illustrative on-demand Linux rates (USD, Mumbai-region ballpark).
They are constants on purpose: replace them with the AWS Price List API or a
Pricing Calculator export before using the numbers for a business case.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import Enum

from .inventory import Server


class Strategy(str, Enum):
    REHOST = "Rehost"
    REPLATFORM = "Replatform"
    REFACTOR = "Refactor"
    RETIRE = "Retire"
    RETAIN = "Retain"
    REPURCHASE = "Repurchase"
    RELOCATE = "Relocate"


# Strategies that result in a workload running on AWS and therefore need a migration wave.
MOVES_TO_AWS = {Strategy.REHOST, Strategy.REPLATFORM, Strategy.REFACTOR, Strategy.RELOCATE}

HOURS_PER_MONTH = 730
PEAK_FACTOR = 1.3        # observed average -> expected peak
TARGET_CPU_UTIL = 0.70   # size so that peak lands at ~70% of the target
MEM_HEADROOM = 1.3
EBS_GP3_PER_GB = 0.08
RDS_STORAGE_PER_GB = 0.115
RDS_COMPUTE_MARKUP = 1.75   # RDS instance price vs. same-size EC2 (includes managed service)
RDS_FAMILIES = ("t3", "m5", "r5")
SUPPORTED_DB_ENGINES = {"mysql", "postgres", "postgresql", "mariadb", "mssql", "oracle"}


@dataclass(frozen=True)
class InstanceType:
    name: str
    vcpu: int
    mem_gb: float
    hourly: float

    @property
    def family(self) -> str:
        return self.name.split(".")[0]


CATALOGUE = [
    InstanceType("t3.micro", 2, 1, 0.0112),
    InstanceType("t3.small", 2, 2, 0.0224),
    InstanceType("t3.medium", 2, 4, 0.0448),
    InstanceType("t3.large", 2, 8, 0.0896),
    InstanceType("c5.large", 2, 4, 0.085),
    InstanceType("c5.xlarge", 4, 8, 0.17),
    InstanceType("c5.2xlarge", 8, 16, 0.34),
    InstanceType("m5.large", 2, 8, 0.101),
    InstanceType("m5.xlarge", 4, 16, 0.202),
    InstanceType("m5.2xlarge", 8, 32, 0.404),
    InstanceType("m5.4xlarge", 16, 64, 0.808),
    InstanceType("r5.large", 2, 16, 0.133),
    InstanceType("r5.xlarge", 4, 32, 0.266),
    InstanceType("r5.2xlarge", 8, 64, 0.532),
]


@dataclass(frozen=True)
class Sizing:
    instance: InstanceType
    required_vcpu: float
    required_mem_gb: float
    capped: bool   # True if even the largest candidate is too small


def rightsize(server: Server, families: tuple[str, ...] | None = None) -> Sizing:
    """Cheapest catalogue instance that fits utilisation-based demand plus headroom."""
    need_vcpu = max(1.0, server.cpu_cores * server.avg_cpu_pct / 100 * PEAK_FACTOR / TARGET_CPU_UTIL)
    need_mem = max(0.5, server.mem_gb * server.avg_mem_pct / 100 * MEM_HEADROOM)
    pool = [i for i in CATALOGUE if families is None or i.family in families]
    fits = [i for i in pool if i.vcpu >= need_vcpu and i.mem_gb >= need_mem]
    if fits:
        return Sizing(min(fits, key=lambda i: (i.hourly, i.name)), need_vcpu, need_mem, False)
    biggest = max(pool, key=lambda i: (i.vcpu, i.mem_gb))
    return Sizing(biggest, need_vcpu, need_mem, True)


def choose_strategy(s: Server) -> tuple[Strategy, str]:
    """First matching rule wins. Order encodes priority: constraints before optimisations."""
    if s.compliance_hold:
        return Strategy.RETAIN, "compliance / data-residency hold: stays on-premises"
    if s.last_active_days >= 90 and s.avg_cpu_pct < 5:
        return Strategy.RETIRE, f"idle {s.last_active_days} days at {s.avg_cpu_pct:g}% CPU: decommission"
    if s.saas_alternative:
        return Strategy.REPURCHASE, f"replace with SaaS ({s.saas_alternative})"
    if s.role == "db" and s.db_engine in SUPPORTED_DB_ENGINES:
        return Strategy.REPLATFORM, f"{s.db_engine} moves to managed Amazon RDS"
    if s.modernise:
        why = "end-of-life OS, " if s.os_eol else ""
        return Strategy.REFACTOR, f"{why}owners approved re-architecture to cloud-native"
    if s.hypervisor == "vmware-cloud-ready":
        return Strategy.RELOCATE, "VMware workload moved as-is to VMware Cloud on AWS"
    return Strategy.REHOST, "lift-and-shift to EC2 with right-sized instance"


@dataclass(frozen=True)
class Assessment:
    server_id: str
    hostname: str
    strategy: Strategy
    rationale: str
    target: str                 # instance type / RDS class / "-"
    current_vcpu: int
    target_vcpu: int
    monthly_compute: float
    monthly_storage: float
    priced: bool
    note: str = ""

    @property
    def monthly_total(self) -> float:
        return round(self.monthly_compute + self.monthly_storage, 2)


def assess_server(s: Server) -> Assessment:
    strategy, why = choose_strategy(s)

    if strategy in (Strategy.RETIRE, Strategy.RETAIN):
        return Assessment(s.server_id, s.hostname, strategy, why, "-", s.cpu_cores, 0, 0.0, 0.0, True)
    if strategy is Strategy.REPURCHASE:
        return Assessment(s.server_id, s.hostname, strategy, why, f"SaaS: {s.saas_alternative}",
                          s.cpu_cores, 0, 0.0, 0.0, False, "licence quote needed from vendor")
    if strategy is Strategy.RELOCATE:
        return Assessment(s.server_id, s.hostname, strategy, why, "VMware Cloud on AWS",
                          s.cpu_cores, s.cpu_cores, 0.0, 0.0, False, "priced per host, not per VM")

    if strategy is Strategy.REPLATFORM:
        sz = rightsize(s, families=RDS_FAMILIES)
        compute = sz.instance.hourly * RDS_COMPUTE_MARKUP * HOURS_PER_MONTH
        storage = s.storage_gb * RDS_STORAGE_PER_GB
        target = f"RDS db.{sz.instance.name}"
    else:  # Rehost / Refactor (interim EC2 sizing)
        sz = rightsize(s)
        compute = sz.instance.hourly * HOURS_PER_MONTH
        storage = s.storage_gb * EBS_GP3_PER_GB
        target = sz.instance.name if strategy is Strategy.REHOST else f"{sz.instance.name} (interim)"

    note = "demand exceeds largest instance: split workload" if sz.capped else ""
    return Assessment(s.server_id, s.hostname, strategy, why, target, s.cpu_cores,
                      sz.instance.vcpu, round(compute, 2), round(storage, 2), True, note)


def assess_inventory(servers: list[Server]) -> list[Assessment]:
    return [assess_server(s) for s in servers]


def summarise(assessments: list[Assessment]) -> dict:
    counts = Counter(a.strategy.value for a in assessments)
    return {
        "servers": len(assessments),
        "by_strategy": {s.value: counts.get(s.value, 0) for s in Strategy},
        "monthly_cost": round(sum(a.monthly_total for a in assessments), 2),
        "unpriced": [a.server_id for a in assessments if not a.priced],
        "vcpu_before": sum(a.current_vcpu for a in assessments if a.strategy in MOVES_TO_AWS),
        "vcpu_after": sum(a.target_vcpu for a in assessments if a.strategy in MOVES_TO_AWS),
    }
