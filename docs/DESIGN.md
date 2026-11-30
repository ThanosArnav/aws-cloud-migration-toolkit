# Design decisions

Each entry: the decision, the alternatives considered, and why.

## 1. Rule-based 7 Rs engine with ordered rules
**Decision:** a single ordered rule list; first match wins and returns a human-readable rationale.
**Alternatives:** weighted scoring; ML classifier.
**Why:** migration strategy has hard constraints (compliance holds, idle servers) that must override preferences. Ordered rules make that explicit, are trivially unit-testable (one test per rule), and every result is explainable to a change board. Scoring models hide *why* a server was assigned a strategy.
**Relocate** is included as the seventh R. It is only chosen when the inventory marks a VMware workload `vmware-cloud-ready`.

## 2. Right-sizing from utilisation, not from on-prem specs
**Decision:** `required_vcpu = cores × avg_cpu% × 1.3 ÷ 0.70`, `required_mem = mem × avg_mem% × 1.3`, then cheapest catalogue instance that satisfies both.
**Why:** on-prem servers are typically over-provisioned; copying specs 1:1 carries the waste into a pay-per-hour model. The 1.3 factor converts averages to expected peak; 0.70 leaves CPU headroom. RDS targets are restricted to RDS-valid families (t3, m5, r5); c5 is not offered for databases.
**Known weakness:** averages hide spikes. Production use should substitute p95 data.

## 3. Wave planning on a dependency graph
**Decision:** weakly connected components are indivisible migration units; topological order (dependencies first) sequences cutover inside a unit; Tarjan SCC finds cycles.
**Why:** splitting a dependent pair across waves means cross-datacentre latency, firewall rules and rollback complexity during the gap. Keeping components together removes that class of failure by construction (tested: no dependency edge ever crosses a wave).
**Cycles:** cannot be topologically ordered. They are reported as issues, emitted as one block, and the unit gets a higher risk score so it is not scheduled early.
**Pilot:** wave 0 contains only low-criticality, non-database groups with no unresolved dependencies, capped at `pilot_size`. Its purpose is to rehearse the process (replication, cutover, rollback), not to move value.
**Non-migrating dependencies:** a migrating server depending on a Retain/Retire/Repurchase server is flagged. It needs hybrid connectivity (VPN/Direct Connect) or a re-pointed dependency before cutover.

## 4. SHA-256 in object metadata for S3 integrity
**Decision:** store each file's SHA-256 as user metadata; compare it (and size) on re-run; `verify --deep` re-downloads and re-hashes.
**Why not ETag:** multipart uploads produce composite ETags and SSE-KMS ETags are not MD5, so ETag cannot prove content equality.
**Idempotency:** a re-run only uploads objects whose stored hash differs, so an interrupted migration resumes cheaply and a re-run after fixing one file touches only that file.
**Shallow vs deep:** shallow (HEAD only) is cheap and catches missing/truncated/unencrypted objects. Deep catches silent corruption at the cost of egress and time. Both are exercised by tests, including a simulated bit-rot case that passes shallow and fails deep.
**Encryption:** SSE-S3 by default, SSE-KMS optional. Verify fails any object without server-side encryption.

## 5. CloudFormation target architecture
- **Two AZs, private app and data tiers.** Only the ALB is internet-facing; instances and RDS have no public IPs.
- **Security groups reference each other**, not CIDRs: internet → ALB → app → DB, each hop only on its own port.
- **IAM least privilege.** The instance role gets SSM and CloudWatch agent managed policies plus access to one S3 prefix only (`app/*`), with `ListBucket` constrained by prefix condition. No SSH key pairs; access is through SSM Session Manager.
- **IMDSv2 required**, encrypted EBS volumes, encrypted RDS, `ManageMasterUserPassword` so no database password exists in the template or parameters.
- **Data safety:** RDS `DeletionPolicy: Snapshot` and deletion protection; backup bucket `DeletionPolicy: Retain`, versioned, public access blocked, TLS-only bucket policy.
- **Optional HTTPS** via a conditional listener set: supply an ACM certificate and HTTP redirects to HTTPS.
- **Alarms** (to an SNS topic): ALB target 5xx, app-tier CPU, RDS CPU, RDS free storage.
- **Validation:** `cfn-lint` in CI.

## 6. Testing strategy
25 tests: inventory validation (3), strategy rules (7), sizing and cost (4), graph algorithms and planning (6), S3 migration (5). S3 tests use `moto`, so CI needs no AWS credentials and costs nothing. Properties, not just examples, are asserted where they matter: *every dependency edge stays inside one wave*, *waves are in non-decreasing risk order*.

## 7. What was deliberately left out
Actual VM replication (use AWS MGN), database replication (use AWS DMS), live pricing, network discovery, and multi-account landing zones. The toolkit produces the plan, the target environment and the verified data path those services plug into.
