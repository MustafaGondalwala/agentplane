"""Host guards for local embedding models: memory pressure and a one-job lock (ADR-0006 §4)."""

from __future__ import annotations

import fcntl
import logging
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

__all__ = ["LOCK_NAME", "loads_local_model", "memory_pressure", "model_slot"]

LOCK_NAME = "local-ml.lock"

log = logging.getLogger(__name__)

# ``openai-compatible`` may point at a local server, so it is treated as local too.
_MODEL_PROVIDERS = frozenset({"ollama", "openai-compatible"})
_LINUX_MIN_AVAILABLE = 0.10


def loads_local_model(provider_name: str) -> bool:
    """True when embedding with this provider can put a model in this host's memory."""
    return provider_name in _MODEL_PROVIDERS


def memory_pressure() -> bool:
    """True when the host reports low memory; False when it cannot be read."""
    try:
        if sys.platform == "darwin":
            # 1 is normal, 2 is warning, 4 is critical.
            proc = subprocess.run(
                ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                check=True,
                capture_output=True,
                text=True,
                timeout=5,
            )
            return int(proc.stdout.strip()) > 1
        fields = dict(
            line.split(":", 1)
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
        )
        total = int(fields["MemTotal"].split()[0])
        return int(fields["MemAvailable"].split()[0]) < total * _LINUX_MIN_AVAILABLE
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        log.debug("memory pressure unknown: %s", exc)
        return False


@contextmanager
def model_slot(lock_path: Path) -> Iterator[bool]:
    """Hold the per-user model lock; yields False when another job already has it.

    The lock only coordinates agentplane processes, not other tools' model jobs.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        # Closing the file releases the lock.
        yield True
