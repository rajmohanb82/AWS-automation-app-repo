"""Guided JetPack wizards with secure defaults and multi-resource expansion."""

from __future__ import annotations

import copy
import re

from jetpack_catalog import SERVICES, service_for


def _slug(value: str, fallback: str = "res") -> str:
    text = re.sub(r"[^a-zA-Z0-9_]+", "_", (value or "").strip().lower()).strip("_")
    return (text or fallback)[:40]


def _resource_field(key: str, label: str, resource_types: list[str], *, required: bool = True, multi: bool = False) -> dict:
    return {
        "key": key,
        "label": label,
        "type": "resource_multi" if multi else "resource",
        "resource_types": resource_types,
        "required": required,
        "default": [] if multi else "",
        "hint": "Pick a canvas node or an inventory resource from the selected account.",
    }


def _rules_field(key: str = "ingress_rules", label: str = "Ingress rules") -> dict:
    return {
        "key": key,
        "label": label,
        "type": "rules",
        "default": [
            {"direction": "ingress", "protocol": "tcp", "from_port": 443, "to_port": 443, "cidr": "10.0.0.0/16", "description": "HTTPS"},
        ],
    }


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
        "lede": "Place a subnet in a VPC from the canvas or account inventory.",
        "security": [
            "Private subnets should not auto-assign public IPs.",
            "Spread critical workloads across at least two AZs.",
        ],
        "steps": [
            {
                "id": "association",
                "label": "VPC",
                "fields": [
                    _resource_field("vpc_ref", "Associate with VPC", ["vpc"]),
                ],
            },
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
            },
        ],
    },
    "igw": {
        "title": "Internet Gateway wizard",
        "lede": "Attach an Internet Gateway to a VPC so public subnets can reach the internet.",
        "security": ["Only public edge tiers should route 0.0.0.0/0 to an IGW."],
        "steps": [
            {
                "id": "association",
                "label": "VPC",
                "fields": [
                    _resource_field("vpc_ref", "Associate with VPC", ["vpc"]),
                    {"key": "name", "label": "Name", "type": "text", "default": "igw"},
                ],
            }
        ],
    },
    "nat": {
        "title": "NAT Gateway wizard",
        "lede": "Provide outbound internet for private subnets. Public NAT needs a public subnet and an Elastic IP; private NAT stays inside the VPC.",
        "security": [
            "Place public NAT in a public subnet that already has an Internet Gateway route.",
            "Prefer one NAT per AZ for production; use a single NAT only for cost-sensitive non-prod.",
            "Private NAT does not allocate a public EIP.",
        ],
        "steps": [
            {
                "id": "basics",
                "label": "Basics",
                "fields": [
                    {"key": "name", "label": "NAT name", "type": "text", "default": "nat"},
                    {
                        "key": "connectivity_type",
                        "label": "NAT type",
                        "type": "select",
                        "options": [
                            {"value": "public", "label": "Public (with EIP)"},
                            {"value": "private", "label": "Private (no EIP)"},
                        ],
                        "default": "public",
                    },
                ],
            },
            {
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("vpc_ref", "VPC", ["vpc"], required=False),
                    _resource_field("subnet_ref", "Subnet to host the NAT", ["subnet"]),
                    {
                        "key": "associate_private_subnets",
                        "label": "Also link private subnets that will use this NAT",
                        "type": "resource_multi",
                        "resource_types": ["subnet"],
                        "required": False,
                        "default": [],
                        "hint": "Optional. Creates canvas links from those private subnets to this NAT.",
                    },
                ],
            },
            {
                "id": "eip",
                "label": "Elastic IP",
                "fields": [
                    {
                        "key": "eip_mode",
                        "label": "Elastic IP",
                        "type": "select",
                        "options": [
                            {"value": "allocate", "label": "Allocate a new EIP (public NAT)"},
                            {"value": "existing", "label": "Use an existing EIP allocation id"},
                            {"value": "none", "label": "None (private NAT)"},
                        ],
                        "default": "allocate",
                    },
                    {
                        "key": "eip_allocation_id",
                        "label": "Existing EIP allocation id (eipalloc-…)",
                        "type": "text",
                        "default": "",
                        "hint": "Required when EIP mode is existing.",
                    },
                ],
            },
        ],
    },
    "security_group": {
        "title": "Security group wizard",
        "lede": "Associate the group with a VPC, then define least-privilege ingress and egress rules.",
        "security": [
            "Avoid 0.0.0.0/0 on SSH (22) and RDP (3389).",
            "Prefer security-group references over wide CIDR ranges when possible.",
            "Always keep an explicit egress policy under review.",
        ],
        "supports_modify": True,
        "steps": [
            {
                "id": "association",
                "label": "VPC",
                "fields": [
                    _resource_field("vpc_ref", "Associate with VPC", ["vpc"]),
                    {"key": "name", "label": "Name", "type": "text", "default": "app-sg"},
                    {"key": "description", "label": "Description", "type": "text", "default": "Application security group"},
                ],
            },
            {
                "id": "rules",
                "label": "Rules",
                "fields": [
                    _rules_field("ingress_rules", "Ingress rules"),
                    {
                        "key": "egress_rules",
                        "label": "Egress rules",
                        "type": "rules",
                        "default": [
                            {"direction": "egress", "protocol": "-1", "from_port": 0, "to_port": 0, "cidr": "0.0.0.0/0", "description": "Allow all egress"},
                        ],
                    },
                    {"key": "allow_ssh", "label": "Also allow SSH from first ingress CIDR", "type": "bool", "default": False},
                ],
            },
        ],
        "modify_steps": [
            {
                "id": "rules",
                "label": "Edit rules",
                "fields": [
                    {
                        "key": "ingress_rules",
                        "label": "Desired ingress rules (applied as managed rule resources)",
                        "type": "rules",
                        "default": [],
                    },
                    {
                        "key": "egress_rules",
                        "label": "Desired egress rules (applied as managed rule resources)",
                        "type": "rules",
                        "default": [],
                    },
                    {
                        "key": "rule_action",
                        "label": "How to apply",
                        "type": "select",
                        "options": [
                            {"value": "replace_managed", "label": "Replace JetPack-managed rules on this SG"},
                            {"value": "add_only", "label": "Only add the rules listed below"},
                        ],
                        "default": "replace_managed",
                    },
                ],
            }
        ],
    },
    "nacl": {
        "title": "Network ACL wizard",
        "lede": "Associate a network ACL with a VPC and optional subnets. NACLs are stateless — allow return traffic explicitly.",
        "security": [
            "NACLs evaluate rules in ascending order; leave room between rule numbers.",
            "Deny rules are useful for quarantine subnets; prefer security groups for most app access control.",
        ],
        "steps": [
            {
                "id": "association",
                "label": "Association",
                "fields": [
                    _resource_field("vpc_ref", "Associate with VPC", ["vpc"]),
                    _resource_field("subnet_refs", "Associate with subnets", ["subnet"], required=False, multi=True),
                    {"key": "name", "label": "Name", "type": "text", "default": "app-nacl"},
                ],
            },
            {
                "id": "rules",
                "label": "Rules",
                "fields": [
                    {
                        "key": "ingress_rules",
                        "label": "Ingress NACL rules",
                        "type": "rules",
                        "default": [
                            {"direction": "ingress", "protocol": "-1", "from_port": 0, "to_port": 0, "cidr": "10.0.0.0/16", "rule_no": 100, "action": "allow", "description": "VPC traffic"},
                        ],
                    },
                    {
                        "key": "egress_rules",
                        "label": "Egress NACL rules",
                        "type": "rules",
                        "default": [
                            {"direction": "egress", "protocol": "-1", "from_port": 0, "to_port": 0, "cidr": "0.0.0.0/0", "rule_no": 100, "action": "allow", "description": "Allow egress"},
                        ],
                    },
                ],
            },
        ],
    },
    "vpc_peering": {
        "title": "VPC peering wizard",
        "lede": "Peer two VPCs for private connectivity.",
        "security": ["Update route tables on both sides after peering.", "Avoid overlapping CIDRs."],
        "steps": [
            {
                "id": "association",
                "label": "VPCs",
                "fields": [
                    _resource_field("vpc_ref", "Requester VPC", ["vpc"]),
                    {"key": "name", "label": "Name", "type": "text", "default": "peer"},
                    {"key": "peer_vpc_id", "label": "Peer VPC id", "type": "text", "default": ""},
                    {"key": "peer_cidr", "label": "Peer CIDR (documentation)", "type": "text", "default": ""},
                ],
            }
        ],
    },
    "flow_logs": {
        "title": "VPC Flow Logs wizard",
        "lede": "Capture IP traffic for a VPC into CloudWatch Logs.",
        "security": ["Retain logs long enough for investigations.", "Restrict IAM on the flow-log role."],
        "steps": [
            {
                "id": "association",
                "label": "VPC",
                "fields": [
                    _resource_field("vpc_ref", "VPC to monitor", ["vpc"]),
                    {"key": "name", "label": "Name", "type": "text", "default": "flow"},
                    {
                        "key": "traffic_type",
                        "label": "Traffic type",
                        "type": "select",
                        "options": [
                            {"value": "ALL", "label": "ALL"},
                            {"value": "ACCEPT", "label": "ACCEPT"},
                            {"value": "REJECT", "label": "REJECT"},
                        ],
                        "default": "ALL",
                    },
                ],
            }
        ],
    },
    "tgw": {
        "title": "Transit Gateway wizard",
        "lede": "Create a hub for VPC connectivity.",
        "security": ["Control route table associations carefully.", "Prefer private attachments."],
        "steps": [
            {
                "id": "basics",
                "label": "Basics",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "hub"},
                    {"key": "amazon_side_asn", "label": "Amazon side ASN", "type": "number", "default": 64512},
                ],
            }
        ],
    },
    "tgw_attachment": {
        "title": "TGW attachment wizard",
        "lede": "Attach a VPC to a Transit Gateway using one or more subnets.",
        "security": ["Use private subnets for attachments when possible."],
        "steps": [
            {
                "id": "association",
                "label": "Links",
                "fields": [
                    _resource_field("tgw_ref", "Transit Gateway", ["tgw"]),
                    _resource_field("vpc_ref", "VPC", ["vpc"]),
                    _resource_field("subnet_refs", "Attachment subnets", ["subnet"], multi=True),
                    {"key": "name", "label": "Name", "type": "text", "default": "vpc-attach"},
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
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_ref", "Subnet", ["subnet"]),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                    _resource_field("iam_role_ref", "Instance IAM role", ["iam_role"], required=False),
                ],
            },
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
            },
        ],
    },
    "asg": {
        "title": "Auto Scaling wizard",
        "lede": "Scale a launch template across subnets with security groups attached.",
        "security": ["Prefer private subnets.", "Keep min/max capacity intentional."],
        "steps": [
            {
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_refs", "Subnets", ["subnet"], multi=True),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                ],
            },
            {
                "id": "basics",
                "label": "Capacity",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "web"},
                    {"key": "instance_type", "label": "Instance type", "type": "text", "default": "t3.small"},
                    {"key": "desired_capacity", "label": "Desired", "type": "number", "default": 2},
                    {"key": "min_size", "label": "Min", "type": "number", "default": 1},
                    {"key": "max_size", "label": "Max", "type": "number", "default": 4},
                ],
            },
        ],
    },
    "alb": {
        "title": "Load balancer wizard",
        "lede": "Place an ALB in public or private subnets with a security group.",
        "security": ["Terminate TLS at the edge when possible.", "Keep internal ALBs private."],
        "steps": [
            {
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_refs", "Subnets", ["subnet"], multi=True),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                    {"key": "name", "label": "Name", "type": "text", "default": "public"},
                    {"key": "internal", "label": "Internal", "type": "bool", "default": False},
                    {"key": "listener_port", "label": "Listener port", "type": "number", "default": 80},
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
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_refs", "DB subnets", ["subnet"], multi=True),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                ],
            },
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
            },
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
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_refs", "Subnets", ["subnet"], multi=True),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                    _resource_field("iam_role_ref", "Cluster IAM role", ["iam_role"], required=False),
                ],
            },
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
            },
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
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_refs", "Subnets", ["subnet"], multi=True),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                ],
            },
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
            },
        ],
    },
    "efs": {
        "title": "EFS wizard",
        "lede": "Encrypted shared file system with mount targets in private subnets.",
        "security": ["Keep encryption enabled.", "Restrict NFS security groups to known clients."],
        "steps": [
            {
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_refs", "Mount subnets", ["subnet"], multi=True, required=False),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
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
    "fsx": {
        "title": "FSx wizard",
        "lede": "High-performance Lustre file system linked to a subnet and optional S3.",
        "security": ["Keep security groups tight.", "Prefer private subnets."],
        "steps": [
            {
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("subnet_ref", "Subnet", ["subnet"]),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                    _resource_field("s3_ref", "Import path bucket", ["s3"], required=False),
                    {"key": "name", "label": "Name", "type": "text", "default": "lustre"},
                    {"key": "storage_capacity", "label": "Capacity (GiB)", "type": "number", "default": 1200},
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
    "iam_user": {
        "title": "IAM user wizard",
        "lede": "Create an IAM user for automation or break-glass use.",
        "security": ["Prefer roles over long-lived users.", "Avoid creating access keys unless required."],
        "steps": [
            {
                "id": "basics",
                "label": "User",
                "fields": [
                    {"key": "name", "label": "User name", "type": "text", "default": "automation"},
                    {"key": "create_access_key", "label": "Create access key", "type": "bool", "default": False},
                ],
            }
        ],
    },
    "cloudwatch": {
        "title": "CloudWatch wizard",
        "lede": "Create a log group with a retention policy.",
        "security": ["Set retention to avoid unbounded log cost."],
        "steps": [
            {
                "id": "basics",
                "label": "Log group",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "app"},
                    {"key": "retention_in_days", "label": "Retention days", "type": "number", "default": 30},
                ],
            }
        ],
    },
    "lambda": {
        "title": "Lambda wizard",
        "lede": "Serverless function skeleton with optional VPC placement.",
        "security": ["Least-privilege execution role.", "Prefer private subnets when attaching to a VPC."],
        "steps": [
            {
                "id": "placement",
                "label": "Placement",
                "fields": [
                    _resource_field("iam_role_ref", "Execution role", ["iam_role"], required=False),
                    _resource_field("subnet_refs", "VPC subnets", ["subnet"], multi=True, required=False),
                    _resource_field("security_group_refs", "Security groups", ["security_group"], multi=True, required=False),
                ],
            },
            {
                "id": "basics",
                "label": "Function",
                "fields": [
                    {"key": "name", "label": "Name", "type": "text", "default": "worker"},
                    {"key": "runtime", "label": "Runtime", "type": "text", "default": "python3.12"},
                    {"key": "handler", "label": "Handler", "type": "text", "default": "index.handler"},
                    {"key": "timeout", "label": "Timeout", "type": "number", "default": 30},
                    {"key": "memory_size", "label": "Memory", "type": "number", "default": 256},
                ],
            },
        ],
    },
}


GENERIC_SECURITY = [
    "Prefer private networking and least-privilege IAM.",
    "Encrypt data at rest and in transit where the service supports it.",
    "Tag resources for ownership and cost allocation.",
]

# Answer keys that create inbound canvas edges (dependency → new node).
_REF_EDGE_KEYS = (
    "vpc_ref",
    "subnet_ref",
    "tgw_ref",
    "iam_role_ref",
    "s3_ref",
    "security_group_refs",
    "subnet_refs",
    "associate_private_subnets",
)


def wizard_for(service_type: str, *, mode: str = "create") -> dict:
    if service_type in WIZARDS:
        spec = copy.deepcopy(WIZARDS[service_type])
        if mode == "modify" and spec.get("modify_steps"):
            spec["steps"] = copy.deepcopy(spec["modify_steps"])
            spec["title"] = f"Modify {service_for(service_type).get('label') if service_for(service_type) else service_type}"
            spec["lede"] = "Update managed rules or properties for the selected existing resource."
            spec["mode"] = "modify"
        return spec
    svc = service_for(service_type) or {}
    fields = [{"key": "name", "label": "Name", "type": "text", "default": (svc.get("defaults") or {}).get("name", service_type)}]
    for dep in (svc.get("ports") or {}).get("in") or []:
        multi = dep in {"subnet", "security_group"}
        fields.insert(
            0,
            _resource_field(
                f"{dep}_refs" if multi else f"{dep}_ref",
                f"Associate with {dep.replace('_', ' ')}",
                [dep],
                required=False,
                multi=multi,
            ),
        )
    return {
        "title": f"{svc.get('label', service_type)} wizard",
        "lede": "Confirm the defaults and associations before JetPack places this service on the canvas.",
        "security": list(GENERIC_SECURITY),
        "steps": [{"id": "basics", "label": "Basics", "fields": fields}],
    }


def all_wizards() -> dict:
    types = {item["type"] for item in SERVICES} | set(WIZARDS)
    return {key: wizard_for(key) for key in sorted(types)}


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
                "props": {
                    "name": f"nat-{index}",
                    "connectivity_type": "public",
                    "eip_mode": "allocate",
                },
            })
            edges.append({"id": f"e_{nat_id}_s", "from": subnet_id, "to": nat_id})
            for private_id in private_ids:
                edges.append({"id": f"e_{nat_id}_p_{private_id}", "from": private_id, "to": nat_id, "kind": "routes"})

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
                "ingress_rules": [],
                "egress_rules": [
                    {"direction": "egress", "protocol": "-1", "from_port": 0, "to_port": 0, "cidr": "0.0.0.0/0", "description": "Allow all egress"},
                ],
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


def _normalize_ref_values(value) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    if "," in text and not text.startswith("canvas:") and not text.startswith("inventory:"):
        return [part.strip() for part in text.split(",") if part.strip()]
    return [text]


def _materialize_ref(token: str, *, offset_x: float, offset_y: float, index: int) -> tuple[str | None, dict | None]:
    """Return (node_id, optional_new_node) for a canvas:/inventory: token."""
    token = (token or "").strip()
    if not token:
        return None, None
    if token.startswith("canvas:"):
        return token.split(":", 1)[1], None
    if token.startswith("inventory:"):
        parts = token.split(":", 2)
        if len(parts) < 3:
            return None, None
        kind, resource_id = parts[1], parts[2]
        node_id = f"ex_{kind}_{_slug(resource_id)}"
        node = {
            "id": node_id,
            "type": kind,
            "name": resource_id,
            "x": offset_x - 220,
            "y": offset_y + index * 90,
            "mode": "existing",
            "resource_id": resource_id,
            "props": {"name": resource_id, "resource_id": resource_id},
        }
        return node_id, node
    # Bare canvas id fallback
    return token, None


def _props_from_answers(service_type: str, answers: dict) -> dict:
    props = dict(answers or {})
    for key in _REF_EDGE_KEYS:
        props.pop(key, None)
    props.pop("deploy_mode", None)
    props.pop("existing_id", None)
    props.pop("rule_action", None)
    if service_type == "security_group":
        rules = list(props.get("ingress_rules") or [])
        if props.get("allow_ssh"):
            cidr = "10.0.0.0/16"
            if rules:
                cidr = rules[0].get("cidr") or cidr
            elif props.get("ingress_cidr"):
                cidr = props.get("ingress_cidr")
            rules.append({
                "direction": "ingress",
                "protocol": "tcp",
                "from_port": 22,
                "to_port": 22,
                "cidr": cidr,
                "description": "SSH",
            })
        if not rules and props.get("ingress_port"):
            rules = [{
                "direction": "ingress",
                "protocol": "tcp",
                "from_port": int(props.get("ingress_port") or 443),
                "to_port": int(props.get("ingress_port") or 443),
                "cidr": props.get("ingress_cidr") or "10.0.0.0/16",
                "description": "Wizard ingress",
            }]
        props["ingress_rules"] = rules
        if not props.get("egress_rules"):
            props["egress_rules"] = [
                {"direction": "egress", "protocol": "-1", "from_port": 0, "to_port": 0, "cidr": "0.0.0.0/0", "description": "Allow all egress"},
            ]
    if service_type == "nat":
        connectivity = props.get("connectivity_type") or "public"
        eip_mode = props.get("eip_mode") or ("none" if connectivity == "private" else "allocate")
        if connectivity == "private":
            eip_mode = "none"
        props["connectivity_type"] = connectivity
        props["eip_mode"] = eip_mode
    return props


def expand_service(service_type: str, answers: dict, x: float, y: float) -> dict:
    answers = dict(answers or {})
    if service_type == "vpc":
        return expand_vpc(answers, x, y)

    if answers.get("deploy_mode") == "modify" and service_type == "security_group":
        # Client updates the existing node props; expand returns empty graph.
        return {
            "nodes": [],
            "edges": [],
            "primary_id": answers.get("target_node_id"),
            "modify": {
                "type": service_type,
                "target_node_id": answers.get("target_node_id"),
                "props": _props_from_answers(service_type, answers),
                "rule_action": answers.get("rule_action") or "replace_managed",
            },
        }

    props = _props_from_answers(service_type, answers)
    node_id = f"{service_type}_{_slug(str(answers.get('name') or service_type))}_{abs(hash(f'{service_type}-{x}-{y}')) % 10000}"
    primary = {
        "id": node_id,
        "type": service_type,
        "name": answers.get("name") or service_type,
        "x": x,
        "y": y,
        "mode": "new",
        "props": props,
    }
    nodes = [primary]
    edges = []
    seen_nodes = {node_id}
    index = 0
    for key in _REF_EDGE_KEYS:
        for token in _normalize_ref_values(answers.get(key)):
            source_id, stub = _materialize_ref(token, offset_x=x, offset_y=y, index=index)
            index += 1
            if not source_id:
                continue
            if stub and stub["id"] not in seen_nodes:
                nodes.append(stub)
                seen_nodes.add(stub["id"])
            if source_id == node_id:
                continue
            edge_id = f"e_{_slug(source_id)}_{_slug(node_id)}_{_slug(key)}"
            if any(item["from"] == source_id and item["to"] == node_id for item in edges):
                continue
            edges.append({"id": edge_id, "from": source_id, "to": node_id, "kind": key})

    return {"nodes": nodes, "edges": edges, "primary_id": node_id}
