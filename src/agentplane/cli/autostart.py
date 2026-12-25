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

from agentplane.cli.project import default_config_path

__all__ = [
    "autostart_config",
    "autostart_label",
    "autostart_paths",
    "install_autostart",
    "real_home",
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


def real_home() -> Path | None:
    """The user's home from the password database, which ``HOME`` does not change."""
    return _real_home()


def _real_home() -> Path | None:
    """The user's home from the password database, which ``HOME`` does not change."""
    try:
        import pwd

        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, OSError):
        return None


def _in_real_home(unit: Path) -> bool:
    """True when ``unit`` lies where launchd or systemd of this user looks for it.

    Both are one per user account: loading a unit from any other folder replaces the
    real one of the same name.
    """
    home = _real_home()
    if home is None:
        return False
    folder = (
        home / "Library" / "LaunchAgents"
        if unit.suffix == ".plist"
        else home / ".config" / "systemd" / "user"
    )
    return unit.parent.resolve() == folder.resolve()


def _written_here(unit: Path) -> bool:
    """True when ``unit`` reads as one this module writes."""
    try:
        if unit.suffix == ".plist":
            data = plistlib.loads(unit.read_bytes())
            argv = [str(part) for part in data["ProgramArguments"]]
            return data["Label"] == _LABEL and argv[1:3] == ["serve", "--detach"]
        return "Description=agentplane local daemon" in unit.read_text(encoding="utf-8")
    except (OSError, ExpatError, KeyError, TypeError, ValueError):
        return False


def _refusal(
    unit: Path,
    *,
    run: bool,
    config_path: Path | None = None,
    replace: bool = False,
) -> dict[str, Any] | None:
    """Why nothing may be installed at ``unit``, or None."""
    if run and not _in_real_home(unit):
        return {
            "ok": True,
            "skipped": True,
            "detail": "no login item: HOME is not your home folder",
        }
    if unit.is_file() and not _written_here(unit):
        return {
            "ok": False,
            "detail": f"no login item: {unit} was not written by agentplane and is left alone",
        }
    if unit.is_file() and not replace:
        try:
            theirs_raw = autostart_config(unit)
        except ValueError:
            return {
                "ok": False,
                "detail": f"no login item: cannot read the config of {unit}; it stays",
            }
        default = default_config_path()
        theirs = (theirs_raw or default).expanduser().resolve()
        ours = (config_path or default).expanduser().resolve()
        if theirs != ours and theirs.exists():
            return {
                "ok": False,
                "detail": (
                    f"the login item starts agentplane with {theirs}; "
                    "it stays; to change it: agentplane init --autostart"
                ),
            }
    return None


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
    replace: bool = False,
) -> dict[str, Any]:
    """Write and enable the user autostart unit for this OS.

    ``run=False`` skips ``launchctl`` / ``systemctl`` (tests).
    """
    sys_name = (system or platform.system()).lower()
    binary = bin_path or _agentplane_bin()
    paths = autostart_paths()
    if sys_name == "darwin":
        path = paths["launchd"]
        refused = _refusal(path, run=run, config_path=config_path, replace=replace)
        if refused is not None:
            return {**refused, "kind": "launchd"}
        # Only an entry that was ours before may be unloaded.
        replaces = path.is_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_launchd_plist(bin_path=binary, config_path=config_path), encoding="utf-8")
        os.chmod(path, 0o644)
        loaded = False
        if run:
            launchctl = _tool("launchctl")
            if replaces:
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
        refused = _refusal(path, run=run, config_path=config_path, replace=replace)
        if refused is not None:
            return {**refused, "kind": "systemd"}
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
        if path.is_file() and not _written_here(path):
            return {"ok": True, "kind": "launchd", "removed": removed}
        if run and path.is_file() and _in_real_home(path):
            subprocess.run(  # noqa: S603 - fixed argv
                [_tool("launchctl"), "unload", str(path)], check=False, capture_output=True
            )
        if path.is_file():
            path.unlink()
            removed.append(str(path))
        return {"ok": True, "kind": "launchd", "removed": removed}
    if sys_name == "linux":
        path = paths["systemd"]
        if path.is_file() and not _written_here(path):
            return {"ok": True, "kind": "systemd", "removed": removed}
        if run and path.is_file() and _in_real_home(path):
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
