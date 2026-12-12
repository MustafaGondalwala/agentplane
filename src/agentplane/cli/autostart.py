"""Install a login/user service so ``agentplane serve --detach`` survives reboot."""

from __future__ import annotations

import os
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from xml.parsers.expat import ExpatError

__all__ = [
    "autostart_config",
    "autostart_label",
    "autostart_paths",
    "install_autostart",
    "uninstall_autostart",
]

_LABEL = "com.agentplane.daemon"


def autostart_label() -> str:
    """LaunchAgent / systemd unit name."""
    return _LABEL


def autostart_paths() -> dict[str, Path]:
    """Paths the installer writes (for uninstall and tests)."""
    home = Path.home()
    return {
        "launchd": home / "Library" / "LaunchAgents" / f"{_LABEL}.plist",
        "systemd": home / ".config" / "systemd" / "user" / f"{_LABEL}.service",
    }


def autostart_config(unit: Path) -> Path | None:
    """Return the ``--config`` path ``unit`` starts the daemon with, or None for the default.

    Raises ``ValueError`` when the unit cannot be read as one this module writes.
    """
    try:
        if unit.suffix == ".plist":
            argv = [str(part) for part in plistlib.loads(unit.read_bytes())["ProgramArguments"]]
            if "--config" not in argv:
                return None
            return Path(argv[argv.index("--config") + 1])
        for line in unit.read_text(encoding="utf-8").splitlines():
            if line.startswith("ExecStart="):
                _, flag, value = line.partition(" --config ")
                return Path(value) if flag else None
    except (OSError, ExpatError, KeyError, IndexError, TypeError, ValueError) as err:
        raise ValueError(f"cannot read the autostart unit {unit}") from err
    raise ValueError(f"cannot read the autostart unit {unit}")


def _agentplane_bin() -> str:
    """Prefer the running interpreter's console script when present."""
    candidate = Path(sys.executable).resolve().parent / "agentplane"
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("agentplane")
    return found or "agentplane"


def _tool(name: str) -> str:
    """Absolute path to a systemctl/launchctl binary when available."""
    return shutil.which(name) or name


def _launchd_plist(*, bin_path: str, config_path: Path | None) -> str:
    program = [bin_path, "serve", "--detach"]
    if config_path is not None:
        program.extend(["--config", str(config_path.expanduser().resolve())])
    args = "\n".join(f"    <string>{part}</string>" for part in program)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
{args}
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <false/>
</dict>
</plist>
"""


def _systemd_unit(*, bin_path: str, config_path: Path | None) -> str:
    exec_start = f"{bin_path} serve --detach"
    if config_path is not None:
        exec_start = f"{bin_path} serve --detach --config {config_path.expanduser().resolve()}"
    return f"""[Unit]
Description=agentplane local daemon
After=default.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart={exec_start}

[Install]
WantedBy=default.target
"""


def install_autostart(
    *,
    config_path: Path | None = None,
    system: str | None = None,
    bin_path: str | None = None,
    run: bool = True,
) -> dict[str, Any]:
    """Write and enable the user autostart unit for this OS.

    ``run=False`` skips ``launchctl`` / ``systemctl`` (tests).
    """
    sys_name = (system or platform.system()).lower()
    binary = bin_path or _agentplane_bin()
    paths = autostart_paths()
    if sys_name == "darwin":
        path = paths["launchd"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_launchd_plist(bin_path=binary, config_path=config_path), encoding="utf-8")
        os.chmod(path, 0o644)
        loaded = False
        if run:
            launchctl = _tool("launchctl")
            subprocess.run(  # noqa: S603 - fixed argv
                [launchctl, "unload", str(path)], check=False, capture_output=True
            )
            result = subprocess.run(  # noqa: S603 - fixed argv
                [launchctl, "load", str(path)], check=False, capture_output=True, text=True
            )
            loaded = result.returncode == 0
        return {
            "ok": True,
            "kind": "launchd",
            "path": str(path),
            "loaded": loaded,
            "label": _LABEL,
        }
    if sys_name == "linux":
        path = paths["systemd"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_systemd_unit(bin_path=binary, config_path=config_path), encoding="utf-8")
        os.chmod(path, 0o644)
        enabled = False
        if run:
            systemctl = _tool("systemctl")
            subprocess.run(  # noqa: S603 - fixed argv
                [systemctl, "--user", "daemon-reload"], check=False, capture_output=True
            )
            result = subprocess.run(  # noqa: S603 - fixed argv
                [systemctl, "--user", "enable", "--now", f"{_LABEL}.service"],
                check=False,
                capture_output=True,
                text=True,
            )
            enabled = result.returncode == 0
        return {
            "ok": True,
            "kind": "systemd",
            "path": str(path),
            "enabled": enabled,
            "label": _LABEL,
        }
    return {"ok": False, "kind": sys_name, "detail": f"autostart not supported on {sys_name}"}


def uninstall_autostart(*, system: str | None = None, run: bool = True) -> dict[str, Any]:
    """Remove the user autostart unit if present."""
    sys_name = (system or platform.system()).lower()
    paths = autostart_paths()
    removed: list[str] = []
    if sys_name == "darwin":
        path = paths["launchd"]
        if run and path.is_file():
            subprocess.run(  # noqa: S603 - fixed argv
                [_tool("launchctl"), "unload", str(path)], check=False, capture_output=True
            )
        if path.is_file():
            path.unlink()
            removed.append(str(path))
        return {"ok": True, "kind": "launchd", "removed": removed}
    if sys_name == "linux":
        path = paths["systemd"]
        if run and path.is_file():
            subprocess.run(  # noqa: S603 - fixed argv
                [_tool("systemctl"), "--user", "disable", "--now", f"{_LABEL}.service"],
                check=False,
                capture_output=True,
            )
        if path.is_file():
            path.unlink()
            removed.append(str(path))
        return {"ok": True, "kind": "systemd", "removed": removed}
    return {"ok": True, "kind": sys_name, "removed": []}
