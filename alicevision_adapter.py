"""Optional AliceVision photogrammetry runner through the official Meshroom batch CLI."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORKER = ROOT / "alicevision_worker.py"
PROCESSES: dict[str, subprocess.Popen] = {}


def _meshroom_executable() -> str | None:
    configured = os.environ.get("PHOTO2GAME_MESHROOM_BATCH", "").strip()
    if configured:
        resolved = shutil.which(configured) or configured
        return resolved if Path(resolved).is_file() else None
    for name in ("meshroom_batch", "meshroom_batch.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


def status() -> dict:
    executable = _meshroom_executable()
    available = bool(executable and WORKER.is_file())
    detail = "Meshroom/AliceVision não encontrado. Instale o pacote oficial Meshroom e configure PHOTO2GAME_MESHROOM_BATCH."
    version = None
    if executable:
        try:
            check = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=15, check=False)
            text = (check.stdout or check.stderr).strip()
            version = text.splitlines()[0][:240] if text else None
            if check.returncode == 0:
                detail = "Meshroom batch disponível; pipeline AliceVision pronto para execução."
            else:
                help_check = subprocess.run([executable, "--help"], capture_output=True, text=True, timeout=15, check=False)
                available = help_check.returncode == 0 or "meshroom_batch" in (help_check.stdout + help_check.stderr).lower()
                detail = "Executável Meshroom detectado." if available else (help_check.stderr or help_check.stdout or detail)[-1000:]
        except (OSError, subprocess.TimeoutExpired) as exc:
            available = False
            detail = str(exc)
    return {
        "engine": "Meshroom / AliceVision",
        "available": available,
        "required": False,
        "enabled": True,
        "executable": executable,
        "version": version,
        "license": "Meshroom: MPL-2.0; AliceVision: MPL-2.0 (verify bundled third-party components)",
        "worker_present": WORKER.is_file(),
        "detail": detail,
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def start_job(project_folder: str | Path, image_paths: list[Path]) -> dict:
    current = status()
    if not current["available"]:
        raise RuntimeError(current["detail"])
    if len(image_paths) < 2 or len(image_paths) > 100:
        raise ValueError("Envie de 2 a 100 fotografias do mesmo ambiente.")
    for active_id, process in list(PROCESSES.items()):
        if process.poll() is None:
            raise RuntimeError("Já existe uma tarefa AliceVision em execução. Aguarde sua conclusão.")
        PROCESSES.pop(active_id, None)

    folder = Path(project_folder).resolve()
    for image in image_paths:
        resolved = Path(image).resolve()
        if folder not in resolved.parents or not resolved.is_file():
            raise ValueError("Uma fotografia está fora da pasta do projeto.")
    job_id = uuid.uuid4().hex[:12]
    job_dir = folder / "alicevision" / job_id
    input_dir = job_dir / "input"
    output_dir = job_dir / "output"
    input_dir.mkdir(parents=True, exist_ok=False)
    output_dir.mkdir()
    for index, source in enumerate(image_paths, start=1):
        shutil.copy2(source, input_dir / f"view_{index:03d}{Path(source).suffix.lower() or '.jpg'}")

    status_path = output_dir / "status.json"
    _write_json(status_path, {
        "job_id": job_id, "status": "queued", "stage": "queued", "progress": 0,
        "message": "Fotografias recebidas; tarefa enfileirada.",
        "image_count": len(image_paths),
    })
    command = [
        sys.executable, str(WORKER), "--input-dir", str(input_dir),
        "--output-dir", str(output_dir), "--meshroom-batch", current["executable"],
    ]
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    log_path = job_dir / "meshroom.log"
    log = log_path.open("w", encoding="utf-8")
    try:
        process = subprocess.Popen(command, cwd=str(ROOT), env=env, stdout=log,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    except Exception:
        log.close()
        raise
    log.close()
    PROCESSES[job_id] = process
    try:
        current_status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current_status = {}
    current_status.setdefault("status", "running")
    current_status.setdefault("stage", "photogrammetry")
    current_status.setdefault("progress", 2)
    current_status.setdefault("message", "Worker AliceVision iniciado.")
    current_status.update(pid=process.pid, log_file=str(log_path))
    _write_json(status_path, current_status)
    return {"job_id": job_id, "status": "running", "image_count": len(image_paths)}


def get_job(project_folder: str | Path, job_id: str) -> dict:
    if not isinstance(job_id, str) or len(job_id) != 12 or any(c not in "0123456789abcdef" for c in job_id):
        raise ValueError("Identificador de tarefa inválido.")
    folder = Path(project_folder).resolve()
    job_dir = (folder / "alicevision" / job_id).resolve()
    if folder not in job_dir.parents:
        raise ValueError("Caminho da tarefa inválido.")
    status_path = job_dir / "output" / "status.json"
    if not status_path.is_file():
        raise FileNotFoundError("Tarefa AliceVision não encontrada.")
    data = json.loads(status_path.read_text(encoding="utf-8"))
    process = PROCESSES.get(job_id)
    if process is not None:
        code = process.poll()
        if code is not None and data.get("status") not in {"completed", "failed"}:
            data.update(status="failed", stage="failed",
                        message=f"Meshroom encerrou sem finalizar o worker (código {code}).")
            _write_json(status_path, data)
    if data.get("status") == "completed":
        prefix = f"/projects/{folder.name}/{job_dir.relative_to(folder).as_posix()}/output/"
        data["artifact_url"] = prefix + data["artifact_file"]
        data["metadata_url"] = prefix + data["metadata_file"]
        project_file = job_dir / "output" / "photogrammetry.mg"
        log_file = job_dir / "meshroom.log"
        if project_file.is_file():
            data["meshroom_project_url"] = prefix + project_file.name
        if log_file.is_file():
            data["meshroom_log_url"] = f"/projects/{folder.name}/{job_dir.relative_to(folder).as_posix()}/meshroom.log"
        workspace_file = job_dir / "meshroom_workspace.zip"
        if workspace_file.is_file():
            data["meshroom_workspace_url"] = f"/projects/{folder.name}/{job_dir.relative_to(folder).as_posix()}/meshroom_workspace.zip"
    return data
