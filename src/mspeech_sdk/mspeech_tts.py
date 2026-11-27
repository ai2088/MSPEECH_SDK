# -*- encoding: utf-8 -*-
"""mspeech-tts C ABI bindings (speakers / synthesis only / synthesize and play; dual event + audio callbacks).

Callback contract:
- Event callback `event_cb(kind, json, user)`: `json` is a `c_char_p` of UTF-8 JSON text,
  the pointer is valid only during this callback; the caller must dereference it inside the callback (e.g. `json.loads`) and save it itself;
  `json` is always JSON text (`{}` when there is no payload) and is never None.
- Audio callback `audio_cb(data, len, user)`: triggered only in `start` (synthesis only) mode; `data` is
  a `uint8*` of L16/16kHz/16bit/mono PCM, the pointer is valid only during this callback; the caller must
  copy it inside the callback with `c.string_at(data, len)`; when `audio_cb` is None, PCM is silently discarded.

Event JSON schema (see the TTS_EVENT_* constants for kind, ABI 2):
- LOG(0)              {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."}
- ERROR(1)            {"action":"error","data":"...","code":N,
                        "stream_id":N,"source":"text|pcm","device_id":"...","fatal":bool}
- PLAYBACK_STATE(2)   {"action":"playback_state","state":"started|paused|resumed|
                        completed|stopped","played_ms":N,"total_ms":N,
                        "stream_id":N,"source":"text|pcm","device_id":"..."}
- SEGMENT_PROGRESS(3) {"action":"segment_progress","segment":i,"total":n}
- COMPLETE(4)         {"action":"complete","segments":n,"audio_ms":N} (start only)
- DEVICE(5)           {"action":"device","event":"lost|changed","id":"...",
                        "name":"...","is_default":bool,"reason":"..."}

Calling model: after create, the core thread and dispatch thread are held internally; `start`/`play`/`audition` are synchronous
calls (may block for several seconds: authentication / speaker list fetch), with results reported via callbacks; `stop` waits for the session
to converge (upper bound 15s); `destroy` may be called from within a callback (deferred join internally). Inside callbacks you may call
`pause_playback`/`resume_playback` and `destroy`; synchronous blocking interfaces must not be called.
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

# Event callback (see TTS_EVENT_* for kind) / audio callback (the PCM uint8* pointer is valid only during this callback).
TTS_EVENT_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
TTS_AUDIO_CB = c.CFUNCTYPE(None, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)
P = c.c_void_p

# Event types (matching the Rust TtsEventKind discriminant values)
(
    TTS_EVENT_LOG,
    TTS_EVENT_ERROR,
    TTS_EVENT_PLAYBACK_STATE,
    TTS_EVENT_SEGMENT_PROGRESS,
    TTS_EVENT_COMPLETE,
    TTS_EVENT_DEVICE,
) = range(6)

# All 21 exports: name -> argtypes (see RESTYPES for restype; symbol prefix mspeech_tts_).
ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "set_app_version": [c.c_char_p],
    "get_speakers_json": [c.c_char_p, c.c_char_p, c.c_int32],
    "create": [c.c_char_p, TTS_EVENT_CB, TTS_AUDIO_CB, P, c.POINTER(c.c_void_p)],
    "start": [P, c.c_char_p],
    "play": [P, c.c_char_p],
    "audition": [P, c.c_int32, c.c_char_p],
    "pause_playback": [],
    "resume_playback": [],
    "stop": [P],
    "destroy": [P],
    "get_output_devices_json": [c.c_char_p, c.c_char_p, c.c_int32],
    "set_output_device": [c.c_char_p],
    "get_playback_state_json": [c.c_char_p, c.c_int32],
    "pcm_stream_open": [P, c.c_char_p, c.POINTER(c.c_uint64)],
    "pcm_stream_write": [P, c.c_uint64, c.c_char_p, c.c_int32, c.c_int32],
    "pause_stream": [P, c.c_uint64],
    "resume_stream": [P, c.c_uint64],
    "stop_stream": [P, c.c_uint64],
    "stop_playback": [],
}

# All exports uniformly return an int32 error code.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

# Output buffer for synchronous interfaces: starts at 64KB, doubles and retries on -25 (insufficient buffer), up to 1MB.
_OUT_INITIAL = 64 * 1024
_OUT_MAX = 1024 * 1024
_BUFFER_TOO_SMALL = -25


def _utf8(value, name: str) -> bytes:
    """Strictly encode to a UTF-8 byte string (raises TypeError for non-str, avoiding None silently becoming b"None")."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str, got {type(value).__name__}")
    return value.encode("utf-8")


