from migration_toolkit.assess import Strategy
from migration_toolkit.waves import (find_cycles, plan_waves, topological_order,
                                     weakly_connected_components)

R, RT, RETIRE, RETAIN = Strategy.REHOST, Strategy.REPLATFORM, Strategy.RETIRE, Strategy.RETAIN


def strategies(servers, **override):
    out = {s.server_id: R for s in servers}
    out.update(override)
    return out


def test_weakly_connected_components_group_dependent_servers():
    adj = {"a": {"b"}, "b": set(), "c": {"d"}, "d": set(), "e": set()}
    assert weakly_connected_components(adj) == [["a", "b"], ["c", "d"], ["e"]]


def test_cycles_and_self_loops_are_detected():
    adj = {"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"d"}, "e": {"a"}}
    cycles = find_cycles(adj)
    assert ["a", "b", "c"] in cycles and ["d"] in cycles and len(cycles) == 2


def test_topological_order_puts_dependencies_first():
    adj = {"web": {"app"}, "app": {"db", "cache"}, "db": set(), "cache": set()}
    order = topological_order(set(adj), adj)
    assert order.index("db") < order.index("app") < order.index("web")
    assert order.index("cache") < order.index("app")


def test_missing_and_non_migrating_dependencies_are_flagged(mk):
    servers = [mk(server_id="a", depends_on=["ghost"]), mk(server_id="b", depends_on=["c"]),
               mk(server_id="c")]
    plan = plan_waves(servers, strategies(servers, c=RETAIN))
    kinds = {(i.kind, i.subject) for i in plan.issues}
    assert ("missing_dependency", "a") in kinds
    assert ("dependency_not_migrating", "b") in kinds
    assert plan.not_migrating == {"c": "Retain"}
    assert all("c" not in w.servers for w in plan.waves)


def test_dependent_servers_always_share_a_wave_and_circular_deps_are_reported(mk):
    servers = [mk(server_id=f"s{i}", criticality="high") for i in range(6)]
    servers[0] = mk(server_id="s0", criticality="high", depends_on=["s1"])
    servers[1] = mk(server_id="s1", criticality="high", depends_on=["s0"])   # cycle
    servers[2] = mk(server_id="s2", criticality="high", depends_on=["s3"])
    plan = plan_waves(servers, strategies(servers), max_wave_size=3)
    wave_of = {sid: w.number for w in plan.waves for sid in w.servers}
    for s in servers:
        for dep in s.depends_on:
            assert wave_of[s.server_id] == wave_of[dep]
    assert any(i.kind == "circular_dependency" for i in plan.issues)
    assert len(wave_of) == 6


def test_pilot_wave_is_low_risk_and_runs_first(mk):
    servers = [
        mk(server_id="crit-db", role="db", criticality="high"),
        mk(server_id="med-app", criticality="medium"),
        mk(server_id="low-a", criticality="low"),
        mk(server_id="low-b", criticality="low"),
        mk(server_id="low-db", role="db", criticality="low"),   # databases never pilot
    ]
    plan = plan_waves(servers, strategies(servers, **{"crit-db": RT, "low-db": RT}), pilot_size=3)
    pilot = plan.waves[0]
    assert pilot.is_pilot and pilot.number == 0
    assert set(pilot.servers) == {"low-a", "low-b"}
    assert [w.risk for w in plan.waves[1:]] == sorted(w.risk for w in plan.waves[1:])
