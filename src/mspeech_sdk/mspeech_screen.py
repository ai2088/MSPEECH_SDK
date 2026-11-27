# -*- encoding: utf-8 -*-
"""mspeech-screen C ABI bindings (display/window enumeration and RGBA screen capture, ABI 1).

Thread model: callable from any thread; `get_displays`/`get_windows`/`capture_rgba` may block
(enumeration/capture), do not call from event callbacks.

Return values are uniformly int32 error codes:
- 0 success; -13 invalid argument/region/display; -25 output buffer too small (capture writes back required);
- -26 platform not supported (region_below_window is macOS only, virtual is Windows only);
- -30 capture/system failure; -33 missing screen recording permission; -99 FFI panic.

`capture_rgba` output is packed RGBA8, top-left, alpha=255; `stride` may be greater than
`width*4`; the binding layer slices by `stride*height`.
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

# All 6 exports (ABI 1): name -> argtypes (see RESTYPES for restype).
ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "check_permissions": [c.c_char_p, c.c_int32],
    "get_displays": [c.c_char_p, c.c_int32],
    "get_windows": [c.c_char_p, c.c_char_p, c.c_int32],
    "capture_rgba": [
        c.c_char_p,
        c.POINTER(c.c_uint8),
        c.c_int32,
        c.POINTER(c.c_int32),
        c.POINTER(c.c_int32),
        c.POINTER(c.c_int32),
        c.POINTER(c.c_int32),
        c.c_char_p,
        c.c_int32,
    ],
}
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

_OUT_INITIAL = 64 * 1024
_OUT_MAX = 4 * 1024 * 1024
_CAPTURE_INITIAL = 1024 * 1024
_CAPTURE_MAX = 512 * 1024 * 1024
_BUFFER_TOO_SMALL = -25


def _json_bytes(value, name: str = "request"):
    if value is None:
        return None
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def _exported_symbols(path: str):
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_screen_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_screen_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_screen_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class ScreenLib:
    def __init__(self, path=None):
        name = {"macos": "libmspeech_screen.dylib", "linux": "libmspeech_screen.so"}.get(
            platform_os(), "mspeech_screen.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_screen_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_screen_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_screen_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_screen_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def _json_output(self, call, name: str):
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = call(buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(f"mspeech_screen_{name} 输出超过 {size} 字节")
            size = min(size * 2, _OUT_MAX)
        if code != 0:
            raise RuntimeError(
                f"mspeech_screen_{name} failed: {code}: {self.last_error()}")
        text = buf.value.decode("utf-8", "replace")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise RuntimeError(f"mspeech_screen_{name} 返回非法 JSON: {text!r}") from None

    def check_permissions(self) -> dict:
        return self._json_output(
            lambda buf, size: self._lib.mspeech_screen_check_permissions(buf, size),
            "check_permissions")

    def get_displays(self) -> dict:
        return self._json_output(
            lambda buf, size: self._lib.mspeech_screen_get_displays(buf, size),
            "get_displays")

    def get_windows(self, options=None) -> dict:
        req = _json_bytes(options, "options")
        return self._json_output(
            lambda buf, size: self._lib.mspeech_screen_get_windows(req, buf, size),
            "get_windows")

    def capture_rgba(self, request) -> dict:
        """Capture the screen; returns `{"width","height","stride","rgba","meta"}`.

        `request` has the form `{"mode":"display","display_id":N}` /
        `{"mode":"region","display_id":N,"x","y","width","height"}` /
        `region_below_window` (macOS) / `virtual` (Windows).
        If the buffer is too small, grow it per `out_required` and retry, capped at 512MB.
        """
        req = _json_bytes(request)
        capacity = _CAPTURE_INITIAL
        while True:
            buf = (c.c_uint8 * capacity)()
            width = c.c_int32(0)
            height = c.c_int32(0)
            stride = c.c_int32(0)
            required = c.c_int32(0)
            meta_buf = c.create_string_buffer(64 * 1024)
            code = self._lib.mspeech_screen_capture_rgba(
                req, buf, capacity, c.byref(width), c.byref(height),
                c.byref(stride), c.byref(required), meta_buf, len(meta_buf))
            if code == _BUFFER_TOO_SMALL:
                if required.value <= capacity or required.value > _CAPTURE_MAX:
                    raise RuntimeError(
                        f"capture_rgba 缓冲不足 required={required.value}")
                capacity = required.value
                continue
            if code != 0:
                raise RuntimeError(
                    f"mspeech_screen_capture_rgba failed: {code}: {self.last_error()}")
            size = max(stride.value, 0) * max(height.value, 0)
            if size > capacity:
                raise RuntimeError("capture_rgba 返回的 stride/height 非法")
            meta_text = meta_buf.value.decode("utf-8", "replace")
            try:
                meta = json.loads(meta_text) if meta_text else {}
            except ValueError:
                meta = {}
            return {
                "width": width.value,
                "height": height.value,
                "stride": stride.value,
                "rgba": bytes(buf[:size]),
                "meta": meta,
            }
