"""Markdown assessment + wave plan report."""
from __future__ import annotations

from .assess import Assessment, summarise
from .waves import WavePlan


def render_markdown(assessments: list[Assessment], plan: WavePlan) -> str:
    s = summarise(assessments)
    by_id = {a.server_id: a for a in assessments}
    out = ["# Migration assessment report", "",
           f"- Servers assessed: **{s['servers']}**",
           f"- Estimated AWS run cost: **${s['monthly_cost']:,.2f}/month** (illustrative pricing)",
           f"- vCPU on moving workloads: {s['vcpu_before']} -> {s['vcpu_after']} after right-sizing",
           f"- Not priced (needs quote): {', '.join(s['unpriced']) or 'none'}", "",
           "## Strategy mix", "", "| Strategy | Servers |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in s["by_strategy"].items()]
    out += ["", "## Server detail", "",
            "| Server | Strategy | Target | $/month | Why |", "|---|---|---|---|---|"]
    out += [f"| {a.hostname} | {a.strategy.value} | {a.target} | {a.monthly_total:,.2f} | {a.rationale} |"
            for a in assessments]
    out += ["", "## Migration waves", ""]
    for w in plan.waves:
        names = ", ".join(by_id[x].hostname for x in w.servers)
        out.append(f"- **{w.name}** (risk {w.risk:g}): {names}")
    out += ["", "## Issues to resolve before cutover", ""]
    out += [f"- `{i.kind}`: {i.detail}" for i in plan.issues] or ["- none"]
    return "\n".join(out) + "\n"
