import json
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, call, patch

from botocore.exceptions import ClientError, EndpointConnectionError
from botocore.session import get_session
from botocore.validate import validate_parameters

from .analytics import compute_optimizer as optimizer


STAMP = datetime(2026, 1, 2, tzinfo=timezone.utc)
INSTANCE = {
    "instanceArn": "arn:aws:ec2:us-east-1:111111111111:instance/i-abc123",
    "instanceName": "not-an-id",
    "finding": "OVER_PROVISIONED",
    "findingReasonCodes": ["CPUOverprovisioned", "MemoryOverprovisioned"],
    "currentInstanceType": "m5.large",
    "currentPerformanceRisk": "Low",
    "recommendationOptions": [
        {"rank": 2, "instanceType": "m6i.large", "performanceRisk": 3.0},
        {"rank": 1, "instanceType": "m7i.large", "performanceRisk": 0.0,
         "savingsOpportunity": {"estimatedMonthlySavings": {"currency": "USD", "value": 0.0}}},
    ],
    "lookBackPeriodInDays": 14.0,
    "lastRefreshTimestamp": STAMP,
}
GROUP = {
    "autoScalingGroupName": "Team/Blue:Workers",
    "finding": "Optimized",
    "currentConfiguration": {"instanceType": "m5.large", "desiredCapacity": 2},
    "recommendationOptions": [
        {"rank": 1, "configuration": {"instanceType": "m6i.large", "minSize": 0},
         "performanceRisk": 1.5,
         "savingsOpportunity": {"estimatedMonthlySavings": {"currency": "USD", "value": 12.34}}},
    ],
}


