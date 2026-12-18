# OPS_PLAYBOOK.md — ChemicAlly Infrastructure Runbook

> **Purpose:** This document aligns engineers and operational agents on the deployment architecture, secrets management, disaster recovery, and day-to-day operational procedures for ChemicAlly.
>
> **Last updated:** 2026-10-22
> **AWS Account:** `768125641662`
> **Region:** `us-east-2` (application stack) / `us-east-1` (edge stack)

---

## 1. Environment Architecture

### Pipeline Flow

```
┌──────────────┐     ┌──────────────────────────────────┐     ┌───────────────────┐     ┌──────────────────────────┐
│  Developer   │────▶│  GitHub Actions Runner             │────▶│  ECR + Lambda      │────▶│  Production Environment  │
│  Push to     │     │  (ubuntu-latest)                   │     │  (us-east-2)       │     │                          │
│  main        │     │                                    │     │                    │     │  Lambda (1024MB, 30s)    │
│              │     │  1. Parallel lint/type/test (3.14) │     │  1. Docker build   │     │  └─ Function URL         │
│              │     │  2. Security Scan (pip-audit)      │     │  2. Push to ECR    │     │  CloudFront (CDN + SSL)  │
│              │     │  3. Build Docker image             │     │  3. SAM deploy     │     │  RDS: PostgreSQL 18.3    │
│              │     │  4. Deploy via SAM                 │     │                    │     │  S3: chemically-env      │
│              │     │                                    │     │                    │     │  Domain: chemic-ally.xyz │
└──────────────┘     └──────────────────────────────────┘     └───────────────────┘     └──────────────────────────┘
```

### Environment Matrix

| Environment | Branch | Settings Module | Database | Deploy Trigger |
|-------------|--------|-----------------|----------|----------------|
| **Local Dev** | Any feature branch | `config.settings.development` | SQLite (`db.sqlite3`) | N/A — `uv run python manage.py runserver` |
| **CI/Runner** | PR to `main` | `config.settings.development` | SQLite (ephemeral) | Push/PR to `main` |
| **Production** | `main` | `config.settings.production` | RDS PostgreSQL 18.3 (5GB, single-AZ) | Push to `main` via CI |

---

## 2. Live AWS Resource Inventory

### Compute

| Resource | ID | Details |
|----------|----|---------|
| **Lambda Function** | `chemically-DjangoFunction-*` | Container image, 1024MB, 30s timeout, Python 3.14 |
| **Function URL** | `*.lambda-url.us-east-2.on.aws` | AuthType: NONE (restricted to CloudFront) |
| **ECR Repository** | `chemically` | Stores container images, scan on push, 10-image retention |
| **CloudFront Distribution** | `*` | Custom domain: chemic-ally.xyz, origin: Function URL |

### Database

| Resource | ID | Details |
|----------|----|---------|
| **RDS Instance** | `chemically-db` | PostgreSQL 18.6, db.t3.micro, 20GB gp3, single-AZ, encrypted |
| **RDS Endpoint** | `chemically-db.cb46qw8cwu75.us-east-2.rds.amazonaws.com:5432` | Set as Lambda env vars via SSM `/chemically/rds/endpoint` |
| **Multi-AZ** | No | Single-AZ deployment |
| **DB User** | `chemically` | DB name `chemically_db` |

### Networking

| Resource | ID | Details |
|----------|----|---------|
| **VPC** | `vpc-0dbf831689e8a98b9` | — |
| **Lambda Security Group** | Managed by SAM | Outbound: all traffic, Inbound: VPC CIDR |
| **Custom Domain** | `chemic-ally.xyz` | DNS hosted in Cloudflare (free plan); SSL via ACM (auto-renewing, DNS-validated through Cloudflare) |

### Storage

| Resource | ID | Details |
|----------|----|---------|
| **App S3 Bucket** | `chemically-env-768125641662` | Static/media files via django-storages |

### IAM

| Resource | ARN | Purpose |
|----------|-----|---------|
| **Lambda Execution Role** | Managed by SAM | Grants logs (CloudWatch), S3 access, VPC access |
| **Deploy IAM User** | `arn:aws:iam::768125641662:user/Franco` | Used by CI/CD |

---

## 3. Environment Variables & Secrets Matrix

### GitHub Actions Secrets

Configure in **GitHub → Repository → Settings → Secrets and variables → Actions**:

| Secret Name | Description | Used In | Required |
|-------------|-------------|---------|----------|
| `AWS_ACCESS_KEY_ID` | IAM user access key | Build + Deploy | Yes |
| `AWS_SECRET_ACCESS_KEY` | IAM user secret key | Build + Deploy | Yes |
| `DJANGO_SECRET_KEY` | Django signing key | Build (collectstatic) | Yes |
| `ORIGIN_SECRET` | Shared secret CloudFront stamps on every origin request (M006/S03, R029) | Deploy (SAM `OriginSecret` parameter) | Yes |
| `AWS_STORAGE_BUCKET_NAME` | S3 bucket for static files (`chemically-env`) | Build (collectstatic) | Yes |
| `ROUTE53_HOSTED_ZONE_ID` | (removed) Route 53 is no longer used | — | No |
| `CLOUDFLARE_API_TOKEN` | Cloudflare API token with `Zone:DNS:Edit` on chemic-ally.xyz | Deploy (ACM validation + DNS sync) | Yes |
| `CLOUDFLARE_ZONE_ID` | Cloudflare zone id for chemic-ally.xyz | Deploy (ACM validation + DNS sync) | Yes |

