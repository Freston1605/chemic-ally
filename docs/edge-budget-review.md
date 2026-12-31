# Edge budget-review record

> **Status:** historical outcome recorded 2026-12-31. The edge request
> ceiling, its observation window, and the deployment spanning two stacks were
> retired by the provider-neutral container migration in commit `3b82855`
> (#126). This document records the outcome; it is not an active runbook.

## Review outcome

- Verdict: `keep` (structural only) — the shipped in-app throttle scopes stay
  unchanged.
- **Verdict basis:** `structural` — there is no observation record in the
  repository to support a traffic-based decision.
- Observed traffic: `null` — reason: no observation record is available
  because the observer and budget-review engine (`scripts/review_edge_budget.py`)
  were removed in #126 along with `edge-template.yaml`. Null is not zero
  traffic: no data is not zero traffic, and the absence of an observation must
  never be reported as zero traffic or a quiet site.
- **Decision note:** this record changes no in-app throttle scope (`D021`);
  the review was read-only and its outcome does not retune any budget.

## Shipped in-app budgets (unchanged)

| Scope | Shipped default | Production override |
|---|---|---|
| `simulate` | `60/min` | `THROTTLE_RATE_SIMULATE` |
| `scores` | `30/min` | `THROTTLE_RATE_SCORES` |

Source: `REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']` in
`config/settings/base.py`, with production overrides parsed in
`config/settings/production.py`. The cheap read-only levels and progress
endpoints remain unthrottled by design.

## Retired two-stack operation (historical record)

Before the provider-neutral migration, the AWS deployment ran as two stacks in
two regions:

- **App stack** `chemically` in `us-east-2`: application runtime, database,
  and the distribution (taking `EdgeWebACLArn`, exporting `DistributionArn`).
- **Edge stack** `chemically-edge` in `us-east-1`: the web ACL and its
  rate-based rule (exporting `WebACLArn`).

The complete historical operating order was:

1. Deploy the edge stack, which creates the web ACL in `us-east-1` and exports
   `WebACLArn`.
2. Deploy the app stack with that ARN; the distribution attaches the rule
   through its `WebACLId` (the association API rejects a distribution ARN
   directly).
3. Verify the attachment and the distribution identity after the deploy: the
   distribution identity was captured before the app-stack deploy and compared
   after it, so an in-place update that changed the distribution ID or ARN
   failed the run instead of silently detaching the rule.

The observation window used `Count` mode first (measure without refusing
traffic), then switched to `Block` once the counters were reviewed; the switch
and its rollback were a single parameter change, and no data was never treated
as zero traffic. The deploy job owned the action parameter on every run, so a
manual change was reverted by the next CI run unless the workflow setting was
changed with it. Credentials needed WAFv2 and CloudFormation access in
`us-east-1` as well as `us-east-2`; the two stacks were otherwise independent,
so an edge-stack failure left the app serving under the in-app throttles and
could be retried without touching the app stack. The origin header check was
rolled out header first, enforcement second. Evidence kept for each run: the
CI run URL, the observer and block-probe output, the count/block records, the
counter readings, and the green live probe.

All of that tooling — templates, edge scripts, deploy and observation
workflows, runtime middleware/metrics, and their tests — was removed in commit
`3b82855` (#126). The current production architecture is a single
provider-neutral portable container with PostgreSQL, WhiteNoise, and the in-app
DRF scoped throttles above. No active two-stack, edge-rule, or origin-header
procedure remains; only this historical record and the git history at
`3b82855^` are kept.
