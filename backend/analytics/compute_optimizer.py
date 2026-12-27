"""Read-only Compute Optimizer recommendations, separate from local estimates."""

import json
import re
from collections import Counter
from datetime import datetime

import boto3
from botocore.exceptions import BotoCoreError, ClientError


_OPERATIONS = (
    ("EC2", "get_ec2_instance_recommendations", "instanceRecommendations"),
    ("ASG", "get_auto_scaling_group_recommendations", "autoScalingGroupRecommendations"),
)
_ASG_EXCLUSIONS = {
    "ASG_WITH_EKS_ECS_OUT_OF_SCOPE": "EKS/ECS-associated groups",
    "ASG_WITH_ZERO_INSTANCE_OUT_OF_SCOPE": "groups with zero instances",
}
_SAFE_CODES = {
    "AccessDenied", "AccessDeniedException", "UnauthorizedOperation",
    "Throttling", "ThrottlingException", "LimitExceededException",
    "InternalServerException", "ServiceUnavailableException", "ValidationException",
    "ResourceNotFoundException", "InvalidParameterValueException", "UnsupportedResource",
    "InsufficientData", "ResourceNotFound", "ExpiredToken", "ExpiredTokenException",
}


def _error_code(code):
    # Messages, resource identifiers and unrecognized codes can contain account data.
    if code in ("OptInRequiredException", "OptInRequired", "NotOptedInException"):
        return f"{code} (not opted in)"
    return code if code in _SAFE_CODES else "AWS error"


def _failure(exc):
    if isinstance(exc, ClientError):
        return _error_code(exc.response.get("Error", {}).get("Code"))
    return type(exc).__name__


def _resource_error(error):
    # Compute Optimizer returns per-resource errors even on successful requests.
    # Preserve symbolic AWS codes but never echo free text, ARNs or identifiers.
    code = error.get("code") or ""
    label = _error_code(code)
    if label == "AWS error":
        label = (code if re.fullmatch(r"[A-Z][A-Za-z_]{1,79}", code)
                 else "unrecognized resource error")
    message = (error.get("message") or "").lower()
    for phrases, reason in (
        (("access denied", "not authorized"), "access denied"),
        (("insufficient data", "insufficient metrics", "not enough data"), "insufficient metrics"),
        (("not supported", "unsupported", "does not support"), "unsupported configuration"),
        (("not eligible", "ineligible"), "not eligible"),
    ):
        if any(phrase in message for phrase in phrases):
            return f"{label} ({reason})"
    return label


def _text(value):
    return "" if value is None else str(value)


def _configuration(config):
    if not config:
        return ""
    # Preserve capacity and mixed-instance settings, not just the instance type.
    return json.dumps(config, sort_keys=True, ensure_ascii=False)


def _row(region, kind, rec):
    options = rec.get("recommendationOptions") or []
    top = min(options, key=lambda opt: opt["rank"] if opt.get("rank") is not None
              else float("inf"), default={})
    if kind == "EC2":
        resource = (rec.get("instanceArn") or "").rsplit("/", 1)[-1]
        current = _text(rec.get("currentInstanceType"))
        recommended = _text(top.get("instanceType"))
    else:
        # Only split at the ARN marker: a group name can itself contain slashes.
        resource = rec.get("autoScalingGroupName") or (
            rec.get("autoScalingGroupArn") or ""
        ).partition(":autoScalingGroupName/")[2]
        current = _configuration(rec.get("currentConfiguration"))
        recommended = _configuration(top.get("configuration"))
    if not resource:
        return None

    savings = (top.get("savingsOpportunity") or {}).get("estimatedMonthlySavings") or {}
    refreshed = rec.get("lastRefreshTimestamp")
    return {
        "Region": region,
        "Type": kind,
        "Resource": resource,
        "Finding": _text(rec.get("finding")),
        "Reasons": ", ".join(rec.get("findingReasonCodes") or []),
        "Current": current,
        "Recommended": recommended,
        "Current performance risk": _text(rec.get("currentPerformanceRisk")),
        "Performance risk": _text(top.get("performanceRisk")),
        "Estimated monthly savings": _text(savings.get("value")),
        "Currency": _text(savings.get("currency")),
        "Lookback days": _text(rec.get("lookBackPeriodInDays")),
        "Last refresh": refreshed.isoformat() if isinstance(refreshed, datetime) else _text(refreshed),
    }


def _scan_pages(client, region, kind, operation, key, rows, errors, exclusions):
    context = f"{region} Compute Optimizer {kind}"
    seen = set()
    params = {}
    while True:
        try:
            page = getattr(client, operation)(**params)
        except (BotoCoreError, ClientError) as exc:
            errors.append(f"{context}: {_failure(exc)}")
            return
        for error in page.get("errors") or []:
            code = error.get("code")
            if kind == "ASG" and code in _ASG_EXCLUSIONS:
                exclusions[region, code] += 1
                continue
            errors.append(f"{context} resource: {_resource_error(error)}")
        for rec in page.get(key) or []:
            row = _row(region, kind, rec)
            if row is None:
                errors.append(f"{context}: missing resource identifier")
            else:
                rows.append(row)
        token = page.get("nextToken")
        if not token:
            return
        if token in seen:
            errors.append(f"{context}: repeated pagination token")
            return
        seen.add(token)
        params = {"nextToken": token}


def scan_optimizer(regions: list[str]) -> tuple[list[dict[str, str]], list[str], list[str]]:
    """Return recommendations, partial failures and nonfatal coverage notices."""
    rows, errors = [], []
    exclusions = Counter()
    for region in dict.fromkeys(regions):
        try:
            client = boto3.client("compute-optimizer", region_name=region)
            status = client.get_enrollment_status().get("status")
            if status != "Active":
                errors.append(f"{region} Compute Optimizer enrollment: {status or 'Unknown'}")
                continue
        except (BotoCoreError, ClientError) as exc:
            errors.append(f"{region} Compute Optimizer: {_failure(exc)}")
            continue
        for kind, operation, key in _OPERATIONS:
            _scan_pages(client, region, kind, operation, key, rows, errors, exclusions)
    failures = [f"{message} ({count} occurrences)" if count > 1 else message
                for message, count in Counter(errors).items()]
    notices = [f"{region} Compute Optimizer ASG exclusions: {count} {_ASG_EXCLUSIONS[code]} ({code})."
               for (region, code), count in exclusions.items()]
    return rows, failures, notices


def compare_optimizer(rows, asg_reviews, members, idle_rows, rightsize_rows):
    """Match by region and resource, not by the similarity of recommendation wording."""
    local = {}
    for candidates, label in ((idle_rows, "Idle review"), (rightsize_rows, "Rightsize review")):
        for candidate in candidates:
            local[candidate["region"], "EC2", candidate["instance_id"]] = label
    for (region, name), advisory in asg_reviews.items():
        local[region, "ASG", name] = advisory

    matched = set()
    for row in rows:
        region, kind, resource = row["Region"], row["Type"], row["Resource"]
        key = region, kind, resource
        if key in local:
            matched.add(key)
            review = local[key]
        elif kind == "EC2" and (region, resource) in members:
            review = "Group member; review group capacity"
        else:
            review = "No matching local finding"
        row["Local review"] = review

    return [{"Region": region, "Type": kind, "Resource": resource, "Local review": review}
            for (region, kind, resource), review in local.items()
            if (region, kind, resource) not in matched]
