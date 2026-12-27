import unittest
from unittest.mock import Mock, call, patch

from botocore.exceptions import ClientError, EndpointConnectionError

from .detectors import s3_lifecycle as s3


def error(code):
    return ClientError({"Error": {"Code": code, "Message": "private detail"}}, "Test")


def abort(days, **fields):
    return dict(Status="Enabled", AbortIncompleteMultipartUpload={"DaysAfterInitiation": days},
                **fields)


class S3Tests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(s3.boto3, "client")
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = self.factory.return_value = Mock(spec_set=[
            "list_buckets", "get_bucket_versioning", "get_bucket_lifecycle_configuration",
        ])
        self.client.list_buckets.return_value = {"Buckets": [{"Name": "example"}]}
        self.client.get_bucket_versioning.return_value = {}
        self.client.get_bucket_lifecycle_configuration.return_value = {"Rules": []}

    def scan_rules(self, *rules):
        self.client.get_bucket_lifecycle_configuration.return_value = {"Rules": list(rules)}
        rows, errors = s3.scan_s3(["us-east-1"])
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 1)
        self.assertTrue(all(isinstance(v, str) for v in rows[0].values()))
        return rows[0]

    def test_regional_pagination_and_partial_failure(self):
        self.client.list_buckets.side_effect = [
            {"Buckets": [{"Name": "a"}, {"Name": "skip", "BucketRegion": "us-west-2"}],
             "ContinuationToken": "next"},
            {"Buckets": [{"Name": "b"}], "ContinuationToken": "last"},
            error("AccessDenied"),
            {"Buckets": [{"Name": "c"}]},
        ]
        rows, errors = s3.scan_s3(["us-east-1", "us-east-1", "eu-west-1"])
        self.assertEqual(self.factory.call_args_list, [
            call("s3", region_name="us-east-1"), call("s3", region_name="eu-west-1")])
        self.assertEqual(self.client.list_buckets.call_args_list, [
            call(BucketRegion="us-east-1", MaxBuckets=1000),
            call(BucketRegion="us-east-1", MaxBuckets=1000, ContinuationToken="next"),
            call(BucketRegion="us-east-1", MaxBuckets=1000, ContinuationToken="last"),
            call(BucketRegion="eu-west-1", MaxBuckets=1000),
        ])
        self.assertEqual([r["bucket"] for r in rows], ["c", "a", "b"])
        self.assertEqual(errors, ["us-east-1 list_buckets: AccessDenied"])
        for method in (self.client.get_bucket_versioning, self.client.get_bucket_lifecycle_configuration):
            self.assertEqual(method.call_args_list, [call(Bucket=b) for b in "abc"])

    def test_absent_vs_denied(self):
        self.client.list_buckets.return_value = {"Buckets": [{"Name": "a"}, {"Name": "b"}]}
        self.client.get_bucket_versioning.side_effect = [error("AccessDenied"), {"Status": "Suspended"}]
        self.client.get_bucket_lifecycle_configuration.side_effect = [
            error("NoSuchLifecycleConfiguration"), error("AccessDenied")]
        (a, b), errors = s3.scan_s3(["us-east-1"])
        self.assertEqual((a["versioning"], a["lifecycle"]), ("Unknown", "Absent"))
        self.assertIn("7 days", a["multipart"])
        self.assertEqual(b["versioning"], "Suspended")
        for key in ("lifecycle", "coverage", "enabled_rules", "noncurrent_expiration",
                    "transitions", "noncurrent_transitions", "multipart"):
            self.assertEqual(b[key], "Unknown")
        self.assertEqual(errors, [
            "us-east-1/a get_bucket_versioning: AccessDenied",
            "us-east-1/b get_bucket_lifecycle_configuration: AccessDenied",
        ])

    def test_transport_error_is_not_absence(self):
        self.client.get_bucket_lifecycle_configuration.side_effect = EndpointConnectionError(
            endpoint_url="https://example.invalid")
        rows, errors = s3.scan_s3(["us-east-1"])
        self.assertEqual(rows[0]["lifecycle"], "Unknown")
        self.assertIn("EndpointConnectionError", errors[0])

    def test_enabled_action_scopes_are_independent(self):
        self.client.get_bucket_versioning.return_value = {"Status": "Enabled"}
        row = self.scan_rules(
            dict(Status="Disabled", NoncurrentVersionExpiration={"NoncurrentDays": 1}),
            dict(Status="Enabled", Filter={}, Expiration={"Days": 30}),
            dict(Status="Enabled", Prefix="logs/", Transitions=[{"Days": 90, "StorageClass": "GLACIER"}]),
            dict(Status="Enabled", Filter={"Prefix": ""},
                 NoncurrentVersionTransitions=[{"NoncurrentDays": 90, "StorageClass": "GLACIER"}]),
        )
        self.assertEqual(row["enabled_rules"], "3")
        self.assertEqual(row["coverage"], "Bucket-wide")
        self.assertEqual(row["transitions"], "Filtered")
        self.assertEqual(row["noncurrent_transitions"], "Bucket-wide")
        self.assertEqual(row["noncurrent_expiration"], "None")

    def test_filters_and_version_cleanup(self):
        for condition in ({"Tag": {"Key": "k", "Value": "v"}}, {"ObjectSizeGreaterThan": 0},
                          {"And": {"Prefix": "", "ObjectSizeLessThan": 500}}):
            row = self.scan_rules(dict(Status="Enabled", Filter=condition,
                                       NoncurrentVersionExpiration={"NoncurrentDays": 30}))
            self.assertEqual(row["coverage"], "Filtered")
            self.assertEqual(row["noncurrent_expiration"], "Filtered")

    def test_multipart_threshold_and_scope(self):
        disabled = dict(abort(1), Status="Disabled")
        row = self.scan_rules(disabled)
        self.assertEqual(row["versioning"], "Unversioned")
        self.assertEqual(row["lifecycle"], "Disabled")
        self.assertIn("Absent", row["multipart"])
        self.assertIn("review", self.scan_rules(abort(8), disabled)["multipart"])
        self.assertIn("review", self.scan_rules(abort(3, Prefix="tmp/"), abort(10))["multipart"])
        self.assertEqual(self.scan_rules(abort(7, Filter={}))["multipart"], "Bucket-wide: 7 days")
        self.assertNotIn("review", self.scan_rules(abort(1), abort(9))["multipart"])

    def test_empty_regions(self):
        self.assertEqual(s3.scan_s3([]), ([], []))
        self.factory.assert_not_called()
