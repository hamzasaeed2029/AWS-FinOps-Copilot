import boto3


def ce_client():
    return boto3.client("ce", region_name="us-east-1")


def pricing_client():
    return boto3.client("pricing", region_name="us-east-1")


def ec2_client(region: str):
    return boto3.client("ec2", region_name=region)


def cw_client(region: str):
    return boto3.client("cloudwatch", region_name=region)
