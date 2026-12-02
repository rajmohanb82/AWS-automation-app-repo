"""Discover related AWS resources and build a JetPack canvas graph with wired links."""

from __future__ import annotations

import re
from botocore.exceptions import ClientError

from jetpack_inventory import _tag_name


def _slug(value: str, fallback: str = "res") -> str:
    text = re.sub(r"[^a-zA-Z0-9_]+", "_", (value or "").strip().lower()).strip("_")
    return (text or fallback)[:36]


def _safe(label, fn, notes):
    try:
        return fn()
    except ClientError as exc:
        err = exc.response.get("Error", {})
        notes.append(f"{label}: {err.get('Code') or 'Error'} — {err.get('Message') or str(exc)}")
        return None
    except Exception as exc:  # noqa: BLE001
        notes.append(f"{label}: {exc}")
        return None


def _node(type_name, resource_id, name, x, y, props=None, **extra):
    return {
        "id": f"ex_{type_name}_{_slug(resource_id)}",
        "type": type_name,
        "name": name or resource_id,
        "x": x,
        "y": y,
        "mode": "existing",
        "resource_id": resource_id,
        "props": {
            "name": name or resource_id,
            "resource_id": resource_id,
            **(props or {}),
        },
        **extra,
    }


def _edge(src, dst, kind="uses"):
    return {"id": f"e_{src['id']}_{dst['id']}", "from": src["id"], "to": dst["id"], "kind": kind}


def discover(session, region: str, root_type: str, resource_id: str) -> dict:
    """Return canvas nodes/edges for a root resource and its related services."""
    notes = []
    root_type = (root_type or "").strip()
    resource_id = (resource_id or "").strip()
    if not root_type or not resource_id:
        return {"nodes": [], "edges": [], "notes": ["Choose a resource to map."], "root_type": root_type}

    if root_type == "vpc":
        return _discover_vpc(session, region, resource_id, notes)
    if root_type == "subnet":
        return _discover_from_subnet(session, region, resource_id, notes)
    if root_type in {"ec2", "rds", "eks", "ecs", "efs", "asg", "alb", "security_group", "igw", "nat", "tgw", "s3", "iam_role"}:
        return _discover_single_hub(session, region, root_type, resource_id, notes)
    return {
        "nodes": [
            _node(root_type, resource_id, resource_id, 80, 80),
        ],
        "edges": [],
        "notes": notes or [f"Mapped {root_type} without related expansion."],
        "root_type": root_type,
        "resource_id": resource_id,
    }


def _discover_from_subnet(session, region, subnet_id, notes):
    client = session.client("ec2", region_name=region)
    detail = _safe("Subnet", lambda: client.describe_subnets(SubnetIds=[subnet_id]).get("Subnets", []), notes) or []
    if not detail:
        return {"nodes": [], "edges": [], "notes": notes or ["Subnet not found."], "root_type": "subnet"}
    vpc_id = detail[0].get("VpcId")
    if not vpc_id:
        return {"nodes": [], "edges": [], "notes": notes + ["Subnet has no VPC."], "root_type": "subnet"}
    return _discover_vpc(session, region, vpc_id, notes)


