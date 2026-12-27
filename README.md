# AWS FinOps Copilot

A read-only Python CLI that reviews AWS infrastructure costs and compares local findings with AWS Compute Optimizer. It generates HTML and Markdown reports locally. It never stops instances, scales groups, changes lifecycle policies or buys commitments.

Use it to identify resources worth investigating, **not** to approve infrastructure changes or forecast guaranteed savings.

## What can I use it for?

| Question | What the report shows | What to verify next |
| --- | --- | --- |
| Which EC2 instances look idle or oversized? | Average CPU, allocated spend and possible smaller instance types | Memory, network, application demand and ownership |
| Could a node group run with fewer nodes? | EKS managed node groups, backing Auto Scaling groups (ASGs), CPU coverage, average, p95 and minimum capacity | Pod requests, disruption budgets, peak loads and redundancy |
| Does AWS agree with the local assessment? | Compute Optimizer findings, top option, performance risk and estimated savings for eligible EC2 instances and ASGs | Whether the recommendations address the same decision and time period |
| Which S3 buckets need lifecycle review? | Enabled rules, filters, transitions, noncurrent version cleanup and incomplete multipart uploads | Retention obligations, retrieval patterns and storage costs |
| What are NAT gateways costing? | Estimated monthly base charges for available gateways at least seven days old | Traffic, route dependencies and resilience before removal |
| Would Reserved Instances help? | A separate pricing scenario based on assumed steady usage | Sustained uncovered demand and existing commitments |

## Quick start on Ubuntu

Use Python 3.10 or later, Bash and AWS CLI v2. Run the commands from the root of your clone. The offline tests do not require an AWS account.

```bash
sudo apt-get install python3-venv
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
python -B -m unittest discover -s backend -t .
```

### 1. Prepare read-only access

Ask your AWS administrator to review the [IAM policy](policy/ro-policy.json) and grant it to a dedicated role. Check other attached policies too: this policy grants read access but does not revoke existing permissions. Cost Explorer must be enabled. AWS API requests may incur charges.

Use a named profile with short-lived credentials. For example, if your organization uses IAM Identity Center:

```bash
aws configure sso --profile finops-reader
aws sso login --profile finops-reader
```

`finops-reader` is an example profile name. If you already have a read-only profile, skip setup and substitute its name below. Run the CLI and Python in the same environment. Use a clean shell without exported access keys or session tokens that could override the profile.

### 2. Run your first scan

Enter the expected 12-digit account ID from a trusted account inventory, not from the current AWS login. The scanner checks the identity with STS before collecting costs when `FINOPS_EXPECTED_ACCOUNT_ID` is set.

```bash
export AWS_PROFILE=finops-reader
read -rp 'Expected AWS account ID: ' FINOPS_EXPECTED_ACCOUNT_ID
export FINOPS_EXPECTED_ACCOUNT_ID
export SCAN_REGIONS=us-east-1
umask 077
export REPORT_DIR="$HOME/finops-reports/$(date -u +%Y%m%dT%H%M%SZ)"
python -B -m backend.main
```

Choose a region where you run workloads. The CLI prints the paths of `finops_report.html` and `finops_report.md`. Open the HTML file in a browser or read the Markdown file locally. Reusing the same output directory and filenames overwrites earlier reports.

## Usage examples

The following examples use the virtual environment and account checks from the quick start.

### Review multiple regions in one account

```bash
SCAN_REGIONS=us-east-1,eu-west-1 \
REPORT_DIR="$HOME/finops-reports/multi-region" python -B -m backend.main
```

`SCAN_REGIONS` limits infrastructure discovery. The Cost Explorer total is **not region-filtered** and reflects the billing scope visible to the caller. Compare it with unblended cost for the same period, not a single region's bill.

### Compare a short CPU window with two full weeks

Keep the threshold fixed to isolate the effect of changing the time window:

```bash
GROUP_DAYS=5 GROUP_CPU_MAX=15 \
REPORT_DIR="$HOME/finops-reports/short" python -B -m backend.main

GROUP_DAYS=14 GROUP_CPU_MAX=15 \
REPORT_DIR="$HOME/finops-reports/fortnight" python -B -m backend.main
```

For example, a group with three nodes averaging 8% CPU may qualify for review over five days but lack enough history over fourteen days. That is a coverage gap, not proof that demand increased. To compare thresholds instead, keep the window fixed and set `GROUP_CPU_MAX=25` for a separate run.

### Scan independent accounts sequentially

