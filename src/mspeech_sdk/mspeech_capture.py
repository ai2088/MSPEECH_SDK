# -*- encoding: utf-8 -*-
"""mspeech-capture C ABI bindings (system audio capture and mixing: mic / loopback / mix).

Capability interfaces: capture handle `create/start/stop/destroy`, permission query `check_permissions`.

Callback conventions:
- Audio callback `CAPTURE_AUDIO_CB(data, len, user)`: 16k/mono/16bit LE PCM;
  each frame is exactly 320 samples = 640 bytes; `data` is `uint8*`, the pointer is valid only during this callback,
  the caller must copy inside the callback via `c.string_at(data, len)`; **the callback is triggered on the library's internal capture thread**.
- Event callback `CAPTURE_EVENT_CB(json, user)`: `json` is the `c_char_p` of UTF-8 JSON text,
  the pointer is valid only during this callback; when `event_cb` is None events are silently dropped.

Event JSON schema:
`{"action":"capture","event":"started","source":"mic|loopback|mix"}`
`{"action":"capture","event":"stopped","source":"..."}`
`{"action":"capture","event":"error","source":"...","code":-33,"message":"..."}`

`source` values for start: `{"source":"mic|loopback|mix"}`; None / empty string / whitespace-only
→ defaults to mic; invalid JSON / unknown source → -13 (state stays Idle, capture does not start).
Engine error codes passed through: -33 permission (macOS only) / -26 loopback unavailable (macOS <13) / -28 busy / -30 system error.

Threading model and lifecycle: the handle is not thread-safe; `stop` blocks until the worker exits (max 8s) and
after a normal return guarantees no further callbacks; stop while Idle → -21; `destroy` is single-shot (internally
stops first); **calling stop / destroy inside a callback is prohibited**; a detached handle (stop join timed out) can
be safely destroyed, but callbacks may continue afterwards.

Return values are uniformly int32 error codes (the set actually used by this library):
- 0 success; -13 invalid argument (NULL handle/audio callback/output buffer, negative length, invalid config JSON);
- -21 stop called while the handle is not capturing; -25 output buffer too small (zero bytes written); -26 platform unsupported (including
  loopback unavailable on macOS <13); -28 busy; -30 system error; -33 insufficient permission (macOS only); -99 FFI fallback.

Convenience layer error semantics: `check_permissions()` raises RuntimeError on failure; `create`
raises RuntimeError on failure; `start/stop/destroy` return the raw error codes.
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

# PCM audio callback (16k/mono/16bit LE, 640 bytes/frame; pointer valid only during this callback).
CAPTURE_AUDIO_CB = c.CFUNCTYPE(None, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)
# Capture event callback (UTF-8 JSON + NUL; pointer valid only during this callback; may be None to silently drop).
CAPTURE_EVENT_CB = c.CFUNCTYPE(None, c.c_char_p, c.c_void_p)
P = c.c_void_p

# All 8 exports: name -> argtypes (see RESTYPES for restype; symbol prefix mspeech_capture_).
ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "create": [CAPTURE_AUDIO_CB, CAPTURE_EVENT_CB, P, c.POINTER(c.c_void_p)],
    "start": [P, c.c_char_p],
    "stop": [P],
    "stop_ex": [P, c.c_int32],
    "destroy": [P],
    "check_permissions": [c.c_char_p, c.c_int32],
}

# All exports uniformly return int32 error codes.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

# JSON output buffer: starts at 1KB, doubles and retries on -25 (buffer too small, zero bytes written), capped at 64KB
# (permission JSON is only about 70 bytes; the cap leaves headroom).
_OUT_INITIAL = 1024
_OUT_MAX = 64 * 1024
_BUFFER_TOO_SMALL = -25

# Capture source (engine discriminant value).
_SOURCES = ("mic", "loopback", "mix")


def _config_bytes(source, name: str = "source"):
    """Capture source → config_json bytes; None → None (library default is mic).

    - `"mic"` / `"loopback"` / `"mix"` → `{"source": ...}`;
    - any other str is treated as raw JSON text supplied by the caller (must be valid, otherwise the library returns -13);
    - dict → JSON.
    """
    if source is None:
        return None
    if isinstance(source, str):
        if source in _SOURCES:
            return json.dumps({"source": source}).encode("utf-8")
        return source.encode("utf-8")
    if isinstance(source, dict):
        return json.dumps(source, ensure_ascii=False).encode("utf-8")
    raise TypeError(f"{name} must be str or dict, got {type(source).__name__}")


def _exported_symbols(path: str):
    """Enumerate the `mspeech_capture_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_capture_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_capture_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_capture_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class CaptureLib:
    """Load the library + bind argtypes + hold audio/event callback references per handle to prevent GC.

    The handle returned by `create` is a `c_void_p`; both callbacks (audio/event) are owned
    per handle, and the Python side must not release them early (references are removed synchronously on destroy).
    """

    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_capture.dylib",
            "linux": "libmspeech_capture.so",
        }.get(platform_os(), "mspeech_capture.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_capture_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify that the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_capture_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_capture_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_capture_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def check_permissions(self) -> dict:
        """Query permission status.

        Returns `{"microphone":"granted|denied|unknown","screen_capture":...}`;
        `unknown` (undetermined/unqueryable) is treated as unauthorized (-33) in start.
        """
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = self._lib.mspeech_capture_check_permissions(buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_capture_check_permissions 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        if code != 0:
            raise RuntimeError(
                f"capture check_permissions failed: {code}: {self.last_error()}")
        text = buf.value.decode("utf-8", "replace")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise RuntimeError(f"capture check_permissions 返回非法 JSON: {text!r}") from None

    def create(self, audio_cb, event_cb=None, user=None):
        """Register audio/event callbacks and create a capture handle (pure in-memory operation, does not start capture); returns the handle.

        `audio_cb` is required (None is equivalent to a NULL callback, constructing a null pointer with no arguments, and the library returns -13);
        `event_cb` may be None (events are silently dropped); both callbacks must remain valid until destroy
        (this class keeps them alive per handle).
        """
        cb = CAPTURE_AUDIO_CB() if audio_cb is None else CAPTURE_AUDIO_CB(audio_cb)
        # CFUNCTYPE formal parameters do not accept None: a NULL event callback must use a null-pointer instance constructed with no arguments.
        event = CAPTURE_EVENT_CB() if event_cb is None else CAPTURE_EVENT_CB(event_cb)
        handle = c.c_void_p()
        ret = self._lib.mspeech_capture_create(cb, event, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"capture create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side stores the raw function pointer, and the Python side must not release it early.
        self._callbacks[handle.value] = (cb, event)
        return handle

    def start(self, handle, source=None) -> int:
        """Start capture (`source` selects the capture source); returns an error code.

        Before returning 0 the `started` event has already been dispatched; except for the -13 invalid-argument error, failure paths have
        the corresponding `error` event dispatched before returning non-zero. **Calling inside a callback is prohibited** (see module docs).
        """
        return self._lib.mspeech_capture_start(handle, _config_bytes(source))

    def stop(self, handle) -> int:
        """Stop capture (blocks until the worker exits); returns -21 when Idle. **Calling inside a callback is prohibited**."""
        return self._lib.mspeech_capture_stop(handle)

    def stop_ex(self, handle, timeout_ms: int = 0) -> int:
        """Stop capture and return the detached timeout (-12); 0 = library default of 8s, negative values -13."""
        return self._lib.mspeech_capture_stop_ex(handle, timeout_ms)

    def destroy(self, handle) -> int:
        """Destroy the handle (single-shot semantics; automatically stops first if running); synchronously removes callback references."""
        ret = self._lib.mspeech_capture_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)
