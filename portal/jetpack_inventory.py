"""Read existing AWS resources with the selected account session (profile or Identity Center)."""

from __future__ import annotations

from botocore.exceptions import ClientError


def _tag_name(tags):
    for item in tags or []:
        if item.get("Key") == "Name":
            return item.get("Value") or ""
    return ""


def _safe(label, fn):
    try:
        return fn(), None
    except ClientError as exc:
        err = exc.response.get("Error", {})
        return [], f"{label}: {err.get('Code') or 'Error'} — {err.get('Message') or str(exc)}"
    except Exception as exc:  # noqa: BLE001 — surface any SDK/network issue to the UI
        return [], f"{label}: {exc}"


def collect(session, region: str) -> dict:
    notes = []
    groups = {}

    def ec2():
        return session.client("ec2", region_name=region)

    def add(kind, items, note=None):
        groups[kind] = items
        if note:
            notes.append(note)

    vpcs, note = _safe("VPC", lambda: [
        {
            "id": item["VpcId"],
            "name": _tag_name(item.get("Tags")) or item["VpcId"],
            "cidr": item.get("CidrBlock") or "",
            "is_default": bool(item.get("IsDefault")),
            "type": "vpc",
            "summary": f"{item.get('CidrBlock') or ''} · {'default' if item.get('IsDefault') else 'custom'}",
        }
        for item in ec2().describe_vpcs().get("Vpcs", [])
    ])
    add("vpc", vpcs, note)

    subnets, note = _safe("Subnet", lambda: [
        {
            "id": item["SubnetId"],
            "name": _tag_name(item.get("Tags")) or item["SubnetId"],
            "vpc_id": item.get("VpcId") or "",
            "cidr": item.get("CidrBlock") or "",
            "az": item.get("AvailabilityZone") or "",
            "public": bool(item.get("MapPublicIpOnLaunch")),
            "type": "subnet",
            "summary": f"{item.get('CidrBlock')} · {item.get('AvailabilityZone')}",
        }
        for item in ec2().describe_subnets().get("Subnets", [])
    ])
    add("subnet", subnets, note)

    sgs, note = _safe("Security group", lambda: [
        {
            "id": item["GroupId"],
            "name": item.get("GroupName") or item["GroupId"],
            "vpc_id": item.get("VpcId") or "",
            "description": (item.get("Description") or "")[:120],
            "type": "security_group",
            "summary": item.get("GroupName") or item["GroupId"],
        }
        for item in ec2().describe_security_groups().get("SecurityGroups", [])
        if item.get("GroupName") != "default"
    ][:80])
    add("security_group", sgs, note)

    nacls, note = _safe("Network ACL", lambda: [
        {
            "id": item["NetworkAclId"],
            "name": _tag_name(item.get("Tags")) or item["NetworkAclId"],
            "vpc_id": item.get("VpcId") or "",
            "default": bool(item.get("IsDefault")),
            "type": "nacl",
            "summary": f"{'default · ' if item.get('IsDefault') else ''}{item.get('VpcId') or ''}",
        }
        for item in ec2().describe_network_acls().get("NetworkAcls", [])
        if not item.get("IsDefault")
    ][:80])
    add("nacl", nacls, note)

    igws, note = _safe("Internet gateway", lambda: [
        {
            "id": item["InternetGatewayId"],
            "name": _tag_name(item.get("Tags")) or item["InternetGatewayId"],
            "vpc_id": (item.get("Attachments") or [{}])[0].get("VpcId") or "",
            "type": "igw",
            "summary": (item.get("Attachments") or [{}])[0].get("VpcId") or "detached",
        }
        for item in ec2().describe_internet_gateways().get("InternetGateways", [])
    ])
    add("igw", igws, note)

    nats, note = _safe("NAT gateway", lambda: [
        {
            "id": item["NatGatewayId"],
            "name": _tag_name(item.get("Tags")) or item["NatGatewayId"],
            "subnet_id": item.get("SubnetId") or "",
            "vpc_id": item.get("VpcId") or "",
            "state": item.get("State") or "",
            "type": "nat",
            "summary": f"{item.get('State')} · {item.get('SubnetId')}",
        }
        for item in ec2().describe_nat_gateways(Filter=[{"Name": "state", "Values": ["available", "pending"]}]).get("NatGateways", [])
    ])
    add("nat", nats, note)

    tgws, note = _safe("Transit gateway", lambda: [
        {
            "id": item["TransitGatewayId"],
            "name": _tag_name(item.get("Tags")) or item["TransitGatewayId"],
            "state": item.get("State") or "",
            "type": "tgw",
            "summary": item.get("State") or "",
        }
        for item in ec2().describe_transit_gateways().get("TransitGateways", [])
    ])
    add("tgw", tgws, note)

    instances, note = _safe("EC2", lambda: [
        {
            "id": item["InstanceId"],
            "name": _tag_name(item.get("Tags")) or item["InstanceId"],
            "instance_type": item.get("InstanceType") or "",
            "state": (item.get("State") or {}).get("Name") or "",
            "subnet_id": item.get("SubnetId") or "",
            "type": "ec2",
            "summary": f"{item.get('InstanceType')} · {(item.get('State') or {}).get('Name')}",
        }
        for reservation in ec2().describe_instances().get("Reservations", [])
        for item in reservation.get("Instances", [])
        if (item.get("State") or {}).get("Name") != "terminated"
    ][:80])
    add("ec2", instances, note)

    buckets, note = _safe("S3", lambda: [
        {
            "id": item["Name"],
            "name": item["Name"],
            "type": "s3",
            "summary": str(item.get("CreationDate") or "")[:10],
        }
        for item in session.client("s3", region_name=region).list_buckets().get("Buckets", [])
    ][:80])
    add("s3", buckets, note)

    def list_rds():
        client = session.client("rds", region_name=region)
        return [
            {
                "id": item["DBInstanceIdentifier"],
                "name": item["DBInstanceIdentifier"],
                "engine": item.get("Engine") or "",
                "class": item.get("DBInstanceClass") or "",
                "type": "rds",
                "summary": f"{item.get('Engine')} · {item.get('DBInstanceClass')}",
            }
            for item in client.describe_db_instances().get("DBInstances", [])
        ]

    rds, note = _safe("RDS", list_rds)
    add("rds", rds, note)

    def list_efs():
        client = session.client("efs", region_name=region)
        return [
            {
                "id": item["FileSystemId"],
                "name": item.get("Name") or item["FileSystemId"],
                "type": "efs",
                "summary": item.get("LifeCycleState") or "",
            }
            for item in client.describe_file_systems().get("FileSystems", [])
        ]

    efs, note = _safe("EFS", list_efs)
    add("efs", efs, note)

    def list_eks():
        client = session.client("eks", region_name=region)
        names = client.list_clusters().get("clusters", [])
        rows = []
        for name in names[:40]:
            detail = client.describe_cluster(name=name).get("cluster") or {}
            rows.append({
                "id": detail.get("arn") or name,
                "name": name,
                "version": detail.get("version") or "",
                "status": detail.get("status") or "",
                "type": "eks",
                "summary": f"k8s {detail.get('version') or ''} · {detail.get('status') or ''}",
            })
        return rows

    eks, note = _safe("EKS", list_eks)
    add("eks", eks, note)

    def list_ecs():
        client = session.client("ecs", region_name=region)
        names = client.list_clusters().get("clusterArns", [])
        return [
            {
                "id": arn,
                "name": arn.split("/")[-1],
                "type": "ecs",
                "summary": arn.split("/")[-1],
            }
            for arn in names[:40]
        ]

    ecs, note = _safe("ECS", list_ecs)
    add("ecs", ecs, note)

    def list_asg():
        client = session.client("autoscaling", region_name=region)
        return [
            {
                "id": item["AutoScalingGroupName"],
                "name": item["AutoScalingGroupName"],
                "desired": item.get("DesiredCapacity"),
                "type": "asg",
                "summary": f"desired {item.get('DesiredCapacity')} · min {item.get('MinSize')} · max {item.get('MaxSize')}",
            }
            for item in client.describe_auto_scaling_groups().get("AutoScalingGroups", [])
        ][:40]

    asg, note = _safe("Auto Scaling", list_asg)
    add("asg", asg, note)

    def list_roles():
        client = session.client("iam", region_name="us-east-1")
        return [
            {
                "id": item["Arn"],
                "name": item["RoleName"],
                "type": "iam_role",
                "summary": item.get("Description") or item["RoleName"],
            }
            for item in client.list_roles(MaxItems=50).get("Roles", [])
        ]

    roles, note = _safe("IAM role", list_roles)
    add("iam_role", roles, note)

    total = sum(len(items) for items in groups.values())
    return {
        "region": region,
        "total": total,
        "groups": groups,
        "notes": notes,
    }
