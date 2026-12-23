"""Bounded, body-free observations; page reads are not verified task successes."""

import json
import logging
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

MAX_HOSTS = 128
KEEP_RUNS = 8
log = logging.getLogger(__name__)


class Outcomes:
    def __init__(self) -> None:
        self.started = time.time_ns()
        self.build = "unknown"
        self.config = "reliability-v1"
        self.hosts: dict[str, dict[str, float]] = {}
        self.memory: dict[
            str, Any
        ] = {}  # {"last": ..., "peak": ...} in MB, from the reaper's samples
        self.history: list[dict] | None = None

    def record(self, host: str, outcome: str, elapsed: float = 0, key: str = "elapsed_s") -> None:
        """Count `outcome` for `host` and add `elapsed` seconds to its `key` sum."""
        if host not in self.hosts and len(self.hosts) >= MAX_HOSTS:
            host = "overflow"
        counts = self.hosts.setdefault(host, defaultdict(int))
        counts[outcome] += 1
        counts[key] += elapsed

    def observe(self, sample: dict) -> None:
        """One reaper sample: cgroup event deltas as counters, the last values and their peaks in
        MB.
        """
        counts = self.hosts.setdefault("", defaultdict(int))
        for k in ("max", "oom", "oom_kill"):
            counts[f"cgroup_{k}"] += (sample.get("event_deltas") or {}).get(k) or 0

        def mb(value: object) -> int | None:
            return value >> 20 if isinstance(value, int) else None

        used = (
            sample["anon"] + sample["shmem"]
            if sample.get("anon") is not None and sample.get("shmem") is not None
            else None
        )
        last = {
            "current_mb": mb(sample.get("current")),
            "anon_shmem_mb": mb(used),
            "max_mb": mb(sample.get("max")),
            "parent_rss_mb": sample.get("parent_rss_mb"),
            "anon_mb_by_kind": sample.get("anon_mb", {}),
        }
        peak = self.memory.get("peak", {})
        for k in ("current_mb", "anon_shmem_mb", "parent_rss_mb"):
            if last[k] is not None:
                peak[k] = max(peak.get(k, 0), last[k])
        self.memory = {"last": last, "peak": peak}

    def save(self, path: Path, hosts: dict) -> None:
        """Retain KEEP_RUNS process runs, replacing this run atomically each tick."""
        if not hosts:
            return
        try:
            if self.history is None:
                try:
                    history = json.loads(path.read_text())
                    if not isinstance(history, list) or any(
                        not isinstance(row, dict) for row in history
                    ):
                        raise ValueError("outcomes history must be a list of run objects")
                    self.history = history[-(KEEP_RUNS - 1) :]
                except FileNotFoundError:
                    self.history = []
            row = {
                "started_ns": self.started,
                "build": self.build,
                "config": self.config,
                "hosts": hosts,
                "memory": self.memory,
            }
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps([*self.history, row]))
            tmp.replace(path)
        except (OSError, ValueError, TypeError) as e:
            log.warning("outcomes snapshot %s failed: %r", path, e)


def memory_sample(root: Path, previous: dict) -> dict:
    """cgroup v2 memory in bytes: current, max, anon and shmem (both charged to memory.max), event
    deltas.
    """
    result: dict[str, Any] = {}
    for name in ("current", "max"):
        try:
            value = (root / f"memory.{name}").read_text().strip()
            result[name] = "max" if value == "max" else int(value)
        except (OSError, ValueError):
            result[name] = None
    try:
        stat = {
            k: int(v)
            for k, v in (line.split() for line in (root / "memory.stat").read_text().splitlines())
            if k in ("anon", "shmem")
        }
        result["anon"], result["shmem"] = stat["anon"], stat["shmem"]
    except (OSError, ValueError, KeyError):
        result["anon"] = result["shmem"] = None
    try:
        events = {
            k: int(v)
            for k, v in (line.split() for line in (root / "memory.events").read_text().splitlines())
        }
        result["event_deltas"] = {
            k: max(0, v - previous[k]) if k in previous else None for k, v in events.items()
        }
        previous.clear()
        previous.update(events)
    except (OSError, ValueError):
        result["event_deltas"] = None
    return result
