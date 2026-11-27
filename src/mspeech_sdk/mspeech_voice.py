# -*- encoding: utf-8 -*-
"""mspeech-voice C ABI bindings (iat/aiui/rtasr/ost; unified JSON event callbacks).

Callback contract: `callback(event_type, json, user)`; `json` is a `c_char_p` of UTF-8 JSON text,
the pointer is valid only during this callback, and the caller must dereference it inside the callback
(e.g. `json.loads`) and save it itself; json is always JSON text (`{}` when there is no payload), never None.

Event JSON schema (see the EVENT_* constants for event_type; field-by-field compatible with Python `cb_fn(dict)`):
- LOG(0)      {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."}
- RESULT(1)   IAT: {"action":"result","status":0|1,"rawText":"...","sn":N,"bg":N,"ed":N};
              streaming final frame appends "iat_stable":true;
              RTASR appends "ls":bool,"spk":"0"
- ERROR(2)    {"action":"error","data":"..."}; OST engine errors append "code":20304 class codes
- PROGRESS(3) {"action":"progress","progress":0..100}
- COMPLETE(4) {"action":"complete","result":{...OST raw query response...}}

Call model: after create, the core thread and dispatch thread are held internally; `start`/`transcribe` return asynchronously,
results are reported via callback; `stop`/`cancel` wait for the session to exit (15s cap); `destroy` shuts down the threads
(can be called from within a callback; joins are deferred internally).
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

VOICE_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
P = c.c_void_p

# Event types (matching Rust VoiceEventKind discriminant values)
EVENT_LOG, EVENT_RESULT, EVENT_ERROR, EVENT_PROGRESS, EVENT_COMPLETE = range(5)

# All 25 exports: name -> argtypes (restype in RESTYPES; aligned parameter-by-parameter with sdk/include/mspeech_voice.h).
ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "set_app_version": [c.c_char_p],
    "iat_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "iat_start": [P],
    "iat_put_audio": [P, c.POINTER(c.c_uint8), c.c_int32],
    "iat_end": [P],
    "iat_stop": [P],
    "iat_destroy": [P],
    "aiui_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "aiui_start": [P],
    "aiui_put_audio": [P, c.POINTER(c.c_uint8), c.c_int32],
    "aiui_end": [P],
    "aiui_stop": [P],
    "aiui_destroy": [P],
    "rtasr_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "rtasr_start": [P],
    "rtasr_put_audio": [P, c.POINTER(c.c_uint8), c.c_int32],
    "rtasr_end": [P],
    "rtasr_stop": [P],
    "rtasr_destroy": [P],
    "ost_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "ost_transcribe": [P, c.c_char_p],
    "ost_cancel": [P],
    "ost_destroy": [P],
}

# All exports uniformly return an int32 error code.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

# Engine kind (kind prefix for create/destroy/put_audio and the __getattr__ convenience entry points).
_KINDS = ("iat", "aiui", "rtasr", "ost")


def _check_kind(kind: str) -> None:
    if kind not in _KINDS:
        raise ValueError(f"unknown kind: {kind!r}; expected one of {_KINDS}")


def _exported_symbols(path: str):
    """Enumerate the `mspeech_voice_*` export names in the library; returns None when nm/dumpbin are unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_voice_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_voice_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class VoiceLib:
    """Load the library + bind argtypes + keep callback references alive to prevent GC (matching the DeviceManagerLib pattern).

    The handle returned by `create` is `c_void_p`; callback ownership is held per handle,
    and the Python side must not release it early (references are removed synchronously on destroy).
    """

    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_voice.dylib",
            "linux": "libmspeech_voice.so",
        }.get(platform_os(), "mspeech_voice.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_voice_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify that the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_voice_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_voice_abi_version()

    def create(self, kind: str, config: dict, callback):
        """kind is one of "iat"/"aiui"/"rtasr"/"ost"; config is a JSON-serializable dict; returns a handle.

        config contains only engine parameters (no auth fields); see sdk/include/mspeech_voice.h for defaults;
        callback signature is `fn(event_type, json, user)`.
        """
        _check_kind(kind)
        cb = VOICE_CB(callback)
        handle = c.c_void_p()
        fn = getattr(self._lib, f"mspeech_voice_{kind}_create")
        ret = fn(json.dumps(config, ensure_ascii=False).encode("utf-8"), cb, None, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"{kind} create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def destroy(self, kind: str, handle) -> int:
        _check_kind(kind)
        ret = getattr(self._lib, f"mspeech_voice_{kind}_destroy")(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def put_audio(self, kind: str, handle, data: bytes) -> int:
        """Copy a chunk of 16k/16bit mono PCM into the queue (may also be called while Idle; cleared on start)."""
        _check_kind(kind)
        buf = (c.c_uint8 * len(data)).from_buffer_copy(data)
        return getattr(self._lib, f"mspeech_voice_{kind}_put_audio")(handle, buf, len(data))

    def callback_count(self) -> int:
        return len(self._callbacks)

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_voice_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def __getattr__(self, item):
        """Convenience method entry points: `iat_start` / `iat_end` / `iat_stop` / `aiui_start` etc.
        map directly to `mspeech_voice_<item>` (including `rtasr_*` / `ost_transcribe` /
        `ost_cancel`); an unknown kind prefix raises AttributeError and hints at the valid values."""
        if item.startswith("_"):
            raise AttributeError(item)
        fn = getattr(self._lib, f"mspeech_voice_{item}", None)
        if fn is None:
            kind = item.partition("_")[0]
            if kind and kind not in _KINDS:
                raise AttributeError(f"unknown kind: {kind!r}; expected one of {_KINDS}")
            raise AttributeError(item)
        return fn
