# JetPack

JetPack is the infrastructure platform inside CloudSync. It designs, generates, and runs Terraform for the AWS account selected in the working scope.

## Open it

Sign in to the console, choose an account and region in the header, then open **Platforms → JetPack**.

## Design

1. Drag services from the left palette onto the canvas (VPC, Subnet, TGW, EC2, ASG, EKS, ECS, S3, EFS, FSx, RDS, IAM, and more).
2. Connect nodes with the orange output port and teal input port so Terraform references wire up.
3. Edit properties in the inspector.
4. Click **Save**. JetPack writes `versions.tf`, `providers.tf`, `variables.tf`, `main.tf`, and `outputs.tf`.

## Terraform IDE

Open the **Terraform IDE** tab to edit generated files. Choose:

- **Sync from canvas** — save regenerates code from the design.
- **Keep IDE code** — your manual edits stay when you save.

**Regenerate from canvas** replaces the files from the current graph.

## Build / modify / destroy

| Action | Who | Notes |
| --- | --- | --- |
| Validate | signed-in users | `terraform validate` when the CLI is installed |
| Plan | signed-in users | uses the selected account credentials |
| Apply | administrators | creates or updates live resources |
| Destroy | administrators | removes resources managed by the stack |

If Terraform is not installed on the host, JetPack still saves the code. Install the Terraform CLI in the console environment to plan and apply.

Stack files for each workspace live under the portal data directory: `data/jetpack/ws-<id>/`.
