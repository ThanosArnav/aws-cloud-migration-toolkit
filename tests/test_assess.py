import pytest

from migration_toolkit.assess import (HOURS_PER_MONTH, EBS_GP3_PER_GB, RDS_FAMILIES, Strategy,
                                      assess_server, choose_strategy, rightsize)


def test_compliance_hold_is_retained_even_if_idle(mk):
    s = mk(compliance_hold=True, last_active_days=500, avg_cpu_pct=1, saas_alternative="X")
    assert choose_strategy(s)[0] is Strategy.RETAIN


def test_long_idle_low_cpu_server_is_retired(mk):
    assert choose_strategy(mk(last_active_days=200, avg_cpu_pct=2))[0] is Strategy.RETIRE


def test_saas_alternative_means_repurchase(mk):
    assert choose_strategy(mk(saas_alternative="Salesforce"))[0] is Strategy.REPURCHASE


def test_supported_database_is_replatformed_to_rds(mk):
    assert choose_strategy(mk(role="db", db_engine="mysql"))[0] is Strategy.REPLATFORM


def test_approved_modernisation_means_refactor_and_mentions_eol(mk):
    strat, why = choose_strategy(mk(modernise=True, os_eol=True))
    assert strat is Strategy.REFACTOR and "end-of-life" in why


def test_vmware_cloud_ready_is_relocated(mk):
    assert choose_strategy(mk(hypervisor="vmware-cloud-ready"))[0] is Strategy.RELOCATE


def test_plain_server_defaults_to_rehost(mk):
    assert choose_strategy(mk())[0] is Strategy.REHOST


def test_underused_server_is_downsized(mk):
    s = mk(cpu_cores=8, mem_gb=32, avg_cpu_pct=10, avg_mem_pct=20)
    sz = rightsize(s)
    assert sz.instance.vcpu < 8 and sz.instance.mem_gb < 32 and not sz.capped


def test_busy_server_is_not_downsized_and_oversized_demand_is_flagged(mk):
    busy = mk(cpu_cores=8, mem_gb=32, avg_cpu_pct=80, avg_mem_pct=80)
    assert rightsize(busy).instance.vcpu >= 8
    huge = mk(cpu_cores=64, mem_gb=512, avg_cpu_pct=90, avg_mem_pct=90)
    assert rightsize(huge).capped


def test_rds_target_only_uses_rds_capable_families(mk):
    a = assess_server(mk(role="db", db_engine="postgres", cpu_cores=4, mem_gb=16, avg_cpu_pct=50))
    assert a.target.startswith("RDS db.")
    assert a.target.split("db.")[1].split(".")[0] in RDS_FAMILIES


def test_monthly_cost_is_compute_plus_storage(mk):
    a = assess_server(mk(storage_gb=250))
    inst = a.target
    from migration_toolkit.assess import CATALOGUE
    price = next(i.hourly for i in CATALOGUE if i.name == inst)
    assert a.monthly_compute == pytest.approx(price * HOURS_PER_MONTH, abs=0.01)
    assert a.monthly_storage == pytest.approx(250 * EBS_GP3_PER_GB)
    assert a.monthly_total == pytest.approx(a.monthly_compute + a.monthly_storage, abs=0.01)
