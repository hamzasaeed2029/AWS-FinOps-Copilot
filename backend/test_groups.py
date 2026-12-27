import os
import unittest
from datetime import timedelta
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

from .detectors import eks_scaling
from .config import load_config


def asg(name, *ids, minimum=0, desired=1):
    return {
        "AutoScalingGroupName": name, "MinSize": minimum, "DesiredCapacity": desired,
        "Instances": [{"InstanceId": instance} for instance in ids],
    }


def denied(operation):
    return ClientError({"Error": {"Code": "AccessDenied"}}, operation)


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.eks, self.autoscaling, self.cw = Mock(), Mock(), Mock()
        clients = {"eks": self.eks, "autoscaling": self.autoscaling, "cloudwatch": self.cw}
        factory = patch.object(eks_scaling.boto3, "client",
                               side_effect=lambda service, region_name: clients[service])
        factory.start()
        self.addCleanup(factory.stop)
        self.clusters, self.nodegroups, self.groups = Mock(), Mock(), Mock()
        self.eks.get_paginator.side_effect = {
            "list_clusters": self.clusters, "list_nodegroups": self.nodegroups
        }.__getitem__
        self.autoscaling.get_paginator.return_value = self.groups
        self.clusters.paginate.return_value = []
        self.groups.paginate.return_value = []
        self.values = {}
        self.cw.get_metric_statistics.side_effect = self.statistics

    def statistics(self, **params):
        self.assertEqual(params["Period"], 3600)
        self.assertEqual(params["Statistics"], ["Average"])
        instance = params["Dimensions"][0]["Value"]
        values = self.values[instance]
        if isinstance(values, Exception):
            raise values
        points = [{"Timestamp": params["StartTime"] + timedelta(hours=i), "Average": value}
                  for i, value in enumerate(values)]
        # Neither duplicates nor the exclusive end should inflate coverage.
        return {"Datapoints": points[::-1] + points[:1] +
                [{"Timestamp": params["EndTime"], "Average": 0}]}

    def managed(self):
        self.clusters.paginate.return_value = [{"clusters": []}, {"clusters": ["prod"]}]
        self.nodegroups.paginate.return_value = [{"nodegroups": []}, {"nodegroups": ["workers"]}]
        self.eks.describe_nodegroup.return_value = {"nodegroup": {
            "resources": {"autoScalingGroups": [{"name": "blue"}, {"name": "green"}]},
            "scalingConfig": {"minSize": 1, "desiredSize": 2},
        }}

    @patch.dict(os.environ, clear=True)
    def test_default_and_overridden_cpu_window(self):
        self.groups.paginate.return_value = [{"AutoScalingGroups": [asg("blue", "i-a", "i-b", desired=2)]}]
        self.values = {"i-a": [5] * 120, "i-b": [5] * 120}
        for days in (5, 7):
            if days == 7:
                os.environ["GROUP_DAYS"] = "7"
            rows, _, errors = eks_scaling.scan_groups(["east"], days=load_config().group_days)
            self.assertFalse(errors)
            request = self.cw.get_metric_statistics.call_args.kwargs
            self.assertEqual(request["EndTime"] - request["StartTime"], timedelta(days=days))
            self.assertEqual("Review scale-in" in rows[0]["Advisory"], days == 5)

    def test_paginated_inventory_and_region_scoped_members(self):
        self.managed()
        self.groups.paginate.return_value = [
            {"AutoScalingGroups": [asg("blue", "i-a"), asg("eks-workers-node", "i-b")]},
            {"AutoScalingGroups": [asg("green", "i-c"), asg("empty", desired=0)]},
        ]
        self.values = {"i-a": [0] * 168, "i-b": [77] * 168, "i-c": [10] * 168}
        reviews = {}
        rows, members, errors = eks_scaling.scan_groups(["east", "west"], asg_reviews=reviews)
        self.assertEqual(reviews["east", "blue"], reviews["east", "green"])
        self.assertIn("scale-in", reviews["west", "green"])
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 6)
        self.assertEqual(members, {(r, i) for r in ("east", "west") for i in self.values})
        self.assertTrue(all(isinstance(k, str) and isinstance(v, str)
                            for row in rows for k, v in row.items()))
        managed, other, empty = rows[:3]
        self.assertEqual(managed["Cluster"], "prod")
        self.assertEqual(managed["Node group"], "workers")
        self.assertEqual(managed["Auto Scaling groups"], "blue, green")
        self.assertEqual(managed["Minimum"], "1")
        self.assertEqual(managed["Desired"], "2")
        self.assertEqual(managed["Nodes under 15%"], "2 (i-a, i-c)")
        self.assertEqual(managed["CPU average"], "5.00%")
        self.assertEqual(managed["CPU p95 (highest node)"], "10.00%")
        self.assertIn("scale-in", managed["Advisory"])
        self.assertEqual(other["Type"], "ASG")
        self.assertEqual(other["Nodes under 15%"], "0")
        self.assertEqual(empty["Nodes"], "0")
        self.assertEqual(empty["CPU average"], "—")

    def test_strict_per_node_gates(self):
        self.groups.paginate.return_value = [{"AutoScalingGroups": [
            asg("coverage", "a", "b"), asg("peak", "p"), asg("floor", "a", minimum=1),
            asg("threshold", "t"), asg("eligible", "a", "c", desired=2), asg("missing", "m"),
            asg("singleton", "s"),
        ]}]
        self.values = {"a": [0] * 108, "b": [0] * 107, "p": [0] * 113 + [40] * 7,
                       "t": [12] * 120, "m": [], "c": [5] * 120, "s": [1] * 120}
        rows, _, errors = eks_scaling.scan_groups(["east"], days=5, threshold=12)
        self.assertFalse(errors)
        self.assertEqual(rows[0]["Coverage"], "1/2 nodes ≥90%; 215/240 hours")
        self.assertEqual(rows[0]["Nodes under 12%"], "1 (a)")
        self.assertEqual(rows[1]["CPU p95 (highest node)"], "40.00%")
        self.assertEqual(rows[3]["Nodes under 12%"], "0")
        self.assertEqual(rows[5]["CPU average"], "—")
        self.assertIn("Scale-to-zero risk", rows[6]["Advisory"])
        self.assertNotIn("Scale-to-zero risk", rows[2]["Advisory"])
        self.assertEqual([r["Auto Scaling groups"] for r in rows if "scale-in" in r["Advisory"]],
                         ["eligible"])

    def test_partial_inventory_and_metric_failure_keep_members(self):
        self.managed()

        def pages():
            yield {"AutoScalingGroups": [asg("blue", "a"), asg("other", "b")]}
            raise denied("DescribeAutoScalingGroups")

        self.groups.paginate.return_value = pages()
        self.values = {"a": [1] * 168, "b": denied("GetMetricStatistics")}
        rows, members, errors = eks_scaling.scan_groups(["east"])
        self.assertEqual(members, {("east", "a"), ("east", "b")})
        self.assertIn("Incomplete", rows[0]["Advisory"])
        self.assertEqual(rows[1]["CPU average"], "—")
        for text in ("describe_auto_scaling_groups", "green", "east b CPUUtilization"):
            self.assertTrue(any(text in error for error in errors))

    def test_unknown_eks_ownership_is_not_guessed(self):
        self.managed()
        self.eks.describe_nodegroup.side_effect = denied("DescribeNodegroup")
        self.groups.paginate.return_value = [{"AutoScalingGroups": [asg("workers", "a")]}]
        self.values = {"a": [0] * 168}
        rows, members, errors = eks_scaling.scan_groups(["east"])
        self.assertIn("prod/workers", errors[0])
        self.assertEqual(rows[0]["Node group"], "workers")
        self.assertIn("unknown", rows[1]["Type"])
        self.assertEqual(members, {("east", "a")})
        self.assertFalse(any("scale-in" in row["Advisory"] for row in rows))