def _discover_single_hub(session, region, root_type, resource_id, notes):
    """Place the selected resource and pull a sensible neighborhood when possible."""
    nodes = []
    edges = []
    if root_type == "ec2":
        client = session.client("ec2", region_name=region)
        reservations = _safe(
            "EC2",
            lambda: client.describe_instances(InstanceIds=[resource_id]).get("Reservations", []),
            notes,
        ) or []
        instances = [item for reservation in reservations for item in reservation.get("Instances", [])]
        if not instances:
            return {"nodes": [], "edges": [], "notes": notes or ["Instance not found."], "root_type": root_type}
        item = instances[0]
        vpc_id = item.get("VpcId")
        if vpc_id:
            graph = _discover_vpc(session, region, vpc_id, notes)
            # Highlight/select by ensuring the instance node exists and is linked.
            ec2_node = _node(
                "ec2",
                resource_id,
                _tag_name(item.get("Tags")) or resource_id,
                760,
                120,
                {
                    "instance_type": item.get("InstanceType") or "",
                    "subnet_id": item.get("SubnetId") or "",
                },
            )
            if not any(node["resource_id"] == resource_id for node in graph["nodes"]):
                graph["nodes"].append(ec2_node)
                subnet = next((n for n in graph["nodes"] if n["type"] == "subnet" and n["resource_id"] == item.get("SubnetId")), None)
                if subnet:
                    graph["edges"].append(_edge(subnet, ec2_node))
                for sg in item.get("SecurityGroups") or []:
                    sg_node = next((n for n in graph["nodes"] if n["resource_id"] == sg.get("GroupId")), None)
                    if sg_node:
                        graph["edges"].append(_edge(sg_node, ec2_node))
            graph["primary_id"] = next(
                (n["id"] for n in graph["nodes"] if n.get("resource_id") == resource_id),
                graph.get("primary_id"),
            )
            return graph
        nodes.append(
            _node("ec2", resource_id, _tag_name(item.get("Tags")) or resource_id, 120, 120, {
                "instance_type": item.get("InstanceType") or "",
            })
        )
        return {"nodes": nodes, "edges": edges, "notes": notes, "root_type": root_type, "resource_id": resource_id, "primary_id": nodes[0]["id"]}

    # Default: map the resource alone; inventory still lists siblings for the wizard.
    node = _node(root_type, resource_id, resource_id, 120, 120)
    return {
        "nodes": [node],
        "edges": [],
        "notes": notes,
        "root_type": root_type,
        "resource_id": resource_id,
        "primary_id": node["id"],
    }


