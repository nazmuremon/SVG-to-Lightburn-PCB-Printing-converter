from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path


APP_EXE_NAME = "UniversalPCBToLightBurn.exe"
APP_TITLE = "Universal PCB to LightBurn"
APP_FOLDER_NAME = "UniversalPCBToLightBurn"


def bundled_path(filename: str) -> Path:
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    local_path = base_dir / filename
    if local_path.exists():
        return local_path
    return Path(__file__).resolve().parent / "dist" / filename


def show_message(text: str, title: str = f"{APP_TITLE} Setup") -> None:
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)


def create_desktop_shortcut(target: Path) -> None:
    command = (
        "$desktop=[Environment]::GetFolderPath('Desktop');"
        "$target=$env:TARGET_EXE;"
        "$shortcut=Join-Path $desktop 'Universal PCB to LightBurn.lnk';"
        "$shell=New-Object -ComObject WScript.Shell;"
        "$link=$shell.CreateShortcut($shortcut);"
        "$link.TargetPath=$target;"
        "$link.WorkingDirectory=(Split-Path $target);"
        "$link.IconLocation=$target;"
        "$link.Save()"
    )
    env = os.environ.copy()
    env["TARGET_EXE"] = str(target)
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        env=env,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def main() -> int:
    try:
        quiet = "--quiet" in sys.argv
        source_exe = bundled_path(APP_EXE_NAME)
        if not source_exe.exists():
            raise FileNotFoundError(f"Bundled app not found: {source_exe}")

        local_appdata = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        install_dir = local_appdata / APP_FOLDER_NAME
        install_dir.mkdir(parents=True, exist_ok=True)

        target_exe = install_dir / APP_EXE_NAME
        shutil.copy2(source_exe, target_exe)
        create_desktop_shortcut(target_exe)

        if not quiet:
            subprocess.Popen(
                [str(target_exe)],
                cwd=str(install_dir),
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            show_message(
                f"{APP_TITLE} was installed successfully.\n\n"
                f"Installed to:\n{target_exe}\n\n"
                "A desktop shortcut was created."
            )
        return 0
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc), f"{APP_TITLE} Setup Error", 0x10)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