### Lambda Environment Variables

Set in the SAM `template.yaml` under `Function.Environment.Variables` or via the Lambda console.

| Variable | Source | Notes |
|----------|--------|-------|
| `DJANGO_SETTINGS_MODULE` | `config.settings.production` | Hardcoded in template |
| `ALLOWED_HOSTS` | `.chemic-ally.xyz` | Hardcoded in template |
| `SECRET_KEY` | SSM Parameter Store or env var | Required |
| `AWS_STORAGE_BUCKET_NAME` | `chemically-env` | Required |
| `AWS_S3_REGION_NAME` | `us-east-2` | Required |
| `RDS_DB_NAME` | RDS instance value | Required |
| `RDS_USERNAME` | `ebroot` | Required |
| `RDS_PASSWORD` | RDS instance value | Required |
| `RDS_HOSTNAME` | RDS endpoint | Required |
| `RDS_PORT` | `5432` | Required |
| `ORIGIN_HEADER_NAME` | `X-ChemicAlly-Origin` | Hardcoded in template (CloudFront origin custom header) |
| `ORIGIN_HEADER_SECRET` | SAM parameter `OriginSecret` (NoEcho) | Required — the origin header guard is inert without it |

### RDS Variables

Same connection details as before, now set explicitly as Lambda environment variables (EB no longer auto-injects them).

### OIDC Setup (Recommended Future Improvement)

Follow the same OIDC setup documented in the previous version of this playbook. Replace EB deploy permissions with:
- ECR: `ecr:GetDownloadUrlForLayer`, `ecr:BatchGetImage`, `ecr:BatchCheckLayerAvailability`, `ecr:PutImage`, `ecr:InitiateLayerUpload`, `ecr:UploadLayerPart`, `ecr:CompleteLayerUpload`
- Lambda: `lambda:UpdateFunctionCode`, `lambda:GetFunction`
- CloudFormation: `cloudformation:DescribeStacks`, `cloudformation:CreateChangeSet`, `cloudformation:ExecuteChangeSet`

---

## 4. Disaster Recovery & Rollback Protocols

### Immediate Rollback (< 2 minutes)

#### Option A: Re-deploy previous image tag

```bash
# Find the previous image tag in ECR
aws ecr describe-images --repository-name chemically --region us-east-2

# Deploy the previous image
aws lambda update-function-code \
  --function-name chemically-DjangoFunction-XXXXX \
  --image-uri 768125641662.dkr.ecr.us-east-2.amazonaws.com/chemically:<PREVIOUS_TAG> \
  --region us-east-2
```

#### Option B: SAM rollback

```bash
# List stack events to find previous version
aws cloudformation describe-stack-events \
  --stack-name chemically \
  --region us-east-2

# Rollback via CloudFormation
aws cloudformation rollback-stack \
  --stack-name chemically \
  --region us-east-2
```

#### Option C: Git Revert

```bash
git checkout main
git revert HEAD
git push origin main
# CI pipeline builds and deploys the reverted code
```

### Database Migration Rollback

```bash
# Invoke a one-off Lambda with a management command
# Temporarily set the handler to run migrations, or run locally:
# (requires network access to RDS)
uv run python manage.py migrate chemistry_calculators <previous_migration_number>

# Or via Lambda: create a custom handler that runs migrations
```

> **WARNING:** Reversing migrations that drop columns or delete data is **not reversible**. Always backup RDS before running migrations.

### RDS Backup & Restore

```bash
# Create manual snapshot before risky operations
aws rds create-db-snapshot \
  --db-instance-identifier awseb-e-2fcyjhgyu9-stack-awsebrdsdatabase-7dafhgsyrlmy \
  --db-snapshot-identifier pre-deploy-$(date +%Y%m%d-%H%M%S) \
  --region us-east-2

# Restore from snapshot (creates new instance)
aws rds restore-db-instance-from-db-snapshot \
  --db-instance-identifier chemically-restored \
  --db-snapshot-identifier <SNAPSHOT_ID> \
  --region us-east-2
```

### Incident Response Checklist

| Step | Action | Owner |
|------|--------|-------|
| 1 | Identify breaking change (monitoring alert, user report) | On-call |
| 2 | Execute rollback (Option A/B/C above) | On-call |
| 3 | Verify rollback success — smoke test the site | On-call |
| 4 | Create incident ticket with root cause analysis | Engineering |
| 5 | Fix issue in feature branch, re-run CI/CD pipeline | Engineering |
| 6 | Post-incident review and update runbook | Team |

---

## 5. Operational Procedures

### Deploying a New Version

**Automated (CI/CD):**
1. Merge code to `main` branch
2. GitHub Actions pipeline (locked uv dependencies from `uv.lock`): parallel jobs Lint (ruff + cfn-lint), Typecheck (ty), Test, and Security Scan all gate the Docker build/push → SAM deploy
3. Monitor: AWS Lambda console or CloudWatch

