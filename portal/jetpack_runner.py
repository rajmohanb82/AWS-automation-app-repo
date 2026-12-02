"""Write JetPack stacks to disk and run Terraform when the binary is available."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import db

ROOT = Path(os.environ.get("PORTAL_DB", db.DB_PATH)).resolve().parent / "jetpack"
PLUGIN_CACHE = Path(os.environ.get("TF_PLUGIN_CACHE_DIR", "/opt/tf-plugin-cache"))


def terraform_path() -> str | None:
    return shutil.which("terraform")


def workspace_dir(workspace_id: int) -> Path:
    path = ROOT / f"ws-{int(workspace_id)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_files(workspace_id: int, files: dict[str, str]) -> Path:
    path = workspace_dir(workspace_id)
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
    PLUGIN_CACHE.mkdir(parents=True, exist_ok=True)
    env["TF_PLUGIN_CACHE_DIR"] = str(PLUGIN_CACHE)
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


def _build_steps(binary: str, action: str, path: Path, region: str) -> list[list[str]]:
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
    if action == "apply" and (path / "jetpack.tfplan").exists():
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
    return steps


def _execute(workspace_id: int, action: str, path: Path, env: dict[str, str], binary: str, region: str) -> tuple[str, str]:
    chunks: list[str] = [
        f"Working directory: {path}",
        f"Terraform binary: {binary}",
        f"Plugin cache: {env.get('TF_PLUGIN_CACHE_DIR')}",
        f"Action: {action} (terraform init runs automatically first)",
    ]
    status = "ok"
    for command in _build_steps(binary, action, path, region):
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
    return status, "\n\n".join(part for part in chunks if part).strip()


def run_action(workspace_id: int, action: str, files: dict[str, str], boto_session, region: str, actor: str) -> dict:
    """Synchronous Terraform run (kept for local/debug use)."""
    binary = terraform_path()
    if not binary:
        message = (
            "Terraform is not installed in this environment. "
            "The stack files are saved. Install the Terraform CLI on the console host to plan, apply, or destroy."
        )
        run_id = db.add_jetpack_run(workspace_id, action, "blocked", message, actor)
        return {"ok": False, "status": "blocked", "run_id": run_id, "output": message, "async": False}

    if action not in {"init", "validate", "plan", "apply", "destroy"}:
        raise ValueError("Unsupported JetPack action.")

    path = write_files(workspace_id, files)
    env = _aws_env(boto_session, region, path)
    status, output = _execute(workspace_id, action, path, env, binary, region)
    run_id = db.add_jetpack_run(workspace_id, action, status, output[-20000:], actor)
    db.update_jetpack_workspace(
        workspace_id,
        status=action if status == "ok" else f"{action}-failed",
        last_run_json=json.dumps({"action": action, "status": status, "run_id": run_id}),
    )
    return {"ok": status == "ok", "status": status, "run_id": run_id, "output": output, "async": False}


def start_action(workspace_id: int, action: str, files: dict[str, str], boto_session, region: str, actor: str) -> dict:
    """Queue Terraform in a background thread and return immediately (Render-safe)."""
    binary = terraform_path()
    if not binary:
        message = (
            "Terraform is not installed in this environment. "
            "The stack files are saved. Install the Terraform CLI on the console host to plan, apply, or destroy."
        )
        run_id = db.add_jetpack_run(workspace_id, action, "blocked", message, actor)
        return {"ok": False, "status": "blocked", "run_id": run_id, "output": message, "async": False}

    if action not in {"init", "validate", "plan", "apply", "destroy"}:
        raise ValueError("Unsupported JetPack action.")

    path = write_files(workspace_id, files)
    # Freeze credentials in the request thread before handing off to a worker.
    env = _aws_env(boto_session, region, path)
    run_id = db.add_jetpack_run(
        workspace_id,
        action,
        "running",
        (
            f"Queued {action}. terraform init runs automatically, then {action}.\n"
            f"Working directory: {path}\n"
            "This continues in the background so Render does not time out the browser request."
        ),
        actor,
    )
    db.update_jetpack_workspace(
        workspace_id,
        status=f"{action}-running",
        last_run_json=json.dumps({"action": action, "status": "running", "run_id": run_id}),
    )

    def worker():
        try:
            status, output = _execute(workspace_id, action, path, env, binary, region)
            db.update_jetpack_run(run_id, status=status, output_text=output[-20000:])
            db.update_jetpack_workspace(
                workspace_id,
                status=action if status == "ok" else f"{action}-failed",
                last_run_json=json.dumps({"action": action, "status": status, "run_id": run_id}),
            )
        except Exception as exc:  # noqa: BLE001 - surface any worker failure in the run log
            message = f"JetPack background {action} crashed: {exc}"
            db.update_jetpack_run(run_id, status="failed", output_text=message)
            db.update_jetpack_workspace(
                workspace_id,
                status=f"{action}-failed",
                last_run_json=json.dumps({"action": action, "status": "failed", "run_id": run_id}),
            )

    threading.Thread(target=worker, name=f"jetpack-{action}-{run_id}", daemon=True).start()
    return {
        "ok": True,
        "status": "running",
        "run_id": run_id,
        "async": True,
        "output": (
            f"{action} started in the background (run #{run_id}). "
            "Stay on Runs — output refreshes until init/plan finishes."
        ),
    }
