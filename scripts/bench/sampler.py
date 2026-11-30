"""Background VRAM / RAM sampler (100 ms).

On Windows (WDDM) NVML cannot attribute VRAM to processes, so VRAM is the device total in use;
the idle baseline (desktop + apps) is captured separately and reported next to the peak.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from types import TracebackType

import psutil

MIB = 1024 * 1024


def vram_used_mib() -> float | None:
    try:
        import pynvml

        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        return float(pynvml.nvmlDeviceGetMemoryInfo(h).used) / MIB
    except Exception:
        return None


def gpu_utilization(seconds: float = 5.0) -> float | None:
    """Mean GPU core utilization (%) over `seconds`, sampled every 250 ms."""
    try:
        import pynvml

        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        samples: list[float] = []
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            samples.append(float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu))
            time.sleep(0.25)
        return sum(samples) / len(samples)
    except Exception:
        return None


def vram_total_mib() -> float | None:
    try:
        import pynvml

        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        return float(pynvml.nvmlDeviceGetMemoryInfo(h).total) / MIB
    except Exception:
        return None


@dataclass
class MemoryStats:
    vram_baseline_mib: float | None
    vram_peak_mib: float | None
    vram_total_mib: float | None
    ram_baseline_used_mib: float
    ram_peak_used_mib: float
    ram_min_available_mib: float
    proc_peak_rss_mib: dict[str, float] = field(default_factory=dict)
    samples: int = 0

    @property
    def vram_delta_mib(self) -> float | None:
        if self.vram_peak_mib is None or self.vram_baseline_mib is None:
            return None
        return self.vram_peak_mib - self.vram_baseline_mib

    def to_dict(self) -> dict[str, object]:
        return {
            "vram_baseline_mib": self.vram_baseline_mib,
            "vram_peak_mib": self.vram_peak_mib,
            "vram_delta_mib": self.vram_delta_mib,
            "vram_total_mib": self.vram_total_mib,
            "ram_baseline_used_mib": self.ram_baseline_used_mib,
            "ram_peak_used_mib": self.ram_peak_used_mib,
            "ram_min_available_mib": self.ram_min_available_mib,
            "proc_peak_rss_mib": self.proc_peak_rss_mib,
            "samples": self.samples,
        }


class MemorySampler:
    """Context manager. `watch(name, pid)` adds a process whose RSS peak is tracked."""

    def __init__(self, interval_s: float = 0.1, vram_baseline_mib: float | None = None) -> None:
        self._interval = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._pids: dict[str, int] = {}
        vm = psutil.virtual_memory()
        self.stats = MemoryStats(
            vram_baseline_mib=vram_baseline_mib
            if vram_baseline_mib is not None
            else vram_used_mib(),
            vram_peak_mib=None,
            vram_total_mib=vram_total_mib(),
            ram_baseline_used_mib=(vm.total - vm.available) / MIB,
            ram_peak_used_mib=(vm.total - vm.available) / MIB,
            ram_min_available_mib=vm.available / MIB,
        )

    def watch(self, name: str, pid: int) -> None:
        self._pids[name] = pid

    def _sample(self) -> None:
        s = self.stats
        v = vram_used_mib()
        if v is not None:
            s.vram_peak_mib = v if s.vram_peak_mib is None else max(s.vram_peak_mib, v)
        vm = psutil.virtual_memory()
        s.ram_peak_used_mib = max(s.ram_peak_used_mib, (vm.total - vm.available) / MIB)
        s.ram_min_available_mib = min(s.ram_min_available_mib, vm.available / MIB)
        for name, pid in list(self._pids.items()):
            try:
                rss = psutil.Process(pid).memory_info().rss / MIB
            except psutil.Error:
                continue
            s.proc_peak_rss_mib[name] = max(s.proc_peak_rss_mib.get(name, 0.0), rss)
        s.samples += 1

    def _run(self) -> None:
        while not self._stop.is_set():
            self._sample()
            time.sleep(self._interval)

    def __enter__(self) -> MemorySampler:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._stop.set()
        self._thread.join()
        self._sample()