**Local quality gates (optional):**
`uv sync --locked` creates and manages `.venv` from `pyproject.toml` and `uv.lock` (including the `dev` dependency group). Pre-commit hooks are a local-only developer convenience; the CI pipeline runs the direct pinned `ruff check .` and `ty check` commands and does not execute or validate hooks. To reproduce the gates locally:

```bash
uv sync --locked
uv run pre-commit install
uv run pre-commit run --all-files
uv run ruff check .
uv run ty check
uv run pytest -v
```

**Manual (fallback):**
```bash
# Build and push Docker image
aws ecr get-login-password --region us-east-2 | docker login --username AWS --password-stdin 768125641662.dkr.ecr.us-east-2.amazonaws.com
docker build -t chemically .
docker tag chemically:latest 768125641662.dkr.ecr.us-east-2.amazonaws.com/chemically:manual-$(date +%Y%m%d%H%M%S)
docker push 768125641662.dkr.ecr.us-east-2.amazonaws.com/chemically:manual-$(date +%Y%m%d%H%M%S)

# Deploy
# NOTE: the OriginSecret parameter has no default on purpose -- it carries the
# CloudFront origin header guard secret and must never be committed. Supply it
# from the secret store (or read it back from the current stack).
# NOTE (M007/S01): the app stack contains NO WAFv2 resource. A CloudFront-scoped
# web ACL can only be created in us-east-1, so the edge rate limit lives in the
# separate us-east-1 edge stack -- see the section below.
sam deploy \
  --template-file template.yaml \
  --stack-name chemically \
  --capabilities CAPABILITY_IAM \
  --region us-east-2 \
  --parameter-overrides \
    ImageTag=manual-$(date +%Y%m%d%H%M%S) \
    OriginSecret="$ORIGIN_SECRET"
```

### The two-stack deployment: app stack (us-east-2) and edge stack (us-east-1)

**Why two stacks.** AWS accepts WAFv2 web ACLs with `Scope: CLOUDFRONT` only
in us-east-1, while the application stack (Lambda, VPC, RDS) lives in
us-east-2 (D015/D018). The edge rate limit therefore lives in its own stack,
`chemically-edge`, and takes the live distribution's ARN as a parameter. The
app stack (`chemically`) keeps the distribution and exports its ARN.

| Stack | Template | Region | Contents |
|-------|----------|--------|----------|
| `chemically` | `template.yaml` | us-east-2 | Lambda, VPC, RDS, S3, the CloudFront distribution (takes `EdgeWebACLArn`, exports `DistributionArn`) |
| `chemically-edge` | `edge-template.yaml` | us-east-1 | the WAF web ACL (exports `WebACLArn`) |

Since M007/S01 the app stack declares **no** `AWS::WAFv2` resource at all:
declaring one in us-east-2 makes every deploy fail on a resource that region
cannot create. The edge stack is the only home of the rate limit.

**How the rule is attached (M007/S06 -- corrected on 2026-10-22).** The
WAFv2 API does not accept a CloudFront distribution ARN: every shape was
rejected live with `WAFInvalidParameterException ... field: RESOURCE_ARN`.
AWS's own CLI reference for `associate-web-acl` says why: *"For Amazon
CloudFront, call `UpdateDistribution` for the distribution and provide the
Amazon Resource Name (ARN) of the web ACL in the web ACL ID."*

So the attachment lives on the **distribution**: the edge stack creates the
web ACL and exports its ARN, and the app stack sets the distribution's
`WebACLId` to that ARN (`EdgeWebACLArn` parameter). The handover therefore
runs the other way round, and neither stack has to know the other's
resources -- which also removes the circular dependency the other direction
would have created.

**Order (never reversed):**
1. Deploy the edge stack (us-east-1). It creates the rule and exports
   `WebACLArn`.
2. Deploy the app stack (us-east-2) with that ARN as `EdgeWebACLArn`. It
   attaches the rule to the distribution.
3. Verify the attachment -- the live distribution must carry exactly that
   web ACL. A rule that exists but is not attached enforces nothing, and
   that must never pass silently.

**Keep the distribution's identity on record.** The edge stack is handed the
distribution's ARN once. CloudFormation updates a CloudFront distribution IN
PLACE while its logical ID is unchanged, so the ID -- and the ARN -- survive
an ordinary deploy; they change only if the stack is deleted and recreated.
Capture the identity before a deploy and compare after it, so a replaced
distribution is caught instead of silently detaching the edge association:

```bash
# BEFORE the app-stack deploy: capture the live identity
uv run --locked --no-dev python scripts/verify_distribution_identity.py --region us-east-2 \
  | tee /tmp/distribution-before.txt
BEFORE_ID=$(grep '^DISTRIBUTION_ID=' /tmp/distribution-before.txt | cut -d= -f2)

# AFTER the app-stack deploy: the ID must be unchanged
uv run --locked --no-dev python scripts/verify_distribution_identity.py --region us-east-2 \
  --expect-distribution-id "$BEFORE_ID"
```

The script is read-only (`cloudformation:DescribeStacks` and
`cloudfront:ListDistributions`) and exits non-zero when the stack is not in
a state that describes the live deployment, when the exported
`DistributionArn` does not match the live distribution, or when the
distribution ID changed.