class OptimizerTests(unittest.TestCase):
    def setUp(self):
        factory = patch.object(optimizer.boto3, "client")
        self.client = factory.start()
        self.client.return_value.get_enrollment_status.return_value = {"status": "Active"}
        self.addCleanup(factory.stop)
        self.ec2 = self.client.return_value.get_ec2_instance_recommendations
        self.asg = self.client.return_value.get_auto_scaling_group_recommendations
        self.ec2.return_value = {}
        self.asg.return_value = {}

    def test_offline_botocore_contract(self):
        # Load the installed data files only; no client, credentials or network.
        model = get_session().get_service_model("compute-optimizer")
        for operation, key, fixture in (
            ("GetEC2InstanceRecommendations", "instanceRecommendations", INSTANCE),
            ("GetAutoScalingGroupRecommendations", "autoScalingGroupRecommendations", GROUP),
        ):
            with self.subTest(operation=operation):
                api = model.operation_model(operation)
                validate_parameters({}, api.input_shape)
                validate_parameters({"nextToken": "next"}, api.input_shape)
                validate_parameters({key: [fixture], "nextToken": "next"}, api.output_shape)

    def test_installed_asg_recommendation_shapes(self):
        # Check newer variants if shipped, without inferring or calling new IAM actions.
        model = get_session().get_service_model("compute-optimizer")
        operations = [name for name in model.operation_names
                      if name.startswith("Get") and "AutoScalingGroupRecommendations" in name]
        self.assertIn("GetAutoScalingGroupRecommendations", operations)
        for name in operations:
            with self.subTest(operation=name):
                api = model.operation_model(name)
                self.assertIn("nextToken", api.input_shape.members)
                output = api.output_shape.members
                self.assertIn("nextToken", output)
                self.assertIn("autoScalingGroupRecommendations", output)
                fields = output["autoScalingGroupRecommendations"].member.members
                self.assertTrue({"autoScalingGroupName", "autoScalingGroupArn"} & fields.keys())
                self.assertIn("finding", fields)
                self.assertIn("currentConfiguration", fields)
                options = fields["recommendationOptions"].member.members
                self.assertIn("configuration", options)
                if "findingReasonCodes" in fields:
                    self.assertEqual(fields["findingReasonCodes"].member.type_name, "string")

    def test_paginated_native_rows_and_top_rank(self):
        self.ec2.side_effect = [
            {"instanceRecommendations": [INSTANCE], "nextToken": "ec2"},
            {"instanceRecommendations": [{"instanceArn": "instance/i-def", "finding": "OPTIMIZED"}]},
        ]
        self.asg.side_effect = [
            {"nextToken": "asg"},
            {"autoScalingGroupRecommendations": [GROUP]},
        ]
        rows, errors, notices = optimizer.scan_optimizer(["us-east-1"])
        self.assertEqual(notices, [])
        self.assertEqual(errors, [])
        self.client.assert_called_once_with("compute-optimizer", region_name="us-east-1")
        self.assertEqual(self.ec2.call_args_list, [call(), call(nextToken="ec2")])
        self.assertEqual(self.asg.call_args_list, [call(), call(nextToken="asg")])
        instance, sparse, group = rows
        self.assertEqual(instance, {
            "Region": "us-east-1", "Type": "EC2", "Resource": "i-abc123",
            "Finding": "OVER_PROVISIONED", "Reasons": "CPUOverprovisioned, MemoryOverprovisioned",
            "Current": "m5.large", "Recommended": "m7i.large", "Current performance risk": "Low",
            "Performance risk": "0.0", "Estimated monthly savings": "0.0", "Currency": "USD",
            "Lookback days": "14.0", "Last refresh": STAMP.isoformat(),
        })
        for key in ("Estimated monthly savings", "Currency", "Recommended", "Performance risk"):
            self.assertEqual(sparse[key], "")
        self.assertEqual(group["Type"], "ASG")
        self.assertEqual(group["Resource"], "Team/Blue:Workers")
        self.assertEqual(group["Finding"], "Optimized")
        self.assertEqual(json.loads(group["Current"]), GROUP["currentConfiguration"])
        self.assertEqual(json.loads(group["Recommended"]), GROUP["recommendationOptions"][0]["configuration"])
        self.assertEqual(group["Estimated monthly savings"], "12.34")
        self.assertEqual(group["Currency"], "USD")
        self.assertTrue(all(row.keys() == instance.keys() and
                            all(isinstance(v, str) for v in row.values()) for row in rows))

    def test_partial_failures_preserve_pages_operations_and_regions(self):
        first = Mock()
        first.get_enrollment_status.return_value = {"status": "Active"}
        first.get_ec2_instance_recommendations.side_effect = [
            {"instanceRecommendations": [INSTANCE], "nextToken": "private",
             "errors": [{"code": "private", "message": "private", "identifier": "private"}]},
            ClientError({"Error": {"Code": "AccessDeniedException", "Message": "private"}}, "private"),
        ]
        first.get_auto_scaling_group_recommendations.return_value = {"autoScalingGroupRecommendations": [GROUP]}
        self.client.side_effect = [
            EndpointConnectionError(endpoint_url="private"), first, self.client.return_value,
        ]
        self.ec2.side_effect = ClientError(
            {"Error": {"Code": "OptInRequiredException", "Message": "private"}}, "private"
        )
        self.asg.return_value = {"autoScalingGroupRecommendations": [GROUP]}
        rows, errors, _ = optimizer.scan_optimizer(["bad", "east", "west"])
        self.assertEqual([(r["Region"], r["Type"]) for r in rows],
                         [("east", "EC2"), ("east", "ASG"), ("west", "ASG")])
        self.assertEqual(errors, [
            "bad Compute Optimizer: EndpointConnectionError",
            "east Compute Optimizer EC2 resource: unrecognized resource error",
            "east Compute Optimizer EC2: AccessDeniedException",
            "west Compute Optimizer EC2: OptInRequiredException (not opted in)",
        ])

    def test_resource_errors_group_across_pages_without_leaking_messages(self):
        error = {"code": "UNSUPPORTED_CONFIGURATION", "identifier": "private",
                 "message": "Group private is not supported"}
        self.asg.side_effect = [
            {"errors": [error] * 30, "nextToken": "next"},
            {"errors": [error] * 12 + [{"code": "InsufficientData"}]},
        ]
        self.ec2.return_value = {"instanceRecommendations": [INSTANCE]}
        rows, errors, _ = optimizer.scan_optimizer(["us-east-1"])
        self.assertEqual([row["Type"] for row in rows], ["EC2"])
        self.assertEqual(errors, [
            "us-east-1 Compute Optimizer ASG resource: UNSUPPORTED_CONFIGURATION "
            "(unsupported configuration) (42 occurrences)",
            "us-east-1 Compute Optimizer ASG resource: InsufficientData",
        ])

    def test_asg_exclusions_are_nonfatal_but_other_failures_remain_visible(self):
        managed = {"code": "ASG_WITH_EKS_ECS_OUT_OF_SCOPE"}
        empty = {"code": "ASG_WITH_ZERO_INSTANCE_OUT_OF_SCOPE"}
        self.asg.side_effect = [
            {"errors": [managed] * 10, "nextToken": "next"},
            {"errors": [managed] * 6 + [empty] * 26},
            {"errors": [empty, {"code": "AccessDenied"}]},
        ]
        rows, errors, notices = optimizer.scan_optimizer(["east"])
        self.assertEqual((rows, errors), ([], []))
        self.assertIn("16 EKS/ECS-associated groups", notices[0])
        self.assertIn("26 groups with zero instances", notices[1])
        _, errors, notices = optimizer.scan_optimizer(["west"])
        self.assertEqual(errors, ["west Compute Optimizer ASG resource: AccessDenied"])
        self.assertEqual(len(notices), 1)

    def test_inactive_enrollment_skips_recommendations(self):
        self.client.return_value.get_enrollment_status.return_value = {"status": "Inactive"}
        self.assertEqual(optimizer.scan_optimizer(["east"]),
                         ([], ["east Compute Optimizer enrollment: Inactive"], []))
        self.ec2.assert_not_called()
        self.asg.assert_not_called()

    def test_match_by_region_and_preserve_local_guard(self):
        groups = {(region, name): "Scale-to-zero risk" for region in ("east", "west")
                  for name in ("Unknown", "blue, green")}
        rows = [{"Region": "east", "Type": "ASG", "Resource": "blue, green", "Finding": "Optimized"},
                {"Region": "east", "Type": "EC2", "Resource": "i-1"}]
        unmatched = optimizer.compare_optimizer(rows, groups, {("east", "i-1")}, [], [])
        self.assertEqual(rows[0]["Local review"], "Scale-to-zero risk")
        self.assertIn("Group member", rows[1]["Local review"])
        self.assertEqual([(r["Region"], r["Resource"]) for r in unmatched],
                         [("east", "Unknown"), ("west", "Unknown"), ("west", "blue, green")])

    def test_arn_fallback_missing_identifier_and_token_cycle(self):
        self.ec2.return_value = {"instanceRecommendations": [{"instanceName": "not-an-id"}]}
        self.asg.side_effect = [
            {"autoScalingGroupRecommendations": [{
                "autoScalingGroupArn": "arn:aws:autoscaling:us-east-1:111111111111:"
                                       "autoScalingGroup:uuid:autoScalingGroupName/Blue/Team",
            }], "nextToken": "private"},
            {"nextToken": "private"},
        ]
        rows, errors, _ = optimizer.scan_optimizer(["east"])
        self.assertEqual([r["Resource"] for r in rows], ["Blue/Team"])
        self.assertEqual(errors, [
            "east Compute Optimizer EC2: missing resource identifier",
            "east Compute Optimizer ASG: repeated pagination token",
        ])

    def test_no_regions(self):
        self.assertEqual(optimizer.scan_optimizer([]), ([], [], []))
        self.client.assert_not_called()
