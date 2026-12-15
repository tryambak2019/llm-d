"""Inference-only Modal endpoint for the integrated Topology-2 GPU gate."""

from __future__ import annotations

import json
import math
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
runtime_image = modal.Image.from_registry(IMAGE).add_local_file(
    CONFIG_PATH, "/root/topology2-gpu-config.json"
)
model_volume = modal.Volume.from_name(
    CONFIG["model_volume"], create_if_missing=False, version=2
)
app = modal.App(APP_NAME)
resources = CONFIG["resources"]
VLLM_METRICS = {
    "vllm:num_requests_running",
    "vllm:num_requests_waiting",
    "vllm:gpu_cache_usage_perc",
    "vllm:prompt_tokens_total",
    "vllm:generation_tokens_total",
    "vllm:request_success_total",
    "vllm:num_preemptions_total",
    "vllm:time_to_first_token_seconds_count",
    "vllm:time_to_first_token_seconds_sum",
    "vllm:e2e_request_latency_seconds_count",
    "vllm:e2e_request_latency_seconds_sum",
    "vllm:time_per_output_token_seconds_count",
    "vllm:time_per_output_token_seconds_sum",
    "vllm:request_queue_time_seconds_count",
    "vllm:request_queue_time_seconds_sum",
}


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


def _metric_snapshot() -> dict[str, float]:
    with urllib.request.urlopen("http://127.0.0.1:8000/metrics", timeout=3) as response:
        text = response.read().decode("utf-8", errors="replace")
    values: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.rsplit(None, 1)
        if len(fields) != 2:
            continue
        name = fields[0].split("{", 1)[0]
        if name not in VLLM_METRICS:
            continue
        try:
            value = float(fields[1])
        except ValueError:
            continue
        if math.isfinite(value):
            values[name] = values.get(name, 0.0) + value
    return values


def _sample_metrics(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            print(
                json.dumps(
                    {
                        "event": "topology2_gpu_vllm_metrics",
                        "monotonic_seconds": round(time.monotonic(), 3),
                        "metrics": _metric_snapshot(),
                        "credentials_recorded": False,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )
        except (OSError, TimeoutError, UnicodeError):
            print(
                json.dumps(
                    {
                        "event": "topology2_gpu_vllm_metrics_error",
                        "error_type": "metrics_unavailable",
                        "credentials_recorded": False,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )
        stop.wait(5)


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
        "--enforce-eager",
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
    metrics_stop = threading.Event()
    metrics_thread = threading.Thread(
        target=_sample_metrics, args=(metrics_stop,), daemon=True
    )
    metrics_thread.start()
    try:
        process.wait()
    finally:
        metrics_stop.set()
        metrics_thread.join(timeout=5)
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