```bash
# 1. Edge stack (us-east-1) -- Count mode (the canary). It creates the
#    web ACL and exports its ARN.
sam deploy \
  --template-file edge-template.yaml \
  --stack-name chemically-edge \
  --region us-east-1 \
  --parameter-overrides \
    WafRateLimit=2000 \
    WafAction=Count \
  --no-fail-on-empty-changeset

# 2. Read the web ACL the edge stack created
EDGE_ACL=$(aws cloudformation describe-stacks \
  --stack-name chemically-edge --region us-east-1 \
  --query "Stacks[0].Outputs[?OutputKey=='WebACLArn'].OutputValue" \
  --output text)

# 3. App stack (us-east-2) -- the distribution ATTACHES the web ACL
#    through its WebACLId, so the app stack needs the ACL's ARN.
sam deploy \
  --template-file template.yaml \
  --stack-name chemically \
  --capabilities CAPABILITY_IAM \
  --region us-east-2 \
  --parameter-overrides \
    ImageTag="$IMAGE_TAG" \
    CertificateArn="$CERTIFICATE_ARN" \
    RDSPassword="$RDS_PASSWORD" \
    DjangoSecretKey="$DJANGO_SECRET_KEY" \
    OriginSecret="$ORIGIN_SECRET" \
    EdgeWebACLArn="$EDGE_ACL" \
  --no-fail-on-empty-changeset

# 4. Verify the attachment: the live distribution must carry that ACL
uv run --locked --no-dev python scripts/verify_edge.py \
  --app-stack-name chemically --app-region us-east-2 \
  --edge-stack-name chemically-edge --edge-region us-east-1
```

**Switching the rule from Count to Block (the canary, and the rollback):**

The full canary procedure -- the window, the counters, the flip, the proof, the evidence and the rollback -- is in "Canarying the edge rate rule: Count first, then Block" further down this page.

```bash
sam deploy --template-file edge-template.yaml --stack-name chemically-edge \
  --region us-east-1 \
  --parameter-overrides WafRateLimit=2000 WafAction=Block
```

`Count` measures the traffic without touching a single request; `Block`
refuses it at the edge, before Lambda. The same parameter change is the
rollback, so the canary never needs a code change.

**CI owns the edge stack's action.** The deploy job sets the action from
ONE workflow setting, `WAF_ACTION` (default `Count`), in
`.github/workflows/deploy.yml`, and it re-deploys the edge stack before every
app deploy (the edge stack's `WebACLArn` is re-read on each run and handed
to the app stack, which attaches it to the distribution). A
manual `sam deploy ... WafAction=Block` is therefore **reverted by the next
CI run**, which redeploys the edge stack with `WAF_ACTION=Count`, unless
that workflow setting is changed to `Block` at the same time. To switch the
canary for real: change `WAF_ACTION` in the workflow and push to `main`.
A manual deploy alone does not survive the next CI run, so a rollback that
must hold has to be made in the workflow.

**Credentials:** the deploy principal needs WAFv2 and CloudFormation
permissions in us-east-1 in addition to us-east-2. The GitHub Actions
credentials (`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`) are account-wide,
so the region is a parameter, not a second credential set.

**Rollback:** the two stacks are independent. If the edge deploy fails, the
site keeps serving and the in-app throttles (D016) remain the only bound --
re-run the edge deploy. The app stack never depends on the edge stack.

### Canarying the edge rate rule: Count first, then Block

The edge rate rule ships in `Count` mode and stays there until somebody
reads the window and decides to flip it. This section is the whole
procedure: how long to watch, what the counters mean, how to flip, what
the proof shows, which evidence to keep, and how to roll back.

**The two phases.**

| Phase | What is live | What the rule does |
|-------|--------------|--------------------|
| **Count (the default)** | `WAF_ACTION: Count` | Measures the traffic against the ceiling without touching a single request. |
| **Block** | `WAF_ACTION: Block` | Refuses the request at the edge, before it reaches Lambda. |

The switch between them is ONE workflow setting, `WAF_ACTION`, in
`.github/workflows/deploy.yml`. Its default is `Count`, so a deploy nobody
reviewed can never refuse traffic.

**CI owns the switch.** The deploy job passes `WAF_ACTION` to the edge
stack on every run, so a manual edge deploy that sets the action to
`Block` is **reverted by the next CI run**, which redeploys the edge stack
with the workflow's setting -- unless `WAF_ACTION` is changed to `Block` at
the same time. The manual command that CI would undo is:

```bash
sam deploy --template-file edge-template.yaml --stack-name chemically-edge \
  --region us-east-1 \
  --parameter-overrides WafRateLimit=2000 WafAction=Block
```

A rollback that must hold is therefore made in the workflow, never by hand.

**The window is a judgement call, not a constant.** How long the rule
counts is decided by how much real traffic has to pass before the counters
mean something: a quiet hour of counters proves nothing about a busy day.
The decision belongs to the operator, with the counters in hand. Read the
window first, then choose it. The deploy job observes 24 hours by default
(`--minutes 1440`).

**The observer.** Read the live Count window with:

```bash
uv run --locked --no-dev python scripts/verify_edge_canary.py --edge-stack-name chemically-edge --edge-region us-east-1 --expect-action Count --minutes 1440 --site-url https://chemic-ally.xyz --record-out edge-canary-count-record.json
```

It is read-only: it creates, changes and deletes nothing. In one run it
proves:

* the live action, the live ceiling and the live evaluation window -- the
  inherited 2000/300s -- all read from the LIVE web ACL and not from the
  stack parameter (the parameter is what was REQUESTED; the ACL is what
  is ENFORCED);
* the three counters for the window, with the metric dimensions DISCOVERED
  through `cloudwatch:ListMetrics` and never guessed;
* that the ordinary site still serves 200 -- the "no legitimate request was
  refused" observation, taken live rather than assumed.

**The three counters.** They live in the `AWS/WAFV2` namespace, on the
`EdgeRateLimit` rule:

| Counter | What it means |
|---------|---------------|
| `AllowedRequests` | Traffic that flowed through the rule's scope-down. |
| `CountedRequests` | Requests that reached the ceiling. In Count mode they were measured instead of refused. |
| `BlockedRequests` | Refusals. It must stay 0 while the rule counts. |

**"No data is not zero traffic."** A window with no datapoints is not
evidence of a quiet site; it is evidence that nothing was observed. The
observer fails on an empty window on purpose (`--require-data` is on by
default) instead of reporting a comfortable zero.

**The ceiling-breach rule.** `CountedRequests > 0` means at least one
source address reached the inherited 2000/300s ceiling, i.e. real requests
WOULD have been refused. The ceiling is inherited and is NOT retuned by
this milestone (D021): the recorded numbers are the INPUT to the budget
review, not a licence to change the limit here.

**The budget-review hand-off.** The observer's JSON record -- uploaded by
the deploy job as the `edge-canary-count-record` artifact -- is what the
budget review (M007/S06) reads. The review decides whether 2000/300s
stays.

**The flip.** Change `WAF_ACTION` to `Block` in `.github/workflows/deploy.yml`
and push to `main`. That single reviewed change is the whole operation:
the deploy job detects that the live action changed and runs the block
probe automatically.

**What the probe does and proves.** It sends a bounded, paced burst at
`/hplc/api/levels/` -- a cheap read-only path inside the rule's scope --
and proves that the edge refused the request before the origin ever saw
it:

* the edge answered with a 403 whose body is NOT the origin guard's
  refusal body ("Forbidden: request did not arrive through the CloudFront
  origin.") -- that body would mean the request never came through
  CloudFront at all;
* the same path WAS answered by the origin a moment earlier, before the
  trip: the proof that the path is live and that the refusal is new;
* the WAF's `BlockedRequests` counter increased;
* the Lambda `Invocations` counter did NOT grow by the blocked requests --
  the origin never saw them;
* the ordinary site still serves 200 afterwards.

The deploy job runs exactly this command:

```bash
uv run --locked --no-dev python scripts/verify_edge_block.py --edge-stack-name chemically-edge --edge-region us-east-1 --site-url https://chemic-ally.xyz --path /hplc/api/levels/ --confirm-live --record-out edge-canary-block-record.json
```

**The safety bounds.** The burst is capped (`--requests`, default 2600)
and paced (`--rate`, default 12/s, so roughly three to four minutes). It
only touches the cheap read-only API path; the equilibria solver path is
never used by the probe. The rule aggregates per source IP, so no visitor
is refused -- only the probe's own address. That address stays over the
ceiling for the rest of the evaluation window, which is why the probe runs
as the LAST step of the deploy job: nothing that runs after it may be
affected by that.

**The evidence to keep.** For the Count window and for the flip, keep:

* the CI run URL of the deploy job;
* the observer's printed lines;
* the `edge-canary-count-record` artifact;
* the probe's printed lines;
* the `edge-canary-block-record` artifact;
* the counter readings -- the three numbers the window produced;
* the green `live-probe` job.

**What to read when the canary looks wrong.**

* the observer's own FAIL line -- it names the contract that failed (the
  stack does not describe the live deployment, the web ACL holds no
  `EdgeRateLimit` rule, the live action contradicts the deploy, the
  ceiling is unreadable, the window holds no observations,
  `BlockedRequests` moved while the rule counts, or the site did not
  serve 200);
* the probe's own FAIL line -- it names the contract that failed (the
  rule is not blocking, the probe path is outside the rule's scope, the
  address was already over the ceiling, the WAF counter did not move, the
  origin-side counter is unreadable, or the origin-side counter shows the
  blocked requests);
* the `BlockedRequests` counter in the `AWS/WAFV2` namespace -- while the
  rule counts it must be 0;
* the `live-probe` job -- if it went red, the ordinary site is in trouble
  and that is the first thing to look at.

**The rollback.** Set `WAF_ACTION` back to `Count` and push to `main`. It
is a parameter change, not a code change, and the rule stops refusing at
once. A rollback that must hold is made in the workflow, because CI owns
the switch.

**The permissions the canary needs.** In us-east-1 the observer and the
probe need read access: `wafv2:GetWebACL`, `cloudformation:DescribeStacks`,
`cloudwatch:ListMetrics` and `cloudwatch:GetMetricStatistics`. The canary
needs CloudWatch READ in us-east-1, which the edge deploy alone does not
need. The origin-side counter additionally needs Lambda read in us-east-2.

