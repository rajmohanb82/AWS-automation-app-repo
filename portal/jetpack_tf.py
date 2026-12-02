"""Generate Terraform HCL from a JetPack design graph."""

from __future__ import annotations

import json
import re
from typing import Any

from jetpack_catalog import service_for


def _slug(value: str, fallback: str = "resource") -> str:
    text = re.sub(r"[^a-zA-Z0-9_]+", "_", (value or "").strip().lower()).strip("_")
    if not text:
        text = fallback
    if text[0].isdigit():
        text = f"r_{text}"
    return text[:48]


def _hcl_bool(value: Any) -> str:
    return "true" if bool(value) else "false"


def _hcl_string(value: Any) -> str:
    text = str(value if value is not None else "")
    return json.dumps(text)


def _props(node: dict) -> dict:
    base = dict((service_for(node.get("type")) or {}).get("defaults") or {})
    base.update(node.get("props") or {})
    return base


def _ref(nodes: dict[str, dict], edges: list[dict], source_types: set[str], target_id: str) -> dict | None:
    for edge in edges:
        if edge.get("to") != target_id:
            continue
        source = nodes.get(edge.get("from") or "")
        if source and source.get("type") in source_types:
            return source
    return None


def _refs(nodes: dict[str, dict], edges: list[dict], source_types: set[str], target_id: str) -> list[dict]:
    found = []
    for edge in edges:
        if edge.get("to") != target_id:
            continue
        source = nodes.get(edge.get("from") or "")
        if source and source.get("type") in source_types:
            found.append(source)
    return found


def _join_refs(items: list[dict], attr: str = "id") -> str:
    if not items:
        return ""
    return ", ".join(_tf_ref(item, attr) for item in items)


def _addr(node: dict) -> str:
    return f"{node['type']}.{_slug(node.get('name') or node['id'], node['type'])}"


_TF_TYPES = {
    "vpc": "aws_vpc",
    "subnet": "aws_subnet",
    "igw": "aws_internet_gateway",
    "nat": "aws_nat_gateway",
    "vpc_peering": "aws_vpc_peering_connection",
    "flow_logs": "aws_flow_log",
    "tgw": "aws_ec2_transit_gateway",
    "tgw_attachment": "aws_ec2_transit_gateway_vpc_attachment",
    "security_group": "aws_security_group",
    "nacl": "aws_network_acl",
    "ec2": "aws_instance",
    "asg": "aws_autoscaling_group",
    "alb": "aws_lb",
    "eks": "aws_eks_cluster",
    "ecs": "aws_ecs_cluster",
    "s3": "aws_s3_bucket",
    "efs": "aws_efs_file_system",
    "fsx": "aws_fsx_lustre_file_system",
    "rds": "aws_db_instance",
    "iam_role": "aws_iam_role",
    "iam_user": "aws_iam_user",
    "cloudwatch": "aws_cloudwatch_log_group",
    "lambda": "aws_lambda_function",
}


def _node_key(node: dict) -> str:
    props = _props(node)
    return _slug(props.get("name") or node.get("name") or node["id"], node.get("type") or "resource")


def _tf_ref(node: dict, attr: str = "id") -> str:
    kind = node.get("type")
    tf_type = _TF_TYPES.get(kind, f"aws_{kind}")
    key = _node_key(node)
    if node.get("mode") == "existing":
        return f"data.{tf_type}.{key}.{attr}"
    return f"{tf_type}.{key}.{attr}"


def _existing_block(node: dict) -> tuple[str | None, list[str]]:
    kind = node.get("type")
    tf_type = _TF_TYPES.get(kind)
    if not tf_type:
        return None, []
    key = _node_key(node)
    resource_id = (node.get("resource_id") or (node.get("props") or {}).get("resource_id") or "").strip()
    if not resource_id:
        return (
            f"# Existing {kind} node is missing a resource id.\n",
            [],
        )
    if kind == "s3":
        body = f'''data "aws_s3_bucket" "{key}" {{
  bucket = {_hcl_string(resource_id)}
}}'''
    elif kind == "iam_role":
        body = f'''data "aws_iam_role" "{key}" {{
  name = {_hcl_string((node.get("props") or {}).get("name") or node.get("name") or resource_id.split("/")[-1])}
}}'''
    elif kind == "cloudwatch":
        body = f'''data "aws_cloudwatch_log_group" "{key}" {{
  name = {_hcl_string(resource_id)}
}}'''
    elif kind == "ecs":
        body = f'''data "aws_ecs_cluster" "{key}" {{
  cluster_name = {_hcl_string((node.get("props") or {}).get("name") or node.get("name") or resource_id.split("/")[-1])}
}}'''
    elif kind == "eks":
        body = f'''data "aws_eks_cluster" "{key}" {{
  name = {_hcl_string((node.get("props") or {}).get("name") or node.get("name") or resource_id)}
}}'''
    elif kind == "asg":
        body = f'''data "aws_autoscaling_group" "{key}" {{
  name = {_hcl_string(resource_id)}
}}'''
    elif kind == "rds":
        body = f'''data "aws_db_instance" "{key}" {{
  db_instance_identifier = {_hcl_string(resource_id)}
}}'''
    elif kind == "vpc_peering":
        body = f'''data "aws_vpc_peering_connection" "{key}" {{
  id = {_hcl_string(resource_id)}
}}'''
    elif kind == "flow_logs":
        body = f'''# Existing VPC Flow Log referenced from JetPack inventory.
# Import later with: terraform import aws_flow_log.{key} {resource_id}
locals {{
  jetpack_existing_flow_log_{key} = {_hcl_string(resource_id)}
}}'''
        outputs = [
            "",
            f'output "existing_{key}_id" {{',
            f"  value       = local.jetpack_existing_flow_log_{key}",
            f'  description = "Existing flow log referenced to avoid recreate drift."',
            "}",
        ]
        return body, outputs
    elif kind == "cloudwatch" and str(resource_id).startswith("/"):
        body = f'''data "aws_cloudwatch_log_group" "{key}" {{
  name = {_hcl_string(resource_id)}
}}'''
    else:
        body = f'''data "{tf_type}" "{key}" {{
  id = {_hcl_string(resource_id)}
}}'''
    outputs = [
        "",
        f'output "existing_{key}_id" {{',
        f"  value       = {_tf_ref(node)}",
        f'  description = "Existing {kind} referenced to avoid recreate drift."',
        "}",
    ]
    return body, outputs


