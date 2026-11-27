# -*- encoding: utf-8 -*-
"""Dynamic library path resolution (matching the probe order in src/sdk_loader.py)."""
import ctypes
import os
import pathlib
import platform
import struct
import sys


def _is_platform_dir(name: str) -> bool:
    """Artifact subdirectories such as `macos_arm64` / `windows_x64` / `linux_arm64`."""
    return name.split("_", 1)[0] in ("macos", "windows", "linux")


def _remember_sdk_dir(path: pathlib.Path) -> None:
    """Write `MSPEECH_SDK_DIR` when the library is first located (only takes effect if the host has not set it explicitly).

    `device_manager` reads this variable in `create` to load the five sibling libraries, and appends
    `<os>_<arch>/` to its value; so in the subdirectory case it must be set to the parent of the platform directory.
    """
    if os.environ.get("MSPEECH_SDK_DIR"):
        return
    parent = path.parent
    os.environ["MSPEECH_SDK_DIR"] = str(
        parent.parent if _is_platform_dir(parent.name) else parent)


def load_library(names, package_root: pathlib.Path | None = None):
    """names: list of candidate relative paths/filenames (in priority order); returns a CDLL.

    Resolution order: `MSPEECH_SDK_DIR` (may be `<repo>/sdk` directly or its platform subdirectory) →
    repository `<repo>/sdk/` → current working directory.
    """
    root = package_root or pathlib.Path(__file__).resolve().parents[2]
    candidates = []
    sdk_dir = os.environ.get("MSPEECH_SDK_DIR")
    if sdk_dir:
        base = pathlib.Path(sdk_dir)
        for name in names:
            candidates.append(base / name)
            candidates.append(base / platform_dir() / pathlib.Path(name).name)
    for name in names:
        candidates.append(root / "sdk" / name)
        candidates.append(pathlib.Path.cwd() / name)
    for path in candidates:
        if path.exists():
            _remember_sdk_dir(path)
            if sys.platform == "win32":
                _prepare_windows_search_path(path.parent)
                # LOAD_WITH_ALTERED_SEARCH_PATH: dependency dlls (third-party ones such as libusb-1.0.dll
                # distributed at runtime in the same directory as the SDK library) are resolved from the library's own directory, not the python.exe directory.
                return ctypes.CDLL(str(path), winmode=8)
            return ctypes.CDLL(str(path))
    raise OSError(f"library not found: {names}; tried: {[str(p) for p in candidates]}")


_WINDOWS_DLL_DIRS = []


def _prepare_windows_search_path(platform_dir: pathlib.Path) -> None:
    """Windows: add the artifact directory to PATH / the DLL search directories.

    device_manager loads sibling libraries via `libloading::Library::new` (LoadLibraryExW flags=0),
    and the default search path of Python 3.8+ does not include that directory, so the
    libusb-1.0.dll dependency of mspeech_usb.dll fails to resolve.
    """
    directory = str(platform_dir)
    os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")
    try:
        handle = os.add_dll_directory(directory)
    except (AttributeError, OSError):
        return
    # The handle must stay alive, otherwise the directory is removed from the search path.
    _WINDOWS_DLL_DIRS.append(handle)


def platform_dir() -> str:
    """Artifact subdirectory name: `<os>_<arch>` (e.g. `macos_arm64` / `windows_x64` / `windows_x86`).

    On Windows, 32-bit is determined by pointer width: a 32-bit Python under WOW64 may still get
    `PROCESSOR_ARCHITECTURE=AMD64`, so looking only at `platform.machine()` would select the x64 artifact incorrectly.
    """
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        arch = "arm64"
    elif sys.platform == "win32" and struct.calcsize("P") * 8 == 32:
        arch = "x86"
    else:
        arch = "x64"
    if sys.platform == "darwin":
        return f"macos_{arch}"
    if sys.platform.startswith("linux"):
        return f"linux_{arch}"
    return f"windows_{arch}"


def platform_os() -> str:
    """System name (`macos` / `linux` / `windows`), used to select the library filename suffix."""
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return "windows"