**The CI steps the operator will look for.** The deploy job's step names
are "Read the live edge rule action" (it decides whether this run is a
flip), "Observe the edge canary (Count mode)" (the observer) and "Prove
the edge block (Block mode)" (the probe). If one of them is missing from
the run, the runbook and the workflow have drifted apart -- re-read this
section before flipping anything.

### Rolling out the origin guard: header first, enforcement second

The origin guard (`chemically.middleware.OriginHeaderGuardMiddleware`) refuses
every request that does not carry the `X-ChemicAlly-Origin` header that
CloudFront stamps on origin requests. Turning it on is therefore a TWO-PHASE
rollout: the header goes live first, enforcement second. This section is the
whole procedure. After reading it you can flip the switch safely, or roll it
back, without asking anybody.

**The two phases.**

| Phase | What is live | What the guard does |
|-------|--------------|---------------------|
| **Phase 1 (the default)** | The CloudFront origin stamps `X-ChemicAlly-Origin`; the Lambda carries NO `ORIGIN_HEADER_SECRET` | Nothing. The guard is INERT: it cannot refuse anything. |
| **Phase 2** | The Lambda carries the shared origin secret as `ORIGIN_HEADER_SECRET` | Every request that did not come through CloudFront is refused with the fixed 403 body (`Forbidden: request did not arrive through the CloudFront origin.`) and counted in the `ChemicAlly/OriginGuardRefusals` metric. |

The switch between them is ONE workflow setting, `ENFORCE_ORIGIN_GUARD`, in
`.github/workflows/deploy.yml`. Its default is `"false"` (phase 1), so a
deploy nobody reviewed can never refuse traffic.

**Why the order matters.** The guard refuses every request that does not
carry the header, so the header must already be live on EVERY CloudFront edge
before the guard may enforce. A distribution configuration change takes "a
few minutes" to propagate to all edge locations, and CloudFormation does not
order the Lambda update against the distribution update: if the Lambda is
updated first, the site refuses its own legitimate traffic until the
distribution starts stamping the header. Header first, enforcement second is
the only order in which that window cannot happen.

**The pre-flight (run this before flipping the switch).**

```bash
uv run --locked --no-dev python scripts/verify_origin_guard.py --expect header-live
```

It proves, read-only, that the origin that actually serves the Function URL
stamps `X-ChemicAlly-Origin` with a non-empty value, that the header name
agrees across the stack parameter and the Lambda environment, that the
distribution has not changed for at least ten minutes (so the header has had
time to reach every edge), and that a Lambda which already carries the secret
matches the stamped value.

It changes nothing: it only describes the live state. It needs AWS
credentials with read access to CloudFormation, CloudFront, Lambda and
CloudWatch -- the same credentials the deploy job uses.

The deploy job runs this pre-flight automatically, as its own step
("Preflight: the origin header must be live before enforcement"), immediately
before the SAM deploy, and only when `ENFORCE_ORIGIN_GUARD` is `"true"`. So a
flip without a live header fails the deploy instead of taking the site down.
The pre-flight cannot be swallowed: it is not `|| true` and it has no
`continue-on-error`.

**Phase 1 -- ship the header, keep the guard inert.**

1. Leave `ENFORCE_ORIGIN_GUARD: "false"` in `.github/workflows/deploy.yml`.
2. Push to `main` and let the deploy job run.
3. Read the deploy job's "Verify the origin guard rollout" step. It must
   report that the origin header is live on the live origin, that the guard
   is inert, and that the public site serves 200.
4. The refusal metric must stay at zero: an inert guard refuses nothing.

```bash
# The refusal count must be zero after a phase-1 deploy
aws cloudwatch get-metric-statistics \
  --namespace ChemicAlly \
  --metric-name OriginGuardRefusals \
  --statistics Sum \
  --period 300 \
  --start-time "$(date -u -d '1 hour ago' +%Y-%m-%dT%H:%M:%SZ)" \
  --region us-east-2
```

**Phase 2 -- turn on enforcement.**

1. Change that single setting to `ENFORCE_ORIGIN_GUARD: "true"` in
   `.github/workflows/deploy.yml`.
2. Push to `main`. This is ONE reviewed change; nothing else changes.
3. The same deploy run proves the new behaviour: a direct Function-URL call
   is refused with the fixed 403 body, the refusal is counted in the metric,
   and the public site still serves 200.
4. The deploy job's pre-flight runs first and refuses to continue if the
   origin header is not live. A deploy that fails there changed nothing: the
   previous deployment is still the live one.

**The evidence to keep.** For BOTH phases, keep:

* the CI run URL (the deploy job of the run that shipped the phase);
* the output of the "Verify the origin guard rollout" step;
* the reading of the refusal metric (`ChemicAlly/OriginGuardRefusals`) taken
  after the run;
* the record that no legitimate request was refused: the public site served
  200 and the `live-probe` job stayed green in both phases.

**The rollback.** Flip the setting back to `ENFORCE_ORIGIN_GUARD: "false"` and
push. The next deploy ships a Lambda with no `ORIGIN_HEADER_SECRET`, so the
guard is inert again and refuses nothing.

