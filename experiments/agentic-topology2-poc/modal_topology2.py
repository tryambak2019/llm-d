"""Inference-only Modal endpoint for the integrated Topology-2 GPU gate."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import modal


ROOT = Path(__file__).parent
CONFIG_PATH = ROOT / "topology2-gpu-config.json"
CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
APP_NAME = os.environ.get("TOPOLOGY2_GPU_APP_NAME", CONFIG["app"])
IMAGE = os.environ.get("TOPOLOGY2_GPU_RUNTIME_IMAGE", CONFIG["runtime_image"])
if "@sha256:" not in IMAGE:
    raise ValueError("TOPOLOGY2_GPU_RUNTIME_IMAGE must be immutable")

MODEL_MOUNT = Path("/models")
MODEL_DIR = MODEL_MOUNT / "qwen3-1.7b"
runtime_image = modal.Image.from_registry(IMAGE)
model_volume = modal.Volume.from_name(
    CONFIG["model_volume"], create_if_missing=False, version=2
)
app = modal.App(APP_NAME)
resources = CONFIG["resources"]


def _stream(name: str, pipe: Any) -> None:
    for line in iter(pipe.readline, ""):
        print(
            json.dumps(
                {
                    "event": "topology2_gpu_process_output",
                    "process": name,
                    "line": line.rstrip()[:4096],
                },
                sort_keys=True,
            ),
            flush=True,
        )


def _ready(process: subprocess.Popen[str]) -> bool:
    if process.poll() is not None:
        raise RuntimeError("vLLM exited before readiness")
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/v1/models", timeout=3) as response:
            return response.status == 200
    except OSError:
        return False


@app.function(
    image=runtime_image,
    gpu=f"{resources['gpu']}:{resources['gpu_count']}",
    cpu=(resources["cpu_request_cores"], resources["cpu_limit_cores"]),
    memory=(resources["memory_mib"], resources["memory_mib"]),
    volumes={MODEL_MOUNT: model_volume.with_mount_options(read_only=True)},
    timeout=resources["function_timeout_seconds"],
    startup_timeout=resources["startup_timeout_seconds"],
    max_containers=resources["max_containers"],
    min_containers=resources["min_containers"],
    buffer_containers=resources["buffer_containers"],
    scaledown_window=resources["scaledown_window_seconds"],
)
@modal.concurrent(max_inputs=8)
@modal.web_server(
    8000,
    startup_timeout=resources["startup_timeout_seconds"],
    requires_proxy_auth=CONFIG["security"]["proxy_auth_required"],
)
def serve_topology2_inference() -> None:
    """Serve only vLLM; routing and lifecycle stay in the qualified cluster."""
    marker = MODEL_DIR / ".llmd-agentic-topology1.json"
    if not marker.exists():
        raise RuntimeError("pinned model volume is not staged")
    os.environ["VLLM_ENABLE_RESPONSES_API_STORE"] = "1"
    command = [
        "vllm",
        "serve",
        str(MODEL_DIR),
        "--served-model-name",
        CONFIG["model"],
        "--host",
        "0.0.0.0",
        "--port",
        "8000",
        "--tensor-parallel-size",
        "1",
        "--enable-auto-tool-choice",
        "--tool-call-parser=hermes",
        "--reasoning-parser=qwen3",
        "--shutdown-timeout=30",
        "--disable-access-log-for-endpoints=/health,/metrics,/v1/models",
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None and process.stderr is not None
    threads = [
        threading.Thread(target=_stream, args=("vllm-stdout", process.stdout), daemon=True),
        threading.Thread(target=_stream, args=("vllm-stderr", process.stderr), daemon=True),
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + resources["startup_timeout_seconds"]
    while time.monotonic() < deadline and not _ready(process):
        time.sleep(2)
    if not _ready(process):
        process.terminate()
        raise TimeoutError("vLLM readiness timed out")
    print(
        json.dumps(
            {
                "event": "topology2_gpu_inference_ready",
                "model": CONFIG["model"],
                "model_revision": CONFIG["model_revision"],
                "runtime_image": IMAGE,
                "gpu": resources["gpu"],
                "control_plane_embedded": False,
                "credentials_recorded": False,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    try:
        process.wait()
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