def generate(workspace: dict, graph: dict, region: str) -> dict[str, str]:
    nodes = {item["id"]: item for item in graph.get("nodes") or [] if item.get("id") and item.get("type")}
    edges = list(graph.get("edges") or [])
    account = workspace.get("account_id") or "000000000000"
    name = workspace.get("name") or "jetpack"

    versions = '''terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.5"
    }
  }
}
'''
    providers = f'''provider "aws" {{
  region = var.aws_region
  default_tags {{
    tags = {{
      ManagedBy   = "JetPack"
      Workspace   = {_hcl_string(name)}
      AccountHint = {_hcl_string(account)}
    }}
  }}
}}
'''
    variables = f'''variable "aws_region" {{
  type        = string
  description = "Region selected in CloudSync for this JetPack workspace."
  default     = {_hcl_string(region or "ap-south-1")}
}}

variable "name_prefix" {{
  type        = string
  description = "Prefix applied to JetPack resource names."
  default     = {_hcl_string(_slug(name, "jetpack"))}
}}

variable "db_password" {{
  type        = string
  description = "Master password for RDS resources created by JetPack."
  sensitive   = true
  default     = "ChangeMe-JetPack-1!"
}}
'''

    blocks: list[str] = []
    outputs: list[str] = [
        'output "jetpack_workspace" {',
        f'  value       = {_hcl_string(name)}',
        '  description = "JetPack workspace name."',
        "}",
        "",
        'output "aws_region" {',
        "  value       = var.aws_region",
        '  description = "Region used by this stack."',
        "}",
    ]

    for node in sorted(nodes.values(), key=lambda item: (item.get("type") or "", item.get("name") or "", item["id"])):
        block, extra_outputs = _resource_block(node, nodes, edges)
        if block:
            blocks.append(block)
        outputs.extend(extra_outputs)

    if not blocks:
        blocks.append(
            "# Drop services onto the canvas, then save. JetPack writes Terraform here automatically.\n"
            "# Connect nodes with links so dependent resources reference each other.\n"
        )

    return {
        "versions.tf": versions,
        "providers.tf": providers,
        "variables.tf": variables,
        "main.tf": "\n\n".join(blocks).rstrip() + "\n",
        "outputs.tf": "\n".join(outputs).rstrip() + "\n",
        "README.md": _readme(name, account, region),
    }


def _readme(name: str, account: str, region: str) -> str:
    return f"""# JetPack stack · {name}

Generated by CloudSync JetPack for account `{account}` in `{region}`.

## Flow

1. Design infrastructure on the canvas (new or existing services).
2. JetPack regenerates this Terraform when you save.
3. Edit files in the IDE when you need precise control.
4. Plan, apply, or destroy from JetPack using the selected account credentials.

Manual edits in the IDE are kept when you choose **Keep IDE code**. Choosing **Sync from canvas** replaces generated files from the current graph.
"""


