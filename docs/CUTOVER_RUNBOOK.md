# Cutover runbook (per wave)

Applies to one wave from `python -m migration_toolkit plan`. Servers are cut over in the order the plan lists them (dependencies first).

## Roles
Cutover lead, application owner, DBA, network engineer, communications owner. Name each person and a deputy before the wave starts.

## T-14 to T-7 days: readiness
- [ ] All `plan` issues for this wave are closed or explicitly accepted (missing dependency resolved, hybrid connectivity for Retain/Retire dependencies tested, cycle owner identified).
- [ ] Target stack deployed from `target-architecture.yaml`; `cfn-lint` clean; alarms subscribed to the on-call address.
- [ ] Replication running and lag within agreed threshold (< 5 minutes, or your own number).
- [ ] S3 data: `manifest` built, `upload` complete, `verify --deep` passes.
- [ ] Application owner has signed off a functional test script and the pass criteria.
- [ ] Backups of source systems taken and restore tested.
- [ ] Change request approved; cutover window and freeze communicated.
- [ ] DNS TTLs lowered to 60 seconds (do this at least one old-TTL period before cutover).

## T-1 day
- [ ] Re-run `verify --deep`; re-run `upload` (should report 0 uploaded).
- [ ] Confirm rollback owner, rollback decision deadline, and communication channel.
- [ ] Freeze changes on in-scope systems.

## Cutover (T-0)
1. Announce start in the agreed channel.
2. Stop writes on the source (maintenance page / application stop).
3. Wait for final replication sync; record the sync timestamp.
4. Cut over servers in plan order. For each: start on AWS, run the smoke test, record result and time.
5. Run `verify --deep` on migrated data one last time.
6. Run the full functional test script from the application owner.
7. Switch DNS (or ALB weighting) to AWS. Keep source systems stopped but intact.
8. Confirm health: ALB healthy host count, no alarm in `ALARM` state, RDS connections normal, error rate at baseline.

## Go / no-go checkpoint
Decide at the pre-agreed time, not when everyone is tired. **No-go** if: any critical test fails, replication lag is not zero at final sync, data verification fails, or error rate is above baseline with no explained cause.

## Rollback
1. Point DNS back to the source (TTL is 60 s).
2. Restart source application; confirm it is the system of record again.
3. If writes happened on AWS after cutover, export and reconcile them before reopening (decide this *before* cutover whether that is feasible; if not, rollback is only valid inside the early window).
4. Announce rollback; record the cause; reschedule.

## Hypercare (T+0 to T+14 days)
- Daily review of alarms, cost and error rates for the first week.
- Keep source systems powered off but retained for the agreed period (typically 14-30 days) before decommission.
- Right-size again with real AWS utilisation after two weeks.
- Close out: decommission sources, remove temporary hybrid connectivity, update CMDB and runbooks, hold a retrospective.

## Evidence to keep
Wave plan version, verification outputs, test script results, cutover timeline with timestamps, approvals, rollback decision record.
