"""Write JetPack stacks to disk and run Terraform when the binary is available."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import db

ROOT = Path(os.environ.get("PORTAL_DB", db.DB_PATH)).resolve().parent / "jetpack"


def terraform_path() -> str | None:
    return shutil.which("terraform")


def workspace_dir(workspace_id: int) -> Path:
    path = ROOT / f"ws-{int(workspace_id)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_files(workspace_id: int, files: dict[str, str]) -> Path:
    path = workspace_dir(workspace_id)
    # Drop stale generated .tf files so renamed/removed canvas nodes do not linger.
    keep_names = {Path(name).name for name in (files or {}) if Path(name).name and not Path(name).name.startswith(".")}
    for existing in path.glob("*.tf"):
        if existing.name not in keep_names:
            try:
                existing.unlink()
            except OSError:
                pass
    for name, content in (files or {}).items():
        safe = Path(name).name
        if not safe or safe.startswith("."):
            continue
        (path / safe).write_text(content or "", encoding="utf-8")
    return path


def _aws_env(boto_session, region: str, work_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    credentials = boto_session.get_credentials()
    if credentials is None:
        raise RuntimeError("No AWS credentials are available for the selected account.")
    frozen = credentials.get_frozen_credentials()
    env["AWS_ACCESS_KEY_ID"] = frozen.access_key
    env["AWS_SECRET_ACCESS_KEY"] = frozen.secret_key
    if frozen.token:
        env["AWS_SESSION_TOKEN"] = frozen.token
    else:
        env.pop("AWS_SESSION_TOKEN", None)
    env["AWS_DEFAULT_REGION"] = region
    env["AWS_REGION"] = region
    env["TF_IN_AUTOMATION"] = "1"
    env["TF_INPUT"] = "0"
    # Keep provider plugins on the persistent disk next to the stack.
    plugin_cache = work_dir / ".terraform-plugin-cache"
    plugin_cache.mkdir(parents=True, exist_ok=True)
    env["TF_PLUGIN_CACHE_DIR"] = str(plugin_cache)
    env["TF_DATA_DIR"] = str(work_dir / ".terraform")
    return env


def _run_step(command: list[str], *, cwd: Path, env: dict[str, str]) -> tuple[int, str]:
    chunks = ["$ " + " ".join(command)]
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
    except subprocess.TimeoutExpired:
        chunks.append("Timed out after 15 minutes.")
        return 1, "\n".join(chunks)
    if completed.stdout:
        chunks.append(completed.stdout.rstrip())
    if completed.stderr:
        chunks.append(completed.stderr.rstrip())
    if completed.returncode != 0:
        chunks.append(f"Exit code {completed.returncode}")
    return completed.returncode, "\n".join(part for part in chunks if part)


def run_action(workspace_id: int, action: str, files: dict[str, str], boto_session, region: str, actor: str) -> dict:
    binary = terraform_path()
    if not binary:
        message = (
            "Terraform is not installed in this environment. "
            "The stack files are saved. Install the Terraform CLI on the console host to plan, apply, or destroy."
        )
        run_id = db.add_jetpack_run(workspace_id, action, "blocked", message, actor)
        return {"ok": False, "status": "blocked", "run_id": run_id, "output": message}

    if action not in {"init", "validate", "plan", "apply", "destroy"}:
        raise ValueError("Unsupported JetPack action.")

    path = write_files(workspace_id, files)
    env = _aws_env(boto_session, region, path)

    # Always initialize providers/modules before validate/plan/apply/destroy.
    init_cmd = [binary, "init", "-input=false", "-no-color", "-upgrade"]
    validate_cmd = [binary, "validate", "-no-color"]
    plan_cmd = [
        binary, "plan",
        "-input=false",
        "-no-color",
        f"-var=aws_region={region}",
        "-out=jetpack.tfplan",
    ]
    apply_cmd = [binary, "apply", "-input=false", "-no-color", "-auto-approve", f"-var=aws_region={region}"]
    # Prefer the saved plan when present so apply matches the last successful plan.
    plan_file = path / "jetpack.tfplan"
    if action == "apply" and plan_file.exists():
        apply_cmd = [binary, "apply", "-input=false", "-no-color", "-auto-approve", "jetpack.tfplan"]
    destroy_cmd = [
        binary, "destroy",
        "-input=false",
        "-no-color",
        "-auto-approve",
        f"-var=aws_region={region}",
    ]

    steps: list[list[str]] = []
    if action != "init":
        steps.append(init_cmd)
    if action == "init":
        steps.append(init_cmd)
    elif action == "validate":
        steps.append(validate_cmd)
    elif action == "plan":
        steps.append(plan_cmd)
    elif action == "apply":
        steps.append(apply_cmd)
    elif action == "destroy":
        steps.append(destroy_cmd)

    chunks: list[str] = [
        f"Working directory: {path}",
        f"Terraform binary: {binary}",
        f"Action: {action} (init runs automatically before plan/validate/apply/destroy)",
    ]
    status = "ok"
    for command in steps:
        code, output = _run_step(command, cwd=path, env=env)
        chunks.append(output)
        if code != 0:
            status = "failed"
            if command[:2] == [binary, "init"]:
                chunks.append(
                    "terraform init failed — providers were not installed, so plan/validate cannot continue. "
                    "Check network access to registry.terraform.io and AWS credentials for the selected account."
                )
            break

    output = "\n\n".join(part for part in chunks if part).strip()
    run_id = db.add_jetpack_run(workspace_id, action, status, output[-20000:], actor)
    db.update_jetpack_workspace(
        workspace_id,
        status=action if status == "ok" else f"{action}-failed",
        last_run_json=json.dumps({"action": action, "status": status, "run_id": run_id}),
    )
    return {"ok": status == "ok", "status": status, "run_id": run_id, "output": output}
