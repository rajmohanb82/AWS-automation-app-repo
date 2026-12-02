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
    for name, content in (files or {}).items():
        safe = Path(name).name
        if not safe or safe.startswith("."):
            continue
        (path / safe).write_text(content or "", encoding="utf-8")
    return path


def _aws_env(boto_session, region: str) -> dict[str, str]:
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
    return env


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
    env = _aws_env(boto_session, region)
    commands = {
        "init": [binary, "init", "-upgrade", "-input=false", "-no-color"],
        "validate": [binary, "validate", "-no-color"],
        "plan": [binary, "plan", "-input=false", "-no-color", "-out=jetpack.tfplan"],
        "apply": [binary, "apply", "-input=false", "-no-color", "-auto-approve"],
        "destroy": [binary, "destroy", "-input=false", "-no-color", "-auto-approve"],
    }

    steps = []
    if action != "init":
        steps.append(commands["init"])
    if action == "validate":
        steps.append(commands["validate"])
    elif action == "plan":
        steps.append(commands["plan"])
    elif action == "apply":
        steps.append(commands["apply"])
    elif action == "destroy":
        steps.append(commands["destroy"])
    else:
        steps.append(commands["init"])

    chunks = []
    status = "ok"
    for command in steps:
        chunks.append("$ " + " ".join(command))
        try:
            completed = subprocess.run(
                command,
                cwd=str(path),
                env=env,
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )
        except subprocess.TimeoutExpired:
            status = "failed"
            chunks.append("Timed out after 15 minutes.")
            break
        chunks.append((completed.stdout or "").rstrip())
        if completed.stderr:
            chunks.append((completed.stderr or "").rstrip())
        if completed.returncode != 0:
            status = "failed"
            chunks.append(f"Exit code {completed.returncode}")
            break

    output = "\n".join(part for part in chunks if part).strip()
    run_id = db.add_jetpack_run(workspace_id, action, status, output[-20000:], actor)
    db.update_jetpack_workspace(
        workspace_id,
        status=action if status == "ok" else f"{action}-failed",
        last_run_json=json.dumps({"action": action, "status": status, "run_id": run_id}),
    )
    return {"ok": status == "ok", "status": status, "run_id": run_id, "output": output}
