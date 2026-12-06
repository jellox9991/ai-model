"""GPU memory sampling (NVIDIA only) and `ollama ps` capture. Both degrade to null when the tool is missing.

    with VramSampler() as v:
        ... run the model ...
    v.peak_mb   # max memory.used seen across GPUs' sum, or None if nvidia-smi is unavailable
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time


def _nvidia_smi() -> str | None:
    return shutil.which("nvidia-smi")


def gpu_memory_used_mb() -> int | None:
    exe = _nvidia_smi()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout
        vals = [int(float(x)) for x in out.split() if x.strip()]
        return sum(vals) if vals else None
    except Exception:
        return None


def gpu_info() -> list[dict] | None:
    exe = _nvidia_smi()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout
        rows = []
        for line in out.strip().splitlines():
            name, total, drv = [x.strip() for x in line.split(",")]
            rows.append({"name": name, "memory_total_mb": int(float(total)), "driver": drv})
        return rows
    except Exception:
        return None


def ollama_ps() -> str | None:
    exe = shutil.which("ollama")
    if not exe:
        return None
    try:
        p = subprocess.run([exe, "ps"], capture_output=True, text=True, timeout=10)
        return (p.stdout or p.stderr).strip() or None
    except Exception:
        return None


class VramSampler:
    def __init__(self, interval: float = 0.5):
        self.interval = interval
        self.available = _nvidia_smi() is not None
        self.samples: list[int] = []
        self._stop = threading.Event()
        self._th: threading.Thread | None = None
        self.baseline_mb = None

    def _loop(self):
        while not self._stop.is_set():
            v = gpu_memory_used_mb()
            if v is not None:
                self.samples.append(v)
            self._stop.wait(self.interval)

    def start(self):
        if self.available:
            self.baseline_mb = gpu_memory_used_mb()
            self._th = threading.Thread(target=self._loop, daemon=True, name="vram-sampler")
            self._th.start()
        return self

    def stop(self):
        self._stop.set()
        if self._th:
            self._th.join(timeout=5)
        return self

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    @property
    def peak_mb(self) -> int | None:
        return max(self.samples) if self.samples else None

    def summary(self) -> dict:
        return {"vram_available": self.available, "vram_baseline_mb": self.baseline_mb, "vram_peak_mb": self.peak_mb,
                "vram_samples": len(self.samples)}


if __name__ == "__main__":
    print("nvidia-smi:", _nvidia_smi(), gpu_info(), gpu_memory_used_mb())
    print("ollama ps:", ollama_ps())
    with VramSampler(0.2) as s:
        time.sleep(1)
    print(s.summary())