Configure and authenticate each named profile first. The scanner uses **one identity per process**. It does not automatically enumerate profiles or consolidate accounts. This Bash example prompts for each expected account ID, isolates output and stops on the first unsuccessful scan.

```bash
scan_account() (
  export AWS_PROFILE="$1"
  read -rp "Expected account ID for $AWS_PROFILE: " FINOPS_EXPECTED_ACCOUNT_ID || exit 1
  export FINOPS_EXPECTED_ACCOUNT_ID
  umask 077
  export REPORT_DIR="$HOME/finops-reports/$AWS_PROFILE/$(date -u +%Y%m%dT%H%M%SZ)"
  python -B -m backend.main
)

scan_account finops-development && scan_account finops-staging
```

## Configuration

Use shell variables or copy [the example settings](backend/.env.example) to `backend/.env` for non-sensitive local defaults. Exported variables take precedence. Never store credentials in this project.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AWS_PROFILE` | AWS SDK default resolution | Named profile for the current run |
| `FINOPS_EXPECTED_ACCOUNT_ID` | Unset | Abort on account mismatch; strongly recommended |
| `SCAN_REGIONS` | `us-east-1` | Comma-separated inventory regions |
| `COST_LOOKBACK_DAYS` | `30` | Cost Explorer lookback |
| `DAYS_IDLE` | `14` | Standalone EC2 CPU lookback |
| `EC2_IDLE_CPU_AVG_MAX` | `5` | Idle CPU threshold (%) |
| `EC2_RIGHTSIZE_CPU_AVG_MAX` | `20` | Upper CPU threshold for rightsizing (%) |
| `GROUP_DAYS` | `5` | Group lookback in days of complete hourly intervals |
| `GROUP_CPU_MAX` | `15` | Per-node average CPU must be below this percentage |
| `RI_PRICING_REGION` | `us-east-1` | Pricing region for the RI scenario |
| `REPORT_DIR` | `reports` | Local output directory |
| `REPORT_HTML_NAME` / `REPORT_MD_NAME` | `finops_report.html` / `finops_report.md` | Output filenames |

## Interpreting results

- **Group capacity:** Each node needs at least 90% hourly coverage, an average below the threshold and a p95 of hourly means below 40%. Desired capacity must exceed minimum. A single current or desired node blocks scale-in advice. A minimum of zero can mean losing the last node.
- **EKS coverage:** Managed node groups are linked through AWS APIs. Other ASGs may contain self-managed workers. Nodes outside ASGs, such as some Karpenter nodes, are not identified by this mapping.
- **AWS comparison:** The scanner matches by region and instance ID or ASG name. AWS can rate an instance type `OPTIMIZED` while low utilization still warrants checking whether the workload is needed. This is not a Cost Optimization Hub integration.
- **Financial estimates:** EC2 idle estimates allocate historical spend by instance type; rightsizing uses monthly pricing assumptions. They are not realized savings. NAT charges, RI alternatives and native AWS estimates stay separate to avoid overlap. The CLI does not evaluate Savings Plans; do not interpret a zero placeholder as an AWS recommendation.
- **S3:** The scanner checks general-purpose bucket configuration without reading objects. A seven-day multipart cleanup suggestion is a review prompt, not a universal retention policy.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| Account mismatch | Stop and verify your profile, shell credentials and expected ID. Do not bypass the check. |
| Partial scan or nonzero exit | Read the error and any saved reports. Check regional permissions, service availability and enrollment. Missing data is not zero usage. |
| Compute Optimizer inactive | Ask your administrator whether to enroll. The scanner never changes enrollment. |
| EKS/ECS-associated or empty ASGs excluded | These Compute Optimizer coverage notices do not fail the scan. Local group findings are not validated by AWS for excluded groups. |
| Insufficient CPU coverage | Check node age, replacements and CloudWatch data before changing the lookback. |

## Contributing safely

Run the offline tests before opening a pull request. Include synthetic fixtures and the expected behavior. Never post credentials, account IDs, real resource names, billing data, raw AWS responses or unredacted reports in issues or pull requests. Generated reports can contain sensitive information even when no credentials are present.

## 🏗️ Architecture

AWS FinOps Copilot uses a modular architecture
to discover AWS resources, analyze infrastructure
findings, estimate optimization opportunities,
and generate actionable reports.

![AWS FinOps Copilot Architecture](docs/images/architecture.png)

Explore the interactive architecture:

[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/hamzasaeed2029/aws-finops-copilot?utm_source=readme&utm_medium=badge)

## License

[MIT](LICENSE)
