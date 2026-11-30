"""Command line interface: `python -m migration_toolkit <command>`."""
from __future__ import annotations

import argparse
import csv
import json
import sys

from .assess import assess_inventory, summarise
from .inventory import InventoryError, load_inventory
from .report import render_markdown
from .waves import plan_waves


def _assess(args):
    servers = load_inventory(args.inventory)
    assessments = assess_inventory(servers)
    if args.json:
        print(json.dumps({"summary": summarise(assessments),
                          "servers": [{**a.__dict__, "strategy": a.strategy.value,
                                       "monthly_total": a.monthly_total} for a in assessments]}, indent=2))
        return 0
    print(f"{'ID':8} {'HOST':18} {'STRATEGY':11} {'TARGET':24} {'vCPU':>9} {'$/MO':>9}")
    for a in assessments:
        print(f"{a.server_id:8} {a.hostname:18} {a.strategy.value:11} {a.target:24} "
              f"{a.current_vcpu:>4}->{a.target_vcpu:<4} {a.monthly_total:>9,.2f}")
    s = summarise(assessments)
    print(f"\nTotal estimated AWS run cost: ${s['monthly_cost']:,.2f}/month")
    print("Strategy mix:", ", ".join(f"{k}={v}" for k, v in s["by_strategy"].items() if v))
    if s["unpriced"]:
        print("Unpriced (quote needed):", ", ".join(s["unpriced"]))
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["server_id", "hostname", "strategy", "target", "monthly_usd", "rationale"])
            for a in assessments:
                w.writerow([a.server_id, a.hostname, a.strategy.value, a.target, a.monthly_total, a.rationale])
    return 0


def _plan_for(args):
    servers = load_inventory(args.inventory)
    assessments = assess_inventory(servers)
    plan = plan_waves(servers, {a.server_id: a.strategy for a in assessments},
                      max_wave_size=args.max_wave_size, pilot_size=args.pilot_size)
    return servers, assessments, plan


def _plan(args):
    servers, _, plan = _plan_for(args)
    host = {s.server_id: s.hostname for s in servers}
    for w in plan.waves:
        print(f"\n{w.name}   risk={w.risk:g}   servers={len(w.servers)}")
        for i, sid in enumerate(w.servers, 1):
            print(f"  {i:>2}. {sid}  {host[sid]}")
    if plan.not_migrating:
        print("\nNot in any wave:", ", ".join(f"{k} ({v})" for k, v in sorted(plan.not_migrating.items())))
    if plan.issues:
        print("\nIssues:")
        for i in plan.issues:
            print(f"  [{i.kind}] {i.detail}")
    return 1 if args.strict and plan.issues else 0


def _report(args):
    _, assessments, plan = _plan_for(args)
    text = render_markdown(assessments, plan)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"wrote {args.output}")
    else:
        print(text)
    return 0


def _s3_client(args):
    import boto3
    return boto3.Session(profile_name=args.profile).client("s3")


def _manifest(args):
    from . import s3migrate as m
    manifest = m.build_manifest(args.source)
    m.save_manifest(manifest, args.manifest)
    print(f"{len(manifest['files'])} files hashed -> {args.manifest}")
    return 0


def _upload(args):
    from . import s3migrate as m
    res = m.upload(m.load_manifest(args.manifest), args.source, args.bucket, args.prefix,
                   _s3_client(args), sse=args.sse, kms_key_id=args.kms_key_id)
    print(f"uploaded={len(res.uploaded)} skipped(already identical)={len(res.skipped)}")
    return 0


def _verify(args):
    from . import s3migrate as m
    rep = m.verify(m.load_manifest(args.manifest), args.bucket, args.prefix, _s3_client(args), deep=args.deep)
    print(f"ok={len(rep.ok)} missing={len(rep.missing)} size_mismatch={len(rep.size_mismatch)} "
          f"hash_mismatch={len(rep.hash_mismatch)} unencrypted={len(rep.unencrypted)}")
    for label in ("missing", "size_mismatch", "hash_mismatch", "unencrypted"):
        for rel in getattr(rep, label):
            print(f"  {label}: {rel}")
    return 0 if rep.passed else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="migration_toolkit", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def inv(sp):
        sp.add_argument("inventory", help="server inventory CSV")

    a = sub.add_parser("assess", help="7 Rs strategy, right-sizing and cost")
    inv(a); a.add_argument("--json", action="store_true"); a.add_argument("--csv")
    a.set_defaults(fn=_assess)

    for name, fn, helptext in (("plan", _plan, "dependency-aware wave plan"),
                               ("report", _report, "markdown report")):
        sp = sub.add_parser(name, help=helptext)
        inv(sp)
        sp.add_argument("--max-wave-size", type=int, default=10)
        sp.add_argument("--pilot-size", type=int, default=3)
        if name == "plan":
            sp.add_argument("--strict", action="store_true", help="exit 1 if any issue is found")
        else:
            sp.add_argument("-o", "--output")
        sp.set_defaults(fn=fn)

    mf = sub.add_parser("manifest", help="hash a directory into a SHA-256 manifest")
    mf.add_argument("source"); mf.add_argument("--manifest", default="manifest.json")
    mf.set_defaults(fn=_manifest)

    for name, fn in (("upload", _upload), ("verify", _verify)):
        sp = sub.add_parser(name, help=f"{name} to S3 against a manifest")
        sp.add_argument("--manifest", default="manifest.json")
        sp.add_argument("--bucket", required=True)
        sp.add_argument("--prefix", default="")
        sp.add_argument("--profile")
        if name == "upload":
            sp.add_argument("source")
            sp.add_argument("--sse", choices=["AES256", "aws:kms"], default="AES256")
            sp.add_argument("--kms-key-id")
        else:
            sp.add_argument("--deep", action="store_true", help="re-download and re-hash every object")
        sp.set_defaults(fn=fn)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (InventoryError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