**CI owns the switch.** The deploy job passes the setting to the deploy as
the `EnforceOriginGuard` parameter override on every run. A manual
`sam deploy ... EnforceOriginGuard=false` (or `EnforceOriginGuard=true`) is
therefore **reverted by the next CI run**, which redeploys the app stack with
the workflow's setting, unless that setting is changed at the same time. A
rollback that must hold has to be made in the workflow.

**The secret rule: never rotate `ORIGIN_SECRET` in the same deploy that
enables enforcement.** A rotation changes the value CloudFront stamps AND the
value the Lambda compares against, in the same stack operation. The
distribution's new value needs "a few minutes" to reach every edge, and
during that window the Lambda refuses the legitimate requests that arrive
carrying the old value. Rotate in a phase-1 deploy (the guard is inert, so a
refused request costs nothing), wait for the propagation, and only then
enable enforcement in a later deploy.

**What to read when something looks wrong.**

* the refusal metric `ChemicAlly/OriginGuardRefusals` (the command above);
* the alarm `chemically-origin-guard-refusals` -- see "Priority 3";
* the middleware's WARNING log line, "Origin header guard refused a request
  without the CloudFront origin header", in the Lambda's CloudWatch log
  group;
* the verification step's own FAIL message, which names the contract that
  failed (the header is not live, the guard is not enforcing, the refusal
  body is not the fixed body, the metric did not move, or the public site did
  not serve 200).

### Running Django Management Commands

Lambda does not have an interactive shell. Use one of:

```bash
# Option 1: Invoke Lambda with a custom event (requires a handler that accepts commands)
aws lambda invoke \
  --function-name chemically-DjangoFunction-XXXXX \
  --payload '{"command": "migrate"}' \
  --region us-east-2 \
  response.json

# Option 2: Run locally with production settings (requires RDS network access)
DJANGO_SETTINGS_MODULE=config.settings.production uv run --locked --no-dev --extra production python manage.py <command>
```

### Viewing Application Logs

```bash
# CloudWatch Logs (primary)
aws logs describe-log-groups --log-group-name-prefix /aws/lambda/chemically

# Tail recent Lambda logs
aws logs tail /aws/lambda/chemically-DjangoFunction-XXXXX --follow --region us-east-2

# CloudWatch Logs Insight query (SQL-like)
# Fields: @timestamp, @requestId, @message, @logStream
# Filter: { $.levelname = "ERROR" }
```

### Rotating Secrets

1. **Django SECRET_KEY:**
   - Generate: `uv run python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`
   - Update Lambda environment variable
   - Update GitHub secret `DJANGO_SECRET_KEY`
   - Redeploy

2. **AWS Credentials (CI):**
   - Rotate IAM user keys in AWS IAM Console
   - Update GitHub secrets `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`
   - No redeploy needed

3. **Origin secret (M006/S03, R029):**
   - Generate: `uv run python -c "import secrets; print(secrets.token_urlsafe(48))"`
   - Update the GitHub secret `ORIGIN_SECRET`
   - Redeploy: the new value must reach BOTH the Lambda environment
     (`ORIGIN_HEADER_SECRET`) and the CloudFront origin custom header. They are
     set from the same SAM parameter, so a single redeploy updates both.
     Until the redeploy lands, the old value is still the live one -- do not
     rotate it out of band.
   - Never rotate it in the same deploy that ENABLES enforcement, and rotate
     it in a phase-1 deploy (guard inert). The distribution's new value needs
     "a few minutes" to reach every edge, and until it does, the Lambda
     refuses legitimate requests carrying the old value. See "Rolling out the
     origin guard: header first, enforcement second" in section 5.

### Local Development with Lambda Emulation

```bash
# Option 1: Standard Django dev server
uv run python manage.py runserver

# Option 2: Test the container locally
docker build -t chemically .
docker run -p 9000:8080 chemically:latest
# Then visit http://localhost:9000/2015-03-31/functions/function/invocations
# Send a test event: {"httpMethod": "GET", "path": "/", "headers": {}}
```

---

## 6. Cost Analysis

| Item | Monthly Cost | Notes |
|------|-------------|-------|
| **Lambda** | ~$0.01-0.10 | Pay-per-request, ~1M requests/mo estimate |
| **ECR** | ~$0.01 | Storage for container images |
| **CloudFront** | ~$0 | Free tier covers low traffic |
| **ACM** | Free | Auto-renewing SSL certificates |
| **DNS (Cloudflare)** | Free | Authoritative DNS on the Cloudflare free plan; replaces Route 53 ($0.50/mo) |
| **RDS PostgreSQL** | ~$15 | Unchanged from EB architecture |
| **S3** | ~$0.10 | Static/media file storage |
| **Total (exc. RDS)** | **~$0.12-0.21/mo** | |
| **Total (inc. RDS)** | **~$15.12-15.21/mo** | |

**Previous EB cost:** ~$23.50/mo (EC2 t3.micro $8.50 + RDS $15)
**Lambda savings:** ~$8.30/mo (EC2 cost eliminated)

---

## 7. Security Hardening

### Priority 1 — Lambda Execution Role

