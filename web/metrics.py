"""Lightweight Linux host resource metrics for the statistics dashboard."""
from __future__ import annotations

import os
import logging
import shutil
import threading
import time
from pathlib import Path

_SAMPLE_LOCK = threading.Lock()
_LAST_CPU: tuple[int, int, float] | None = None
_LAST_NETWORK: tuple[str, int, int, float] | None = None
_METRICS_LOCK = threading.Lock()
_METRICS_CACHE: dict[str, object] | None = None
_METRICS_THREAD: threading.Thread | None = None


def _cpu_counters() -> tuple[int, int] | None:
    try:
        with open("/proc/stat", "r", encoding="ascii") as stream:
            first = stream.readline().split()
        if not first or first[0] != "cpu":
            return None
        values = [int(value) for value in first[1:9]]
        if len(values) < 4:
            return None
        total = sum(values)
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        return total, idle
    except (OSError, ValueError):
        return None


def _memory() -> tuple[int, int] | None:
    try:
        values: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="ascii") as stream:
            for line in stream:
                fields = line.split()
                if len(fields) < 2:
                    continue
                key, raw = fields[:2]
                values[key.rstrip(":")] = int(raw) * 1024
        total = values.get("MemTotal", 0)
        available = values.get("MemAvailable")
        if available is None:
            available = (
                values.get("MemFree", 0)
                + values.get("Buffers", 0)
                + values.get("Cached", 0)
                + values.get("SReclaimable", 0)
                - values.get("Shmem", 0)
            )
        if total <= 0:
            return None
        used = min(total, max(0, total - available))
        return used, total
    except (OSError, ValueError):
        return None


def _disk() -> tuple[int, int] | None:
    # The panel's bind-mounted project directory points to the host filesystem.
    project_mount = Path("/opt/mtproto/telemt")
    path = project_mount if project_mount.is_dir() else Path(__file__).resolve().parent
    try:
        usage = shutil.disk_usage(path)
        return usage.used, usage.total
    except OSError:
        try:
            usage = shutil.disk_usage("/")
            return usage.used, usage.total
        except OSError:
            return None


def _default_interface() -> str | None:
    try:
        routes: list[tuple[int, str]] = []
        with open("/proc/net/route", "r", encoding="ascii") as stream:
            next(stream, None)
            for line in stream:
                fields = line.split()
                if len(fields) < 7 or fields[1] != "00000000":
                    continue
                flags = int(fields[3], 16)
                if flags & 1:
                    routes.append((int(fields[6]), fields[0]))
        return min(routes)[1] if routes else None
    except (OSError, ValueError):
        return None


def _network_counters() -> tuple[str, int, int] | None:
    try:
        target = _default_interface()
        interfaces: list[tuple[str, int, int]] = []
        with open("/proc/net/dev", "r", encoding="ascii") as stream:
            for line in stream.readlines()[2:]:
                if ":" not in line:
                    continue
                name, raw = line.split(":", 1)
                name = name.strip()
                fields = raw.split()
                if len(fields) < 9 or name == "lo":
                    continue
                rx, tx = int(fields[0]), int(fields[8])
                if target and name == target:
                    return name, rx, tx
                if not target and not name.startswith(("docker", "veth", "br-", "virbr")):
                    interfaces.append((name, rx, tx))
        if interfaces:
            return ("all", sum(row[1] for row in interfaces), sum(row[2] for row in interfaces))
    except (OSError, ValueError):
        return None
    return None


def _load_average() -> tuple[float, float, float] | None:
    try:
        values = os.getloadavg()
        return tuple(max(0.0, float(value)) for value in values[:3])  # type: ignore[return-value]
    except (AttributeError, OSError, ValueError):
        return None


def _sample_server_metrics() -> dict[str, object]:
    """Return a fresh point-in-time host snapshot and interval-based rates."""
    global _LAST_CPU, _LAST_NETWORK

    now_mono = time.monotonic()
    now_wall = int(time.time())

    cpu_percent: float | None = None
    network_rx_bps: float | None = None
    network_tx_bps: float | None = None
    sample_seconds: float | None = None

    with _SAMPLE_LOCK:
        cpu = _cpu_counters()
        memory = _memory()
        disk = _disk()
        load = _load_average()
        network = _network_counters()
        if cpu:
            total, idle = cpu
            if _LAST_CPU:
                old_total, old_idle, old_at = _LAST_CPU
                total_delta = total - old_total
                elapsed = now_mono - old_at
                if total_delta > 0 and elapsed > 0:
                    idle_delta = max(0, idle - old_idle)
                    cpu_percent = round(min(100.0, max(0.0, (total_delta - idle_delta) * 100.0 / total_delta)), 1)
                    sample_seconds = round(elapsed, 2)
            _LAST_CPU = (total, idle, now_mono)

        if network:
            name, rx, tx = network
            if _LAST_NETWORK and _LAST_NETWORK[0] == name:
                _old_name, old_rx, old_tx, old_at = _LAST_NETWORK
                elapsed = now_mono - old_at
                if elapsed > 0:
                    network_rx_bps = round(max(0, rx - old_rx) / elapsed, 2)
                    network_tx_bps = round(max(0, tx - old_tx) / elapsed, 2)
                    sample_seconds = round(elapsed, 2) if sample_seconds is None else sample_seconds
            _LAST_NETWORK = (name, rx, tx, now_mono)

    memory_used, memory_total = memory if memory else (None, None)
    disk_used, disk_total = disk if disk else (None, None)
    return {
        "updatedAt": now_wall,
        "sampleSeconds": sample_seconds,
        "cpuPercent": cpu_percent,
        "memoryUsedBytes": memory_used,
        "memoryTotalBytes": memory_total,
        "memoryPercent": round(memory_used * 100.0 / memory_total, 1) if memory_used is not None and memory_total else None,
        "diskUsedBytes": disk_used,
        "diskTotalBytes": disk_total,
        "diskPercent": round(disk_used * 100.0 / disk_total, 1) if disk_used is not None and disk_total else None,
        "loadAverage": list(load) if load else None,
        "networkRxBytesPerSecond": network_rx_bps,
        "networkTxBytesPerSecond": network_tx_bps,
    }


def _sample_loop():
    global _METRICS_CACHE
    while True:
        time.sleep(1)
        try:
            sample = _sample_server_metrics()
        except Exception:
            logging.exception('Server metrics collection failed')
            continue
        with _METRICS_LOCK:
            _METRICS_CACHE = sample


def server_metrics_payload() -> dict[str, object]:
    """Share one server-side sampling stream between all open panels."""
    global _METRICS_CACHE, _METRICS_THREAD
    with _METRICS_LOCK:
        if _METRICS_THREAD is None:
            _METRICS_CACHE = _sample_server_metrics()
            _METRICS_THREAD = threading.Thread(target=_sample_loop, name='server-metrics', daemon=True)
            _METRICS_THREAD.start()
        result = dict(_METRICS_CACHE or {})
        if result.get('updatedAt'):
            result['sampleAgeSeconds'] = max(0, time.time() - float(result['updatedAt']))
        return result
