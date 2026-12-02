# JetPack

JetPack designs, discovers, and generates Terraform for the AWS account selected in CloudSync.

## Open it

Sign in, choose an account and region, then open **Platforms → JetPack**.

## Create or use existing

Drag any service onto the canvas. The wizard opens with two modes:

- **Create new** — guided properties and secure defaults (VPC builds multi-AZ subnets, IGW, NAT, flow logs, baseline SG).
- **Use existing** — pick a live resource from a dropdown (fed by inventory using the console AWS credentials). JetPack discovers related infrastructure and **auto-populates a wired diagram**.

For an existing **VPC**, the canvas is filled with:

- VPC
- Public and private subnets (classified from route tables)
- Internet Gateway
- NAT Gateways (linked to their public subnets)
- Security groups
- VPC peering
- Transit Gateway attachments
- VPC Flow Logs and CloudWatch log groups
- Related EC2 instances linked to their subnets and security groups

The same pattern applies when you open other services from inventory or the wizard: JetPack maps the neighborhood it can see and wires the links.

## Drift-safe Terraform

- **Existing** nodes generate data sources / locals that reference live IDs.
- **New** nodes generate create resources.
- Save writes `versions.tf`, `providers.tf`, `variables.tf`, `main.tf`, and `outputs.tf`.

## Inventory

**Refresh inventory** reads the selected account through the existing profile or IAM Identity Center session. Use a row under **Existing in account** to map that resource and its related graph onto the canvas.

## Apply

Validate / Plan / Apply / Destroy use the selected account. Apply and Destroy are administrators only. Existing referenced resources are not destroyed by Destroy of a JetPack stack.