def _json_bytes(value, name: str):
    """dict -> UTF-8 JSON; str -> UTF-8; None -> None (left to the library-side default value/NULL)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def _exported_symbols(path: str):
    """Enumerate the `mspeech_tts_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_tts_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_tts_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_tts_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class TtsLib:
    """Load the library + bind argtypes + hold event/audio callback references per handle to prevent GC.

    The handle returned by `create` is `c_void_p`; both callbacks (event/audio) are owned per handle
    and must not be released early on the Python side (references are removed synchronously on destroy).
    """

    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_tts.dylib",
            "linux": "libmspeech_tts.so",
        }.get(platform_os(), "mspeech_tts.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_tts_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_tts_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_tts_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_tts_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def get_speakers_json(self, request=None):
        """Synchronously fetch the speaker configuration JSON; returns `(code, dict)`.

        `request` is a dict/JSON text or None (default request); the output buffer starts at 64KB, `-25`
        (insufficient buffer) doubles and retries up to 1MB; network failures are absorbed by the library's built-in 20-speaker fallback (still returns 0).
        """
        req = _json_bytes(request, "request")
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = self._lib.mspeech_tts_get_speakers_json(req, buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_tts_get_speakers_json 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        text = buf.value.decode("utf-8", "replace")
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            payload = {}
        return code, payload

    def _json_output(self, call, name: str):
        """Call a `char* + int32_t` JSON output interface; doubles and retries on -25, returns (code, dict)."""
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = call(buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"{name} 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        text = buf.value.decode("utf-8", "replace")
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            payload = {}
        return code, payload

    def get_output_devices_json(self, request=None):
        """Enumerate output devices JSON (including the synthesized `default` and the current selection); returns (code, dict)."""
        req = _json_bytes(request, "request")
        return self._json_output(
            lambda buf, size: self._lib.mspeech_tts_get_output_devices_json(req, buf, size),
            "mspeech_tts_get_output_devices_json")

    def set_output_device(self, device_id=None) -> int:
        """Set the process-level output device; None/empty string/"default" falls back to the system default."""
        payload = None if device_id is None else _utf8(device_id, "device_id")
        return self._lib.mspeech_tts_set_output_device(payload)

    def get_playback_state_json(self):
        """Synchronous playback status JSON: `{"active": bool, ...}`."""
        return self._json_output(
            lambda buf, size: self._lib.mspeech_tts_get_playback_state_json(buf, size),
            "mspeech_tts_get_playback_state_json")

    def create(self, config=None, event_cb=None, audio_cb=None, user=None):
        """Create a TTS handle; `event_cb` is required, `audio_cb` is needed only in start mode (may be None).

        `config` is a dict/JSON text or None (default `{"speed":50,"volume":50,"pitch":50}`);
        `user` is passed through as `c_void_p` to the third callback argument; returns the handle.
        """
        cb = TTS_EVENT_CB(event_cb)
        audio = None if audio_cb is None else TTS_AUDIO_CB(audio_cb)
        handle = c.c_void_p()
        ret = self._lib.mspeech_tts_create(
            _json_bytes(config, "config"), cb, audio, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"tts create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side stores the raw function pointers; the Python side must not release them early.
        self._callbacks[handle.value] = (cb, audio)
        return handle

    def start(self, handle, request) -> int:
        """Synthesis only: PCM is returned via the audio callback (not played); the request contains text + speaker_index/vcn."""
        return self._lib.mspeech_tts_start(handle, _json_bytes(request, "request"))

    def play(self, handle, request) -> int:
        """Synthesize and play (library-internal global player, automatically preempts current playback)."""
        return self._lib.mspeech_tts_play(handle, _json_bytes(request, "request"))

    def audition(self, handle, speaker_index: int, text=None) -> int:
        """Audition a speaker; when `text` is None, that speaker's audition_text is used."""
        payload = None if text is None else _utf8(text, "text")
        return self._lib.mspeech_tts_audition(handle, int(speaker_index), payload)

    def pause_playback(self) -> int:
        return self._lib.mspeech_tts_pause_playback()

    def resume_playback(self) -> int:
        return self._lib.mspeech_tts_resume_playback()

    def stop(self, handle) -> int:
        """Stop this handle (returns -21 when there is neither synthesis nor playback)."""
        return self._lib.mspeech_tts_stop(handle)

    def stop_playback(self) -> int:
        """Globally stop the current playback session (text or PCM); returns -21 when there is no playback."""
        return self._lib.mspeech_tts_stop_playback()

    def pcm_stream_open(self, handle, config=None) -> int:
        """Open a handle-level PCM stream, returns stream_id; config defaults to 16k/mono/s16le/default.

        Returns 0 on failure (read the error code via last_error).
        """
        stream_id = c.c_uint64(0)
        ret = self._lib.mspeech_tts_pcm_stream_open(
            handle, _json_bytes(config, "config"), c.byref(stream_id))
        if ret != 0:
            raise RuntimeError(
                f"pcm_stream_open failed: {ret}: {self.last_error()}")
        return stream_id.value

    def pcm_stream_write(self, handle, stream_id: int, data: bytes, is_last: bool = False) -> int:
        """Push interleaved s16le PCM; `is_last=True` (may be empty) marks the end of the source."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"data must be bytes, got {type(data).__name__}")
        payload = bytes(data)
        return self._lib.mspeech_tts_pcm_stream_write(
            handle, int(stream_id), payload, len(payload), 1 if is_last else 0)

    def pause_stream(self, handle, stream_id: int) -> int:
        return self._lib.mspeech_tts_pause_stream(handle, int(stream_id))

    def resume_stream(self, handle, stream_id: int) -> int:
        return self._lib.mspeech_tts_resume_stream(handle, int(stream_id))

    def stop_stream(self, handle, stream_id: int) -> int:
        return self._lib.mspeech_tts_stop_stream(handle, int(stream_id))

    def destroy(self, handle) -> int:
        """Release the handle (single call; may be called from within a callback); synchronously removes the event/audio callback references."""
        ret = self._lib.mspeech_tts_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)
