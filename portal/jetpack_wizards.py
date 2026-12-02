"""Guided JetPack wizards with secure defaults and multi-resource expansion."""

from __future__ import annotations

import copy
import re


def _slug(value: str, fallback: str = "res") -> str:
    text = re.sub(r"[^a-zA-Z0-9_]+", "_", (value or "").strip().lower()).strip("_")
    return (text or fallback)[:40]


WIZARDS = {
    "vpc": {
        "title": "VPC network wizard",
        "lede": "Build a multi-AZ VPC with public and private subnets. JetPack prefers private workloads and optional NAT for outbound access.",
        "security": [
            "Private subnets keep compute and data away from the public internet.",
            "Enable VPC Flow Logs for network forensics and compliance.",
            "Prefer a single NAT in non-prod; use one NAT per AZ for production resilience.",
            "Do not map public IPs onto application subnets unless this is an edge tier.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Basics",
                "fields": [
                    {"key": "name", "label": "VPC name", "type": "text", "default": "main"},
                    {"key": "cidr_block", "label": "VPC CIDR", "type": "text", "default": "10.0.0.0/16"},
                    {"key": "enable_dns_hostnames", "label": "DNS hostnames", "type": "bool", "default": True},
                    {"key": "enable_dns_support", "label": "DNS support", "type": "bool", "default": True},
                ],
            },
            {
                "id": "layout",
                "label": "Subnets & AZs",
                "fields": [
                    {
                        "key": "az_count",
                        "label": "Availability zones",
                        "type": "select",
                        "options": [{"value": 2, "label": "2 AZs"}, {"value": 3, "label": "3 AZs"}],
                        "default": 2,
                    },
                    {"key": "create_public_subnets", "label": "Create public subnets", "type": "bool", "default": True},
                    {"key": "create_private_subnets", "label": "Create private subnets", "type": "bool", "default": True},
                    {
                        "key": "public_cidr_base",
                        "label": "Public subnet base (third octet starts at)",
                        "type": "number",
                        "default": 0,
                    },
                    {
                        "key": "private_cidr_base",
                        "label": "Private subnet base (third octet starts at)",
                        "type": "number",
                        "default": 10,
                    },
                ],
            },
            {
                "id": "edge",
                "label": "Gateways",
                "fields": [
                    {"key": "create_igw", "label": "Internet Gateway for public subnets", "type": "bool", "default": True},
                    {
                        "key": "nat_mode",
                        "label": "NAT Gateway",
                        "type": "select",
                        "options": [
                            {"value": "none", "label": "None"},
                            {"value": "single", "label": "Single NAT (cost-aware)"},
                            {"value": "per_az", "label": "One NAT per AZ (HA)"},
                        ],
                        "default": "single",
                    },
                    {"key": "enable_flow_logs", "label": "VPC Flow Logs to CloudWatch", "type": "bool", "default": True},
                    {
                        "key": "create_baseline_sg",
                        "label": "Create baseline security group (egress only)",
                        "type": "bool",
                        "default": True,
                    },
                ],
            },
        ],
    },
    "subnet": {
        "title": "Subnet wizard",
        "lede": "Place a subnet in an existing VPC. Prefer private subnets for workloads.",
        "security": [
            "Private subnets should not auto-assign public IPs.",
            "Spread critical workloads across at least two AZs.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Basics",
                "fields": [
                    {"key": "name", "label": "Subnet name", "type": "text", "default": "app"},
                    {"key": "cidr_block", "label": "CIDR", "type": "text", "default": "10.0.1.0/24"},
                    {
                        "key": "availability_zone_suffix",
                        "label": "AZ suffix",
                        "type": "select",
                        "options": [{"value": "a", "label": "a"}, {"value": "b", "label": "b"}, {"value": "c", "label": "c"}],
                        "default": "a",
                    },
                    {"key": "map_public_ip_on_launch", "label": "Auto-assign public IPv4", "type": "bool", "default": False},
                    {
                        "key": "tier",
                        "label": "Tier",
                        "type": "select",
                        "options": [
                            {"value": "private", "label": "Private"},
                            {"value": "public", "label": "Public"},
                        ],
                        "default": "private",
                    },
                ],
            }
        ],
    },
    "security_group": {
        "title": "Security group wizard",
        "lede": "Open only the ports you need. Prefer least privilege and known CIDR sources.",
        "security": [
            "Avoid 0.0.0.0/0 on SSH (22) and RDP (3389).",
            "Prefer security-group references over wide CIDR ranges when possible.",
            "Always keep an explicit egress policy under review.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Rules",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "app-sg"},
                    {"key": "description", "label": "Description", "type": "text", "default": "Application security group"},
                    {"key": "ingress_port", "label": "Ingress TCP port", "type": "number", "default": 443},
                    {"key": "ingress_cidr", "label": "Ingress CIDR", "type": "text", "default": "10.0.0.0/16"},
                    {
                        "key": "allow_ssh",
                        "label": "Also allow SSH from ingress CIDR",
                        "type": "bool",
                        "default": False,
                    },
                ],
            }
        ],
    },
    "ec2": {
        "title": "EC2 wizard",
        "lede": "Launch into a private subnet with IMDSv2 and encrypted volumes when possible.",
        "security": [
            "Prefer private subnets and Session Manager over public SSH.",
            "Attach only the IAM permissions the workload needs.",
            "Keep instance metadata at IMDSv2 (required hops = 2).",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Instance",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "app"},
                    {
                        "key": "instance_type",
                        "label": "Instance type",
                        "type": "select",
                        "options": [
                            {"value": "t3.micro", "label": "t3.micro"},
                            {"value": "t3.small", "label": "t3.small"},
                            {"value": "t3.medium", "label": "t3.medium"},
                            {"value": "m6i.large", "label": "m6i.large"},
                        ],
                        "default": "t3.micro",
                    },
                    {"key": "enforce_imdsv2", "label": "Require IMDSv2", "type": "bool", "default": True},
                    {"key": "encrypted_root", "label": "Encrypted root volume", "type": "bool", "default": True},
                ],
            }
        ],
    },
    "s3": {
        "title": "S3 wizard",
        "lede": "Block public access and turn on versioning and encryption by default.",
        "security": [
            "Keep Block Public Access on unless this bucket is intentionally public.",
            "Enable versioning for recovery and ransomware resilience.",
            "Use SSE-S3 or SSE-KMS for encryption at rest.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Bucket",
                "fields": [
                    {"key": "name", "label": "Name prefix", "type": "text", "default": "assets"},
                    {"key": "versioning", "label": "Versioning", "type": "bool", "default": True},
                    {"key": "force_destroy", "label": "Allow destroy with objects", "type": "bool", "default": False},
                    {"key": "block_public", "label": "Block all public access", "type": "bool", "default": True},
                ],
            }
        ],
    },
    "rds": {
        "title": "RDS wizard",
        "lede": "Place databases in private subnets with encryption and no public access.",
        "security": [
            "Never set publicly_accessible for production databases.",
            "Store the master password in a secret manager before production use.",
            "Require encryption at rest and prefer Multi-AZ for production.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Database",
                "fields": [
                    {"key": "name", "label": "Identifier", "type": "text", "default": "appdb"},
                    {
                        "key": "engine",
                        "label": "Engine",
                        "type": "select",
                        "options": [
                            {"value": "postgres", "label": "PostgreSQL"},
                            {"value": "mysql", "label": "MySQL"},
                        ],
                        "default": "postgres",
                    },
                    {"key": "engine_version", "label": "Engine version", "type": "text", "default": "16.3"},
                    {"key": "instance_class", "label": "Instance class", "type": "text", "default": "db.t4g.micro"},
                    {"key": "allocated_storage", "label": "Storage (GiB)", "type": "number", "default": 20},
                    {"key": "username", "label": "Master username", "type": "text", "default": "appadmin"},
                    {"key": "publicly_accessible", "label": "Publicly accessible", "type": "bool", "default": False},
                    {"key": "multi_az", "label": "Multi-AZ", "type": "bool", "default": False},
                    {"key": "storage_encrypted", "label": "Storage encrypted", "type": "bool", "default": True},
                ],
            }
        ],
    },
    "eks": {
        "title": "EKS wizard",
        "lede": "Create a private-capable cluster with a modest managed node group.",
        "security": [
            "Prefer private endpoint access for the API when possible.",
            "Use least-privilege cluster and node IAM roles.",
            "Keep the control plane on a supported Kubernetes version.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Cluster",
                "fields": [
                    {"key": "name", "label": "Cluster name", "type": "text", "default": "platform"},
                    {"key": "version", "label": "Kubernetes version", "type": "text", "default": "1.31"},
                    {"key": "node_instance_type", "label": "Node instance type", "type": "text", "default": "t3.medium"},
                    {"key": "desired_size", "label": "Desired nodes", "type": "number", "default": 2},
                    {"key": "endpoint_private", "label": "Private API endpoint", "type": "bool", "default": True},
                    {"key": "endpoint_public", "label": "Public API endpoint", "type": "bool", "default": False},
                ],
            }
        ],
    },
    "ecs": {
        "title": "ECS wizard",
        "lede": "Fargate service skeleton with no public assignment unless required.",
        "security": [
            "Run tasks in private subnets when an ALB terminates TLS at the edge.",
            "Use task execution roles with least privilege.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Service",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "apps"},
                    {"key": "cpu", "label": "CPU", "type": "text", "default": "256"},
                    {"key": "memory", "label": "Memory", "type": "text", "default": "512"},
                    {"key": "container_image", "label": "Container image", "type": "text", "default": "public.ecr.aws/nginx/nginx:latest"},
                    {"key": "desired_count", "label": "Desired count", "type": "number", "default": 1},
                    {"key": "assign_public_ip", "label": "Assign public IP", "type": "bool", "default": False},
                ],
            }
        ],
    },
    "efs": {
        "title": "EFS wizard",
        "lede": "Encrypted shared file system with mount targets in private subnets.",
        "security": ["Keep encryption enabled.", "Restrict NFS security groups to known clients."],
        "steps": [
            {
                "id": "basics",
                "label": "File system",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "shared"},
                    {"key": "encrypted", "label": "Encrypted", "type": "bool", "default": True},
                    {
                        "key": "performance_mode",
                        "label": "Performance mode",
                        "type": "select",
                        "options": [
                            {"value": "generalPurpose", "label": "General Purpose"},
                            {"value": "maxIO", "label": "Max I/O"},
                        ],
                        "default": "generalPurpose",
                    },
                ],
            }
        ],
    },
    "iam_role": {
        "title": "IAM role wizard",
        "lede": "Create a role with a single service principal and managed policies you intentionally attach.",
        "security": [
            "Avoid AdministratorAccess except for break-glass roles.",
            "Prefer AWS managed policies that match the workload (SSM, ECS, EKS).",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Role",
                "fields": [
                    {"key": "name", "label": "Role name", "type": "text", "default": "workload"},
                    {
                        "key": "service_principal",
                        "label": "Trusted service",
                        "type": "select",
                        "options": [
                            {"value": "ec2.amazonaws.com", "label": "EC2"},
                            {"value": "ecs-tasks.amazonaws.com", "label": "ECS tasks"},
                            {"value": "lambda.amazonaws.com", "label": "Lambda"},
                            {"value": "eks.amazonaws.com", "label": "EKS"},
                        ],
                        "default": "ec2.amazonaws.com",
                    },
                    {
                        "key": "managed_policy_arns",
                        "label": "Managed policy ARNs (comma-separated)",
                        "type": "text",
                        "default": "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
                    },
                ],
            }
        ],
    },
}


