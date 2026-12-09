"""Process and job management for the optional MapAnything engine."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORKER = ROOT / "mapanything_worker.py"
DEFAULT_MODEL = "facebook/map-anything-apache"
PROCESSES: dict[str, subprocess.Popen] = {}


def _python_executable() -> str:
    configured = os.environ.get("PHOTO2GAME_MAPANYTHING_PYTHON", "").strip()
    if not configured:
        return sys.executable
    resolved = shutil.which(configured) or configured
    if not Path(resolved).is_file():
        raise RuntimeError("PHOTO2GAME_MAPANYTHING_PYTHON aponta para um Python inexistente.")
    return resolved


def status() -> dict:
    executable = None
    available = False
    detail = "MapAnything não instalado neste ambiente."
    torch = None
    try:
        executable = _python_executable()
        check = subprocess.run(
            [executable, "-c",
             "import json, mapanything, torch; print(json.dumps({'torch':torch.__version__,'cuda':bool(torch.cuda.is_available()),'mapanything':getattr(mapanything,'__version__','installed')}))"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if check.returncode == 0:
            import json as _json
            info = _json.loads(check.stdout.strip().splitlines()[-1])
            available = True
            torch = info
            detail = "MapAnything e PyTorch detectados no ambiente isolado."
        else:
            detail = (check.stderr or check.stdout or "Importação do MapAnything falhou.")[-1200:]
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as exc:
        detail = str(exc)
    return {
        "engine": "MapAnything",
        "available": available,
        "required": False,
        "python": executable,
        "model_id": os.environ.get("PHOTO2GAME_MAPANYTHING_MODEL", DEFAULT_MODEL),
        "license": "Apache-2.0",
        "torch": torch,
        "detail": detail,
        "isolated_environment": executable != sys.executable if executable else True,
        "worker_present": WORKER.is_file(),
        "enabled": True,
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def start_job(project_id: str, project_folder: str | Path, image_paths: list[Path]) -> dict:
    current = status()
    if not current["available"]:
        raise RuntimeError(
            "MapAnything não está instalado. Configure PHOTO2GAME_MAPANYTHING_PYTHON "
            "com o executável do ambiente dedicado e instale o pacote oficial."
        )
    if not WORKER.is_file():
        raise RuntimeError("O worker mapanything_worker.py não foi encontrado.")
    if len(image_paths) < 2 or len(image_paths) > 30:
        raise ValueError("Envie de 2 a 30 fotografias.")
    for active_id, active_process in list(PROCESSES.items()):
        if active_process.poll() is None:
            raise RuntimeError("Já existe uma tarefa MapAnything em execução. Aguarde sua conclusão.")
        PROCESSES.pop(active_id, None)
    folder = Path(project_folder).resolve()
    for image in image_paths:
        resolved = Path(image).resolve()
        if folder not in resolved.parents or not resolved.is_file():
            raise ValueError("Uma imagem da tarefa está fora da pasta do projeto.")
    job_id = uuid.uuid4().hex[:12]
    job_dir = folder / "mapanything" / job_id
    job_dir.mkdir(parents=True, exist_ok=False)
    input_dir = job_dir / "input"
    input_dir.mkdir()
    for index, source in enumerate(image_paths, start=1):
        suffix = Path(source).suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
            suffix = ".jpg"
        shutil.copy2(source, input_dir / f"view_{index:03d}{suffix}")
    output_dir = job_dir / "output"
    output_dir.mkdir()
    status_path = output_dir / "status.json"
    _write_json(status_path, {
        "job_id": job_id, "status": "queued", "stage": "queued", "progress": 0,
        "message": "Tarefa enfileirada.", "image_count": len(image_paths),
    })
    python = current["python"] or sys.executable
    model_id = current["model_id"]
    command = [
        python, str(WORKER), "--input-dir", str(job_dir / "input"),
        "--output-dir", str(output_dir), "--model-id", model_id, "--stride", "2",
    ]
    env = os.environ.copy()
    env.setdefault("TOKENIZERS_PARALLELISM", "false")
    log_path = job_dir / "worker.log"
    log = log_path.open("w", encoding="utf-8")
    try:
        process = subprocess.Popen(
            command, cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    except Exception:
        log.close()
        raise
    log.close()
    PROCESSES[job_id] = process
    # Do not overwrite progress written by the worker if it started immediately.
    try:
        current_status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current_status = {}
    if current_status.get("status") in {"queued", "running"}:
        current_status.update(pid=process.pid, log_file=str(log_path))
        _write_json(status_path, current_status)
    return {"job_id": job_id, "status": "running", "image_count": len(image_paths)}


def get_job(project_folder: str | Path, job_id: str) -> dict:
    if not isinstance(job_id, str) or len(job_id) != 12 or any(c not in "0123456789abcdef" for c in job_id):
        raise ValueError("Identificador de tarefa inválido.")
    folder = Path(project_folder).resolve()
    job_dir = (folder / "mapanything" / job_id).resolve()
    if folder not in job_dir.parents:
        raise ValueError("Caminho da tarefa inválido.")
    status_path = job_dir / "output" / "status.json"
    if not status_path.is_file():
        raise FileNotFoundError("Tarefa MapAnything não encontrada.")
    data = json.loads(status_path.read_text(encoding="utf-8"))
    process = PROCESSES.get(job_id)
    if process is not None:
        code = process.poll()
        if code is not None and data.get("status") not in {"completed", "failed"}:
            data.update(status="failed", stage="failed",
                        message=f"Worker encerrou inesperadamente (código {code}).")
            _write_json(status_path, data)
    if data.get("status") == "completed":
        data["artifact_url"] = f"/projects/{job_dir.relative_to(folder).as_posix()}/output/{data['artifact_file']}"
        data["metadata_url"] = f"/projects/{job_dir.relative_to(folder).as_posix()}/output/{data['metadata_file']}"
    return data