def _existing_sg_managed_rules(node: dict, props: dict) -> tuple[str | None, list[str]]:
    """Data source for an existing SG plus JetPack-managed ingress/egress rule resources."""
    base, outputs = _existing_block(node)
    key = _node_key(node)
    sg_id = _tf_ref(node)
    chunks = [base or ""]
    ingress_rules = list(props.get("ingress_rules") or [])
    egress_rules = list(props.get("egress_rules") or [])
    if not ingress_rules and not egress_rules:
        return base, outputs
    chunks.append(f"# JetPack-managed rules for existing security group {_slug(node.get('name') or key)}")
    for index, rule in enumerate(ingress_rules):
        protocol = rule.get("protocol") or "tcp"
        from_port = int(rule.get("from_port") or 0)
        to_port = int(rule.get("to_port") or from_port)
        chunks.append(f'''
resource "aws_vpc_security_group_ingress_rule" "{key}_in_{index}" {{
  security_group_id = {sg_id}
  cidr_ipv4         = {_hcl_string(rule.get("cidr") or "0.0.0.0/0")}
  from_port         = {from_port}
  to_port           = {to_port}
  ip_protocol       = {_hcl_string(protocol)}
  description       = {_hcl_string(rule.get("description") or f"ingress-{index}")}
}}''')
    for index, rule in enumerate(egress_rules):
        protocol = rule.get("protocol") or "-1"
        from_port = int(rule.get("from_port") or 0)
        to_port = int(rule.get("to_port") or from_port)
        chunks.append(f'''
resource "aws_vpc_security_group_egress_rule" "{key}_eg_{index}" {{
  security_group_id = {sg_id}
  cidr_ipv4         = {_hcl_string(rule.get("cidr") or "0.0.0.0/0")}
  from_port         = {from_port}
  to_port           = {to_port}
  ip_protocol       = {_hcl_string(protocol)}
  description       = {_hcl_string(rule.get("description") or f"egress-{index}")}
}}''')
    return "\n".join(chunk for chunk in chunks if chunk).strip() + "\n", outputs


def _resource_block(node: dict, nodes: dict[str, dict], edges: list[dict]) -> tuple[str | None, list[str]]:
    kind = node.get("type")
    if node.get("mode") == "existing":
        props = _props(node)
        if kind == "security_group" and (props.get("ingress_rules") or props.get("egress_rules")):
            return _existing_sg_managed_rules(node, props)
        return _existing_block(node)
    props = _props(node)
    key = _slug(props.get("name") or node.get("name") or node["id"], kind or "resource")
    name = props.get("name") or key
    tag_name = f"${{var.name_prefix}}-{_slug(name, key)}"
    outputs: list[str] = []

    if kind == "vpc":
        body = f'''resource "aws_vpc" "{key}" {{
  cidr_block           = {_hcl_string(props.get("cidr_block", "10.0.0.0/16"))}
  enable_dns_hostnames = {_hcl_bool(props.get("enable_dns_hostnames", True))}
  enable_dns_support   = {_hcl_bool(props.get("enable_dns_support", True))}
  tags = {{ Name = "{tag_name}" }}
}}'''
        if props.get("enable_flow_logs"):
            body += f'''

resource "aws_flow_log" "{key}" {{
  vpc_id               = aws_vpc.{key}.id
  traffic_type         = "ALL"
  log_destination_type = "cloud-watch-logs"
  log_destination      = aws_cloudwatch_log_group.{key}_flow.arn
  iam_role_arn         = aws_iam_role.{key}_flow.arn
}}

resource "aws_cloudwatch_log_group" "{key}_flow" {{
  name              = "/jetpack/{tag_name}/flow"
  retention_in_days = 30
}}

resource "aws_iam_role" "{key}_flow" {{
  name = "{tag_name}-flow"
  assume_role_policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect = "Allow"
      Principal = {{ Service = "vpc-flow-logs.amazonaws.com" }}
      Action = "sts:AssumeRole"
    }}]
  }})
}}

resource "aws_iam_role_policy" "{key}_flow" {{
  name = "{tag_name}-flow"
  role = aws_iam_role.{key}_flow.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect = "Allow"
      Action = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogGroups", "logs:DescribeLogStreams"]
      Resource = "*"
    }}]
  }})
}}'''
        outputs += [
            "",
            f'output "vpc_{key}_id" {{',
            f"  value = aws_vpc.{key}.id",
            "}",
        ]
        return body, outputs

    if kind == "subnet":
        vpc = _ref(nodes, edges, {"vpc"}, node["id"])
        vpc_ref = _tf_ref(vpc) if vpc else "null"
        suffix = props.get("availability_zone_suffix") or "a"
        body = f'''resource "aws_subnet" "{key}" {{
  vpc_id                  = {vpc_ref}
  cidr_block              = {_hcl_string(props.get("cidr_block", "10.0.1.0/24"))}
  availability_zone       = "${{var.aws_region}}{suffix}"
  map_public_ip_on_launch = {_hcl_bool(props.get("map_public_ip_on_launch", False))}
  tags = {{ Name = "{tag_name}", Tier = {_hcl_string(props.get("tier", "private"))} }}
}}'''
        return body, outputs

    if kind == "igw":
        vpc = _ref(nodes, edges, {"vpc"}, node["id"])
        vpc_ref = _tf_ref(vpc) if vpc else "null"
        body = f'''resource "aws_internet_gateway" "{key}" {{
  vpc_id = {vpc_ref}
  tags   = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "nat":
        subnet = _ref(nodes, edges, {"subnet"}, node["id"])
        subnet_ref = _tf_ref(subnet) if subnet else "null"
        connectivity = props.get("connectivity_type") or "public"
        eip_mode = props.get("eip_mode") or ("none" if connectivity == "private" else "allocate")
        if connectivity == "private":
            body = f'''resource "aws_nat_gateway" "{key}" {{
  connectivity_type = "private"
  subnet_id         = {subnet_ref}
  tags              = {{ Name = "{tag_name}" }}
}}'''
        elif eip_mode == "existing" and props.get("eip_allocation_id"):
            body = f'''resource "aws_nat_gateway" "{key}" {{
  connectivity_type = "public"
  allocation_id     = {_hcl_string(props.get("eip_allocation_id"))}
  subnet_id         = {subnet_ref}
  tags              = {{ Name = "{tag_name}" }}
}}'''
        else:
            body = f'''resource "aws_eip" "{key}" {{
  domain = "vpc"
  tags   = {{ Name = "{tag_name}-eip" }}
}}