GENERIC_SECURITY = [
    "Prefer private networking and least-privilege IAM.",
    "Encrypt data at rest and in transit where the service supports it.",
    "Tag resources for ownership and cost allocation.",
]


def wizard_for(service_type: str) -> dict:
    if service_type in WIZARDS:
        return copy.deepcopy(WIZARDS[service_type])
    return {
        "title": f"{service_type} wizard",
        "lede": "Confirm the defaults before JetPack places this service on the canvas.",
        "security": list(GENERIC_SECURITY),
        "steps": [
            {
                "id": "basics",
                "label": "Basics",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": service_type},
                ],
            }
        ],
    }


def all_wizards() -> dict:
    return {key: wizard_for(key) for key in WIZARDS}


def expand_vpc(answers: dict, origin_x: float, origin_y: float) -> dict:
    """Turn VPC wizard answers into a linked canvas graph."""
    answers = dict(answers or {})
    name = answers.get("name") or "main"
    cidr = answers.get("cidr_block") or "10.0.0.0/16"
    az_count = int(answers.get("az_count") or 2)
    az_count = max(1, min(az_count, 3))
    suffixes = ["a", "b", "c"][:az_count]
    public_base = int(answers.get("public_cidr_base") or 0)
    private_base = int(answers.get("private_cidr_base") or 10)
    octets = (cidr.split("/")[0].split(".") + ["0", "0", "0", "0"])[:4]
    try:
        first_two = f"{int(octets[0])}.{int(octets[1])}"
    except ValueError:
        first_two = "10.0"
    nodes = []
    edges = []

    def nid(prefix, extra=""):
        return f"{prefix}_{_slug(name)}_{_slug(extra or prefix)}_{abs(hash(f'{prefix}-{extra}-{origin_x}-{origin_y}')) % 10000}"

    vpc_id = nid("vpc")
    nodes.append({
        "id": vpc_id,
        "type": "vpc",
        "name": name,
        "x": origin_x,
        "y": origin_y,
        "mode": "new",
        "props": {
            "name": name,
            "cidr_block": cidr,
            "enable_dns_hostnames": bool(answers.get("enable_dns_hostnames", True)),
            "enable_dns_support": bool(answers.get("enable_dns_support", True)),
            "enable_flow_logs": bool(answers.get("enable_flow_logs", True)),
        },
    })

    public_ids = []
    private_ids = []
    if answers.get("create_public_subnets", True):
        for index, suffix in enumerate(suffixes):
            sid = nid("subnet", f"public_{suffix}")
            public_ids.append(sid)
            nodes.append({
                "id": sid,
                "type": "subnet",
                "name": f"{name}-public-{suffix}",
                "x": origin_x + 240,
                "y": origin_y + index * 120,
                "mode": "new",
                "props": {
                    "name": f"public-{suffix}",
                    "cidr_block": f"{first_two}.{public_base + index}.0/24",
                    "availability_zone_suffix": suffix,
                    "map_public_ip_on_launch": True,
                    "tier": "public",
                },
            })
            edges.append({"id": f"e_{sid}", "from": vpc_id, "to": sid})

    if answers.get("create_private_subnets", True):
        for index, suffix in enumerate(suffixes):
            sid = nid("subnet", f"private_{suffix}")
            private_ids.append(sid)
            nodes.append({
                "id": sid,
                "type": "subnet",
                "name": f"{name}-private-{suffix}",
                "x": origin_x + 240,
                "y": origin_y + (len(public_ids) + index) * 120,
                "mode": "new",
                "props": {
                    "name": f"private-{suffix}",
                    "cidr_block": f"{first_two}.{private_base + index}.0/24",
                    "availability_zone_suffix": suffix,
                    "map_public_ip_on_launch": False,
                    "tier": "private",
                },
            })
            edges.append({"id": f"e_{sid}", "from": vpc_id, "to": sid})

    if answers.get("create_igw", True):
        igw_id = nid("igw")
        nodes.append({
            "id": igw_id,
            "type": "igw",
            "name": f"{name}-igw",
            "x": origin_x,
            "y": origin_y + 140,
            "mode": "new",
            "props": {"name": "igw"},
        })
        edges.append({"id": f"e_{igw_id}", "from": vpc_id, "to": igw_id})

    nat_mode = answers.get("nat_mode") or "single"
    if nat_mode != "none" and public_ids:
        targets = public_ids if nat_mode == "per_az" else public_ids[:1]
        for index, subnet_id in enumerate(targets):
            nat_id = nid("nat", str(index))
            nodes.append({
                "id": nat_id,
                "type": "nat",
                "name": f"{name}-nat-{index}",
                "x": origin_x + 480,
                "y": origin_y + index * 120,
                "mode": "new",
                "props": {"name": f"nat-{index}"},
            })
            edges.append({"id": f"e_{nat_id}_s", "from": subnet_id, "to": nat_id})

    if answers.get("create_baseline_sg", True):
        sg_id = nid("sg", "baseline")
        nodes.append({
            "id": sg_id,
            "type": "security_group",
            "name": f"{name}-baseline",
            "x": origin_x,
            "y": origin_y + 280,
            "mode": "new",
            "props": {
                "name": "baseline",
                "description": "Baseline egress-only security group",
                "ingress_port": 443,
                "ingress_cidr": cidr,
            },
        })
        edges.append({"id": f"e_{sg_id}", "from": vpc_id, "to": sg_id})

    if answers.get("enable_flow_logs", True):
        cw_id = nid("cw", "flow")
        nodes.append({
            "id": cw_id,
            "type": "cloudwatch",
            "name": f"{name}-flow-logs",
            "x": origin_x + 480,
            "y": origin_y + 280,
            "mode": "new",
            "props": {"name": f"{name}-flow", "retention_in_days": 30},
        })

    return {"nodes": nodes, "edges": edges, "primary_id": vpc_id}


def expand_service(service_type: str, answers: dict, x: float, y: float) -> dict:
    if service_type == "vpc":
        return expand_vpc(answers, x, y)
    node = {
        "id": f"{service_type}_{_slug(str(answers.get('name') or service_type))}",
        "type": service_type,
        "name": answers.get("name") or service_type,
        "x": x,
        "y": y,
        "mode": "new",
        "props": dict(answers or {}),
    }
    return {"nodes": [node], "edges": [], "primary_id": node["id"]}
