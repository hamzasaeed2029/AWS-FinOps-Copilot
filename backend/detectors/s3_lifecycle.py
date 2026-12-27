"""Read-only lifecycle inventory for general-purpose S3 buckets."""

import boto3
from botocore.exceptions import BotoCoreError, ClientError


def _scope(rule):
    # Empty Filter and the legacy empty Prefix both match the whole bucket.
    if rule.get("Prefix") or rule.get("Filter", {}) not in ({}, {"Prefix": ""}):
        return "Filtered"
    return "Bucket-wide"


def _coverage(rules):
    if not rules:
        return "None"
    return "Bucket-wide" if any(_scope(r) == "Bucket-wide" for r in rules) else "Filtered"


def _multipart(rules):
    aborts = [r for r in rules if "AbortIncompleteMultipartUpload" in r]
    timely = []
    details = set()
    for rule in aborts:
        days = rule["AbortIncompleteMultipartUpload"].get("DaysAfterInitiation")
        if type(days) is not int or days < 1:
            return "Unknown"
        details.add(f"{_scope(rule)}: {days} days")
        if days <= 7:
            timely.append(rule)
    if not aborts:
        return "Absent; consider bucket-wide cleanup within 7 days"
    summary = "; ".join(sorted(details))
    if _coverage(timely) != "Bucket-wide":
        summary += "; review bucket-wide cleanup within 7 days"
    return summary


def _lifecycle(rules):
    if rules is None:
        return dict(lifecycle="Unknown", enabled_rules="Unknown", coverage="Unknown",
                    noncurrent_expiration="Unknown", transitions="Unknown",
                    noncurrent_transitions="Unknown", multipart="Unknown")
    enabled = [r for r in rules if r.get("Status") == "Enabled"]
    return dict(
        lifecycle="Enabled" if enabled else ("Disabled" if rules else "Absent"),
        enabled_rules=str(len(enabled)),
        coverage=_coverage(enabled),
        noncurrent_expiration=_coverage([r for r in enabled if r.get("NoncurrentVersionExpiration")]),
        transitions=_coverage([r for r in enabled if r.get("Transitions")]),
        noncurrent_transitions=_coverage([r for r in enabled if r.get("NoncurrentVersionTransitions")]),
        multipart=_multipart(enabled),
    )


def _read(client, operation, region, bucket, errors):
    try:
        return getattr(client, operation)(Bucket=bucket)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "ClientError")
        if operation == "get_bucket_lifecycle_configuration" and code == "NoSuchLifecycleConfiguration":
            return {"Rules": []}
    except BotoCoreError as exc:
        code = type(exc).__name__
    errors.append(f"{region}/{bucket} {operation}: {code}")
    return None


def _buckets(client, region):
    # BucketRegion must match the endpoint. ListBuckets excludes directory buckets.
    params = {"BucketRegion": region, "MaxBuckets": 1000}
    tokens = set()
    while True:
        page = client.list_buckets(**params)
        for bucket in page.get("Buckets", []):
            if bucket.get("BucketRegion", region) == region:
                yield bucket["Name"]
        token = page.get("ContinuationToken")
        if not token:
            return
        if token in tokens:
            raise ValueError("Repeated ListBuckets continuation token")
        tokens.add(token)
        params["ContinuationToken"] = token


def scan_s3(regions: list[str]) -> tuple[list[dict[str, str]], list[str]]:
    """Return display rows and sanitized errors. Coverage describes rules, not objects."""
    rows, errors = [], []
    for region in dict.fromkeys(regions):
        try:
            client = boto3.client("s3", region_name=region)
            for bucket in _buckets(client, region):
                version = _read(client, "get_bucket_versioning", region, bucket, errors)
                config = _read(client, "get_bucket_lifecycle_configuration", region, bucket, errors)
                rows.append(dict(
                    region=region,
                    bucket=bucket,
                    versioning="Unknown" if version is None else version.get("Status", "Unversioned"),
                    **_lifecycle(config.get("Rules") if config is not None else None),
                ))
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "ClientError")
            errors.append(f"{region} list_buckets: {code}")
        except (BotoCoreError, ValueError) as exc:
            errors.append(f"{region} list_buckets: {type(exc).__name__}")
    rows.sort(key=lambda row: (row["region"], row["bucket"]))
    return rows, errors