resource "aws_nat_gateway" "{key}" {{
  connectivity_type = "public"
  allocation_id     = aws_eip.{key}.id
  subnet_id         = {subnet_ref}
  tags              = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "vpc_peering":
        vpc = _ref(nodes, edges, {"vpc"}, node["id"])
        vpc_ref = _tf_ref(vpc) if vpc else "null"
        body = f'''resource "aws_vpc_peering_connection" "{key}" {{
  vpc_id        = {vpc_ref}
  peer_vpc_id   = {_hcl_string(props.get("peer_vpc_id", ""))}
  auto_accept   = true
  tags          = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "flow_logs":
        vpc = _ref(nodes, edges, {"vpc"}, node["id"])
        vpc_ref = _tf_ref(vpc) if vpc else "null"
        body = f'''resource "aws_cloudwatch_log_group" "{key}" {{
  name              = "/jetpack/{tag_name}/flow"
  retention_in_days = 30
}}

resource "aws_iam_role" "{key}" {{
  name = "{tag_name}-flow"
  assume_role_policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect = "Allow"
      Principal = {{ Service = "vpc-flow-logs.amazonaws.com" }}
      Action = "sts:AssumeRole"
    }}]
  }})
}}

resource "aws_iam_role_policy" "{key}" {{
  name = "{tag_name}-flow"
  role = aws_iam_role.{key}.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogGroups", "logs:DescribeLogStreams"]
      Resource = "*"
    }}]
  }})
}}

