"""PlatformIO pre-script to provide a Windows x64 C/C++17 compiler via ziglang when g++ is absent."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

Import("env")  # noqa: F821


def _system_gxx_works() -> bool:
    gxx = shutil.which("g++")
    if not gxx:
        return False
    try:
        res = subprocess.run([gxx, "--version"], capture_output=True, timeout=5, check=False)
        return res.returncode == 0
    except OSError:
        return False


if sys.platform == "win32" and not _system_gxx_works():
    try:
        import ziglang  # type: ignore[import-not-found]

        zig_dir = Path(ziglang.__file__).resolve().parent
        zig_exe = zig_dir / "zig.exe"
        if zig_exe.is_file():
            shim_dir = Path(env.subst("$PROJECT_BUILD_DIR")) / "zig_shims"  # noqa: F821
            shim_dir.mkdir(parents=True, exist_ok=True)
            lib_dir = zig_dir / "lib"

            shims = {
                "gcc.cmd": f'@echo off\r\nset "ZIG_LIB_DIR={lib_dir}"\r\n"{zig_exe}" cc %*\r\n',
                "g++.cmd": f'@echo off\r\nset "ZIG_LIB_DIR={lib_dir}"\r\n"{zig_exe}" c++ %*\r\n',
                "ar.cmd": f'@echo off\r\nset "ZIG_LIB_DIR={lib_dir}"\r\n"{zig_exe}" ar %*\r\n',
                "ranlib.cmd": f'@echo off\r\nset "ZIG_LIB_DIR={lib_dir}"\r\n"{zig_exe}" ranlib %*\r\n',
            }
            for name, content in shims.items():
                (shim_dir / name).write_text(content, encoding="utf-8")

            os.environ["ZIG_LIB_DIR"] = str(lib_dir)
            env.PrependENVPath("PATH", str(shim_dir))  # noqa: F821
    except ImportError:
        pass