def _discover_vpc(session, region: str, vpc_id: str, notes: list) -> dict:
    client = session.client("ec2", region_name=region)
    nodes = []
    edges = []

    vpcs = _safe("VPC", lambda: client.describe_vpcs(VpcIds=[vpc_id]).get("Vpcs", []), notes) or []
    if not vpcs:
        return {"nodes": [], "edges": [], "notes": notes or ["VPC not found."], "root_type": "vpc", "resource_id": vpc_id}
    vpc = vpcs[0]
    vpc_node = _node(
        "vpc",
        vpc_id,
        _tag_name(vpc.get("Tags")) or vpc_id,
        60,
        220,
        {
            "cidr_block": vpc.get("CidrBlock") or "",
            "enable_dns_hostnames": True,
            "enable_dns_support": True,
        },
    )
    nodes.append(vpc_node)

    # Route tables help classify public vs private subnets.
    route_tables = _safe(
        "Route tables",
        lambda: client.describe_route_tables(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}]).get("RouteTables", []),
        notes,
    ) or []
    public_subnet_ids = set()
    for table in route_tables:
        routes = table.get("Routes") or []
        has_igw = any(str(route.get("GatewayId") or "").startswith("igw-") for route in routes)
        if not has_igw:
            continue
        for assoc in table.get("Associations") or []:
            if assoc.get("SubnetId"):
                public_subnet_ids.add(assoc["SubnetId"])

    subnets = _safe(
        "Subnets",
        lambda: client.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}]).get("Subnets", []),
        notes,
    ) or []
    public_nodes = []
    private_nodes = []
    for index, subnet in enumerate(sorted(subnets, key=lambda item: item.get("AvailabilityZone") or item["SubnetId"])):
        sid = subnet["SubnetId"]
        is_public = sid in public_subnet_ids or bool(subnet.get("MapPublicIpOnLaunch"))
        column = 320
        row = 40 + len(public_nodes if is_public else private_nodes) * 110
        if not is_public:
            column = 320
            row = 40 + (len(public_subnet_ids) + len(private_nodes)) * 110
        node = _node(
            "subnet",
            sid,
            _tag_name(subnet.get("Tags")) or sid,
            column,
            40 + index * 100,
            {
                "cidr_block": subnet.get("CidrBlock") or "",
                "availability_zone_suffix": (subnet.get("AvailabilityZone") or "a")[-1],
                "map_public_ip_on_launch": bool(subnet.get("MapPublicIpOnLaunch")),
                "tier": "public" if is_public else "private",
                "vpc_id": vpc_id,
            },
        )
        nodes.append(node)
        edges.append(_edge(vpc_node, node))
        (public_nodes if is_public else private_nodes).append(node)

    igws = _safe(
        "Internet gateways",
        lambda: client.describe_internet_gateways(Filters=[{"Name": "attachment.vpc-id", "Values": [vpc_id]}]).get("InternetGateways", []),
        notes,
    ) or []
    for index, igw in enumerate(igws):
        node = _node(
            "igw",
            igw["InternetGatewayId"],
            _tag_name(igw.get("Tags")) or igw["InternetGatewayId"],
            60,
            40 + index * 100,
        )
        nodes.append(node)
        edges.append(_edge(vpc_node, node))

    nats = _safe(
        "NAT gateways",
        lambda: client.describe_nat_gateways(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}, {"Name": "state", "Values": ["available", "pending"]}]).get("NatGateways", []),
        notes,
    ) or []
    for index, nat in enumerate(nats):
        node = _node(
            "nat",
            nat["NatGatewayId"],
            _tag_name(nat.get("Tags")) or nat["NatGatewayId"],
            560,
            40 + index * 110,
            {"subnet_id": nat.get("SubnetId") or "", "vpc_id": vpc_id},
        )
        nodes.append(node)
        subnet = next((item for item in nodes if item["type"] == "subnet" and item["resource_id"] == nat.get("SubnetId")), None)
        if subnet:
            edges.append(_edge(subnet, node))
        else:
            edges.append(_edge(vpc_node, node))

    sgs = _safe(
        "Security groups",
        lambda: [
            item for item in client.describe_security_groups(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}]).get("SecurityGroups", [])
            if item.get("GroupName") != "default"
        ][:24],
        notes,
    ) or []
    for index, sg in enumerate(sgs):
        node = _node(
            "security_group",
            sg["GroupId"],
            sg.get("GroupName") or sg["GroupId"],
            60,
            420 + index * 90,
            {"description": (sg.get("Description") or "")[:80], "vpc_id": vpc_id},
        )
        nodes.append(node)
        edges.append(_edge(vpc_node, node))

    peerings = _safe(
        "VPC peering",
        lambda: client.describe_vpc_peering_connections(
            Filters=[
                {"Name": "status-code", "Values": ["active", "pending-acceptance", "provisioning"]},
                {"Name": "requester-vpc-info.vpc-id", "Values": [vpc_id]},
            ]
        ).get("VpcPeeringConnections", [])
        + client.describe_vpc_peering_connections(
            Filters=[
                {"Name": "status-code", "Values": ["active", "pending-acceptance", "provisioning"]},
                {"Name": "accepter-vpc-info.vpc-id", "Values": [vpc_id]},
            ]
        ).get("VpcPeeringConnections", []),
        notes,
    ) or []
    seen_peers = set()
    for index, peer in enumerate(peerings):
        pid = peer.get("VpcPeeringConnectionId")
        if not pid or pid in seen_peers:
            continue
        seen_peers.add(pid)
        remote = peer.get("AccepterVpcInfo") or peer.get("RequesterVpcInfo") or {}
        if (peer.get("RequesterVpcInfo") or {}).get("VpcId") == vpc_id:
            remote = peer.get("AccepterVpcInfo") or {}
        node = _node(
            "vpc_peering",
            pid,
            _tag_name(peer.get("Tags")) or pid,
            560,
            420 + index * 90,
            {
                "peer_vpc_id": remote.get("VpcId") or "",
                "peer_cidr": ((remote.get("CidrBlock") or "") if isinstance(remote, dict) else ""),
                "status": ((peer.get("Status") or {}).get("Code") if isinstance(peer.get("Status"), dict) else "") or "",
            },
        )
        nodes.append(node)
        edges.append(_edge(vpc_node, node))

    tgw_attachments = _safe(
        "TGW attachments",
        lambda: client.describe_transit_gateway_vpc_attachments(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}]).get("TransitGatewayVpcAttachments", []),
        notes,
    ) or []
    for index, attachment in enumerate(tgw_attachments):
        tgw_id = attachment.get("TransitGatewayId")
        if tgw_id and not any(node["resource_id"] == tgw_id for node in nodes):
            tgw_node = _node("tgw", tgw_id, tgw_id, 760, 40 + index * 100)
            nodes.append(tgw_node)
            edges.append(_edge(tgw_node, vpc_node))
        attach_node = _node(
            "tgw_attachment",
            attachment["TransitGatewayAttachmentId"],
            attachment["TransitGatewayAttachmentId"],
            760,
            200 + index * 100,
            {"vpc_id": vpc_id, "tgw_id": tgw_id or ""},
        )
        nodes.append(attach_node)
        edges.append(_edge(vpc_node, attach_node))

    flow_logs = _safe(
        "VPC Flow Logs",
        lambda: client.describe_flow_logs(Filters=[{"Name": "resource-id", "Values": [vpc_id]}]).get("FlowLogs", []),
        notes,
    ) or []
    for index, flow in enumerate(flow_logs):
        dest = flow.get("LogDestination") or flow.get("LogGroupName") or flow.get("FlowLogId")
        flow_node = _node(
            "flow_logs",
            flow["FlowLogId"],
            flow.get("LogGroupName") or flow["FlowLogId"],
            760,
            420 + index * 90,
            {
                "traffic_type": flow.get("TrafficType") or "ALL",
                "destination": dest or "",
                "vpc_id": vpc_id,
            },
        )
        nodes.append(flow_node)
        edges.append(_edge(vpc_node, flow_node))
        if flow.get("LogGroupName"):
            cw = _node(
                "cloudwatch",
                flow["LogGroupName"],
                flow["LogGroupName"],
                960,
                420 + index * 90,
                {"name": flow["LogGroupName"], "retention_in_days": 30},
            )
            if not any(item["resource_id"] == cw["resource_id"] for item in nodes):
                nodes.append(cw)
                edges.append(_edge(flow_node, cw))

    # Related compute/data plane in this VPC (capped for readability).
    instances = _safe(
        "EC2 in VPC",
        lambda: [
            item
            for reservation in client.describe_instances(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}]).get("Reservations", [])
            for item in reservation.get("Instances", [])
            if (item.get("State") or {}).get("Name") != "terminated"
        ][:12],
        notes,
    ) or []
    for index, item in enumerate(instances):
        node = _node(
            "ec2",
            item["InstanceId"],
            _tag_name(item.get("Tags")) or item["InstanceId"],
            960,
            40 + index * 90,
            {"instance_type": item.get("InstanceType") or "", "subnet_id": item.get("SubnetId") or ""},
        )
        nodes.append(node)
        subnet = next((s for s in nodes if s["type"] == "subnet" and s["resource_id"] == item.get("SubnetId")), None)
        if subnet:
            edges.append(_edge(subnet, node))
        for sg in item.get("SecurityGroups") or []:
            sg_node = next((s for s in nodes if s["resource_id"] == sg.get("GroupId")), None)
            if sg_node:
                edges.append(_edge(sg_node, node))

    return {
        "nodes": nodes,
        "edges": edges,
        "notes": notes,
        "root_type": "vpc",
        "resource_id": vpc_id,
        "primary_id": vpc_node["id"],
        "summary": {
            "subnets": len(subnets),
            "public_subnets": len(public_nodes),
            "private_subnets": len(private_nodes),
            "igw": len(igws),
            "nat": len(nats),
            "security_groups": len(sgs),
            "peering": len(seen_peers),
            "flow_logs": len(flow_logs),
            "ec2": len(instances),
        },
    }
