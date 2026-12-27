import unittest
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from . import main
from .config import load_config

from .detectors import ec2_idle


class IdleTests(unittest.TestCase):
    @patch.dict(os.environ, {"FINOPS_EXPECTED_ACCOUNT_ID": "111111111111"})
    @patch.object(main.boto3, "client")
    def test_account_mismatch_stops_before_cost_collection(self, client):
        client.return_value.get_caller_identity.return_value = {"Account": "222222222222"}
        with patch.object(main, "get_total_aws_cost") as cost:
            with self.assertRaisesRegex(RuntimeError, "account mismatch"):
                main.main()
            cost.assert_not_called()

    def test_reports_exclude_eks_and_ri_overlap(self):
        nodes = [dict(region="east", instance_id=str(i), name=f"node{i}", est_savings=10) for i in range(3)]
        with TemporaryDirectory() as folder, patch.dict(os.environ, clear=True), \
             patch.object(main, "load_config") as config, \
             patch.object(main, "_load_fn", side_effect=[Mock(return_value=(nodes, 30)), Mock(return_value=([], 0))]), \
             patch.object(main, "scan_groups", return_value=([{"Cluster": "demo-eks", "Region": "east", "Auto Scaling groups": "blue", "Advisory": "Hold"}], {("east", "0")}, [])), \
             patch.object(main, "scan_optimizer", return_value=([{"Region": "east", "Type": "EC2", "Resource": "1", "Finding": "OVER_PROVISIONED", "Estimated monthly savings": "888"}], [], ["16 EKS/ECS-associated groups"])), \
             patch.object(main, "scan_s3", return_value=([{"bucket": "demo-bucket"}], [])), \
             patch.object(main, "get_total_aws_cost", return_value=100), \
             patch.object(main, "get_daily_total_cost_series", return_value=[]), \
             patch.object(main, "model_ri_opportunity", return_value=([], 30)), \
             patch.object(main, "detect_idle_nat_gateways", return_value=([{"monthly_cost": 32.85}] * 14, 459.90)):
            cfg = config.return_value = load_config()
            cfg.report_dir = folder
            main.main()
            for filename in (cfg.report_md_name, cfg.report_html_name):
                text = (Path(folder) / filename).read_text(encoding="utf-8")
                self.assertIn("excluded from total): $30.00", text)
                self.assertIn("$20.00", text)
                self.assertIn("Estimated monthly NAT cost (not savings)", text)
                self.assertIn("$459.90", text)
                self.assertNotIn("$479.90", text)
                self.assertNotIn("NAT Gateways (review candidates)", text)
                self.assertIn("demo-eks", text)
                self.assertIn("OVER_PROVISIONED", text)
                self.assertIn("16 EKS/ECS-associated groups", text)
                self.assertNotIn("Partial scan:", text)
                self.assertIn("Idle review", text)
                self.assertNotIn("$908", text)
                self.assertIn("demo-bucket", text)
                self.assertNotIn("$60", text)
    def test_missing_cpu_is_not_measured_zero(self):
        instances = [
            dict(region="east", instance_id=i, instance_type="small", name=i, owner="")
            for i in ("missing", "zero")
        ]
        with patch.object(ec2_idle, "_get_running_instances", return_value=(instances, {"small": 2})), \
             patch.object(ec2_idle, "get_ec2_cost_by_instance_type", return_value={"small": 20}), \
             patch.object(ec2_idle, "_avg_cpu_percent", side_effect=[(0, 0, []), (0, 1, [0])]):
            rows, savings, _ = ec2_idle.scan_idle_ec2_instances_multi_region(["east"], 7, 5, 30)
        self.assertEqual([r["instance_id"] for r in rows], ["zero"])
        self.assertEqual(savings, 10)

