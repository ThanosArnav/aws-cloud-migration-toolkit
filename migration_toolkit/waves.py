"""Dependency-aware migration wave planning.

Approach
  1. Build a directed graph (server -> servers it depends on) over workloads that move to AWS.
  2. Weakly connected components = groups that must migrate together (latency / split-brain risk).
  3. Tarjan SCC finds circular dependencies; they are flagged and kept together.
  4. Topological ordering (dependencies first) gives the cutover order inside each group.
  5. Groups are risk-scored; the lowest-risk groups form a pilot wave, the rest are packed
     in ascending risk order up to a maximum wave size.
"""
from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass, field

from .assess import MOVES_TO_AWS, Strategy
from .inventory import Server

CRIT_SCORE = {"low": 1, "medium": 2, "high": 3}


@dataclass(frozen=True)
class Issue:
    kind: str          # missing_dependency | dependency_not_migrating | circular_dependency | oversized_group | no_pilot_candidate
    subject: str
    detail: str


@dataclass
class Wave:
    number: int
    name: str
    is_pilot: bool
    servers: list[str]          # cutover order
    risk: float


@dataclass
class WavePlan:
    waves: list[Wave]
    issues: list[Issue] = field(default_factory=list)
    not_migrating: dict[str, str] = field(default_factory=dict)   # server_id -> strategy


# ---------- graph algorithms ----------

def weakly_connected_components(adj: dict[str, set[str]]) -> list[list[str]]:
    parent = {n: n for n in adj}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for n, deps in adj.items():
        for d in deps:
            ra, rb = find(n), find(d)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    groups: dict[str, list[str]] = defaultdict(list)
    for n in adj:
        groups[find(n)].append(n)
    return sorted((sorted(g) for g in groups.values()), key=lambda g: g[0])


def strongly_connected_components(adj: dict[str, set[str]]) -> list[list[str]]:
    """Iterative Tarjan (no recursion limit problems on large estates)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    out: list[list[str]] = []
    counter = 0

    for root in sorted(adj):
        if root in index:
            continue
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        work = [(root, iter(sorted(adj[root])))]
        while work:
            node, it = work[-1]
            descended = False
            for nxt in it:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(sorted(adj[nxt]))))
                    descended = True
                    break
                if nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
            if descended:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                out.append(sorted(comp))
    return out


def find_cycles(adj: dict[str, set[str]]) -> list[list[str]]:
    return [c for c in strongly_connected_components(adj) if len(c) > 1 or c[0] in adj[c[0]]]


def topological_order(nodes: set[str], adj: dict[str, set[str]]) -> list[str]:
    """Dependencies first. Members of a cycle are emitted together (sorted) as one block."""
    sub = {n: {d for d in adj[n] if d in nodes} for n in nodes}
    sccs = strongly_connected_components(sub)
    cid = {n: i for i, comp in enumerate(sccs) for n in comp}
    needs: dict[int, set[int]] = {i: set() for i in range(len(sccs))}
    users: dict[int, set[int]] = defaultdict(set)
    for n, deps in sub.items():
        for d in deps:
            if cid[d] != cid[n]:
                needs[cid[n]].add(cid[d])
                users[cid[d]].add(cid[n])
    heap = [(sccs[i][0], i) for i in needs if not needs[i]]
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        _, i = heapq.heappop(heap)
        order.extend(sccs[i])
        for j in sorted(users[i]):
            needs[j].discard(i)
            if not needs[j]:
                heapq.heappush(heap, (sccs[j][0], j))
    return order


# ---------- planning ----------

def _group_risk(group: list[str], by_id: dict[str, Server], cyclic: set[str]) -> float:
    crit = max(CRIT_SCORE[by_id[s].criticality] for s in group)
    risk = crit * 10 + len(group)
    if any(by_id[s].role == "db" for s in group):
        risk += 5
    if any(s in cyclic for s in group):
        risk += 5
    return float(risk)


def plan_waves(servers: list[Server], strategies: dict[str, Strategy],
               max_wave_size: int = 10, pilot_size: int = 3) -> WavePlan:
    by_id = {s.server_id: s for s in servers}
    moving = {sid for sid, st in strategies.items() if st in MOVES_TO_AWS}
    plan = WavePlan(waves=[], not_migrating={sid: st.value for sid, st in strategies.items()
                                             if st not in MOVES_TO_AWS})
    issues = plan.issues

    adj: dict[str, set[str]] = {sid: set() for sid in moving}
    for sid in sorted(moving):
        for dep in by_id[sid].depends_on:
            if dep not in by_id:
                issues.append(Issue("missing_dependency", sid,
                                    f"{sid} depends on '{dep}', which is not in the inventory"))
            elif dep in moving:
                adj[sid].add(dep)
            else:
                issues.append(Issue("dependency_not_migrating", sid,
                                    f"{sid} depends on {dep} ({strategies[dep].value}): "
                                    "needs hybrid connectivity or a re-pointed dependency"))

    unresolved = {i.subject for i in issues if i.kind in ("missing_dependency", "dependency_not_migrating")}
    cycles = find_cycles(adj)
    cyclic = {n for c in cycles for n in c}
    for c in cycles:
        issues.append(Issue("circular_dependency", ",".join(c),
                            f"circular dependency among {', '.join(c)}: migrate as one unit, "
                            "break the cycle at the next release"))

    units = []
    for comp in weakly_connected_components(adj):
        ordered = topological_order(set(comp), adj)
        units.append({"servers": ordered, "risk": _group_risk(comp, by_id, cyclic),
                      "key": comp[0], "cyclic": bool(set(comp) & cyclic)})

    def pilot_ok(u: dict) -> bool:
        grp = u["servers"]
        return (len(grp) <= pilot_size and not u["cyclic"] and not (set(grp) & unresolved)
                and all(by_id[s].criticality == "low" and by_id[s].role != "db" for s in grp))

    waves: list[Wave] = []
    pilot_units: list[dict] = []
    used = 0
    for u in sorted((u for u in units if pilot_ok(u)), key=lambda u: (u["risk"], u["key"])):
        if used + len(u["servers"]) <= pilot_size:
            pilot_units.append(u)
            used += len(u["servers"])

    number = 0
    if pilot_units:
        waves.append(Wave(0, "Wave 0 (pilot)", True,
                          [s for u in pilot_units for s in u["servers"]],
                          max(u["risk"] for u in pilot_units)))
        number = 1
    elif units:
        issues.append(Issue("no_pilot_candidate", "-",
                            "no low-risk group small enough to pilot; start with the lowest-risk wave"))
        number = 1

    pilot_ids = {id(u) for u in pilot_units}
    rest = sorted((u for u in units if id(u) not in pilot_ids), key=lambda u: (u["risk"], u["key"]))
    current: list[dict] = []

    def flush() -> None:
        nonlocal number, current
        if current:
            waves.append(Wave(number, f"Wave {number}", False,
                              [s for u in current for s in u["servers"]],
                              max(u["risk"] for u in current)))
            number += 1
            current = []

    for u in rest:
        size = len(u["servers"])
        if size > max_wave_size:
            flush()
            issues.append(Issue("oversized_group", u["key"],
                                f"dependency group of {size} servers exceeds max wave size "
                                f"{max_wave_size}; kept together in its own wave"))
            current = [u]
            flush()
            continue
        if sum(len(x["servers"]) for x in current) + size > max_wave_size:
            flush()
        current.append(u)
    flush()

    plan.waves = waves
    return plan
