"""GPU samples from inside the job: NVML through ctypes (no pynvml), else ``nvidia-smi``.

``GpuSampler`` samples every 15 s and writes one ``job.metrics`` event per minute with the
averages, and with a ``TreeCpu`` the CPU the job's processes used over that minute (as the bash
wrapper does). Without a GPU it writes nothing and stops quietly.
"""

import ctypes
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from hpcnav_job.cpu import TreeCpu
from hpcnav_job.reporter import Reporter


class GpuReading(NamedTuple):
    util_pct: float
    mem_used_bytes: int
    mem_total_bytes: int
    power_w: Optional[float]


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Memory(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


class Nvml:
    """The few NVML calls needed, loaded from the driver's own library."""

    origin = "nvml"
    LIBRARIES = ("libnvidia-ml.so.1", "libnvidia-ml.so", "nvml.dll")

    def __init__(self) -> None:
        self.lib = None
        for name in self.LIBRARIES:
            try:
                self.lib = ctypes.CDLL(name)
                break
            except OSError:
                continue
        if self.lib is None:
            raise OSError("NVML library not found")
        if self.lib.nvmlInit_v2() != 0:
            raise OSError("nvmlInit failed")
        count = ctypes.c_uint()
        if self.lib.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0 or count.value == 0:
            raise OSError("no GPUs visible")
        self.handles = []
        for i in range(count.value):
            handle = ctypes.c_void_p()
            if self.lib.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(handle)) == 0:
                self.handles.append(handle)

    def read(self) -> List[GpuReading]:
        out = []
        assert self.lib is not None
        for h in self.handles:
            util, mem, power = _Utilization(), _Memory(), ctypes.c_uint()
            if self.lib.nvmlDeviceGetUtilizationRates(h, ctypes.byref(util)) != 0:
                continue
            if self.lib.nvmlDeviceGetMemoryInfo(h, ctypes.byref(mem)) != 0:
                continue
            ok = self.lib.nvmlDeviceGetPowerUsage(h, ctypes.byref(power)) == 0
            out.append(
                GpuReading(
                    float(util.gpu),
                    int(mem.used),
                    int(mem.total),
                    power.value / 1000 if ok else None,
                )
            )
        return out


class NvidiaSmi:
    origin = "nvidia-smi"
    QUERY = "--query-gpu=utilization.gpu,memory.used,memory.total,power.draw"

    def __init__(self) -> None:
        self.path = shutil.which("nvidia-smi")
        if not self.path:
            raise OSError("nvidia-smi not found")
        if not self.read():
            raise OSError("nvidia-smi reports no GPUs")

    def read(self) -> List[GpuReading]:
        assert self.path is not None
        try:
            proc = subprocess.run(
                [self.path, self.QUERY, "--format=csv,noheader,nounits"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20, check=False,
                universal_newlines=True,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            return []
        return parse_nvidia_smi(proc.stdout) if proc.returncode == 0 else []


def parse_nvidia_smi(text: str) -> List[GpuReading]:
    out = []
    mib = 1024 * 1024
    for line in text.splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) < 4:
            continue
        try:
            power = float(cols[3]) if cols[3] not in ("[N/A]", "N/A", "") else None
            out.append(
                GpuReading(
                    float(cols[0]), int(float(cols[1]) * mib), int(float(cols[2]) * mib), power
                )
            )
        except ValueError:
            continue
    return out


def open_source() -> Optional[object]:
    """NVML if it works, else nvidia-smi, else None (no GPU)."""
    for cls in (Nvml, NvidiaSmi):
        try:
            return cls()
        except OSError:
            continue
    return None


class GpuSampler:
    def __init__(
        self,
        reporter: Reporter,
        *,
        source: Optional[object] = None,
        sample_every_s: float = 15.0,
        report_every_s: float = 60.0,
        on_report: Optional[Callable[[float, Optional[float]], None]] = None,
        cpu: Optional[TreeCpu] = None,
    ) -> None:
        self.reporter = reporter
        self.source = source if source is not None else open_source()
        self.sample_every_s = sample_every_s
        self.report_every_s = report_every_s
        self.on_report = on_report
        """Called with the window's average GPU busy % and the job's CPU (% of one core, None
        if unread), e.g. by the idle guard."""
        self.cpu = cpu
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._readings: List[List[GpuReading]] = []
        self._window_started = time.monotonic()

    @property
    def available(self) -> bool:
        return self.source is not None

    def start(self) -> "GpuSampler":
        if self.source is not None and self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name="hpcnav-gpu-sampler", daemon=True
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.flush()

    def sample(self) -> None:
        if self.source is None:
            return
        try:
            reading = self.source.read()  # type: ignore[attr-defined]
        except Exception:
            reading = []
        if reading:
            self._readings.append(reading)

    def flush(self) -> None:
        """Write the window's averages as one job.metrics event."""
        readings, self._readings = self._readings, []
        window = time.monotonic() - self._window_started
        self._window_started = time.monotonic()
        if not readings:
            return
        n = len(readings)
        gpus = len(readings[-1])
        util = sum(sum(r.util_pct for r in rs) / len(rs) for rs in readings) / n
        used = int(sum(sum(r.mem_used_bytes for r in rs) for rs in readings) / n)
        total = sum(r.mem_total_bytes for r in readings[-1])
        # Power is left out when no GPU reports it ([N/A]), as the bash wrapper does, not 0 W
        powers = [
            sum(r.power_w for r in rs if r.power_w is not None)
            for rs in readings
            if any(r.power_w is not None for r in rs)
        ]
        payload: Dict[str, Any] = {
            "gpu_util_pct": round(util, 1),
            "gpu_mem_used_bytes": used,
            "gpu_mem_total_bytes": total,
            "window_s": round(window, 1),
            "gpu_count": gpus,
            "origin": getattr(self.source, "origin", "nvml"),
        }
        if powers:
            payload["power_w"] = round(sum(powers) / len(powers), 1)
        cpu = None
        if self.cpu is not None:
            try:
                cpu = self.cpu.read()
            except Exception:
                cpu = None
        if cpu is not None:
            payload["cpu_cores_used"] = round(cpu.percent / 100, 2)
            payload["cpu_top_pct"] = [round(x, 1) for x in cpu.top]
        self.reporter.emit("job.metrics", payload)
        if self.on_report is not None:
            self.on_report(util, cpu.percent if cpu is not None else None)

    def _run(self) -> None:
        next_report = time.monotonic() + self.report_every_s
        while not self._stop.wait(self.sample_every_s):
            self.sample()
            if time.monotonic() >= next_report:
                self.flush()
                next_report = time.monotonic() + self.report_every_s