resource "aws_flow_log" "{key}" {{
  vpc_id               = {vpc_ref}
  traffic_type         = {_hcl_string(props.get("traffic_type", "ALL"))}
  log_destination_type = "cloud-watch-logs"
  log_destination      = aws_cloudwatch_log_group.{key}.arn
  iam_role_arn         = aws_iam_role.{key}.arn
  tags                 = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "tgw":
        body = f'''resource "aws_ec2_transit_gateway" "{key}" {{
  amazon_side_asn                 = {int(props.get("amazon_side_asn") or 64512)}
  default_route_table_association = {_hcl_string(props.get("default_route_table_association", "enable"))}
  default_route_table_propagation = {_hcl_string(props.get("default_route_table_propagation", "enable"))}
  tags = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "tgw_attachment":
        tgw = _ref(nodes, edges, {"tgw"}, node["id"])
        vpc = _ref(nodes, edges, {"vpc"}, node["id"])
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        tgw_ref = _tf_ref(tgw) if tgw else "null"
        vpc_ref = _tf_ref(vpc) if vpc else "null"
        subnet_list = _join_refs(subnets) or "null"
        body = f'''resource "aws_ec2_transit_gateway_vpc_attachment" "{key}" {{
  transit_gateway_id = {tgw_ref}
  vpc_id             = {vpc_ref}
  subnet_ids         = [{subnet_list}]
  tags               = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "security_group":
        vpc = _ref(nodes, edges, {"vpc"}, node["id"])
        vpc_ref = _tf_ref(vpc) if vpc else "null"
        ingress_rules = list(props.get("ingress_rules") or [])
        egress_rules = list(props.get("egress_rules") or [])
        if not ingress_rules and props.get("ingress_port"):
            ingress_rules = [{
                "protocol": "tcp",
                "from_port": int(props.get("ingress_port") or 443),
                "to_port": int(props.get("ingress_port") or 443),
                "cidr": props.get("ingress_cidr") or "10.0.0.0/16",
                "description": "Wizard ingress",
            }]
        if props.get("allow_ssh"):
            ingress_rules.append({
                "protocol": "tcp",
                "from_port": 22,
                "to_port": 22,
                "cidr": (ingress_rules[0].get("cidr") if ingress_rules else None) or props.get("ingress_cidr") or "10.0.0.0/16",
                "description": "SSH",
            })
        if not egress_rules:
            egress_rules = [{
                "protocol": "-1",
                "from_port": 0,
                "to_port": 0,
                "cidr": "0.0.0.0/0",
                "description": "Allow all egress",
            }]

        def _sg_block(rule: dict, direction: str) -> str:
            protocol = rule.get("protocol") or "tcp"
            from_port = int(rule.get("from_port") or 0)
            to_port = int(rule.get("to_port") or from_port)
            cidr = rule.get("cidr") or "0.0.0.0/0"
            description = rule.get("description") or direction
            return f'''
  {direction} {{
    description = {_hcl_string(description)}
    from_port   = {from_port}
    to_port     = {to_port}
    protocol    = {_hcl_string(protocol)}
    cidr_blocks = [{_hcl_string(cidr)}]
  }}'''

        ingress_hcl = "".join(_sg_block(rule, "ingress") for rule in ingress_rules)
        egress_hcl = "".join(_sg_block(rule, "egress") for rule in egress_rules)

        body = f'''resource "aws_security_group" "{key}" {{
  name        = "{tag_name}"
  description = {_hcl_string(props.get("description", "JetPack security group"))}
  vpc_id      = {vpc_ref}
{ingress_hcl}{egress_hcl}
  tags = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "nacl":
        vpc = _ref(nodes, edges, {"vpc"}, node["id"])
        vpc_ref = _tf_ref(vpc) if vpc else "null"
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        ingress_rules = list(props.get("ingress_rules") or [])
        egress_rules = list(props.get("egress_rules") or [])

        def _nacl_rule(rule: dict, direction: str, index: int) -> str:
            rule_no = int(rule.get("rule_no") or (100 + index * 10))
            protocol = rule.get("protocol") or "-1"
            from_port = int(rule.get("from_port") or 0)
            to_port = int(rule.get("to_port") or 0)
            action = rule.get("action") or "allow"
            cidr = rule.get("cidr") or "0.0.0.0/0"
            return f'''
resource "aws_network_acl_rule" "{key}_{direction}_{index}" {{
  network_acl_id = aws_network_acl.{key}.id
  rule_number    = {rule_no}
  egress         = {"true" if direction == "egress" else "false"}
  protocol       = {_hcl_string(protocol)}
  rule_action    = {_hcl_string(action)}
  cidr_block     = {_hcl_string(cidr)}
  from_port      = {from_port}
  to_port        = {to_port}
}}'''

        assoc = ""
        for index, subnet in enumerate(subnets):
            assoc += f'''
resource "aws_network_acl_association" "{key}_assoc_{index}" {{
  network_acl_id = aws_network_acl.{key}.id
  subnet_id      = {_tf_ref(subnet)}
}}'''
        rules_hcl = "".join(_nacl_rule(rule, "ingress", i) for i, rule in enumerate(ingress_rules))
        rules_hcl += "".join(_nacl_rule(rule, "egress", i) for i, rule in enumerate(egress_rules))
        body = f'''resource "aws_network_acl" "{key}" {{
  vpc_id = {vpc_ref}
  tags   = {{ Name = "{tag_name}" }}
}}
{rules_hcl}{assoc}'''
        return body, outputs

    if kind == "ec2":
        subnet = _ref(nodes, edges, {"subnet"}, node["id"])
        sgs = _refs(nodes, edges, {"security_group"}, node["id"])
        role = _ref(nodes, edges, {"iam_role"}, node["id"])
        subnet_ref = _tf_ref(subnet) if subnet else "null"
        sg_list = _join_refs(sgs)
        profile = ""
        profile_line = ""
        if role:
            profile = f'''
resource "aws_iam_instance_profile" "{key}" {{
  name = "{tag_name}-profile"
  role = {_tf_ref(role, "name")}
}}
'''
            profile_line = f"  iam_instance_profile   = aws_iam_instance_profile.{key}.name\n"
        metadata = ""
        if props.get("enforce_imdsv2", True):
            metadata = '''
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }
'''
        root = ""
        if props.get("encrypted_root", True):
            root = '''
  root_block_device {
    encrypted = true
  }
'''
        body = f'''data "aws_ssm_parameter" "{key}_ami" {{
  name = {_hcl_string(props.get("ami_ssm", "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"))}
}}
{profile}
resource "aws_instance" "{key}" {{
  ami                    = data.aws_ssm_parameter.{key}_ami.value
  instance_type          = {_hcl_string(props.get("instance_type", "t3.micro"))}
  subnet_id              = {subnet_ref}
  vpc_security_group_ids = [{sg_list}]
{profile_line}{metadata}{root}  tags = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "asg":
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        sgs = _refs(nodes, edges, {"security_group"}, node["id"])
        subnet_list = _join_refs(subnets) or "null"
        sg_list = _join_refs(sgs)
        body = f'''data "aws_ssm_parameter" "{key}_ami" {{
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}}

resource "aws_launch_template" "{key}" {{
  name_prefix   = "{tag_name}-"
  image_id      = data.aws_ssm_parameter.{key}_ami.value
  instance_type = {_hcl_string(props.get("instance_type", "t3.small"))}
  vpc_security_group_ids = [{sg_list}]
  tag_specifications {{
    resource_type = "instance"
    tags = {{ Name = "{tag_name}" }}
  }}
}}

resource "aws_autoscaling_group" "{key}" {{
  name                      = "{tag_name}"
  desired_capacity          = {int(props.get("desired_capacity") or 2)}
  min_size                  = {int(props.get("min_size") or 1)}
  max_size                  = {int(props.get("max_size") or 4)}
  vpc_zone_identifier       = [{subnet_list}]
  health_check_type         = "EC2"
  launch_template {{
    id      = aws_launch_template.{key}.id
    version = "$Latest"
  }}
  tag {{
    key                 = "Name"
    value               = "{tag_name}"
    propagate_at_launch = true
  }}
}}'''
        return body, outputs

    if kind == "alb":
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        sgs = _refs(nodes, edges, {"security_group"}, node["id"])
        subnet_list = _join_refs(subnets) or "null"
        sg_list = _join_refs(sgs)
        body = f'''resource "aws_lb" "{key}" {{
  name               = substr("{tag_name}", 0, 32)
  internal           = {_hcl_bool(props.get("internal", False))}
  load_balancer_type = "application"
  security_groups    = [{sg_list}]
  subnets            = [{subnet_list}]
  tags               = {{ Name = "{tag_name}" }}
}}

resource "aws_lb_target_group" "{key}" {{
  name     = substr("{tag_name}-tg", 0, 32)
  port     = {int(props.get("listener_port") or 80)}
  protocol = "HTTP"
  vpc_id   = length([{subnet_list}]) > 0 ? element([for s in [{subnet_list}] : s], 0) == null ? null : aws_subnet.{_slug(_props(subnets[0]).get("name") or subnets[0]["id"], "subnet") if subnets else "app"}.vpc_id : null
  health_check {{
    path = "/"
  }}
}}

resource "aws_lb_listener" "{key}" {{
  load_balancer_arn = aws_lb.{key}.arn
  port              = {int(props.get("listener_port") or 80)}
  protocol          = "HTTP"
  default_action {{
    type             = "forward"
    target_group_arn = aws_lb_target_group.{key}.arn
  }}
}}'''
        # Simplify ALB vpc_id - the ternary above is fragile. Fix with cleaner approach.
        if subnets:
            vpc_from_subnet = _tf_ref(subnets[0], "vpc_id")
            body = f'''resource "aws_lb" "{key}" {{
  name               = substr(replace("{tag_name}", "_", "-"), 0, 32)
  internal           = {_hcl_bool(props.get("internal", False))}
  load_balancer_type = "application"
  security_groups    = [{sg_list}]
  subnets            = [{subnet_list}]
  tags               = {{ Name = "{tag_name}" }}
}}

resource "aws_lb_target_group" "{key}" {{
  name     = substr(replace("{tag_name}-tg", "_", "-"), 0, 32)
  port     = {int(props.get("listener_port") or 80)}
  protocol = "HTTP"
  vpc_id   = {vpc_from_subnet}
  health_check {{
    path = "/"
  }}
}}

resource "aws_lb_listener" "{key}" {{
  load_balancer_arn = aws_lb.{key}.arn
  port              = {int(props.get("listener_port") or 80)}
  protocol          = "HTTP"
  default_action {{
    type             = "forward"
    target_group_arn = aws_lb_target_group.{key}.arn
  }}
}}'''
        return body, outputs

    if kind == "eks":
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        role = _ref(nodes, edges, {"iam_role"}, node["id"])
        subnet_list = _join_refs(subnets) or "null"
        role_ref = _tf_ref(role, "arn") if role else "null"
        body = f'''resource "aws_eks_cluster" "{key}" {{
  name     = "{tag_name}"
  role_arn = {role_ref}
  version  = {_hcl_string(props.get("version", "1.31"))}
  vpc_config {{
    subnet_ids              = [{subnet_list}]
    endpoint_private_access = {_hcl_bool(props.get("endpoint_private", True))}
    endpoint_public_access  = {_hcl_bool(props.get("endpoint_public", False))}
  }}
  tags = {{ Name = "{tag_name}" }}
}}

resource "aws_eks_node_group" "{key}" {{
  cluster_name    = aws_eks_cluster.{key}.name
  node_group_name = "{tag_name}-nodes"
  node_role_arn   = {role_ref}
  subnet_ids      = [{subnet_list}]
  scaling_config {{
    desired_size = {int(props.get("desired_size") or 2)}
    max_size     = {int(props.get("desired_size") or 2) + 1}
    min_size     = 1
  }}
  instance_types = [{_hcl_string(props.get("node_instance_type", "t3.medium"))}]
}}'''
        return body, outputs

    if kind == "ecs":
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        sgs = _refs(nodes, edges, {"security_group"}, node["id"])
        subnet_list = _join_refs(subnets) or "null"
        sg_list = _join_refs(sgs)
        body = f'''resource "aws_ecs_cluster" "{key}" {{
  name = "{tag_name}"
  tags = {{ Name = "{tag_name}" }}
}}

resource "aws_iam_role" "{key}_task" {{
  name = "{tag_name}-task"
  assume_role_policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect = "Allow"
      Principal = {{ Service = "ecs-tasks.amazonaws.com" }}
      Action = "sts:AssumeRole"
    }}]
  }})
}}

resource "aws_ecs_task_definition" "{key}" {{
  family                   = "{tag_name}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = {_hcl_string(props.get("cpu", "256"))}
  memory                   = {_hcl_string(props.get("memory", "512"))}
  execution_role_arn       = aws_iam_role.{key}_task.arn
  container_definitions = jsonencode([{{
    name  = "app"
    image = {_hcl_string(props.get("container_image", "public.ecr.aws/nginx/nginx:latest"))}
    essential = true
    portMappings = [{{ containerPort = 80, hostPort = 80 }}]
  }}])
}}

resource "aws_ecs_service" "{key}" {{
  name            = "{tag_name}"
  cluster         = aws_ecs_cluster.{key}.id
  task_definition = aws_ecs_task_definition.{key}.arn
  desired_count   = {int(props.get("desired_count") or 1)}
  launch_type     = "FARGATE"
  network_configuration {{
    subnets         = [{subnet_list}]
    security_groups = [{sg_list}]
    assign_public_ip = {_hcl_bool(props.get("assign_public_ip", False))}
  }}
}}'''
        return body, outputs

    if kind == "s3":
        body = f'''resource "random_id" "{key}" {{
  byte_length = 2
}}

resource "aws_s3_bucket" "{key}" {{
  bucket        = lower(replace("{tag_name}-${{random_id.{key}.hex}}", "_", "-"))
  force_destroy = {_hcl_bool(props.get("force_destroy", False))}
  tags          = {{ Name = "{tag_name}" }}
}}

resource "aws_s3_bucket_public_access_block" "{key}" {{
  bucket                  = aws_s3_bucket.{key}.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}}

resource "aws_s3_bucket_versioning" "{key}" {{
  bucket = aws_s3_bucket.{key}.id
  versioning_configuration {{
    status = "{"Enabled" if props.get("versioning", True) else "Suspended"}"
  }}
}}'''
        outputs += ["", f'output "s3_{key}_bucket" {{', f"  value = aws_s3_bucket.{key}.bucket", "}"]
        return body, outputs

    if kind == "efs":
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        sgs = _refs(nodes, edges, {"security_group"}, node["id"])
        mounts = "\n".join(
            f'''resource "aws_efs_mount_target" "{key}_{idx}" {{
  file_system_id  = aws_efs_file_system.{key}.id
  subnet_id       = {_tf_ref(item)}
  security_groups = [{_join_refs(sgs)}]
}}'''
            for idx, item in enumerate(subnets)
        )
        body = f'''resource "aws_efs_file_system" "{key}" {{
  creation_token   = "{tag_name}"
  performance_mode = {_hcl_string(props.get("performance_mode", "generalPurpose"))}
  throughput_mode  = {_hcl_string(props.get("throughput_mode", "bursting"))}
  encrypted        = {_hcl_bool(props.get("encrypted", True))}
  tags             = {{ Name = "{tag_name}" }}
}}
{mounts}'''
        return body, outputs

    if kind == "fsx":
        subnet = _ref(nodes, edges, {"subnet"}, node["id"])
        sgs = _refs(nodes, edges, {"security_group"}, node["id"])
        s3 = _ref(nodes, edges, {"s3"}, node["id"])
        subnet_ref = _tf_ref(subnet) if subnet else "null"
        sg_list = _join_refs(sgs)
        import_path = ""
        if s3:
            s3_key = _slug(_props(s3).get("name") or s3["id"], "s3")
            import_path = f"\n  import_path = \"s3://${{aws_s3_bucket.{s3_key}.bucket}}\""
        body = f'''resource "aws_fsx_lustre_file_system" "{key}" {{
  storage_capacity              = {int(props.get("storage_capacity") or 1200)}
  subnet_ids                    = [{subnet_ref}]
  security_group_ids            = [{sg_list}]
  deployment_type               = {_hcl_string(props.get("deployment_type", "SCRATCH_2"))}
  per_unit_storage_throughput   = {int(props.get("per_unit_storage_throughput") or 200)}{import_path}
  tags = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "rds":
        subnets = _refs(nodes, edges, {"subnet"}, node["id"])
        sgs = _refs(nodes, edges, {"security_group"}, node["id"])
        subnet_list = _join_refs(subnets) or "null"
        sg_list = _join_refs(sgs)
        body = f'''resource "aws_db_subnet_group" "{key}" {{
  name       = "{tag_name}-subnets"
  subnet_ids = [{subnet_list}]
  tags       = {{ Name = "{tag_name}-subnets" }}
}}

resource "aws_db_instance" "{key}" {{
  identifier              = replace("{tag_name}", "_", "-")
  engine                  = {_hcl_string(props.get("engine", "postgres"))}
  engine_version          = {_hcl_string(props.get("engine_version", "16.3"))}
  instance_class          = {_hcl_string(props.get("instance_class", "db.t4g.micro"))}
  allocated_storage       = {int(props.get("allocated_storage") or 20)}
  db_subnet_group_name    = aws_db_subnet_group.{key}.name
  vpc_security_group_ids  = [{sg_list}]
  username                = {_hcl_string(props.get("username", "appadmin"))}
  password                = var.db_password
  publicly_accessible     = {_hcl_bool(props.get("publicly_accessible", False))}
  multi_az                = {_hcl_bool(props.get("multi_az", False))}
  storage_encrypted       = {_hcl_bool(props.get("storage_encrypted", True))}
  skip_final_snapshot     = true
  deletion_protection     = false
  tags                    = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "iam_role":
        policies = [
            item.strip()
            for item in str(props.get("managed_policy_arns") or "").split(",")
            if item.strip()
        ]
        policy_lines = "\n".join(f'  "{arn}",' for arn in policies) or '  # add managed policy ARNs'
        body = f'''resource "aws_iam_role" "{key}" {{
  name = "{tag_name}"
  assume_role_policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect = "Allow"
      Principal = {{ Service = {_hcl_string(props.get("service_principal", "ec2.amazonaws.com"))} }}
      Action = "sts:AssumeRole"
    }}]
  }})
  tags = {{ Name = "{tag_name}" }}
}}

resource "aws_iam_role_policy_attachment" "{key}" {{
  for_each = toset([
{policy_lines}
  ])
  role       = aws_iam_role.{key}.name
  policy_arn = each.value
}}'''
        return body, outputs

    if kind == "iam_user":
        key_block = ""
        if props.get("create_access_key"):
            key_block = f'''
resource "aws_iam_access_key" "{key}" {{
  user = aws_iam_user.{key}.name
}}'''
        body = f'''resource "aws_iam_user" "{key}" {{
  name = "{tag_name}"
  tags = {{ Name = "{tag_name}" }}
}}{key_block}'''
        return body, outputs

    if kind == "cloudwatch":
        body = f'''resource "aws_cloudwatch_log_group" "{key}" {{
  name              = "/jetpack/{tag_name}"
  retention_in_days = {int(props.get("retention_in_days") or 30)}
  tags              = {{ Name = "{tag_name}" }}
}}'''
        return body, outputs

    if kind == "lambda":
        role = _ref(nodes, edges, {"iam_role"}, node["id"])
        role_ref = _tf_ref(role, "arn") if role else "null"
        body = f'''data "archive_file" "{key}" {{
  type        = "zip"
  output_path = "${{path.module}}/{key}.zip"
  source {{
    content  = <<-EOT
      def handler(event, context):
          return {{"ok": True, "service": "jetpack"}}
    EOT
    filename = "index.py"
  }}
}}

resource "aws_lambda_function" "{key}" {{
  function_name = "{tag_name}"
  role          = {role_ref}
  handler       = {_hcl_string(props.get("handler", "index.handler"))}
  runtime       = {_hcl_string(props.get("runtime", "python3.12"))}
  filename      = data.archive_file.{key}.output_path
  source_code_hash = data.archive_file.{key}.output_base64sha256
  timeout       = {int(props.get("timeout") or 30)}
  memory_size   = {int(props.get("memory_size") or 256)}
  tags          = {{ Name = "{tag_name}" }}
}}'''
        # archive_file needs hashicorp/archive - add a note; for simplicity use inline filename without archive provider
        body = f'''resource "aws_lambda_function" "{key}" {{
  function_name = "{tag_name}"
  role          = {role_ref}
  handler       = {_hcl_string(props.get("handler", "index.handler"))}
  runtime       = {_hcl_string(props.get("runtime", "python3.12"))}
  filename      = "${{path.module}}/placeholder-lambda.zip"
  timeout       = {int(props.get("timeout") or 30)}
  memory_size   = {int(props.get("memory_size") or 256)}
  tags          = {{ Name = "{tag_name}" }}
  lifecycle {{
    ignore_changes = [filename]
  }}
}}

# Package a zip named placeholder-lambda.zip beside this stack before apply,
# or replace this resource in the IDE with your deployment package.
'''
        return body, outputs

    return (
        f"# Unsupported or empty node type: {kind}\n"
        f"# id={node.get('id')} name={node.get('name')}\n",
        outputs,
    )


def merge_files(generated: dict[str, str], current: dict[str, str] | None, keep_manual: bool) -> dict[str, str]:
    if not keep_manual or not current:
        return dict(generated)
    merged = dict(current)
    for name, content in generated.items():
        if name not in merged or name in {"README.md"}:
            merged[name] = content
        elif name.endswith(".tf") and "// jetpack:manual" in (merged.get(name) or ""):
            continue
        else:
            merged[name] = content
    return merged
