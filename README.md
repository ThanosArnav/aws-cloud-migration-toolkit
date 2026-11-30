# AWS Cloud Migration Toolkit

A Python toolkit that takes an on-premises server inventory through the first four stages of a cloud migration: **assess → plan → build → migrate data**.

| Stage | What it does | Where |
|---|---|---|
| Assess | Assigns each server one of the 7 Rs, right-sizes the AWS target from CPU/memory utilisation, estimates monthly cost | `migration_toolkit/assess.py` |
| Plan | Dependency-aware migration waves: connected components, topological ordering, low-risk pilot first, circular/missing dependency detection | `migration_toolkit/waves.py` |
| Build | CloudFormation target architecture (2-AZ VPC, ALB, Auto Scaling EC2, encrypted RDS MySQL, S3 backups, least-privilege IAM, CloudWatch alarms) | `cloudformation/target-architecture.yaml` |
| Migrate data | SHA-256 manifests, idempotent re-runnable uploads, SSE, deep integrity verification | `migration_toolkit/s3migrate.py` |
| Quality | 25 pytest tests (S3 mocked with moto), GitHub Actions CI, cfn-lint | `tests/`, `.github/workflows/ci.yml` |
| Operate | Design decisions and cutover runbook | `docs/` |

## Pipeline

```mermaid
flowchart LR
    A[inventory.csv] --> B[assess<br/>7 Rs + right-size + cost]
    B --> C[plan<br/>components + topo order + waves]
    C --> D[report.md]
    C --> E[CloudFormation<br/>target architecture]
    F[on-prem files] --> G[manifest.json<br/>SHA-256]
    G --> H[upload<br/>idempotent + SSE]
    H --> I[verify --deep]
    E --> H
```

## Quick start

```bash
pip install -r requirements-dev.txt
pytest -q                                              # 25 tests, no AWS credentials needed

python -m migration_toolkit assess data/sample_inventory.csv
python -m migration_toolkit plan   data/sample_inventory.csv
python -m migration_toolkit report data/sample_inventory.csv -o report.md

cfn-lint cloudformation/target-architecture.yaml
aws cloudformation deploy --stack-name migration-target \
  --template-file cloudformation/target-architecture.yaml --capabilities CAPABILITY_IAM

# data migration
python -m migration_toolkit manifest ./legacy-files --manifest manifest.json
python -m migration_toolkit upload ./legacy-files --manifest manifest.json --bucket my-bucket --prefix app
python -m migration_toolkit verify --manifest manifest.json --bucket my-bucket --prefix app --deep
```

`verify` exits with code 2 on any mismatch, so it can gate a pipeline step. `plan --strict` exits 1 if any dependency issue is found.

## Inventory format

One row per server (see `data/sample_inventory.csv`). Key columns: `cpu_cores`, `mem_gb`, `avg_cpu_pct`, `avg_mem_pct` (from 30+ days of monitoring), `criticality` (low/medium/high), `last_active_days`, `saas_alternative`, `compliance_hold`, `modernise`, and `depends_on` (semicolon-separated server IDs). Validation reports **every** bad row in one pass, not just the first.

## The 7 Rs rule order

First match wins, so hard constraints beat optimisations:

1. `compliance_hold` → **Retain**
2. idle ≥ 90 days and < 5% CPU → **Retire**
3. SaaS replacement exists → **Repurchase**
4. database with a supported engine → **Replatform** (RDS)
5. owners approved re-architecture → **Refactor**
6. `hypervisor = vmware-cloud-ready` → **Relocate** (VMware Cloud on AWS)
7. otherwise → **Rehost** (right-sized EC2)

## Sample output

On the bundled 20-server inventory the toolkit produces 11 Rehost, 3 Replatform, 1 Refactor, 2 Retire, 1 Retain, 1 Repurchase and 1 Relocate; three waves (a 3-server pilot, then 7 and 6 servers); and four issues (a missing dependency, a dependency on a retired server, a dependency on a retained server, and a circular dependency between the billing app and batch server).

## Limitations (read before using for a real estate)

- **Pricing is illustrative.** Rates in `assess.py` are constants. For a business case, pull current figures from the AWS Price List API or the Pricing Calculator. Reserved/Savings Plan discounts, data transfer and licensing are not modelled.
- **Right-sizing uses averages plus a peak factor**, not percentile (p95) data. Feed it p95 utilisation if you have it.
- **Relocate and Repurchase are unpriced** and listed as such.
- **The toolkit plans and verifies; it does not move VMs.** Server replication would use AWS Application Migration Service (MGN) or similar, driven by the wave plan; database moves would use AWS DMS.
- The CloudFormation template uses a NAT gateway per AZ for resilience, which is a meaningful fixed cost in non-production; reduce to one for dev.

## Project layout

```
migration_toolkit/   inventory.py  assess.py  waves.py  s3migrate.py  report.py  cli.py
cloudformation/      target-architecture.yaml
data/                sample_inventory.csv
docs/                DESIGN.md  CUTOVER_RUNBOOK.md
tests/               25 tests
.github/workflows/   ci.yml
```