The Lambda execution role should have least-privilege permissions:
- S3: only the `chemically-env` bucket
- RDS: only via VPC (no public access)
- CloudWatch: only `CreateLogGroup`, `CreateLogStream`, `PutLogEvents`

### Priority 2 — Restrict Function URL

The Function URL should only accept traffic from CloudFront. The Lambda resource policy in `template.yaml` grants `lambda:InvokeFunctionUrl` to `Principal "*"` (CloudFront cannot sign requests), so the Function URL is reachable by anyone who learns its URL. The bypass around the WAF is therefore closed in the application instead: CloudFront stamps every origin request with the `X-ChemicAlly-Origin` header (value: the NoEcho `OriginSecret` SAM parameter) and the Django middleware `chemically.middleware.OriginHeaderGuardMiddleware` refuses any request that does not carry it with 403.

Verify the guard is live:

```bash
# Must fail with 403: a direct Function-URL request carries no origin header.
curl -s -o /dev/null -w '%{http_code}\n' \
  "https://<function-url-id>.lambda-url.us-east-2.on.aws/"

# Must succeed with 200: the public site goes through CloudFront.
curl -s -o /dev/null -w '%{http_code}\n' https://chemic-ally.xyz/

aws lambda get-resource-policy \
  --function-name chemically-DjangoFunction-XXXXX \
  --region us-east-2
```

Rollout note: the guard is rolled out in TWO PHASES -- the origin header first, enforcement second -- and the procedure is "Rolling out the origin guard: header first, enforcement second" in section 5. The switch is the single `ENFORCE_ORIGIN_GUARD` setting in `.github/workflows/deploy.yml` (default `"false"`), and the deploy job refuses to enable enforcement until the origin header is live on the live distribution. The curl commands above are still the fastest way to see the two behaviours by hand: a 403 on the Function URL and a 200 on the public site.

### Priority 3 — Enable CloudWatch Alarms

| Metric | Namespace | Threshold | Action |
|--------|-----------|-----------|--------|
| `Errors` | AWS/Lambda | > 0 over 5 min | SNS alert |
| `Throttles` | AWS/Lambda | > 0 over 5 min | SNS alert |
| `Duration` | AWS/Lambda | > 25000 ms | SNS alert |
| `DatabaseConnections` | AWS/RDS | > 80% of max | SNS alert |

#### Origin guard refusals (M007/S03 — deployed)

The origin header guard counts every direct Function-URL call it refuses.
That count is the alarm:

| Alarm | Namespace / Metric | Statistic | Threshold | Action |
|-------|--------------------|-----------|-----------|--------|
| `chemically-origin-guard-refusals` | `ChemicAlly` / `OriginGuardRefusals` | Sum over 300 s | ≥ 5 refusals in 5 min | none yet (see below) |

The alarm is declared in the **us-east-2 app stack** (CloudWatch metrics are
regional and the Lambda publishes there). It has **no SNS action yet**: the
account has no alert topic, so the alarm is a dashboard-and-API signal until
one exists.

```bash
# Read the refusal count directly
aws cloudwatch get-metric-statistics \
  --namespace ChemicAlly \
  --metric-name OriginGuardRefusals \
  --statistics Sum \
  --period 300 \
  --start-time "$(date -u -d '1 hour ago' +%Y-%m-%dT%H:%M:%SZ)" \
  --region us-east-2

# The alarm's state
aws cloudwatch describe-alarms \
  --alarm-names chemically-origin-guard-refusals --region us-east-2
```

What a refusal means: somebody called the Lambda Function URL directly and
skipped CloudFront — and with it every WAF rule, including the edge rate
limit. One refusal is usually a mis-configured client; a burst is an
abuse signal. The metric is published on a best-effort basis: a
CloudWatch failure is logged and swallowed, so it never turns a refused
request into a 500.

### Priority 4 — Enable Lambda Reserved Concurrency

Set reserved concurrency to prevent runaway costs:

```bash
aws lambda put-function-concurrency \
  --function-name chemically-DjangoFunction-XXXXX \
  --reserved-concurrent-executions 5 \
  --region us-east-2
```

This limits concurrent executions to 5, capping worst-case monthly cost.

---

## 8. Migration Checklist (EB → Lambda)

- [ ] Create `config/asgi.py` with Mangum
- [ ] Add Mangum to production dependencies
- [ ] Create `Dockerfile` for Lambda container image
- [ ] Update `config/settings/production.py` for Lambda
- [ ] Create `template.yaml` (SAM)
- [ ] Update CI/CD pipeline in `.github/workflows/deploy.yml`
- [ ] Verify CloudFront SSL certificate issues
- [ ] Test Lambda function with Function URL
- [ ] Point Cloudflare DNS (apex + www) at CloudFront; ACM cert DNS-validated via Cloudflare
- [ ] Disable old EB environment (do not delete immediately)
- [ ] Monitor for errors in CloudWatch
- [ ] Delete EB environment + application once stable
- [ ] Delete `.ebextensions/`, `.platform/`, `.elasticbeanstalk/` from repo
- [ ] Update `OPS_PLAYBOOK.md`

---

*Last updated: 2026-10-22 | Maintained by: DevOps / Engineering Team*
