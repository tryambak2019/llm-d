"""Stage a small model and validate the no-Kubernetes llm-d route on Modal.

The GPU validation starts vLLM, the llm-d EPP, and Envoy in one bounded Modal
Function. Five OpenAI-compatible completion requests pass through Envoy and the
EPP before the Function stores logs and structured evidence in a Modal Volume.
This validates live inference routing; it does not run Agent Substrate actors.
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import json
import math
import os
import platform
import resource
import shutil
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import modal

CONFIG_PATH = Path(__file__).parents[1] / "agentic-topology2-poc" / "modal-config.json"
EMBEDDED_LIVE_CONFIG = {
    "actor_count": 5,
    "app": "llmd-agentic-topology1",
    "buffer_containers": 0,
    "cpu_limit_cores": 8.0,
    "cpu_request_cores": 8.0,
    "function_timeout_seconds": 900,
    "gpu": "L4",
    "inference_timeout_seconds": 180,
    "max_containers": 1,
    "max_tokens": 32,
    "min_containers": 0,
    "model": "Qwen/Qwen3-1.7B",
    "model_revision": "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e",
    "native_responses": {
        "enable_thinking": False,
        "max_output_tokens": 256,
        "seed": 0,
        "temperature": 0.7,
        "top_k": 20,
        "top_p": 0.8,
    },
    "proxy_auth_required": True,
    "repetitions": 1,
    "runtime_image": "ghcr.io/tryambak2019/llm-d-agentic-topology2-modal@sha256:077ddd9f5f8291de68332a6a5a71381e7d002e92a135ef35ab18e422d7c06f03",
    "scope": {
        "control_plane": "topology1-embedded-epp",
        "integrated_topology2_cross_plane": False,
        "supported_claim": "automatic-cpu-kv-mechanism-only",
    },
    "scaledown_window_seconds": 2,
    "startup_timeout_seconds": 600,
    "temperature": 0,
}
if CONFIG_PATH.exists():
    LIVE_CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if LIVE_CONFIG != EMBEDDED_LIVE_CONFIG:
        raise ValueError("embedded Modal contract does not match modal-config.json")
else:
    # Modal uploads this entrypoint as /root/modal_topology1.py. The checked
    # local JSON is not present during remote module hydration.
    LIVE_CONFIG = EMBEDDED_LIVE_CONFIG
APP_NAME = os.environ.get("TOPOLOGY2_MODAL_APP_NAME", LIVE_CONFIG["app"])
DEFAULT_IMAGE = LIVE_CONFIG["runtime_image"]
MODEL_ID = LIVE_CONFIG["model"]
MODEL_REVISION = LIVE_CONFIG["model_revision"]
MODEL_MOUNT = Path("/models")
MODEL_DIR = MODEL_MOUNT / "qwen3-1.7b"
RESULTS_MOUNT = Path("/results")
CONFIG_ROOT = Path("/opt/llmd-topology1")
KV_OFFLOAD_BYTES = 20 * 1024**3
KV_TIER_VALIDATION_OFFLOAD_BYTES = 24 * 1024**3
KV_TIER_VALIDATION_TIMEOUT_SECONDS = 600
MODAL_MEMORY_MIB = 48 * 1024
KV_TIER_VALIDATION_MEMORY_MIB = 44 * 1024
GPU_CPU = (
    LIVE_CONFIG["cpu_request_cores"],
    LIVE_CONFIG["cpu_limit_cores"],
)

REGISTRY_IMAGE = os.environ.get("LLMD_TOPOLOGY1_IMAGE", DEFAULT_IMAGE)
if "@sha256:" not in REGISTRY_IMAGE:
    raise ValueError("LLMD_TOPOLOGY1_IMAGE must be an immutable image@sha256 reference")
runtime_image = modal.Image.from_registry(REGISTRY_IMAGE)
CPU_REGISTRY_IMAGE = os.environ.get("LLMD_TOPOLOGY1_CPU_IMAGE")
if CPU_REGISTRY_IMAGE is not None and "@sha256:" not in CPU_REGISTRY_IMAGE:
    raise ValueError(
        "LLMD_TOPOLOGY1_CPU_IMAGE must be an immutable image@sha256 reference"
    )
cpu_runtime_image = (
    modal.Image.from_registry(CPU_REGISTRY_IMAGE)
    if CPU_REGISTRY_IMAGE is not None
    else None
)
model_volume = modal.Volume.from_name(
    "llmd-agentic-topology1-models", create_if_missing=True, version=2
)
results_volume = modal.Volume.from_name(
    "llmd-agentic-topology1-results", create_if_missing=True, version=2
)
app = modal.App(APP_NAME)

_SAFE_RUNTIME_ENVIRONMENT_VALUES = (
    "MODAL_CLOUD_PROVIDER",
    "MODAL_ENVIRONMENT",
    "MODAL_IMAGE_ID",
    "MODAL_IS_REMOTE",
    "MODAL_REGION",
    "MODAL_TASK_ID",
)
_SENSITIVE_ENVIRONMENT_NAME_FRAGMENTS = (
    "AUTH",
    "CREDENTIAL",
    "IDENTITY",
    "KEY",
    "PASSWORD",
    "SECRET",
    "TOKEN",
)


class _FatalWaitError(RuntimeError):
    """A readiness failure that cannot recover through further polling."""


def _request(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    timeout: float = 10,
) -> tuple[int, dict[str, Any]]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
            return response.status, json.loads(payload or b"{}")
    except urllib.error.HTTPError as error:
        payload = error.read()
        detail = payload.decode(errors="replace")
        raise RuntimeError(f"HTTP {error.code} from {url}: {detail}") from error


def _read_text(url: str, timeout: float = 10) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read().decode(errors="replace")


def _wait_for(description: str, predicate, timeout: float) -> Any:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except _FatalWaitError:
            raise
        except (OSError, RuntimeError, ValueError) as error:
            last_error = error
        time.sleep(1)
    detail = f"; last error: {last_error}" if last_error else ""
    raise TimeoutError(f"timed out waiting for {description}{detail}")


class _Process:
    def __init__(
        self,
        name: str,
        command: list[str],
        run_dir: Path,
        stream_logs: bool = False,
    ) -> None:
        self.name = name
        self.command = command
        self.log_path = run_dir / f"{name}.log"
        self.stream_logs = stream_logs
        self._log = None
        self._log_thread: threading.Thread | None = None
        self.process: subprocess.Popen[str] | None = None

    def start(self) -> None:
        self._log = self.log_path.open("w")
        if self.stream_logs:
            self.process = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            self._log_thread = threading.Thread(target=self._copy_logs, daemon=True)
            self._log_thread.start()
        else:
            self.process = subprocess.Popen(
                self.command,
                stdout=self._log,
                stderr=subprocess.STDOUT,
                text=True,
            )

    def _copy_logs(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        assert self._log is not None
        for line in self.process.stdout:
            self._log.write(line)
            self._log.flush()
            print(f"[{self.name}] {line}", end="", flush=True)

    def assert_running(self) -> bool:
        if self.process is None:
            raise RuntimeError(f"{self.name} has not started")
        status = self.process.poll()
        if status is not None:
            raise _FatalWaitError(f"{self.name} exited with status {status}")
        return True

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        if self._log is not None:
            if self._log_thread is not None:
                self._log_thread.join(timeout=5)
            self._log.close()


def _tail(path: Path, lines: int = 80) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(errors="replace").splitlines()[-lines:]


_PROMETHEUS_FAMILIES = (
    "vllm:admission_rejections_total",
    "vllm:generation_tokens_total",
    "vllm:gpu_cache_usage_perc",
    "vllm:gpu_prefix_cache_hit_rate",
    "vllm:inter_token_latency_seconds",
    "vllm:external_prefix_cache_hits_total",
    "vllm:external_prefix_cache_queries_total",
    "vllm:kv_block_idle_before_evict_seconds",
    "vllm:kv_block_lifetime_seconds",
    "vllm:kv_block_reuse_gap_seconds",
    "vllm:kv_cache_usage_perc",
    "vllm:kv_offload_allocation_failure_total",
    "vllm:kv_offload_cpu_cache_usage_perc",
    "vllm:kv_offload_load_bytes_total",
    "vllm:kv_offload_load_time_total",
    "vllm:kv_offload_store_bytes_total",
    "vllm:kv_offload_store_time_total",
    "vllm:num_preemptions_total",
    "vllm:num_requests_running",
    "vllm:num_requests_swapped",
    "vllm:num_requests_waiting",
    "vllm:prefix_cache_hits",
    "vllm:prefix_cache_queries",
    "vllm:prompt_tokens_total",
    "vllm:request_generation_tokens",
    "vllm:request_prompt_tokens",
    "vllm:request_success_total",
    "vllm:request_time_per_output_token_seconds",
    "vllm:time_to_first_token_seconds",
)

_EPP_PROMETHEUS_FAMILIES = (
    "llm_d_epp_agent_identity_requests_total",
    "llm_d_epp_agent_substrate_requests_total",
    "llm_d_epp_agent_substrate_reconcile_total",
    "llm_d_epp_thunder_agent_sessions",
    "llm_d_epp_thunder_agent_lifecycle_operations_total",
)


def _selected_prometheus_samples(
    payload: str, families: tuple[str, ...] = _PROMETHEUS_FAMILIES
) -> dict[str, float]:
    samples: dict[str, float] = {}
    for line in payload.splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.rsplit(None, 1)
        if len(fields) != 2:
            continue
        series, raw_value = fields
        name = series.split("{", 1)[0]
        selected = (
            any(
                name == family or name.startswith(f"{family}_")
                for family in families
            )
            or "mfu" in name.lower()
        )
        if not selected:
            continue
        try:
            value = float(raw_value)
        except ValueError:
            continue
        if math.isfinite(value):
            samples[series] = value
    return samples


def _gpu_sample() -> dict[str, float]:
    output = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=utilization.gpu,utilization.memory,memory.used,memory.total,power.draw",
            "--format=csv,noheader,nounits",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout.strip()
    values = [value.strip() for value in output.split(",")]
    names = (
        "utilization_gpu_percent",
        "utilization_memory_percent",
        "memory_used_mib",
        "memory_total_mib",
        "power_draw_watts",
    )
    if len(values) != len(names):
        raise ValueError("unexpected nvidia-smi sample")
    return {name: float(value) for name, value in zip(names, values)}


def _gpu_identity() -> dict[str, str]:
    output = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=name,uuid,driver_version",
            "--format=csv,noheader,nounits",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout.strip()
    values = [value.strip() for value in output.split(",")]
    if len(values) != 3:
        raise ValueError("unexpected nvidia-smi identity")
    return dict(zip(("name", "uuid", "driver_version"), values))


def _runtime_versions() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "vllm": importlib.metadata.version("vllm"),
        "torch": importlib.metadata.version("torch"),
        "transformers": importlib.metadata.version("transformers"),
    }


def _cgroup_identity() -> str:
    return Path("/proc/self/cgroup").read_text(encoding="utf-8").strip()


def _cgroup_memory_files(
    cgroup_root: Path = Path("/sys/fs/cgroup"),
    cgroup_identity: str | None = None,
    mountinfo: str | None = None,
) -> tuple[int, dict[str, Path]]:
    v2: dict[str, Path] = {
        "current": cgroup_root / "memory.current",
        "maximum": cgroup_root / "memory.max",
    }
    if all(path.exists() for path in v2.values()):
        peak = cgroup_root / "memory.peak"
        if peak.exists():
            v2["peak"] = peak
        return 2, v2

    memory_path = next(
        (
            line.rsplit(":", 1)[1]
            for line in (cgroup_identity or _cgroup_identity()).splitlines()
            if "memory" in line.split(":", 2)[1].split(",")
        ),
        "/",
    )
    v1_roots = []
    mountinfo = (
        mountinfo
        if mountinfo is not None
        else Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    )
    for line in mountinfo.splitlines():
        before, separator, after = line.partition(" - ")
        if not separator:
            continue
        filesystem = after.split()
        mount = before.split()
        if (
            len(filesystem) < 3
            or filesystem[0] != "cgroup"
            or "memory" not in filesystem[2].split(",")
            or len(mount) < 5
        ):
            continue
        mounted_root = mount[3].rstrip("/") or "/"
        if memory_path == mounted_root:
            relative = ""
        elif memory_path.startswith(mounted_root.rstrip("/") + "/"):
            relative = memory_path[len(mounted_root) :].lstrip("/")
        else:
            relative = memory_path.lstrip("/")
        v1_roots.append(Path(mount[4]) / relative)
    v1_roots.extend(
        (
            cgroup_root / "memory",
            cgroup_root / "memory" / memory_path.lstrip("/"),
            cgroup_root / memory_path.lstrip("/"),
        )
    )
    for root in v1_roots:
        v1: dict[str, Path] = {
            "current": root / "memory.usage_in_bytes",
            "maximum": root / "memory.limit_in_bytes",
        }
        if all(path.exists() for path in v1.values()):
            peak = root / "memory.max_usage_in_bytes"
            if peak.exists():
                v1["peak"] = peak
            return 1, v1
    raise FileNotFoundError("no cgroup v1 or v2 current/limit files found")


def _process_tree_rss_bytes(root_pid: int) -> tuple[int, int]:
    parents: dict[int, int] = {}
    rss_pages: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            pid = int(entry.name)
            stat = (entry / "stat").read_text(encoding="utf-8")
            fields = stat[stat.rfind(")") + 2 :].split()
            parents[pid] = int(fields[1])
            rss_pages[pid] = int(
                (entry / "statm").read_text(encoding="utf-8").split()[1]
            )
        except (FileNotFoundError, IndexError, OSError, ValueError):
            continue
    descendants = {root_pid}
    changed = True
    while changed:
        changed = False
        for pid, parent in parents.items():
            if parent in descendants and pid not in descendants:
                descendants.add(pid)
                changed = True
    page_size = os.sysconf("SC_PAGE_SIZE")
    return sum(rss_pages.get(pid, 0) * page_size for pid in descendants), len(
        descendants
    )


def _cgroup_memory_sample() -> dict[str, float]:
    cgroup_version, files = _cgroup_memory_files()
    memory_max = files["maximum"].read_text(encoding="utf-8").strip()
    if memory_max == "max":
        raise ValueError("memory.max is unbounded")
    sample = {
        "cgroup_memory_current_bytes": float(
            files["current"].read_text(encoding="utf-8").strip()
        ),
        "cgroup_memory_max_bytes": float(memory_max),
        "cgroup_version": float(cgroup_version),
    }
    if peak := files.get("peak"):
        sample["cgroup_memory_peak_bytes"] = float(
            peak.read_text(encoding="utf-8").strip()
        )
    return sample


def _safe_file_probe(path: Path, maximum_bytes: int = 16 * 1024) -> dict[str, Any]:
    evidence: dict[str, Any] = {"path": str(path)}
    try:
        metadata = path.stat()
        evidence.update(
            {
                "exists": True,
                "mode": oct(metadata.st_mode & 0o7777),
                "size_bytes": metadata.st_size,
            }
        )
        if path.is_dir():
            evidence["type"] = "directory"
            evidence["entries"] = sorted(item.name for item in path.iterdir())[:512]
        elif path.is_file():
            evidence["type"] = "file"
            payload = path.read_bytes()
            evidence["truncated"] = len(payload) > maximum_bytes
            evidence["content"] = payload[:maximum_bytes].decode(errors="replace")
        else:
            evidence["type"] = "other"
    except OSError as error:
        evidence.update(
            {
                "exists": path.exists(),
                "error": type(error).__name__,
                "errno": error.errno,
            }
        )
    return evidence


def _cgroup_mount_points(mountinfo: str) -> list[Path]:
    mounts = []
    for line in mountinfo.splitlines():
        before, separator, after = line.partition(" - ")
        if not separator:
            continue
        before_fields = before.split()
        after_fields = after.split()
        if (
            len(before_fields) >= 5
            and after_fields
            and after_fields[0] in {"cgroup", "cgroup2"}
        ):
            mounts.append(Path(before_fields[4]))
    return sorted(set(mounts), key=str)


def _runtime_capability_evidence() -> dict[str, Any]:
    """Return a redacted inventory; never serialize secret-bearing values."""
    visible_environment_names = sorted(
        name
        for name in os.environ
        if not any(
            fragment in name.upper()
            for fragment in _SENSITIVE_ENVIRONMENT_NAME_FRAGMENTS
        )
    )
    safe_environment_values = {
        name: os.environ[name]
        for name in _SAFE_RUNTIME_ENVIRONMENT_VALUES
        if name in os.environ
    }
    redacted_environment_count = len(os.environ) - len(visible_environment_names)

    proc_paths = (
        Path("/proc/self/cgroup"),
        Path("/proc/1/cgroup"),
        Path("/proc/self/mountinfo"),
        Path("/proc/1/mountinfo"),
        Path("/proc/self/status"),
        Path("/proc/meminfo"),
        Path("/proc/pressure/memory"),
    )
    proc = {str(path): _safe_file_probe(path) for path in proc_paths}
    mountinfo = proc["/proc/self/mountinfo"].get("content", "")
    mount_points = _cgroup_mount_points(mountinfo)

    candidate_roots = sorted(
        {Path("/sys/fs/cgroup"), *mount_points}, key=str
    )
    cgroup_candidates = []
    for root in candidate_roots:
        cgroup_candidates.append(_safe_file_probe(root))
        for filename in (
            "cgroup.controllers",
            "cgroup.events",
            "cgroup.procs",
            "memory.current",
            "memory.events",
            "memory.events.local",
            "memory.high",
            "memory.max",
            "memory.peak",
            "memory.stat",
            "memory.swap.current",
            "memory.swap.max",
            "memory.swap.peak",
            "memory.usage_in_bytes",
            "memory.limit_in_bytes",
            "memory.max_usage_in_bytes",
        ):
            cgroup_candidates.append(_safe_file_probe(root / filename))

    detected_memory_controller: dict[str, Any]
    try:
        cgroup_version, memory_files = _cgroup_memory_files(
            cgroup_identity=proc["/proc/self/cgroup"].get("content", ""),
            mountinfo=mountinfo,
        )
        detected_memory_controller = {
            "found": True,
            "version": cgroup_version,
            "files": {
                name: _safe_file_probe(path)
                for name, path in memory_files.items()
            },
        }
    except (OSError, RuntimeError, ValueError) as error:
        detected_memory_controller = {
            "found": False,
            "error": type(error).__name__,
            "message": str(error),
            "errno": getattr(error, "errno", None),
        }

    return {
        "schema_version": 1,
        "event": "topology2_modal_runtime_capability_probe",
        "scope": "CPU-only Modal runtime using the pinned GPU closure image",
        "image": REGISTRY_IMAGE,
        "wall_time": time.time(),
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "pid": os.getpid(),
            "uid": os.getuid(),
            "gid": os.getgid(),
        },
        "environment": {
            "safe_values": safe_environment_values,
            "visible_names": visible_environment_names,
            "redacted_name_count": redacted_environment_count,
            "redaction_fragments": list(_SENSITIVE_ENVIRONMENT_NAME_FRAGMENTS),
        },
        "rlimits": {
            "address_space": list(resource.getrlimit(resource.RLIMIT_AS)),
            "resident_set": list(resource.getrlimit(resource.RLIMIT_RSS)),
            "data": list(resource.getrlimit(resource.RLIMIT_DATA)),
        },
        "proc": proc,
        "cgroup": {
            "mount_points": [str(path) for path in mount_points],
            "candidates": cgroup_candidates,
            "detected_memory_controller": detected_memory_controller,
        },
    }


def _process_memory_sample() -> dict[str, float]:
    process_tree_rss, process_count = _process_tree_rss_bytes(os.getpid())
    return {
        "process_tree_rss_bytes": float(process_tree_rss),
        "process_tree_process_count": float(process_count),
    }


class _MetricsSampler:
    def __init__(
        self, interval_seconds: float = 1.0, *, include_gpu: bool = True
    ) -> None:
        self.interval_seconds = interval_seconds
        self.include_gpu = include_gpu
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            errors = []
            try:
                vllm = _selected_prometheus_samples(
                    _read_text("http://127.0.0.1:8000/metrics", timeout=3)
                )
            except (OSError, RuntimeError, ValueError) as error:
                vllm = {}
                errors.append(f"vllm:{type(error).__name__}")
            try:
                epp = _selected_prometheus_samples(
                    _read_text("http://127.0.0.1:9090/metrics", timeout=3),
                    _EPP_PROMETHEUS_FAMILIES,
                )
            except (OSError, RuntimeError, ValueError) as error:
                epp = {}
                errors.append(f"epp:{type(error).__name__}")
            try:
                gpu = _gpu_sample() if self.include_gpu else {}
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                gpu = {}
                errors.append(f"gpu:{type(error).__name__}")
            memory = {}
            diagnostic_errors = []
            try:
                memory.update(_process_memory_sample())
            except (OSError, RuntimeError, ValueError) as error:
                diagnostic_errors.append(f"process_memory:{type(error).__name__}")
            try:
                memory.update(_cgroup_memory_sample())
            except (OSError, RuntimeError, ValueError) as error:
                errors.append(f"cgroup_memory:{type(error).__name__}")
            print(
                json.dumps(
                    {
                        "schema_version": 1,
                        "event": "topology2_metric_sample",
                        "wall_time": time.time(),
                        "monotonic_ns": time.monotonic_ns(),
                        "vllm": vllm,
                        "epp": epp,
                        "gpu": gpu,
                        "memory": memory,
                        "errors": errors,
                        "diagnostic_errors": diagnostic_errors,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )
            remaining = self.interval_seconds - (time.monotonic() - started)
            self._stop.wait(max(0.0, remaining))


@app.function(
    image=runtime_image,
    cpu=0.125,
    memory=(512, 512),
    timeout=60,
    max_containers=1,
    min_containers=0,
    buffer_containers=0,
    scaledown_window=2,
)
def probe_runtime_capabilities() -> dict[str, Any]:
    """Inspect a CPU-only runtime without loading the model or allocating a GPU."""
    evidence = _runtime_capability_evidence()
    print(json.dumps(evidence, sort_keys=True), flush=True)
    return evidence


@app.function(
    image=runtime_image,
    volumes={MODEL_MOUNT: model_volume},
    timeout=60 * 60,
    max_containers=1,
    min_containers=0,
    buffer_containers=0,
    scaledown_window=2,
)
def stage_model() -> dict[str, Any]:
    """Download the pinned model using CPU-backed persistent storage."""
    from huggingface_hub import snapshot_download

    marker = MODEL_DIR / ".llmd-agentic-topology1.json"
    expected = {"model": MODEL_ID, "revision": MODEL_REVISION}
    if marker.exists() and json.loads(marker.read_text()) == expected:
        return {**expected, "path": str(MODEL_DIR), "cached": True}

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=MODEL_ID,
        revision=MODEL_REVISION,
        local_dir=MODEL_DIR,
    )
    marker.write_text(json.dumps(expected, indent=2) + "\n")
    model_volume.commit()
    return {**expected, "path": str(MODEL_DIR), "cached": False}


def _prepare_configs(run_dir: Path) -> tuple[Path, Path]:
    epp_config = run_dir / "epp-config.yaml"
    endpoints = run_dir / "endpoints.yaml"
    envoy_config = run_dir / "envoy.yaml"

    source = (CONFIG_ROOT / "epp-config.yaml").read_text()
    epp_config.write_text(source.replace("/etc/epp/endpoints.yaml", str(endpoints)))
    endpoints.write_text(
        "endpoints:\n"
        "  - name: vllm-0\n"
        "    address: 127.0.0.1\n"
        '    port: "8000"\n'
        "    labels:\n"
        f"      model: {MODEL_ID}\n"
    )
    shutil.copyfile(CONFIG_ROOT / "envoy.yaml", envoy_config)
    return epp_config, envoy_config


def _vllm_command(
    kv_offload_bytes: int = 0, *, include_gpu_metrics: bool = True
) -> list[str]:
    command = [
        "vllm",
        "serve",
        str(MODEL_DIR),
        "--served-model-name",
        MODEL_ID,
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
        "--tensor-parallel-size",
        "1",
        "--disable-access-log-for-endpoints=/health,/metrics,/v1/models",
        "--enable-auto-tool-choice",
        "--tool-call-parser=hermes",
        "--reasoning-parser=qwen3",
        "--shutdown-timeout=30",
    ]
    if include_gpu_metrics:
        command.extend(["--kv-cache-metrics", "--enable-mfu-metrics"])
    if kv_offload_bytes:
        command.extend(
            [
                "--kv-transfer-config",
                json.dumps(
                    {
                        "kv_connector": "OffloadingConnector",
                        "kv_role": "kv_both",
                        "kv_connector_extra_config": {
                            "cpu_bytes_to_use": kv_offload_bytes,
                            "block_size": 64,
                        },
                    },
                    separators=(",", ":"),
                ),
            ]
        )
    return command


def _start_topology1_stack(
    run_dir: Path,
    processes: list[_Process],
    *,
    stream_logs: bool = False,
    kv_offload_bytes: int = 0,
    hardware: str = "gpu",
) -> None:
    epp_config, envoy_config = _prepare_configs(run_dir)
    vllm = _Process(
        "vllm",
        _vllm_command(kv_offload_bytes, include_gpu_metrics=hardware == "gpu"),
        run_dir,
        stream_logs,
    )
    vllm.start()
    processes.append(vllm)
    _wait_for(
        "vLLM readiness",
        lambda: (
            vllm.assert_running()
            and _request("GET", "http://127.0.0.1:8000/v1/models", timeout=3)[0] == 200
        ),
        timeout=10 * 60,
    )

    epp = _Process(
        "epp",
        [
            "/usr/local/bin/llm-d-epp",
            f"--config-file={epp_config}",
            "--pool-name=file-discovery",
            "--pool-namespace=default",
            "--grpc-port=9002",
            "--grpc-health-port=9003",
            "--metrics-port=9090",
            "--metrics-endpoint-auth=false",
            "--secure-serving=false",
            "--health-checking=true",
            "--tracing=false",
            "--v=2",
        ],
        run_dir,
        stream_logs,
    )
    epp.start()
    processes.append(epp)
    _wait_for(
        "EPP metrics",
        lambda: (
            epp.assert_running()
            and bool(_read_text("http://127.0.0.1:9090/metrics", timeout=3))
        ),
        timeout=120,
    )

    envoy = _Process(
        "envoy",
        [
            "/usr/local/bin/envoy",
            "--service-node",
            "envoy-proxy",
            "--log-level",
            "warn",
            "--concurrency",
            "2",
            "--drain-strategy",
            "immediate",
            "--drain-time-s",
            "30",
            "-c",
            str(envoy_config),
        ],
        run_dir,
        stream_logs,
    )
    envoy.start()
    processes.append(envoy)
    _wait_for(
        "Envoy readiness",
        lambda: (
            envoy.assert_running()
            and "LIVE" in _read_text("http://127.0.0.1:19000/ready", timeout=3)
        ),
        timeout=120,
    )
    _wait_for(
        "Envoy EPP health check",
        lambda: any(
            line.startswith("ext_proc::") and "health_flags::healthy" in line
            for line in _read_text(
                "http://127.0.0.1:19000/clusters", timeout=3
            ).splitlines()
        ),
        timeout=120,
    )


def _serve_topology1_endpoint(kv_offload_bytes: int, *, hardware: str = "gpu") -> None:
    marker = MODEL_DIR / ".llmd-agentic-topology1.json"
    if not marker.exists():
        raise RuntimeError("model is not staged; run the stage entrypoint first")
    if hardware not in {"cpu", "gpu"}:
        raise ValueError(f"unsupported inference hardware: {hardware}")
    if hardware == "cpu":
        os.environ.setdefault("VLLM_CPU_KVCACHE_SPACE", "8")
    # Native Responses continuation uses previous_response_id. vLLM 0.31.0
    # otherwise ignores store=true and cannot resolve the continuation.
    os.environ["VLLM_ENABLE_RESPONSES_API_STORE"] = "1"
    mode = (
        "cpu-inference"
        if hardware == "cpu"
        else ("cpu-offload" if kv_offload_bytes else "hbm-only")
    )
    modal_memory_mib = (
        KV_TIER_VALIDATION_MEMORY_MIB
        if kv_offload_bytes == KV_TIER_VALIDATION_OFFLOAD_BYTES
        else MODAL_MEMORY_MIB
    )
    run_dir = Path("/tmp") / f"topology1-{mode}-{int(time.time())}"
    run_dir.mkdir(parents=True)
    processes: list[_Process] = []
    _start_topology1_stack(
        run_dir,
        processes,
        stream_logs=True,
        kv_offload_bytes=kv_offload_bytes,
        hardware=hardware,
    )
    metrics_sampler = _MetricsSampler(include_gpu=hardware == "gpu")
    metrics_sampler.start()
    print(
        json.dumps(
            {
                "event": "topology1_endpoint_ready",
                "image": (CPU_REGISTRY_IMAGE if hardware == "cpu" else REGISTRY_IMAGE),
                "model": MODEL_ID,
                "model_revision": MODEL_REVISION,
                "gpu": LIVE_CONFIG["gpu"],
                "inference_hardware": hardware,
                "max_containers": LIVE_CONFIG["max_containers"],
                "min_containers": LIVE_CONFIG["min_containers"],
                "proxy_auth_required": LIVE_CONFIG["proxy_auth_required"],
                "scaledown_window_seconds": LIVE_CONFIG["scaledown_window_seconds"],
                "kv_mode": mode,
                "kv_offload_bytes": kv_offload_bytes,
                "modal_memory_bytes": modal_memory_mib * 1024**2,
                "process_pid": os.getpid(),
                "process_started_monotonic_ns": time.monotonic_ns(),
                "cgroup_identity": _cgroup_identity(),
                "gpu_identity": _gpu_identity() if hardware == "gpu" else None,
                "runtime_versions": _runtime_versions(),
                "vllm_command": _vllm_command(
                    kv_offload_bytes, include_gpu_metrics=hardware == "gpu"
                ),
                "metrics_sample_seconds": metrics_sampler.interval_seconds,
                "function_timeout_seconds": (
                    KV_TIER_VALIDATION_TIMEOUT_SECONDS
                    if kv_offload_bytes == KV_TIER_VALIDATION_OFFLOAD_BYTES
                    else LIVE_CONFIG["function_timeout_seconds"]
                ),
                "live_config": LIVE_CONFIG
                | {
                    "function_timeout_seconds": (
                        KV_TIER_VALIDATION_TIMEOUT_SECONDS
                        if kv_offload_bytes == KV_TIER_VALIDATION_OFFLOAD_BYTES
                        else LIVE_CONFIG["function_timeout_seconds"]
                    )
                },
                "run_dir": str(run_dir),
            },
            sort_keys=True,
        ),
        flush=True,
    )


@app.function(
    image=runtime_image,
    gpu=LIVE_CONFIG["gpu"],
    cpu=GPU_CPU,
    memory=(MODAL_MEMORY_MIB, MODAL_MEMORY_MIB),
    volumes={MODEL_MOUNT: model_volume.with_mount_options(read_only=True)},
    timeout=LIVE_CONFIG["function_timeout_seconds"],
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    max_containers=LIVE_CONFIG["max_containers"],
    min_containers=LIVE_CONFIG["min_containers"],
    buffer_containers=LIVE_CONFIG["buffer_containers"],
    # Keep the sole container warm only long enough to bridge smoke and paired
    # arms. The orchestration explicitly stops the app after capture.
    scaledown_window=LIVE_CONFIG["scaledown_window_seconds"],
)
@modal.concurrent(max_inputs=32)
@modal.web_server(
    8081,
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    requires_proxy_auth=LIVE_CONFIG["proxy_auth_required"],
)
def serve_topology1() -> None:
    """Expose the proven Envoy -> EPP -> vLLM route for a bounded run."""
    _serve_topology1_endpoint(0)


if cpu_runtime_image is not None:

    @app.function(
        image=cpu_runtime_image,
        cpu=GPU_CPU,
        memory=(MODAL_MEMORY_MIB, MODAL_MEMORY_MIB),
        volumes={MODEL_MOUNT: model_volume.with_mount_options(read_only=True)},
        timeout=LIVE_CONFIG["function_timeout_seconds"],
        startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
        max_containers=LIVE_CONFIG["max_containers"],
        min_containers=LIVE_CONFIG["min_containers"],
        buffer_containers=LIVE_CONFIG["buffer_containers"],
        scaledown_window=LIVE_CONFIG["scaledown_window_seconds"],
    )
    @modal.concurrent(max_inputs=2)
    @modal.web_server(
        8081,
        startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
        requires_proxy_auth=LIVE_CONFIG["proxy_auth_required"],
    )
    def serve_topology1_cpu() -> None:
        """Expose the same pinned route with the vLLM CPU runtime."""
        _serve_topology1_endpoint(0, hardware="cpu")


@app.function(
    image=runtime_image,
    gpu=LIVE_CONFIG["gpu"],
    cpu=GPU_CPU,
    memory=(MODAL_MEMORY_MIB, MODAL_MEMORY_MIB),
    volumes={MODEL_MOUNT: model_volume.with_mount_options(read_only=True)},
    timeout=LIVE_CONFIG["function_timeout_seconds"],
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    max_containers=LIVE_CONFIG["max_containers"],
    min_containers=LIVE_CONFIG["min_containers"],
    buffer_containers=LIVE_CONFIG["buffer_containers"],
    scaledown_window=LIVE_CONFIG["scaledown_window_seconds"],
)
@modal.concurrent(max_inputs=32)
@modal.web_server(
    8081,
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    requires_proxy_auth=LIVE_CONFIG["proxy_auth_required"],
)
def serve_topology1_offload() -> None:
    """Expose the same route with a bounded native CPU KV tier."""
    _serve_topology1_endpoint(KV_OFFLOAD_BYTES)


@app.function(
    image=runtime_image,
    gpu=LIVE_CONFIG["gpu"],
    cpu=GPU_CPU,
    memory=(KV_TIER_VALIDATION_MEMORY_MIB, KV_TIER_VALIDATION_MEMORY_MIB),
    volumes={MODEL_MOUNT: model_volume.with_mount_options(read_only=True)},
    timeout=KV_TIER_VALIDATION_TIMEOUT_SECONDS,
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    max_containers=LIVE_CONFIG["max_containers"],
    min_containers=LIVE_CONFIG["min_containers"],
    buffer_containers=LIVE_CONFIG["buffer_containers"],
    scaledown_window=LIVE_CONFIG["scaledown_window_seconds"],
)
@modal.concurrent(max_inputs=32)
@modal.web_server(
    8081,
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    requires_proxy_auth=LIVE_CONFIG["proxy_auth_required"],
)
def serve_topology1_offload_24g() -> None:
    """Expose the bounded route with a 24 GiB native CPU KV tier."""
    _serve_topology1_endpoint(KV_TIER_VALIDATION_OFFLOAD_BYTES)


@app.function(
    image=runtime_image,
    gpu=LIVE_CONFIG["gpu"],
    cpu=GPU_CPU,
    memory=(KV_TIER_VALIDATION_MEMORY_MIB, KV_TIER_VALIDATION_MEMORY_MIB),
    volumes={MODEL_MOUNT: model_volume.with_mount_options(read_only=True)},
    timeout=LIVE_CONFIG["function_timeout_seconds"],
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    max_containers=LIVE_CONFIG["max_containers"],
    min_containers=LIVE_CONFIG["min_containers"],
    buffer_containers=LIVE_CONFIG["buffer_containers"],
    scaledown_window=LIVE_CONFIG["scaledown_window_seconds"],
)
@modal.concurrent(max_inputs=32)
@modal.web_server(
    8081,
    startup_timeout=LIVE_CONFIG["startup_timeout_seconds"],
    requires_proxy_auth=LIVE_CONFIG["proxy_auth_required"],
)
def serve_topology1_offload_24g_native() -> None:
    """Expose the live native gate with timeout headroom above its watchdog."""
    _serve_topology1_endpoint(KV_TIER_VALIDATION_OFFLOAD_BYTES)


@app.function(
    image=runtime_image,
    gpu="L4",
    volumes={
        MODEL_MOUNT: model_volume.with_mount_options(read_only=True),
        RESULTS_MOUNT: results_volume,
    },
    timeout=30 * 60,
    startup_timeout=15 * 60,
    max_containers=1,
    min_containers=0,
    buffer_containers=0,
    scaledown_window=2,
)
def validate_topology1() -> dict[str, Any]:
    """Run five live requests through Envoy, the llm-d EPP, and vLLM."""
    marker = MODEL_DIR / ".llmd-agentic-topology1.json"
    if not marker.exists():
        raise RuntimeError("model is not staged; run the stage entrypoint first")

    run_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    run_dir = RESULTS_MOUNT / run_id
    run_dir.mkdir(parents=True)
    evidence_path = run_dir / "evidence.json"
    epp_config, envoy_config = _prepare_configs(run_dir)
    evidence: dict[str, Any] = {
        "schema_version": 1,
        "run_id": run_id,
        "image": os.environ.get("LLMD_TOPOLOGY1_IMAGE", DEFAULT_IMAGE),
        "model": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "request_count": 5,
        "scope": "live llm-d routing smoke; Agent Substrate actors are not included",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    processes: list[_Process] = []
    started = time.monotonic()

    try:
        vllm = _Process(
            "vllm",
            [
                "vllm",
                "serve",
                str(MODEL_DIR),
                "--served-model-name",
                MODEL_ID,
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
                "--tensor-parallel-size",
                "1",
                "--disable-access-log-for-endpoints=/health,/metrics,/v1/models",
                "--enable-auto-tool-choice",
                "--tool-call-parser=hermes",
                "--reasoning-parser=qwen3",
                "--shutdown-timeout=30",
            ],
            run_dir,
        )
        vllm.start()
        processes.append(vllm)
        _wait_for(
            "vLLM readiness",
            lambda: (
                vllm.assert_running()
                and _request("GET", "http://127.0.0.1:8000/v1/models", timeout=3)[0]
                == 200
            ),
            timeout=10 * 60,
        )

        epp = _Process(
            "epp",
            [
                "/usr/local/bin/llm-d-epp",
                f"--config-file={epp_config}",
                "--pool-name=file-discovery",
                "--pool-namespace=default",
                "--grpc-port=9002",
                "--grpc-health-port=9003",
                "--metrics-port=9090",
                "--metrics-endpoint-auth=false",
                "--secure-serving=false",
                "--health-checking=true",
                "--tracing=false",
                "--v=2",
            ],
            run_dir,
        )
        epp.start()
        processes.append(epp)
        _wait_for(
            "EPP metrics",
            lambda: (
                epp.assert_running()
                and bool(_read_text("http://127.0.0.1:9090/metrics", timeout=3))
            ),
            timeout=120,
        )

        envoy = _Process(
            "envoy",
            [
                "/usr/local/bin/envoy",
                "--service-node",
                "envoy-proxy",
                "--log-level",
                "warn",
                "--concurrency",
                "2",
                "--drain-strategy",
                "immediate",
                "--drain-time-s",
                "30",
                "-c",
                str(envoy_config),
            ],
            run_dir,
        )
        envoy.start()
        processes.append(envoy)
        _wait_for(
            "Envoy readiness",
            lambda: (
                envoy.assert_running()
                and "LIVE" in _read_text("http://127.0.0.1:19000/ready", timeout=3)
            ),
            timeout=120,
        )
        _wait_for(
            "Envoy EPP health check",
            lambda: any(
                line.startswith("ext_proc::") and "health_flags::healthy" in line
                for line in _read_text(
                    "http://127.0.0.1:19000/clusters", timeout=3
                ).splitlines()
            ),
            timeout=120,
        )

        def complete(index: int) -> dict[str, Any]:
            request_started = time.monotonic()
            status, response = _request(
                "POST",
                "http://127.0.0.1:8081/v1/completions",
                {
                    "model": MODEL_ID,
                    "prompt": f"Reply with only the number {index}.",
                    "max_tokens": 16,
                    "temperature": 0,
                },
                timeout=180,
            )
            return {
                "index": index,
                "status": status,
                "latency_seconds": round(time.monotonic() - request_started, 6),
                "completion_id": response.get("id"),
                "finish_reason": response.get("choices", [{}])[0].get("finish_reason"),
            }

        with ThreadPoolExecutor(max_workers=5) as executor:
            requests = list(executor.map(complete, range(1, 6)))
        if any(item["status"] != 200 for item in requests):
            raise RuntimeError("one or more inference requests failed")

        evidence["requests"] = requests
        evidence["successful_requests"] = len(requests)
        evidence["epp_metrics"] = [
            line
            for line in _read_text("http://127.0.0.1:9090/metrics").splitlines()
            if line.startswith("llm_d")
        ]
        evidence["status"] = "passed"
    except Exception as error:
        evidence["status"] = "failed"
        evidence["error"] = f"{type(error).__name__}: {error}"
        evidence["traceback"] = traceback.format_exc()
        raise
    finally:
        for process in reversed(processes):
            with contextlib.suppress(Exception):
                process.stop()
        evidence["logs"] = {
            process.name: _tail(process.log_path) for process in processes
        }
        evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
        evidence["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        evidence_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
        results_volume.commit()

    return {
        "run_id": run_id,
        "status": evidence["status"],
        "successful_requests": evidence["successful_requests"],
        "elapsed_seconds": evidence["elapsed_seconds"],
        "evidence": str(evidence_path),
    }


@app.local_entrypoint()
def stage() -> None:
    print(json.dumps(stage_model.remote(), indent=2))


@app.local_entrypoint()
def probe() -> None:
    print(json.dumps(probe_runtime_capabilities.remote(), indent=2, sort_keys=True))


@app.local_entrypoint()
def main(gpu: str = "L4") -> None:
    result = validate_topology1.with_options(gpu=gpu).remote()
    print(json.dumps(result, indent=2))
