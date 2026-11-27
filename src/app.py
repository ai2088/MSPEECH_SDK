# -*- encoding: utf-8 -*-
"""MSpeech SDK interactive UI demo (tkinter).

On startup it automatically loads the dynamic library and creates the device_manager, then automatically scans/connects/handshakes/authenticates;
the left side lists devices grouped by "receiver / device", and the right side shows details and settable properties of the selected device.

Usage:
    python src/app.py                              # load sdk by default
    python src/app.py --sdk-dir /path/to/mspeech_sdk
    UIDEMO_PCM_DUMP=1 python src/app.py            # additionally dump each session's PCM to logs/pcm_*.wav (as evidence)
"""
from __future__ import annotations

import argparse
import ctypes as c
import itertools
import json
import os
import pathlib
import queue
import sys
import threading
import time
import tkinter as tk
import wave
from array import array
from tkinter import colorchooser, filedialog, messagebox, ttk
from urllib.parse import urlparse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from constants import (
    ACTION_AUTHENTICATION,
    ACTION_BATTERY,
    ACTION_GET_UNSYNCED_FILE_COUNT,
    ACTION_SET_FTP_TRANSFER,
    BREATH_MODE_DEFAULT_COLORS,
    CLIPBOARD_DELIVER_SECONDS,
    CLIPBOARD_MODES,
    CLIPBOARD_PNG_FILETYPES,
    CLIPBOARD_POST_ACTIONS,
    CONN_LABELS,
    DEFAULT_LED_BRIGHTNESS,
    DEFAULT_LIGHT_DURATION,
    DONGLE_SCAN_MS,
    DONGLE_SCAN_RSSI,
    DPI_OPTIONS,
    EVENT_BLE_REMOVED,
    EVENT_DISCONNECT,
    EVENT_INT64_CODES,
    EVENT_JSON_CODES,
    EVENT_KEY_DOWN,
    EVENT_KEY_UP,
    EVENT_LABELS,
    EVENT_LOG_MAX_ROWS,
    EVENT_PCM_DATA,
    EVENT_USB_HOTPLUG,
    EVENT_USB_MANAGER_CONNECTED,
    EVENT_USB_MANAGER_SCAN,
    FIELD_LABELS,
    LED_BRIGHTNESS_FACTORS,
    LED_BRIGHTNESS_LEVEL_TO_LABEL,
    LED_BRIGHTNESS_LEVEL_TO_RGB,
    LED_BRIGHTNESS_LEVELS,
    LED_BRIGHTNESS_RGB_TO_LEVEL,
    LATE_FINAL_GRACE_SECS,
    LIGHT_EFFECT_LABELS,
    LIGHT_EFFECTS,
    MEETING_AUDIO_SOURCES,
    MEETING_EXPORT_GLOB,
    MEETING_EXPORT_KEEP,
    MEETING_LANGUAGES,
    MEETING_ROLE_TYPES,
    OCR_EVENT_COMPLETE,
    OCR_EVENT_ERROR,
    OCR_EVENT_PAGE,
    OCR_IMAGE_FILETYPES,
    OCR_IMAGE_SUFFIXES,
    OCR_LOG_MAX_LINES,
    OCR_MODE_DOCUMENT,
    OCR_MODE_GENERAL,
    OCR_MODE_TABLE,
    OCR_MODE_TRANSLATE,
    OCR_MODES,
    OCR_STATE_CANCELLING,
    OCR_STATE_IDLE,
    OCR_STATE_LABELS,
    OCR_STATE_RUNNING,
    OCR_TABLE_EXPORT_GLOB,
    OCR_TABLE_EXPORT_KEEP,
    OCR_TRANSLATE_TARGETS,
    POLLING_RATE_OPTIONS,
    PAIRED_STATE_LABELS,
    RECEIVER_FIELD_LABELS,
    REFRESH_POLL_INTERVAL_MS,
    REFRESH_WATCH_SECONDS,
    REMOVE_PENDING_TTL_SECONDS,
    SELECTION_EVENT_LOG_MAX_LINES,
    SELECTION_EVENT_TEXT_LIMIT,
    SELECTION_PERMISSION_HINT,
    SELECTION_TRANSLATE_TO,
    SIDE_KEY_FUNCS,
    SIDE_KEY_INDEXES,
    TYPE_LABELS,
    TTS_DEFAULT_TEXT,
    TTS_DUMP_GLOB,
    TTS_DUMP_MAX_BYTES,
    TTS_EVENT_COMPLETE,
    TTS_EVENT_ERROR,
    TTS_EVENT_PLAYBACK_STATE,
    TTS_EVENT_SEGMENT_PROGRESS,
    TTS_FILTER_ALL,
    TTS_GENDER_LABELS,
    TTS_LOG_MAX_LINES,
    TTS_PARAM_DEFAULTS,
    TTS_PARAM_LABELS,
    TTS_STATE_IDLE,
    TTS_STATE_LABELS,
    TTS_STATE_LOADING,
    TTS_STATE_PAUSED,
    TTS_STATE_PLAYING,
    TTS_STATE_STOPPING,
    TTS_STATE_SYNTHESIZING,
    TRANSFER_DEFAULT_APP_DIR,
    TRANSFER_DOWNLOAD_SUBDIR,
    TRANSFER_LOG_MAX_LINES,
    TRANSFER_MODE_WIFI,
    TRANSFER_MODES,
    TRANSFER_STATE_CANCELLING,
    TRANSFER_STATE_IDLE,
    TRANSFER_STATE_RUNNING,
    UI_DRAIN_INTERVAL_MS,
    VOICE_EVENT_ERROR,
    VOICE_EVENT_RESULT,
    VOICE_KEY_DICTATION,
    VOICE_KEY_TRANSLATE,
    VOICE_LANGUAGES,
    VOICE_LOG_LINE_LIMIT,
    VOICE_LOG_MAX_LINES,
    VOICE_TRANSLATE_FROM,
    VOICE_TRANSLATE_TO,
    meeting_export_line_text,
    meeting_speaker_text,
    meeting_time_text,
    ocr_error_label,
    ocr_excel_bytes,
    transfer_button_states,
    transfer_channel_app_dir,
    transfer_default_dir,
    transfer_event_line,
    transfer_home_root,
    transfer_status_text,
    voice_engine_config,
    voice_language,
)
from sdk_loader import (
    CaptureLib,
    ClipboardLib,
    DeviceManagerLib,
    DmConfig,
    OcrLib,
    SelectionLib,
    TransferLib,
    TranslatorLib,
    TtsLib,
    VoiceLib,
    device_ready_keys,
    has_ble_library,
    join_translation,
    mac_str_to_bytes,
)


def device_display_name(key: str, snapshot: dict) -> str:
    """List display name: `{pno}_{mac}` (e.g. `1044_FF49XXXXXXXX`); falls back to key when missing."""
    receiver = snapshot.get("receiver") or {}
    pno = snapshot.get("product_no") or receiver.get("dongle_product_no")
    mac = (
        snapshot.get("mac")
        or receiver.get("dongle_mac")
        or (key.split("#", 1)[1] if "#" in key else key)
    )
    compact = str(mac).replace(":", "").replace("-", "").upper()
    if pno is None:
        return key
    return f"{pno}_{compact}"


def should_query_unsynced_file_count(snapshot: dict) -> bool:
    return str((snapshot or {}).get("product_no") or "").strip() in (
        UNSYNCED_FILE_COUNT_PRODUCT_NOS)


def receiver_key_of(key: str) -> str:
    """Receiver part of a session key: `"4#aabbcc"` → `"4"`; returned as-is when there is no suffix."""
    return key.split("#", 1)[0]


def key_mac_suffix(key: str) -> str:
    """MAC suffix of a session key: `"4#ffeeddccbbaa"` → `"ffeeddccbbaa"`; returns an empty string when there is no suffix."""
    return key.split("#", 1)[1] if "#" in key else ""


def _event_bytes_text(raw: bytes) -> str:
    if not raw:
        return "—"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.hex(" ")
    return text if text.isprintable() else raw.hex(" ")


def _name_and_mac(name: str, mac: str) -> str:
    if name and mac:
        return f"{name} ({mac})"
    return name or (f"({mac})" if mac else "—")


def event_payload_text(code: int, raw: bytes) -> str:
    """Event payload → display text (numeric events as 8-byte little-endian i64, JSON events rendered by field)."""
    if code in EVENT_JSON_CODES:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return _event_bytes_text(raw)
        if not isinstance(payload, dict):
            return str(payload)
        mac = str(payload.get("mac") or "")
        name = str(payload.get("device_name") or "")
        if code == EVENT_USB_MANAGER_SCAN:
            return f"扫描到 {_name_and_mac(name, mac)}"
        if code == EVENT_USB_MANAGER_CONNECTED:
            state = payload.get("state")
            state_text = PAIRED_STATE_LABELS.get(state, f"state={state}")
            return f"{state_text} {_name_and_mac(name, mac)}"
        if code == EVENT_DISCONNECT:
            return f"断开 {_name_and_mac(name, mac)}"
        return json.dumps(payload, ensure_ascii=False)
    if code in EVENT_INT64_CODES and len(raw) >= 8:
        value = int.from_bytes(raw[:8], "little", signed=True)
        if code == ACTION_BATTERY:
            # Battery level is reported in mV (Assistant5 get_battery_level semantics): ≥5000 means charging.
            return f"{value} mV" + ("（充电中）" if value >= 5000 else "")
        if code in (EVENT_KEY_DOWN, EVENT_KEY_UP):
            return f"按键索引 {value}"
        if code == ACTION_GET_UNSYNCED_FILE_COUNT:
            return f"未同步文件 {value} 个"
        return str(value)
    return _event_bytes_text(raw)


def describe_event(code: int, addr: str, raw: bytes, device_name: str | None = None):
    """Device-initiated event → `(event label, device, payload text)` (for the event panel display)."""
    label = EVENT_LABELS.get(code, f"事件码 0x{code:02X}" if code >= 0 else str(code))
    device = device_name or addr or "—"
    return label, device, event_payload_text(code, raw)


def format_lib_log_line(ts: float, source: str, text: str,
                        limit: int = VOICE_LOG_LINE_LIMIT) -> str:
    """`[HH:MM:SS.mmm] [source] <flattened to one line and truncated>`."""
    stamp = time.strftime("%H:%M:%S", time.localtime(ts)) + f".{int(ts % 1 * 1000):03d}"
    single = str(text).replace("\r", "\\r").replace("\n", "\\n")
    if len(single) > limit:
        single = single[:limit] + "…"
    return f"[{stamp}] [{source}] {single}"


def trim_log_lines(line_count: int, keep: int) -> int:
    return line_count - keep if line_count > keep else 0


LOG_DIR = pathlib.Path(__file__).resolve().parent / "logs"
LOG_FILE = LOG_DIR / "voice_debug.log"
LOG_FILE_MAX_BYTES = 5 * 1024 * 1024
# Engine (mspeech-voice) staged debug logging: env is setdefault'ed when the app starts (see _load_sdk).
ENGINE_DEBUG_LOG_NAME = "voice_engine_debug.log"
_log_file_lock = threading.Lock()

# PCM level instrumentation and recording dumps (diagnostics only; instrumentation only by default, dumping requires UIDEMO_PCM_DUMP=1).
PCM_WINDOW_FRAMES = 50   # Cut a level window every 50 frames (a frame is ~20ms → ~1s)
PCM_WINDOW_MAX = 120     # Maximum number of windows retained per session (oldest dropped when exceeded, preventing unbounded memory)
PCM_SAMPLE_RATE = 16000  # Device recording sample rate (WAV header for dumps)
PCM_DUMP_KEEP = 20       # Number of recent dump WAVs to retain (oldest deleted by mtime when exceeded)
PCM_DUMP_MAX_BYTES = 50 * 1024 * 1024  # Cumulative per-session dump cap (truncated when exceeded, keeping worst-case disk writes bounded)
PCM_DUMP_ENV = "UIDEMO_PCM_DUMP"

# The unsynced-file-count API is used only by the device models below; the receiver PNO cannot substitute for the sub-device model.
UNSYNCED_FILE_COUNT_PRODUCT_NOS = frozenset({"1042"})

# Meeting page: timer refresh interval and the upper bound for waiting on shutdown when closing the window (rtasr stop ≤15s + destroy margin).
MEETING_TICK_MS = 1000
MEETING_CLOSE_WAIT_SECS = 20.0

# OCR page: upper bound for waiting on the worker to finish when closing the window (margin for document destroy/synchronous calls; after timeout the daemon
# worker only operates on the OCR library and in-memory queues, no longer touching dm/Tk).
OCR_CLOSE_WAIT_SECS = 10.0


def append_debug_log(line: str) -> None:
    """Thread-safe debug log append (single rotation when over the limit; IO failures are silent)."""
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with _log_file_lock:
            if LOG_FILE.exists() and LOG_FILE.stat().st_size > LOG_FILE_MAX_BYTES:
                LOG_FILE.replace(LOG_FILE.parent / (LOG_FILE.name + ".1"))
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        pass


def rotate_engine_debug_log() -> None:
    """Engine debug log startup rotation: single `.1` when over the limit (reuses the voice_debug rotation pattern; IO failures are silent)."""
    path = LOG_DIR / ENGINE_DEBUG_LOG_NAME
    try:
        with _log_file_lock:
            if path.exists() and path.stat().st_size > LOG_FILE_MAX_BYTES:
                path.replace(path.parent / (path.name + ".1"))
    except OSError:
        pass


def enable_engine_debug_log() -> None:
    """Start engine staged debug logging: setdefault does not override explicit user settings; the old file is rotated first."""
    os.environ.setdefault("MSPEECH_VOICE_DEBUG", "1")
    os.environ.setdefault("MSPEECH_VOICE_DEBUG_LOG", str(LOG_DIR / ENGINE_DEBUG_LOG_NAME))
    rotate_engine_debug_log()


def _log_tag_for(source: str) -> str:
    return {"voice": "log_voice", "mt": "log_mt", "api": "log_api",
            "key": "log_api", "session": "log_api", "final": "log_mt",
            "net": "log_api", "pcm": "log_api", "tts": "log_tts",
            "rtasr": "log_rtasr", "rtasr_err": "log_rtasr_err",
            "rtasr_api": "log_rtasr_api",
            "ocr": "log_ocr", "ocr_err": "log_ocr_err",
            "ocr_api": "log_ocr_api",
            "error": "log_err"}.get(source, "log_api")


def pcm_stats_text(session: dict) -> str:
    """Session PCM stats: `frames=N bytes=N put_err=N late_dropped=M`."""
    return (f"frames={session.get('frames', 0)} bytes={session.get('bytes', 0)} "
            f"put_err={session.get('put_err', 0)} late_dropped={session.get('late_dropped', 0)}")


def pcm_stats_update(ss: int, n: int, peak: int, raw: bytes):
    """Accumulate a chunk of int16 PCM: returns `(sum of squares, sample count, peak absolute value)`.

    Native little-endian (array("h")) matches the device PCM byte order; a trailing byte is ignored for odd lengths.
    """
    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    for sample in samples:
        ss += sample * sample
        n += 1
        magnitude = -sample if sample < 0 else sample
        if magnitude > peak:
            peak = magnitude
    return ss, n, peak


def pcm_rms(ss: int, n: int) -> int:
    """Energy root mean square (rounded); 0 when there are no samples."""
    if n <= 0:
        return 0
    return int((ss / n) ** 0.5)


def pcm_energy_text(stats: dict) -> str:
    """Energy instrumentation: `energy rms=.. peak=.. windows=[..]` (appends ` windows+` / ` dump=truncated` when truncated)."""
    windows = ",".join(str(pcm_rms(ss, n)) for ss, n in stats.get("pcm_windows") or [])
    text = (f"energy rms={pcm_rms(stats.get('pcm_ss', 0), stats.get('pcm_n', 0))} "
            f"peak={stats.get('pcm_peak', 0)} windows=[{windows}]")
    if stats.get("windows_truncated"):
        text += " windows+"
    if stats.get("dump_truncated"):
        text += " dump=truncated"
    return text


def pcm_dump_enabled() -> bool:
    """Recording dump switch: env `UIDEMO_PCM_DUMP=1`."""
    return os.environ.get(PCM_DUMP_ENV) == "1"


def prune_pcm_dumps(directory=None, keep=PCM_DUMP_KEEP, pattern="pcm_*.wav") -> None:
    """Retain the most recent keep WAV files matching `pattern` (oldest deleted by mtime); failures are silent.

    `pattern` defaults to `pcm_*.wav` (voice page recording dumps); TTS synthesis dumps pass
    `TTS_DUMP_GLOB` (`tts_[0-9]*.wav`, excluding `tts_selftest_*.wav`), reusing the same pruning pattern.
    """
    root = pathlib.Path(directory) if directory is not None else LOG_DIR
    try:
        files = sorted(root.glob(pattern), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for stale in (files[:-keep] if keep > 0 else files):
        try:
            stale.unlink()
        except OSError:
            pass


def paired_entries(receiver_key: str, devices: dict, paired: dict):
    """Receiver paired-device view: `(view, labels)`.

    `view` maps iid → entry (`mac`/`key`/`name`/`connected`), `labels` maps iid → display text.
    The union = Ready sub-sessions (currently connected, with a full snapshot) ∪ the receiver event pairing table (including offline devices);
    relying only on the session list would make "paired but currently offline" devices impossible to list/remove.
    """
    view: dict[str, dict] = {}
    labels: dict[str, str] = {}
    for key, snap in sorted(devices.items()):
        if key == receiver_key:
            continue
        if (snap.get("receiver") or {}).get("receiver_addr") != receiver_key:
            continue
        name = device_display_name(key, snap)
        view[key] = {"key": key, "mac": key_mac_suffix(key), "name": name,
                     "state": 1, "connected": True}
        labels[key] = f"{name}  [已连接]"
    for mac, info in sorted((paired.get(receiver_key) or {}).items()):
        iid = f"{receiver_key}#{mac}"
        if iid in view:
            continue
        name = info.get("device_name") or mac
        state = info.get("state", 0)
        label = PAIRED_STATE_LABELS.get(state, "已配对")
        view[iid] = {"key": None, "mac": mac, "name": name,
                     "state": state, "connected": False}
        labels[iid] = f"{name}  [{label}]"
    return view, labels


def build_label_text(info: dict) -> str:
    """Build info → status bar text: `mspeech v0.1.0` (appends `(env)` when overridden by an environment variable at runtime)."""
    if not isinstance(info, dict) or not info.get("channel"):
        return ""
    text = f"{info['channel']} v{info.get('version') or '?'}"
    if info.get("overridden_by_env"):
        text += " (env)"
    return text


# Repository channel config (display value for the default download directory on the quick-transfer page; aligned with the library-side default computation).
CHANNELS_FILE = pathlib.Path(__file__).resolve().parent / "config" / "channels.json"


def load_channels_config(path=None):
    """Read `src/config/channels.json`; missing/corrupt → {} (the default directory falls back to `.Assistant5`)."""
    try:
        return json.loads(
            (pathlib.Path(path) if path is not None else CHANNELS_FILE)
            .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def effective_channel_id(channels_file, build_info=None):
    """Effective channel: `MSPEECH_CHANNEL` (must exist in the config) takes priority, otherwise `build_info["build_channel"]`
    (the compile-time channel, consistent with the env→BUILD_CHANNEL resolution in the library's `channel::channel_id()`),
    finally falling back to `channels.json default_channel`.
    """
    channels = (channels_file or {}).get("channels") or {}
    env_channel = (os.environ.get("MSPEECH_CHANNEL") or "").strip()
    if env_channel and env_channel in channels:
        return env_channel
    build_channel = ""
    if isinstance(build_info, dict):
        build_channel = str(build_info.get("build_channel") or "").strip()
    if build_channel:
        return build_channel
    return str((channels_file or {}).get("default_channel") or "mspeech").strip() or "mspeech"


def transfer_default_download_dir(channels_file=None, env=None, build_info=None):
    """Default download directory for the quick-transfer page (display value, consistent with the default computation in the library's config.rs).

    Channel resolution = runtime `MSPEECH_CHANNEL` + compile-time `build_info["build_channel"]`
    (see `effective_channel_id`); home root: Windows `%APPDATA%`, otherwise `$HOME`,
    falling back to the expanded `~` when missing.
    """
    if channels_file is None:
        channels_file = load_channels_config()
    env = os.environ if env is None else env
    is_windows = sys.platform.startswith("win")
    app_dir = transfer_channel_app_dir(
        channels_file, effective_channel_id(channels_file, build_info))
    home = transfer_home_root(env, is_windows) or os.path.expanduser("~")
    return transfer_default_dir(app_dir, home, is_windows)


def scale_color(color, level) -> list[int]:
    """Scale RGB by brightness level (Assistant5 semantics: low ×1/3, medium ×2/3, high ×1)."""
    factor = LED_BRIGHTNESS_FACTORS.get(level, 1.0)
    return [int(max(0, min(255, int(v))) * factor) for v in color[:3]]


def build_led_payload(led_type: int, level: int, colors: list[list[int]]):
    """Build `set_led_rgb` arguments `(led_type, duration, rgb_bytes)`.

    Matches Assistant5 device_handler:
    - off (0): duration=0, no color data;
    - solid (1): duration=0, 1 color;
    - breathing (3): duration=3000, at most 2 colors (degenerates to 1 when both colors are the same).
    """
    if led_type == 0:
        return led_type, 0, b""
    if led_type == 3:
        picks = [list(color[:3]) for color in colors[:2]]
        if len(picks) == 2 and picks[0] == picks[1]:
            picks = picks[:1]
        rgb = [byte for color in picks for byte in scale_color(color, level)]
        return led_type, DEFAULT_LIGHT_DURATION, bytes(rgb)
    rgb = scale_color(colors[0], level) if colors else []
    return led_type, 0, bytes(rgb)


def theme_brightness_level(theme):
    """theme.rgb level value (255/170/85) → logical brightness level 2/1/0; returns None when unknown."""
    if not isinstance(theme, dict):
        return None
    return LED_BRIGHTNESS_RGB_TO_LEVEL.get(theme.get("brightness"))


def theme_primary_color(theme):
    """Primary color of theme (after removing the brightness encoding); returns None when it cannot be parsed."""
    if not isinstance(theme, dict):
        return None
    rgb = theme.get("rgb")
    if not isinstance(rgb, list) or len(rgb) < 3:
        return None
    level = theme_brightness_level(theme)
    marker = LED_BRIGHTNESS_LEVEL_TO_RGB.get(level)
    if marker in (85, 170):
        rgb = [255 if v == marker else v for v in rgb[:3]]
    return [int(v) for v in rgb[:3]]


def tts_button_states(state: str) -> dict:
    """TTS control button state machine → `{button: "normal"|"disabled"}`.

    State transitions (event-driven, see `_drain_tts_events` / `_tts_done`):
      idle → preview/synthesize-to-disk/play available;
      loading (fetching voices)/stopping → all disabled;
      synthesizing (synthesis only) → can stop;
      playing → can stop/pause; paused → can stop/resume.
    """
    enabled = {
        "audition": state == TTS_STATE_IDLE,
        "synth": state == TTS_STATE_IDLE,
        "play": state == TTS_STATE_IDLE,
        "pause": state == TTS_STATE_PLAYING,
        "resume": state == TTS_STATE_PAUSED,
        "stop": state in (TTS_STATE_SYNTHESIZING, TTS_STATE_PLAYING, TTS_STATE_PAUSED),
    }
    return {name: ("normal" if on else "disabled") for name, on in enabled.items()}


MEETING_STATE_IDLE = "idle"
MEETING_STATE_RUNNING = "running"
MEETING_STATE_STOPPING = "stopping"

MEETING_STATE_LABELS = {
    MEETING_STATE_IDLE: "Idle",
    MEETING_STATE_RUNNING: "转写中",
    MEETING_STATE_STOPPING: "停止中",
}


def meeting_button_states(state: str) -> dict:
    """Meeting control button state machine → `{button: "normal"|"disabled"}`."""
    return {
        "start": "normal" if state == MEETING_STATE_IDLE else "disabled",
        "stop": "normal" if state == MEETING_STATE_RUNNING else "disabled",
        "export": "normal" if state == MEETING_STATE_IDLE else "disabled",
    }


def meeting_start_guard(voice_session, device_ready, lib_available):
    """Returns None=allowed; otherwise returns the rejection reason (used for the status line hint)."""
    if not lib_available:
        return "语音库不可用，无法开始会议转写"
    if voice_session is not None:
        return "语音会话进行中，请先结束再开始会议转写"
    if not device_ready:
        return "设备未就绪，无法开始会议转写"
    return None


def meeting_row_from_event(msg: dict):
    """RTASR result message → segment list row `(time mm:ss, speaker, text)`."""
    return (meeting_time_text(msg.get("bg", 0)),
            meeting_speaker_text(msg.get("spk")),
            str(msg.get("rawText") or ""))


def meeting_speaker_tag(speaker_text: str) -> str:
    """Speaker display name → colored tag (cycles spk1/spk2/spk3 by index)."""
    digits = "".join(ch for ch in str(speaker_text) if ch.isdigit())
    index = (int(digits) - 1) % 3 + 1 if digits else 1
    return f"spk{index}"


def meeting_export_text(rows) -> str:
    """List of `(rendered time, rendered speaker, text)` → exported text (unified line format + newlines)."""
    return "".join(meeting_export_line_text(t, spk, text) + "\n"
                   for (t, spk, text) in rows)


def meeting_connection_matches(addr, code, addr_s, raw) -> bool:
    """Whether a disconnect event matches the given conference device address (0x43 matched by receiver + mac suffix)."""
    if code == EVENT_DISCONNECT:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = {}
        mac = str(payload.get("mac") or "")
        return (receiver_key_of(addr) == addr_s
                and (not mac or key_mac_suffix(addr) == mac))
    if code == EVENT_USB_HOTPLUG:
        return receiver_key_of(addr) == addr_s
    if code == EVENT_BLE_REMOVED:
        return addr == addr_s
    return False


def meeting_source_value(value) -> str:
    """Conference "Audio Source" dropdown label/raw value → capture source value (unknown falls back to mic)."""
    if value in ("mic", "loopback", "mix"):
        return value
    for label, source in MEETING_AUDIO_SOURCES:
        if label == value:
            return source
    return "mic"


def meeting_capture_guidance(rc, source=None) -> str:
    """Capture start failure code → permission/version/in-use guidance text (-33 gives the corresponding authorization item by capture source)."""
    if rc == -33:
        if source == "loopback":
            return "请在 系统设置→隐私与安全性→屏幕录制（系统声音）中授权"
        if source == "mic":
            return "请在 系统设置→隐私与安全性→麦克风中授权"
        if source == "mix":
            return "请在 系统设置→隐私与安全性→屏幕录制（系统声音）/麦克风（混音）中授权"
        return "请在 系统设置→隐私与安全性→屏幕录制（系统声音）/麦克风（混音）中授权"
    if rc == -26:
        return "系统声音采集需 macOS 13+（ScreenCaptureKit）"
    if rc == -28:
        return "采集会话被占用（可能已有回环采集在运行），请稍后重试"
    if rc == -30:
        return "采集初始化失败（无输入设备/建流失败），详见库日志"
    return f"采集启动失败 rc={rc}"


def tts_filter_speakers(speakers, name="", gender="", language=""):
    """Speaker filter: name substring (case-insensitive) + exact match on gender/language; empty conditions apply no filtering.

    `speakers` is the `speakers` array output by `get_speakers_json`; missing fields are treated as empty strings.
    """
    needle = (name or "").strip().lower()
    picked = []
    for speaker in speakers or []:
        if not isinstance(speaker, dict):
            continue
        if needle and needle not in str(speaker.get("display_name") or "").lower():
            continue
        if gender and speaker.get("gender") != gender:
            continue
        if language and speaker.get("display_language") != language:
            continue
        picked.append(speaker)
    return picked


def tts_gender_filter_value(label: str) -> str:
    """Gender filter display label → raw field value; `All`/empty → empty string (no filtering)."""
    if not label or label == TTS_FILTER_ALL:
        return ""
    for key, text in TTS_GENDER_LABELS.items():
        if text == label:
            return key
    return label


# ---------------- OCR pure functions (mode/buttons/result formatting/export naming) ----------------

def ocr_mode_enabled(mode: str) -> dict:
    """Mode → mode-related control availability: target language only in translate mode; export only in table mode."""
    return {"translate_target": mode == OCR_MODE_TRANSLATE,
            "export": mode == OCR_MODE_TABLE}


def ocr_button_states(state: str, has_image: bool, mode: str,
                      has_table: bool = False) -> dict:
    """OCR control button state machine → `{button: "normal"|"disabled"}`.

    In idle an image can be selected, and start is enabled after selection; while running only document mode can be cancelled (the async handle is cancellable,
    the three synchronous interfaces block in the worker until return); export requires table mode and existing results.
    """
    idle = state == OCR_STATE_IDLE
    enabled = ocr_mode_enabled(mode)
    return {
        "choose": "normal" if idle else "disabled",
        "start": "normal" if idle and has_image else "disabled",
        "cancel": "normal" if (state == OCR_STATE_RUNNING
                               and mode == OCR_MODE_DOCUMENT) else "disabled",
        "export": "normal" if idle and enabled["export"] and has_table else "disabled",
    }


def image_magic_format(head: bytes) -> str:
    """Detect image format by magic number (aligned with the library-side detection range; unknown returns "Unknown" and is submitted as jpg)."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "gif"
    if head.startswith(b"BM"):
        return "bmp"
    if head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return "tiff"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    return "未知"


def ocr_file_info_text(path, size: int, fmt: str) -> str:
    """File info area text (path/size/magic-number format)."""
    return (f"路径: {path}\n大小: {size} 字节（{size / 1024:.1f} KB）\n"
            f"魔数格式: {fmt}")


def ocr_cell_text(value) -> str:
    """chat_ocr field (string or 2D array) → display text; other types yield an empty string."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        rows = []
        for row in value:
            if isinstance(row, list):
                rows.append(" ".join(str(cell) for cell in row))
            else:
                rows.append(str(row))
        return "\n".join(rows)
    return "" if value is None else str(value)


def ocr_general_paragraphs(payload) -> list[str]:
    """general response → list of paragraph texts (per paragraph when paragraphs is non-empty; otherwise falls back to a single segment from text)."""
    if not isinstance(payload, dict):
        return []
    paragraphs = payload.get("paragraphs")
    texts = [str(item.get("text") or "") for item in paragraphs or []
             if isinstance(item, dict)]
    if paragraphs and texts:
        return texts
    text = str(payload.get("text") or "")
    return [text] if text else []


def ocr_translate_pairs(payload) -> list[tuple[str, str]]:
    """translate response → list of `(source text, translation)` pairs (per items entry)."""
    items = payload.get("items") if isinstance(payload, dict) else None
    pairs = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        pairs.append((ocr_cell_text(item.get("text")),
                      ocr_cell_text(item.get("translate"))))
    return pairs


def ocr_table_rows(payload) -> list[tuple[str, str, str, str]]:
    """table response → `(table, row, column, text)` summary rows; missing coordinates display as `-`."""
    cells = payload.get("cells") if isinstance(payload, dict) else None
    rows = []
    for cell in cells or []:
        if not isinstance(cell, dict):
            continue
        rows.append((
            "-" if cell.get("table_index") is None else str(cell.get("table_index")),
            "-" if cell.get("row") is None else str(cell.get("row")),
            "-" if cell.get("col") is None else str(cell.get("col")),
            str(cell.get("text") or ""),
        ))
    return rows


def ocr_document_items(msg) -> list[str]:
    """document PAGE event → list of in-page item texts (`data.items[].text`)."""
    data = msg.get("data") if isinstance(msg, dict) else None
    items = data.get("items") if isinstance(data, dict) else None
    return [str(item.get("text") or "") for item in items or []
            if isinstance(item, dict)]


def ocr_document_progress_text(page, total) -> str:
    """Per-page progress text: `page N/M` (missing values display as `?`)."""
    return (f"第 {'?' if page is None else page}/"
            f"{'?' if total is None else total} 页")


def ocr_table_export_name(stamp=None) -> str:
    """Table Excel export file name (timestamp injectable for testing): `ocr_table_<ts>.xlsx`."""
    moment = time.time() if stamp is None else stamp
    return (f"ocr_table_{time.strftime('%Y%m%d_%H%M%S', time.localtime(moment))}"
            f"_{int(moment * 1000) % 1000:03d}.xlsx")


# ---------------- Clipboard page pure functions (button states/delivery parameters/status text) ----------------

CLIPBOARD_STATE_IDLE = "idle"
CLIPBOARD_STATE_DELIVERING = "delivering"


def clipboard_button_states(state: str, has_text: bool,
                            has_deliver_text=None) -> dict:
    """Clipboard control state machine → `{button: "normal"|"disabled"}`.

    All disabled during delivery countdown/delivering; "Write" requires a non-empty text box, "Deliver" requires
    a non-empty delivery input box (`has_deliver_text` defaults to `has_text`). The restore button stays enabled
    (the handler prompts when there is no backup, giving the user clear feedback).
    """
    idle = state == CLIPBOARD_STATE_IDLE
    deliver_text = has_text if has_deliver_text is None else has_deliver_text
    return {
        "read": "normal" if idle else "disabled",
        "write": "normal" if idle and has_text else "disabled",
        "backup": "normal" if idle else "disabled",
        "restore": "normal" if idle else "disabled",
        "write_png": "normal" if idle else "disabled",
        "deliver": "normal" if idle and deliver_text else "disabled",
    }


def clipboard_deliver_payload(mode: str, post_action: str) -> dict:
    """Delivery dropdown value → mode_json for `deliver_text` (aligned with the header schema)."""
    return {"mode": mode, "post_action": post_action}


def clipboard_deliver_countdown_text(seconds: int, mode: str, post_action: str) -> str:
    """Delivery countdown status line text (reminds to switch to the target window first)."""
    return (f"{seconds} 秒后投递（mode={mode}, post_action={post_action}）"
            "到当前前台应用，请先切换目标窗口")


def clipboard_backup_status_text(has_backup: bool) -> str:
    """Backup status label text."""
    return "备份: 有（可还原）" if has_backup else "备份: 无"


def clipboard_result_text(op: str, rc: int, error: str = "",
                          change_count=None) -> str:
    """Clipboard operation result → status line text (0 success; -26/-30 include reason category)."""
    if rc != 0:
        if rc == -26:
            return f"{op}失败 rc=-26（当前平台不支持）: {error}"
        if rc == -30:
            return f"{op}失败 rc=-30（系统调用失败）: {error}"
        return f"{op}失败 rc={rc}: {error}"
    text = f"{op}成功"
    if change_count is not None:
        text += f"（changeCount={change_count}）"
    return text


def clipboard_deliver_result_text(rc: int, error: str = "") -> str:
    """Delivery result → status line text (failures include accessibility permission guidance, per header contract)."""
    if rc == 0:
        return "投递完成（未授予辅助功能权限时按键可能被系统静默丢弃）"
    if rc == -13:
        return f"投递失败 rc=-13（参数非法）: {error}"
    if rc == -26:
        return f"投递失败 rc=-26（当前平台不支持）: {error}"
    if rc == -30:
        return (f"投递失败 rc=-30（系统调用失败）: {error}；"
                "合成按键依赖辅助功能权限，"
                "请在 系统设置→隐私与安全性→辅助功能 授权后重试")
    return f"投递失败 rc={rc}: {error}"


# ---------------- Selection page pure functions (event rows/permission text/button state machine) ----------------

def selection_button_states(monitoring: bool, pending: bool) -> dict:
    """Selection control state machine → `{button: "normal"|"disabled"}`.

    All disabled when `pending` (text capture/translation/start-stop in flight) (the worker is serial, preventing duplicate enqueue);
    `monitoring` determines the start/stop toggle.
    """
    return {
        "refresh": "normal" if not pending else "disabled",
        "start": "normal" if not pending and not monitoring else "disabled",
        "stop": "normal" if not pending and monitoring else "disabled",
        "get": "normal" if not pending else "disabled",
        "translate": "normal" if not pending else "disabled",
    }


def selection_permission_text(perms) -> str:
    """`check_permissions` output → permission area text (input monitoring restart hint)."""
    perms = perms or {}
    accessibility = "已授权" if perms.get("accessibility") else "未授权"
    monitoring = "已授权" if perms.get("input_monitoring") else "未授权"
    return (f"辅助功能: {accessibility}   输入监控: {monitoring}"
            "（输入监控授权后需重启本应用生效）")


def selection_monitor_error_text(rc) -> str:
    """`monitor_start` failure code → status line guidance text."""
    if rc == -33:
        return ("监听启动失败 rc=-33（权限不足）：请在 系统设置→隐私与安全性→"
                "辅助功能 / 输入监控 授予权限（输入监控授权后需重启本应用）")
    if rc == -28:
        return "监听启动失败 rc=-28（忙）：已有监听会话占用，请先停止现有监听"
    if rc == -30:
        return "监听启动失败 rc=-30（系统调用失败）：请检查权限后重试"
    if rc == -26:
        return "监听启动失败 rc=-26（当前平台不支持）"
    return f"监听启动失败 rc={rc}"


def selection_event_line(msg: dict, ts=None) -> str:
    """Monitor event JSON → list row: `[time] bundle=... method=... first 80 characters of text`."""
    moment = time.time() if ts is None else ts
    stamp = time.strftime("%H:%M:%S", time.localtime(moment))
    msg = msg or {}
    text = str(msg.get("text") or "")
    preview = text.replace("\r", " ").replace("\n", " ")[:SELECTION_EVENT_TEXT_LIMIT]
    if len(text) > SELECTION_EVENT_TEXT_LIMIT:
        preview += "…"
    return (f"[{stamp}] bundle={msg.get('bundle_id') or '—'} "
            f"method={msg.get('method')} {preview}")


def selection_payload_text(payload) -> str:
    """`get_text` output → text capture result area text; empty text shows the "No selected text detected" hint."""
    payload = payload or {}
    text = str(payload.get("text") or "")
    if not text:
        return "未检测到选中文本"
    bounds = payload.get("bounds") or {}
    editable = {1: "可编辑", 0: "只读"}.get(payload.get("editable"), "未知")
    return (f"文本: {text}\n"
            f"可编辑: {editable}   bundle: {payload.get('bundle_id') or '—'}   "
            f"detect_type: {payload.get('detect_type')}   "
            f"method: {payload.get('method')}\n"
            f"位置: ({bounds.get('start_top_x')},{bounds.get('start_top_y')}) → "
            f"({bounds.get('end_bottom_x')},{bounds.get('end_bottom_y')})")


class ScrollableFrame(ttk.Frame):
    """A container with a vertical scrollbar."""

    def __init__(self, master):
        super().__init__(master)
        canvas = tk.Canvas(self, borderwidth=0, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        self.inner = ttk.Frame(canvas)
        self.inner.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        window = canvas.create_window((0, 0), window=self.inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")


class App(tk.Tk):
    def __init__(self, sdk_dir=None):
        super().__init__()
        self.title("MSpeech SDK 交互式 Demo")
        self.geometry("1120x720")
        self.minsize(900, 600)

        self._events: queue.Queue = queue.Queue()
        self.devices: dict[str, dict] = {}
        self.scanned: dict[str, dict] = {}
        # Receiver paired-device model (from um CONNECTED/DISCONNECT events): `{receiver: {mac: {...}}}`.
        # Displayed as a union with "Ready sessions", so currently offline but paired devices can also be listed and removed.
        self.paired: dict[str, dict[str, dict]] = {}
        # Entries currently rendered in the "Paired devices" list (iid → entry), used by the remove button to look up mac.
        self.paired_view: dict[str, dict] = {}
        # Cooldown period after an explicit user removal (receiver, mac) → deadline, used to distinguish
        # "disconnects caused by removal" from "devices disconnecting on their own".
        self._pending_removals: dict[tuple[str, str], float] = {}
        self.selected_key: str | None = None
        self.detail_key: str | None = None
        self.built_kind: str | None = None
        self.paired_tree = None
        self.scan_tree = None
        self.event_tree = None
        self._event_total = 0
        self.info_vars: dict[str, tk.StringVar] = {}
        self.dm = None
        self.handle = None
        # Whether the artifact includes the BLE library (False for USB-only builds; in that case device_manager runs with USB capability).
        self.ble_supported = True
        self.build_info: dict = {}
        # Polling read-back window after a property is set (refresh_device_info is an asynchronous multi-step command).
        self._watch_deadline = 0.0
        self._watch_job = None
        # Local optimistic display after a lighting setting succeeds; cleared once the device read-back matches.
        self._optimistic_theme: dict[str, dict] = {}
        # Local optimistic value after a DPI/report-rate setting succeeds; cleared once the device read-back matches.
        self._optimistic_attrs: dict[str, dict] = {}
        self._authenticated: set[str] = set()
        self._unsynced_queried: set[str] = set()
        # Properties the user has selected but not yet applied (prevents polling read-back from snapping the dropdown back to the device's old value).
        self._pending: dict[str, set[str]] = {}

        # ---- Voice page state (Notebook "Voice" page; used by the U3 session state machine) ----
        self.voice = None
        self.translator = None
        # None=not loaded yet / True=available / False=load failed (after failure, the status line shows a persistent warning).
        self._voice_available = None
        self._translate_available = None
        self._voice_state = {"引擎": "Idle", "录音": "off", "会话": "-"}
        self.voice_state_var = tk.StringVar(value="")
        # Recognition language (Voice page dropdown; session startup selects iat/aiui and configuration based on this; falls back to Mandarin when the widget is absent).
        self._voice_lang_index = VOICE_LANGUAGES[0]["index"]
        self._voice_session = None
        # Event identity: token auto-increments; `voice.create(user=token)` is carried back unchanged by the callback.
        # `_voice_by_token` (token→session) holds active sessions and released ones (grace period / in-flight translation);
        # No event ordering is guaranteed across handles; routing relies solely on the token with no heuristics.
        self._voice_token_seq = 0
        self._voice_by_token = {}
        # Token owning the recognition area's interim line (None if no line/cleared): on finalization, ownership decides whether to clear the line.
        self._voice_interim_owner = None
        self._pcm_dropped = 0  # Count of out-of-session / late-at-teardown / write-failure frames (written directly from the PCM callback thread)
        self._cloud_cmds = queue.PriorityQueue()
        self._cloud_seq = itertools.count()
        self._cloud_ui = queue.Queue()
        self._voice_events = queue.Queue()
        self._lib_log = queue.Queue()
        # Mutex between direct PCM writes and iat/aiui.destroy: once finishing is set, callbacks no longer enter put_audio.
        self._voice_io_lock = threading.Lock()
        self._voice_closed = False
        self._cloud_thread = None
        # The initial status line is generated uniformly by _voice_state (must be called after all voice state fields are initialized).
        self._voice_set_state()

        # ---- Synthesis page state (Notebook "Synthesis" page; TTS worker + event pump) ----
        self.tts = None
        # None=not loaded yet / True=available / False=load failed (after failure, the status line shows a persistent warning).
        self._tts_available = None
        self._tts_state = TTS_STATE_IDLE
        self.tts_state_var = tk.StringVar(value=TTS_STATE_LABELS[TTS_STATE_IDLE])
        self._tts_session = None
        self._tts_speakers = []
        # Entries currently rendered in the speaker list (iid=str(index) → speaker dict), used for preview/synthesis lookup.
        self._tts_speaker_view: dict[str, dict] = {}
        # The selected item (iid) whose preview text was last populated: avoids overwriting user edits when re-rendering after filtering.
        self._tts_last_speaker_iid = None
        # Synthesis parameter widget variables (speed/volume/pitch → tk variables), populated when the page is built.
        self.tts_param_vars: dict[str, tk.Variable] = {}
        # SDK calls go through the worker (blocking: speaker fetch / start / play / preview(play) / stop);
        # Event/audio callbacks only enqueue; a 30ms pump renders on the main thread, and callback threads must not touch Tk.
        self._tts_cmds: queue.Queue = queue.Queue()
        self._tts_ui: queue.Queue = queue.Queue()
        self._tts_events: queue.Queue = queue.Queue()
        self._tts_thread = None
        # Mutex between the audio callback thread and the main thread (snapshot-to-disk): PCM is accumulated only for synthesis sessions that save to disk.
        self._tts_io_lock = threading.Lock()
        self._tts_buttons: dict[str, ttk.Button] = {}

        # ---- Meeting page state (Notebook "Meeting" page; standalone RTASR session) ----
        self._meeting_state = MEETING_STATE_IDLE
        # Capture library (system audio/mix; device microphone still goes through dm.start_record).
        self.capture = None
        self._meeting_capture = None
        # Cache of the library-side last_error at the moment start failed (release's stop -21 would overwrite it).
        self._meeting_capture_last_error = ""
        self._meeting_session = None
        self._meeting_rows: list[tuple[str, str, str]] = []
        self._meeting_started = 0.0
        # Window-close/in-flight start safety (aligned with the voice page's `_voice_closed`):
        # After `closed`, the capture seam rejects new start_record; `pending_start` covers
        # The "enqueued but session object not ready" window; window close must wait for the worker's acknowledgement before allowing dm.destroy.
        self._meeting_closed = False
        self._meeting_pending_start = False
        self._meeting_pending_addr = None
        self._meeting_pending_dropped = 0
        # Device disconnected during an in-flight start: once set, abort teardown runs as soon as the acknowledgement arrives (skipping the recording stop).
        self._meeting_abort_pending = False
        self._meeting_tick_gen = 0
        # SDK calls go through the worker (create/start/end/stop/destroy all block);
        # Event callbacks only enqueue; a 30ms pump renders on the main thread, and callback threads must not touch Tk.
        self._meeting_cmds: queue.Queue = queue.Queue()
        self._meeting_ui: queue.Queue = queue.Queue()
        self._meeting_events: queue.Queue = queue.Queue()
        self._meeting_thread = None

        # ---- OCR page state (Notebook "OCR" page; three synchronous interfaces + document handle) ----
        self.ocr = None
        # None=not loaded yet / True=available / False=load failed (after failure, the status line shows a persistent warning).
        self._ocr_available = None
        self._ocr_state = OCR_STATE_IDLE
        self.ocr_state_var = tk.StringVar(value=OCR_STATE_LABELS[OCR_STATE_IDLE])
        self._ocr_image_path = None
        self._ocr_session = None
        # Most recent table result (payload dict): Excel export decodes base64 and writes it to disk.
        self._ocr_table_payload = None
        # Document mode statistics (page count/entry count; used for progress and completion messages).
        self._ocr_document_pages = 0
        self._ocr_document_item_count = 0
        # Window-close flag: rejects new starts after closed (aligned with the voice/meeting page safety pattern).
        self._ocr_closed = False
        # SDK calls go through the worker (the three synchronous interfaces block for 20s/120s/30s; document events are asynchronous);
        # Event callbacks only enqueue; a 30ms pump renders on the main thread, and callback threads must not touch Tk.
        self._ocr_cmds: queue.Queue = queue.Queue()
        self._ocr_ui: queue.Queue = queue.Queue()
        self._ocr_events: queue.Queue = queue.Queue()
        self._ocr_thread = None
        self._ocr_buttons: dict[str, ttk.Button] = {}

        # ---- Clipboard page state (Notebook "Clipboard" page; no callbacks/handles) ----
        self.clipboard = None
        self._clipboard_state = CLIPBOARD_STATE_IDLE
        self.clipboard_state_var = tk.StringVar(value="")
        self._clipboard_has_backup = False
        self.clipboard_backup_var = tk.StringVar(
            value=clipboard_backup_status_text(False))
        # Dispatch runs on a short-lived thread (deliver_text blocks synchronously); results return to the main thread via `_clipboard_ui`.
        self._clipboard_countdown_job = None
        self._clipboard_ui: queue.Queue = queue.Queue()
        self._clipboard_buttons: dict[str, ttk.Button] = {}

        # # ---- Text selection page state (Notebook "Selection" tab; listener handle + worker) ----
        self.sel = None
        self._selection_monitoring = False
        self._selection_pending = False
        self._selection_handle = None
        # # Text from the most recent word capture (one-click translate reuses it when available; if empty, the worker captures the selection first).
        self._selection_text = ""
        self.selection_state_var = tk.StringVar(value="空闲（未监听）")
        self.selection_permission_var = tk.StringVar(value="权限未查询，请点「刷新权限」")
        self.selection_translate_var = tk.StringVar(value="")
        # # SDK calls run in a worker (selection capture is dispatched from the main thread with a 10s timeout; translation blocks on the network);
        # # Event callbacks (fired on the main thread's main queue) and worker results are only enqueued; a 30ms pump renders them all.
        self._selection_cmds: queue.Queue = queue.Queue()
        self._selection_ui: queue.Queue = queue.Queue()
        self._selection_events: queue.Queue = queue.Queue()
        self._selection_thread = None
        self._selection_buttons: dict[str, ttk.Button] = {}

        # # ---- Quick transfer page state (Notebook "Quick Transfer" tab; handle + event queue) ----
        self.transfer = None
        self._transfer_phase = TRANSFER_STATE_IDLE
        # # create handle (held while a task is in progress; destroyed on done / start rejection / window close).
        self._transfer_handle = None
        # # Device dropdown (label, key); refreshed together with the device list by _refresh_transfer_devices.
        self._transfer_device_choices: list[tuple[str, str]] = []
        self.transfer_state_var = tk.StringVar(value="空闲（选择模式与目录后开始）")
        self.transfer_progress_var = tk.DoubleVar(value=0.0)
        self.transfer_current_var = tk.StringVar(value="")
        # # Event callbacks (worker thread) only enqueue; the 30ms pump renders on the main thread.
        self._transfer_events: queue.Queue = queue.Queue()
        self._transfer_buttons: dict[str, ttk.Button] = {}

        self._build_layout()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(50, lambda: self._load_sdk(sdk_dir))
        self.after(UI_DRAIN_INTERVAL_MS, self._drain_events)

    # # ---------------- Layout ----------------
    def _build_layout(self):
        toolbar = ttk.Frame(self, padding=(8, 6))
        toolbar.pack(side="top", fill="x")
        ttk.Label(toolbar, text="MSpeech SDK Demo", font=("Helvetica", 14, "bold")).pack(side="left")
        self.status_var = tk.StringVar(value="正在加载动态库…")
        self.status_label = ttk.Label(toolbar, textvariable=self.status_var, foreground="#666")
        self.status_label.pack(side="left", padx=12)
        # # Always-visible channel/version display (injected at build time; may be overridden at runtime by MSPEECH_CHANNEL/MSPEECH_VERSION).
        self.build_var = tk.StringVar(value="")
        ttk.Label(toolbar, textvariable=self.build_var, foreground="#2c3e50").pack(
            side="left", padx=8)
        ttk.Button(toolbar, text="刷新列表", command=self._refresh_all).pack(side="right")

        # # Main area paging: the "Devices" page (list/detail/event panel) and the "Speech" page (recognition/translation).
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        devices_page = ttk.Frame(self.notebook)
        self.notebook.add(devices_page, text="设备")
        self.voice_page = ttk.Frame(self.notebook)
        self.notebook.add(self.voice_page, text="语音")
        self.tts_page = ttk.Frame(self.notebook)
        self.notebook.add(self.tts_page, text="合成")

        # # Top/bottom split: the top holds the device list + detail, the bottom holds the panel of events actively reported by devices.
        outer = ttk.Panedwindow(devices_page, orient="vertical")
        outer.pack(fill="both", expand=True)

        body = ttk.Panedwindow(outer, orient="horizontal")

        left = ttk.Frame(body)
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        self.tree.heading("#0", text="设备列表")
        self.tree.pack(side="left", fill="both", expand=True)
        left_scroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        left_scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=left_scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        body.add(left, weight=1)

        self.detail = ScrollableFrame(body)
        body.add(self.detail, weight=2)

        outer.add(body, weight=4)
        outer.add(self._build_event_panel(outer), weight=1)
        self._build_voice_page(self.voice_page)
        self._build_tts_page(self.tts_page)
        self._build_meeting_page()
        self._build_ocr_page()
        self._build_clipboard_page()
        self._build_selection_page()
        self._build_transfer_page()

    def _build_event_panel(self, master):
        """Panel for events actively reported by devices (button press / charging / connected / disconnected, etc.)."""
        frame = ttk.Frame(master)
        header = ttk.Frame(frame, padding=(0, 4, 0, 2))
        header.pack(fill="x")
        ttk.Label(header, text="设备主动上报事件", font=("Helvetica", 11, "bold")).pack(side="left")
        self.event_count_var = tk.StringVar(value="等待事件…")
        ttk.Label(header, textvariable=self.event_count_var, foreground="#666").pack(
            side="left", padx=8)
        ttk.Button(header, text="清空", command=self._clear_events).pack(side="right")

        columns = ("time", "event", "device", "payload")
        headings = {"time": "时间", "event": "事件", "device": "设备", "payload": "负载"}
        widths = {"time": 90, "event": 180, "device": 150, "payload": 420}
        self.event_tree = ttk.Treeview(frame, columns=columns, show="headings", height=7)
        for column in columns:
            self.event_tree.heading(column, text=headings[column])
            self.event_tree.column(column, width=widths[column], anchor="w", stretch=(column == "payload"))
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.event_tree.yview)
        self.event_tree.configure(yscrollcommand=scrollbar.set)
        self.event_tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        return frame

    # # ---------------- Speech page ----------------
    def _build_voice_page(self, page):
        """Speech page: status line + recognition language dropdown + three panes for recognition/translation/raw library output (draggable dividers)."""
        pad = ttk.Frame(page, padding=8)
        pad.pack(fill="both", expand=True)

        state_row = ttk.Frame(pad)
        state_row.pack(fill="x")
        ttk.Label(state_row, text="语音流程", font=("Helvetica", 11, "bold")).pack(side="left")
        ttk.Label(state_row, textvariable=self.voice_state_var,
                  foreground="#2c3e50").pack(side="left", padx=12)
        # # Recognition language: iat uses language/accent (Mandarin/English/Cantonese/Sichuanese/Northeastern Mandarin),
        # # aiui uses scene (6 dialects such as Jiangxi); shortcut keys 1/2 are shared, the translation flow is unchanged.
        ttk.Label(state_row, text="识别语言").pack(side="left", padx=(16, 4))
        self.voice_lang_var = tk.StringVar(value=VOICE_LANGUAGES[0]["name"])
        self.voice_lang_combo = ttk.Combobox(
            state_row, textvariable=self.voice_lang_var, state="readonly", width=12,
            values=[entry["name"] for entry in VOICE_LANGUAGES])
        self.voice_lang_combo.pack(side="left")
        self.voice_lang_combo.bind("<<ComboboxSelected>>",
                                   self._on_voice_language_selected)

        paned = ttk.Panedwindow(pad, orient="vertical")
        paned.pack(fill="both", expand=True, pady=(8, 0))

        rec = ttk.Frame(paned)
        ttk.Label(rec, text="识别文本", font=("Helvetica", 11, "bold")).pack(
            anchor="w", pady=(0, 2))
        rec_frame = ttk.Frame(rec)
        rec_frame.pack(fill="both", expand=True)
        self.voice_text = tk.Text(rec_frame, state="disabled", height=8, wrap="word")
        rec_scroll = ttk.Scrollbar(rec_frame, orient="vertical", command=self.voice_text.yview)
        self.voice_text.configure(yscrollcommand=rec_scroll.set)
        self.voice_text.pack(side="left", fill="both", expand=True)
        rec_scroll.pack(side="right", fill="y")
        # # interim = engine interim result (gray), final = finalized result (black).
        self.voice_text.tag_configure("interim", foreground="#888888")
        self.voice_text.tag_configure("final", foreground="#000000")
        paned.add(rec, weight=8)

        tr = ttk.Frame(paned)
        ttk.Label(tr, text="翻译译文", font=("Helvetica", 11, "bold")).pack(
            anchor="w", pady=(0, 2))
        tr_frame = ttk.Frame(tr)
        tr_frame.pack(fill="both", expand=True)
        self.voice_trans_text = tk.Text(tr_frame, state="disabled", height=8, wrap="word")
        tr_scroll = ttk.Scrollbar(tr_frame, orient="vertical",
                                  command=self.voice_trans_text.yview)
        self.voice_trans_text.configure(yscrollcommand=tr_scroll.set)
        self.voice_trans_text.pack(side="left", fill="both", expand=True)
        tr_scroll.pack(side="right", fill="y")
        paned.add(tr, weight=8)

        log = ttk.Frame(paned)
        log_head = ttk.Frame(log)
        log_head.pack(fill="x")
        ttk.Label(log_head, text="库原始输出", font=("Helvetica", 11, "bold")).pack(side="left")
        ttk.Button(log_head, text="清空",
                   command=lambda: self._clear_source_log("api")).pack(side="right")
        log_scroll_x = ttk.Scrollbar(log, orient="horizontal")
        log_scroll_x.pack(side="bottom", fill="x")
        log_frame = ttk.Frame(log)
        log_frame.pack(fill="both", expand=True)
        self.voice_log_text = tk.Text(log_frame, state="disabled", height=7, wrap="none",
                                      font=("Menlo", 10))
        log_scroll_y = ttk.Scrollbar(log_frame, orient="vertical",
                                     command=self.voice_log_text.yview)
        log_scroll_x.configure(command=self.voice_log_text.xview)
        self.voice_log_text.configure(yscrollcommand=log_scroll_y.set,
                                      xscrollcommand=log_scroll_x.set)
        self.voice_log_text.pack(side="left", fill="both", expand=True)
        log_scroll_y.pack(side="right", fill="y")
        self.voice_log_text.tag_configure("log_voice", foreground="#1f4e79")
        self.voice_log_text.tag_configure("log_mt", foreground="#1e6b3a")
        self.voice_log_text.tag_configure("log_api", foreground="#444444")
        self.voice_log_text.tag_configure("log_err", foreground="#b00020")
        paned.add(log, weight=7)

        ttk.Label(pad, text="按键1：语音听写（设备录音 → IAT 识别）；"
                            "按键2：语音翻译（识别后逐段翻译 auto→en）。",
                  foreground="#666").pack(anchor="w", pady=(8, 0))

        def place_sashes(attempt=0):
            # # Three panes at roughly 8/8/7 rows: briefly retry if layout is not complete, ignore failure (only affects appearance).
            try:
                self.update_idletasks()
                height = paned.winfo_height()
                if height > 1:
                    paned.sashpos(0, int(height * 8 / 23))
                    paned.sashpos(1, int(height * 16 / 23))
                elif attempt < 5:
                    self.after(50, lambda: place_sashes(attempt + 1))
            except tk.TclError:
                pass

        self.after_idle(place_sashes)

    def _on_voice_language_selected(self, _event=None):
        """Recognition language dropdown: looks up the table entry by name and records the index (the session picks the engine from the mapping at startup)."""
        name = self.voice_lang_var.get()
        entry = next((item for item in VOICE_LANGUAGES if item["name"] == name),
                     VOICE_LANGUAGES[0])
        self._voice_lang_index = entry["index"]
        self._queue_lib_log(
            "key",
            f"language={entry['name']} engine={entry['engine']} index={entry['index']}")

    # # ---------------- Synthesis page ----------------
    def _build_tts_page(self, page):
        """Synthesis page: voice list (with filters) + audition/synthesize-to-disk/playback controls + raw library output."""
        pad = ttk.Frame(page, padding=8)
        pad.pack(fill="both", expand=True)

        state_row = ttk.Frame(pad)
        state_row.pack(fill="x")
        ttk.Label(state_row, text="语音合成", font=("Helvetica", 11, "bold")).pack(side="left")
        ttk.Label(state_row, textvariable=self.tts_state_var,
                  foreground="#2c3e50").pack(side="left", padx=12)
        self._tts_buttons["refresh"] = ttk.Button(
            state_row, text="刷新发音人", command=self._tts_refresh_speakers)
        self._tts_buttons["refresh"].pack(side="right")

        paned = ttk.Panedwindow(pad, orient="vertical")
        paned.pack(fill="both", expand=True, pady=(8, 0))

        body = ttk.Panedwindow(paned, orient="horizontal")

        # # Left: voice list + filters (avatars show only the URL text, images are not downloaded).
        left = ttk.Frame(body)
        head = ttk.Frame(left)
        head.pack(fill="x")
        ttk.Label(head, text="发音人", font=("Helvetica", 11, "bold")).pack(side="left")
        self.tts_count_var = tk.StringVar(value="0 人")
        ttk.Label(head, textvariable=self.tts_count_var, foreground="#666").pack(
            side="left", padx=8)

        filters = ttk.Frame(left)
        filters.pack(fill="x", pady=(4, 2))
        ttk.Label(filters, text="名称").pack(side="left")
        self.tts_name_filter = tk.StringVar(value="")
        name_entry = ttk.Entry(filters, textvariable=self.tts_name_filter, width=10)
        name_entry.pack(side="left", padx=(2, 6))
        name_entry.bind("<KeyRelease>", lambda _e: self._render_tts_speakers())
        ttk.Label(filters, text="性别").pack(side="left")
        self.tts_gender_filter = tk.StringVar(value=TTS_FILTER_ALL)
        self.tts_gender_combo = ttk.Combobox(
            filters, textvariable=self.tts_gender_filter, width=6, state="readonly",
            values=[TTS_FILTER_ALL])
        self.tts_gender_combo.pack(side="left", padx=(2, 6))
        self.tts_gender_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._render_tts_speakers())
        ttk.Label(filters, text="语言").pack(side="left")
        self.tts_language_filter = tk.StringVar(value=TTS_FILTER_ALL)
        self.tts_language_combo = ttk.Combobox(
            filters, textvariable=self.tts_language_filter, width=8, state="readonly",
            values=[TTS_FILTER_ALL])
        self.tts_language_combo.pack(side="left", padx=(2, 0))
        self.tts_language_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._render_tts_speakers())

        tree_frame = ttk.Frame(left)
        tree_frame.pack(fill="both", expand=True)
        columns = ("index", "name", "gender", "language", "avatar")
        headings = {"index": "序号", "name": "名称", "gender": "性别",
                    "language": "语言", "avatar": "头像 URL"}
        widths = {"index": 44, "name": 110, "gender": 56, "language": 80, "avatar": 260}
        self.tts_speaker_tree = ttk.Treeview(tree_frame, columns=columns, show="headings",
                                             selectmode="browse")
        for column in columns:
            self.tts_speaker_tree.heading(column, text=headings[column])
            self.tts_speaker_tree.column(column, width=widths[column], anchor="w",
                                         stretch=(column == "avatar"))
        tree_scroll = ttk.Scrollbar(tree_frame, orient="vertical",
                                    command=self.tts_speaker_tree.yview)
        self.tts_speaker_tree.configure(yscrollcommand=tree_scroll.set)
        self.tts_speaker_tree.pack(side="left", fill="both", expand=True)
        tree_scroll.pack(side="right", fill="y")
        self.tts_speaker_tree.bind("<<TreeviewSelect>>", self._on_tts_speaker_select)
        self.tts_speaker_tree.bind("<Double-1>", lambda _e: self._tts_audition())
        body.add(left, weight=3)

        # # Right: text input + control buttons.
        right = ttk.Frame(body)
        ttk.Label(right, text="合成文本", font=("Helvetica", 11, "bold")).pack(anchor="w")
        text_frame = ttk.Frame(right)
        text_frame.pack(fill="both", expand=True, pady=(2, 6))
        self.tts_text = tk.Text(text_frame, height=8, wrap="word")
        text_scroll = ttk.Scrollbar(text_frame, orient="vertical", command=self.tts_text.yview)
        self.tts_text.configure(yscrollcommand=text_scroll.set)
        self.tts_text.insert("1.0", TTS_DEFAULT_TEXT)
        self.tts_text.pack(side="left", fill="both", expand=True)
        text_scroll.pack(side="right", fill="y")

        self.tts_selected_var = tk.StringVar(value="未选择发音人")
        ttk.Label(right, textvariable=self.tts_selected_var, foreground="#666").pack(anchor="w")
        self.tts_progress_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.tts_progress_var, foreground="#666").pack(anchor="w")

        # # Synthesis parameters (speed/volume/pitch): slider + current value, sent with the request to start/play.
        params = ttk.Frame(right)
        params.pack(fill="x", pady=(6, 0))
        self.tts_param_vars = {}
        self._tts_param_text_vars = {}
        for column, (key, default) in enumerate(TTS_PARAM_DEFAULTS.items()):
            ttk.Label(params, text=TTS_PARAM_LABELS[key]).grid(
                row=0, column=column * 3, sticky="w")
            var = tk.DoubleVar(value=float(default))
            text_var = tk.StringVar(value=str(default))
            ttk.Scale(params, from_=0, to=100, orient="horizontal", length=80,
                      variable=var,
                      command=lambda value, key=key: self._on_tts_param_change(key, value)
                      ).grid(row=0, column=column * 3 + 1, sticky="w", padx=(4, 4))
            ttk.Label(params, textvariable=text_var, width=3).grid(
                row=0, column=column * 3 + 2, sticky="w")
            self.tts_param_vars[key] = var
            self._tts_param_text_vars[key] = text_var

        buttons = ttk.Frame(right)
        buttons.pack(fill="x", pady=(6, 0))
        # # Two-row grid (row 1: audition/play/synthesize to disk; row 2: pause/resume/stop), sticky=w prevents clipping in narrow windows.
        specs = (("audition", "试听", self._tts_audition),
                 ("play", "播放", self._tts_play),
                 ("synth", "合成落盘", self._tts_synth),
                 ("pause", "暂停", self._tts_pause),
                 ("resume", "继续", self._tts_resume),
                 ("stop", "停止", self._tts_stop))
        for position, (name, text, command) in enumerate(specs):
            row, column = divmod(position, 3)
            self._tts_buttons[name] = ttk.Button(buttons, text=text, command=command,
                                                 width=10)
            self._tts_buttons[name].grid(row=row, column=column, sticky="w",
                                         padx=(0, 6), pady=(0, 4))
        body.add(right, weight=5)
        paned.add(body, weight=8)

        # # Bottom: raw library output (logs with source=tts).
        log = ttk.Frame(paned)
        log_head = ttk.Frame(log)
        log_head.pack(fill="x")
        ttk.Label(log_head, text="库原始输出", font=("Helvetica", 11, "bold")).pack(side="left")
        ttk.Button(log_head, text="清空",
                   command=lambda: self._clear_source_log("tts")).pack(side="right")
        log_scroll_x = ttk.Scrollbar(log, orient="horizontal")
        log_scroll_x.pack(side="bottom", fill="x")
        log_frame = ttk.Frame(log)
        log_frame.pack(fill="both", expand=True)
        self.tts_log_text = tk.Text(log_frame, state="disabled", height=7, wrap="none",
                                    font=("Menlo", 10))
        log_scroll_y = ttk.Scrollbar(log_frame, orient="vertical",
                                     command=self.tts_log_text.yview)
        log_scroll_x.configure(command=self.tts_log_text.xview)
        self.tts_log_text.configure(yscrollcommand=log_scroll_y.set,
                                    xscrollcommand=log_scroll_x.set)
        self.tts_log_text.pack(side="left", fill="both", expand=True)
        log_scroll_y.pack(side="right", fill="y")
        self.tts_log_text.tag_configure("log_tts", foreground="#6a3d9a")
        self.tts_log_text.tag_configure("log_api", foreground="#444444")
        self.tts_log_text.tag_configure("log_err", foreground="#b00020")
        paned.add(log, weight=4)

        ttk.Label(pad, text="发音人来自云端配置（6h 缓存；网络不可达时使用内置 20 人回退）；"
                            "合成落盘写 src/logs/tts_<时间戳>.wav（16k/mono/16bit）。",
                  foreground="#666").pack(anchor="w", pady=(8, 0))

        def place_sashes(attempt=0):
            # # Top area about 2/3, log about 1/3: briefly retry if layout is not complete, ignore failure (only affects appearance).
            try:
                self.update_idletasks()
                height = paned.winfo_height()
                if height > 1:
                    paned.sashpos(0, int(height * 2 / 3))
                elif attempt < 5:
                    self.after(50, lambda: place_sashes(attempt + 1))
            except tk.TclError:
                pass

        self.after_idle(place_sashes)
        self._apply_tts_controls()

    def _tts_warnings(self) -> list[str]:
        """Library load-failure warning (displayed persistently, not overwritten by subsequent status updates)."""
        return ["合成库不可用"] if self._tts_available is False else []

    def _tts_set_state(self, state=None, text=None):
        """Update the synthesis status line + button state machine (same-named interface, the unified entry point for events/worker results)."""
        if state is not None:
            self._tts_state = state
        if text is None:
            text = TTS_STATE_LABELS.get(self._tts_state, self._tts_state)
        warnings = self._tts_warnings()
        if warnings:
            text = f"{text} [{' '.join(warnings)}]"
        self.tts_state_var.set(text)
        self._apply_tts_controls()

    def _apply_tts_controls(self):
        """Refresh control button availability according to the state machine (skipped when the page has not been built)."""
        buttons = getattr(self, "_tts_buttons", None)
        if not buttons:
            return
        states = tts_button_states(self._tts_state)
        for name, button in buttons.items():
            if name in states:
                button.configure(state=states[name])

    def _render_tts_speakers(self):
        """Incrementally render the voice list according to the filter criteria (iid=str(index), preserves the existing selection)."""
        tree = getattr(self, "tts_speaker_tree", None)
        if tree is None:
            return
        gender = tts_gender_filter_value(self.tts_gender_filter.get())
        language = self.tts_language_filter.get()
        if language == TTS_FILTER_ALL:
            language = ""
        picked = tts_filter_speakers(
            self._tts_speakers, self.tts_name_filter.get(), gender, language)
        view = {}
        for speaker in picked:
            iid = str(speaker.get("index"))
            view[iid] = speaker
        self._tts_speaker_view = view
        for iid in set(tree.get_children()) - view.keys():
            tree.delete(iid)
        for iid, speaker in view.items():
            gender_raw = str(speaker.get("gender") or "")
            values = (iid, speaker.get("display_name") or "",
                      TTS_GENDER_LABELS.get(gender_raw, gender_raw),
                      speaker.get("display_language") or "",
                      speaker.get("avatar_url") or "")
            if tree.exists(iid):
                tree.item(iid, values=values)
            else:
                tree.insert("", "end", iid=iid, values=values)
        self.tts_count_var.set(f"{len(view)} 人")
        self._on_tts_speaker_select()

    def _refresh_tts_filter_options(self):
        """Rebuild the gender/language filter dropdowns from the loaded voices (value = raw field value)."""
        genders = sorted({str(s.get("gender") or "") for s in self._tts_speakers
                          if s.get("gender")})
        gender_labels = [TTS_FILTER_ALL] + [TTS_GENDER_LABELS.get(g, g) for g in genders]
        self.tts_gender_combo.configure(values=gender_labels)
        if self.tts_gender_filter.get() not in gender_labels:
            self.tts_gender_filter.set(TTS_FILTER_ALL)
        languages = sorted({str(s.get("display_language") or "") for s in self._tts_speakers
                            if s.get("display_language")})
        options = [TTS_FILTER_ALL] + languages
        self.tts_language_combo.configure(values=options)
        if self.tts_language_filter.get() not in options:
            self.tts_language_filter.set(TTS_FILTER_ALL)

    def _on_tts_speaker_select(self, _event=None):
        """Select a voice: backfill the text box with a non-empty audition_text (do not overwrite repeatedly for the same selection), and update the hint."""
        speaker = self._tts_selected_speaker()
        if speaker is None:
            self._tts_last_speaker_iid = None
            self.tts_selected_var.set("未选择发音人")
            return
        tree = getattr(self, "tts_speaker_tree", None)
        selection = tree.selection() if tree is not None else ()
        iid = selection[0] if selection else None
        audition = str(speaker.get("audition_text") or "").strip()
        if iid != getattr(self, "_tts_last_speaker_iid", None) and audition:
            widget = getattr(self, "tts_text", None)
            if widget is not None:
                widget.delete("1.0", "end")
                widget.insert("1.0", audition)
        self._tts_last_speaker_iid = iid
        note = "已填入试听文本，可编辑" if audition else "该发音人无试听文本，请手动输入"
        self.tts_selected_var.set(
            f"已选：{speaker.get('display_name') or ''}（{speaker.get('vcn') or ''}）· {note}")

    def _on_tts_param_change(self, key, value):
        """Parameter slider drag: refresh the current-value label (0-100, rounded to integer)."""
        var = getattr(self, "_tts_param_text_vars", {}).get(key)
        if var is None:
            return
        try:
            var.set(str(int(round(float(value)))))
        except (TypeError, ValueError):
            return

    def _tts_param_values(self) -> dict:
        """Parameter widget current values -> request fields (speed/volume/pitch, 0-100 rounded to integer, defaults used when a widget is missing)."""
        values = {}
        widgets = getattr(self, "tts_param_vars", None) or {}
        for key, default in TTS_PARAM_DEFAULTS.items():
            var = widgets.get(key)
            try:
                value = int(round(float(var.get()))) if var is not None else default
            except (TypeError, ValueError):
                value = default
            values[key] = max(0, min(100, value))
        return values

    def _tts_selected_speaker(self):
        """The currently selected voice dict; returns None if nothing is selected or the entry is stale."""
        tree = getattr(self, "tts_speaker_tree", None)
        if tree is None:
            return None
        selection = tree.selection()
        if not selection:
            return None
        return self._tts_speaker_view.get(selection[0])

    def _tts_available_warning(self) -> bool:
        """Availability check: shows a prompt and returns False when the library is not loaded."""
        if not self._tts_available:
            self._tts_set_state(text="合成库未加载，操作不可用")
            return False
        return True

    def _tts_guard_idle(self) -> bool:
        """Idle gate: ignores new operations when not Idle (a session is in progress) to avoid -28 BUSY."""
        if not self._tts_available_warning():
            return False
        return self._tts_state == TTS_STATE_IDLE

    # ---------------- Synthesis page operations (Tk thread) ----------------
    def _tts_refresh_speakers(self):
        if not self._tts_available_warning():
            return
        if self._tts_state != TTS_STATE_IDLE:
            return
        self._tts_set_state(TTS_STATE_LOADING)
        self._tts_submit("speakers")

    def _tts_text_value(self) -> str:
        widget = getattr(self, "tts_text", None)
        return widget.get("1.0", "end").strip() if widget is not None else ""

    def _tts_require_speaker(self):
        """Selected voice validation: no list / nothing selected → prompt and return None (shared by preview/synthesis)."""
        speaker = self._tts_selected_speaker()
        if speaker is None:
            self._tts_set_state(text="请先刷新发音人列表并选择一行")
            return None
        try:
            index = int(speaker.get("index"))
        except (TypeError, ValueError):
            self._tts_set_state(text="该发音人缺少有效 index，无法合成")
            return None
        return speaker, index

    def _tts_audition(self):
        """Preview the selected voice (via the play path: text box content + selected voice + synthesis parameters)."""
        if not self._tts_guard_idle():
            return
        text = self._tts_text_value()
        if not text:
            self._tts_set_state(text="合成文本为空")
            return
        picked = self._tts_require_speaker()
        if picked is None:
            return
        _speaker, index = picked
        session = {"mode": "audition", "speaker_index": index, "frames": None, "bytes": 0}
        self._tts_session = session
        self._tts_set_state(TTS_STATE_PLAYING)
        self._tts_submit("audition",
                         request={"text": text, "speaker_index": index,
                                  **self._tts_param_values()},
                         session=session)

    def _tts_synth(self):
        """Synthesis only: PCM callbacks accumulate into session memory; after complete, write `logs/tts_<timestamp>.wav`."""
        if not self._tts_guard_idle():
            return
        text = self._tts_text_value()
        if not text:
            self._tts_set_state(text="合成文本为空")
            return
        picked = self._tts_require_speaker()
        if picked is None:
            return
        _speaker, index = picked
        session = {"mode": "dump", "speaker_index": index, "frames": [], "bytes": 0}
        self._tts_session = session
        self._tts_set_state(TTS_STATE_SYNTHESIZING)
        self._tts_submit("start",
                         request={"text": text, "speaker_index": index,
                                  **self._tts_param_values()},
                         session=session)

    def _tts_play(self):
        """Synthesize and play (library-global player, automatically preempting current playback)."""
        if not self._tts_guard_idle():
            return
        text = self._tts_text_value()
        if not text:
            self._tts_set_state(text="合成文本为空")
            return
        picked = self._tts_require_speaker()
        if picked is None:
            return
        _speaker, index = picked
        session = {"mode": "play", "speaker_index": index, "frames": None, "bytes": 0}
        self._tts_session = session
        self._tts_set_state(TTS_STATE_PLAYING)
        self._tts_submit("play",
                         request={"text": text, "speaker_index": index,
                                  **self._tts_param_values()},
                         session=session)

    def _tts_pause(self):
        if self._tts_state != TTS_STATE_PLAYING:
            return
        self._tts_submit("pause")

    def _tts_resume(self):
        if self._tts_state != TTS_STATE_PAUSED:
            return
        self._tts_submit("resume")

    def _tts_stop(self):
        if self._tts_state not in (TTS_STATE_SYNTHESIZING, TTS_STATE_PLAYING,
                                   TTS_STATE_PAUSED):
            return
        self._tts_set_state(TTS_STATE_STOPPING)
        self._tts_submit("stop")

    # ---------------- Synthesis worker (blocking sdk calls) ----------------
    def _tts_submit(self, op, **payload):
        """Main thread: enqueue commands to the worker queue (the only sdk-calling thread, avoiding UI blocking)."""
        self._tts_cmds.put({"op": op, **payload})

    def _start_tts_worker(self):
        if self._tts_thread is not None:
            return
        self._tts_thread = threading.Thread(target=self._tts_worker, daemon=True)
        self._tts_thread.start()

    def _tts_worker(self):
        """TTS worker: executes blocking calls serially; results are rendered back on the main thread via `_tts_ui`.

        The handle is created lazily on the first command (callbacks registered right after); a None sentinel exits and wraps up
        stop/destroy (returns -21 when not running, which is ignored).
        """
        handle = None
        try:
            while True:
                cmd = self._tts_cmds.get()
                if cmd is None:
                    break
                op = cmd["op"]
                try:
                    if handle is None:
                        handle = self.tts.create({}, self._on_tts_event, self._on_tts_audio)
                    if op == "speakers":
                        code, payload = self.tts.get_speakers_json()
                        self._tts_ui.put({"op": "speakers", "code": code, "payload": payload})
                    elif op == "audition":
                        # Preview uses the play path (request contains text box content + voice + parameters).
                        rc = self.tts.play(handle, cmd["request"])
                        self._tts_ui.put({"op": "done", "name": "audition", "rc": rc,
                                          "session": cmd.get("session"),
                                          "last_error": self.tts.last_error()})
                    elif op in ("start", "play"):
                        rc = (self.tts.start if op == "start" else self.tts.play)(
                            handle, cmd["request"])
                        self._tts_ui.put({"op": "done", "name": op, "rc": rc,
                                          "session": cmd.get("session"),
                                          "last_error": self.tts.last_error()})
                    elif op == "pause":
                        rc = self.tts.pause_playback()
                        self._tts_ui.put({"op": "done", "name": "pause", "rc": rc,
                                          "last_error": self.tts.last_error()})
                    elif op == "resume":
                        rc = self.tts.resume_playback()
                        self._tts_ui.put({"op": "done", "name": "resume", "rc": rc,
                                          "last_error": self.tts.last_error()})
                    elif op == "stop":
                        rc = self.tts.stop(handle)
                        self._tts_ui.put({"op": "done", "name": "stop", "rc": rc,
                                          "last_error": self.tts.last_error()})
                except Exception as exc:  # noqa: BLE001  worker must not die
                    self._tts_ui.put({"op": "error", "name": op, "error": str(exc),
                                      "session": cmd.get("session")})
        finally:
            if handle is not None:
                try:
                    self.tts.stop(handle)
                except Exception as exc:  # noqa: BLE001
                    print(f"[demo] tts 收尾 stop 失败: {exc}", file=sys.stderr)
                try:
                    self.tts.destroy(handle)
                except Exception as exc:  # noqa: BLE001
                    print(f"[demo] tts 收尾 destroy 失败: {exc}", file=sys.stderr)

    # ---------------- Synthesis events (callback thread → main thread) ----------------
    def _on_tts_event(self, kind, json_bytes, _user):
        """TTS event callback (dispatch thread): only enqueues to the UI queue; Tk is always handled back on the main thread."""
        self._tts_events.put((kind, bytes(json_bytes) if json_bytes else b""))

    def _on_tts_audio(self, data, size, _user):
        """Audio callback (dispatch thread): only accumulates PCM for the synthesis-to-disk session (holding the lock); never touches Tk."""
        session = self._tts_session
        if session is None or session.get("mode") != "dump":
            return
        with self._tts_io_lock:
            frames = session.get("frames")
            if frames is None or session.get("truncated"):
                return
            raw = c.string_at(data, size) if data and size else b""
            if not raw:
                return
            if session.get("bytes", 0) + len(raw) > TTS_DUMP_MAX_BYTES:
                session["truncated"] = True
                return
            frames.append(raw)
            session["bytes"] = session.get("bytes", 0) + len(raw)

    def _finish_tts_dump(self):
        """Synthesis complete (main thread): in-memory PCM → `logs/tts_<date>_<time>_<ms>.wav`.

        Naming/trimming reuses the voice page PCM dump pattern (no colons, Windows-safe; milliseconds within the same second;
        written only once; keeps the most recent 20); write failures are silent and logged.
        """
        session = self._tts_session
        if session is None or session.get("mode") != "dump":
            return
        with self._tts_io_lock:
            if "frames" not in session:
                return  # Already written out: single flush to disk
            frames = session.pop("frames", None)
        if not frames:
            self._tts_set_state(TTS_STATE_IDLE, text="合成完成，但未收到音频数据")
            return
        payload = b"".join(frames)
        name = (f"tts_{time.strftime('%Y%m%d_%H%M%S')}"
                f"_{int(time.time() * 1000) % 1000:03d}.wav")
        path = LOG_DIR / name
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(PCM_SAMPLE_RATE)
                wav.writeframes(payload[: len(payload) - (len(payload) % 2)])
        except (OSError, wave.Error) as exc:
            self._queue_lib_log("tts", f"dump failed: {exc}")
            self._tts_set_state(TTS_STATE_IDLE, text=f"合成完成，WAV 写盘失败: {exc}")
            return
        seconds = len(payload) // 2 / PCM_SAMPLE_RATE
        self._queue_lib_log(
            "tts", f"dump={path} bytes={len(payload)} duration={seconds:.2f}s"
            + (" truncated" if session.get("truncated") else ""))
        prune_pcm_dumps(LOG_DIR, pattern=TTS_DUMP_GLOB)
        self._tts_set_state(TTS_STATE_IDLE,
                            text=f"合成完成：{seconds:.1f}s → {path.name}")

    def _drain_tts_events(self):
        """Main thread consumes TTS events: raw JSON goes to the log pane; playback state drives the button state machine."""
        while True:
            try:
                kind, raw = self._tts_events.get_nowait()
            except queue.Empty:
                return
            self._queue_lib_log("tts", raw.decode("utf-8", "replace") if raw else "{}")
            try:
                msg = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                msg = {}
            if kind == TTS_EVENT_ERROR:
                code = msg.get("code")
                if code in (-31, -32):
                    # Missing auth / playback device failure: the session will not continue; return to Idle (clear chunk progress).
                    self._tts_session = None
                    self.tts_progress_var.set("")
                    self._tts_set_state(TTS_STATE_IDLE,
                                        text=f"合成错误 code={code}: {msg.get('data', '')}")
                else:
                    # Chunk errors do not interrupt the whole segment (subsequent chunks continue); only a notice is shown.
                    self._tts_set_state(text=f"合成错误: {msg.get('data', '')}")
            elif kind == TTS_EVENT_PLAYBACK_STATE:
                state = str(msg.get("state") or "")
                if state == "started":
                    self._tts_set_state(TTS_STATE_PLAYING)
                elif state == "paused":
                    self._tts_set_state(TTS_STATE_PAUSED)
                elif state == "resumed":
                    self._tts_set_state(TTS_STATE_PLAYING)
                elif state in ("completed", "stopped"):
                    self._tts_session = None
                    self._tts_set_state(TTS_STATE_IDLE, text=f"播放{state}")
            elif kind == TTS_EVENT_SEGMENT_PROGRESS:
                self.tts_progress_var.set(
                    f"分片 {msg.get('segment')}/{msg.get('total')}")
            elif kind == TTS_EVENT_COMPLETE:
                self._finish_tts_dump()
                self._tts_session = None
                self.tts_progress_var.set("")

    def _drain_tts_ui(self):
        """Main thread consumes worker results: voice list / sdk return codes / exceptions."""
        while True:
            try:
                msg = self._tts_ui.get_nowait()
            except queue.Empty:
                return
            op = msg.get("op")
            if op == "speakers":
                payload = msg.get("payload") or {}
                if msg.get("code") == 0:
                    self._tts_speakers = list(payload.get("speakers") or [])
                    self._refresh_tts_filter_options()
                    self._render_tts_speakers()
                    note = "（云端不可达，使用内置回退）" if payload.get("is_local_fallback") else ""
                    self._tts_set_state(
                        TTS_STATE_IDLE, text=f"发音人 {len(self._tts_speakers)} 人{note}")
                else:
                    self._tts_set_state(
                        TTS_STATE_IDLE, text=f"发音人拉取失败 code={msg.get('code')}")
            elif op == "done":
                self._tts_done(msg)
            elif op == "error":
                self._tts_session = None
                self._tts_set_state(
                    TTS_STATE_IDLE, text=f"{msg.get('name')} 调用异常: {msg.get('error')}")

    def _tts_done(self, msg):
        """Worker return code handling: failure returns to Idle; stop's -21 is treated as already converged."""
        name = msg.get("name")
        rc = msg.get("rc")
        if name == "stop":
            self._tts_session = None
            if rc in (0, -21):
                self._tts_set_state(TTS_STATE_IDLE, text="已停止")
            else:
                self._tts_set_state(
                    TTS_STATE_IDLE, text=f"停止失败 rc={rc}: {msg.get('last_error')}")
            return
        if name in ("pause", "resume"):
            # Success does not change state here (driven by playback_state events); failure shows a notice but does not return to Idle.
            if rc != 0:
                self._tts_set_state(text=f"{name} 失败 rc={rc}: {msg.get('last_error')}")
            return
        if rc != 0:
            self._tts_session = None
            label = {"start": "合成", "play": "播放", "audition": "试听"}.get(name, name)
            self._tts_set_state(
                TTS_STATE_IDLE, text=f"{label}失败 rc={rc}: {msg.get('last_error')}")

    # ---------------- Meeting page (RTASR real-time transcription) ----------------
    def _build_meeting_page(self):
        """Meeting page: language/role_type + start/stop/export + timer/statistics + segment list + raw library output."""
        page = ttk.Frame(self.notebook, padding=8)
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(4, 2))
        ttk.Label(bar, text="语言:").pack(side="left")
        self.meeting_lang_combo = ttk.Combobox(
            bar, state="readonly", width=8,
            values=[label for label, _ in MEETING_LANGUAGES])
        self.meeting_lang_combo.current(0)
        self.meeting_lang_combo.pack(side="left", padx=(2, 8))
        ttk.Label(bar, text="role_type:").pack(side="left")
        self.meeting_role_combo = ttk.Combobox(
            bar, state="readonly", width=8,
            values=[label for label, _ in MEETING_ROLE_TYPES])
        self.meeting_role_combo.current(0)
        self.meeting_role_combo.pack(side="left", padx=(2, 8))
        ttk.Label(bar, text="音频源:").pack(side="left")
        self._meeting_source_var = tk.StringVar(value=MEETING_AUDIO_SOURCES[0][0])
        self.meeting_source_combo = ttk.Combobox(
            bar, textvariable=self._meeting_source_var, state="readonly", width=10,
            values=[label for label, _ in MEETING_AUDIO_SOURCES])
        self.meeting_source_combo.current(0)
        self.meeting_source_combo.pack(side="left", padx=(2, 8))
        self._meeting_buttons = {}
        for name, text, cmd in (("start", "开始转写", self._meeting_start),
                                ("stop", "停止", self._meeting_stop),
                                ("export", "导出 TXT", self._meeting_export)):
            self._meeting_buttons[name] = ttk.Button(bar, text=text, command=cmd)
            self._meeting_buttons[name].pack(side="left", padx=(0, 6))
        self.meeting_timer_var = tk.StringVar(value="00:00")
        ttk.Label(bar, textvariable=self.meeting_timer_var).pack(side="left", padx=(8, 8))
        self.meeting_stats_var = tk.StringVar(value="段数 0  字数 0")
        ttk.Label(bar, textvariable=self.meeting_stats_var).pack(side="left")

        tree_frame = ttk.Frame(page)
        tree_frame.pack(fill="both", expand=True)
        self.meeting_tree = ttk.Treeview(tree_frame, columns=("time", "speaker", "text"),
                                         show="headings")
        for col, txt, width in (("time", "时间", 70), ("speaker", "说话人", 90),
                                ("text", "文本", 700)):
            self.meeting_tree.heading(col, text=txt)
            self.meeting_tree.column(col, width=width, anchor="w",
                                     stretch=(col == "text"))
        for tag, color in (("spk1", "#1a4f8a"), ("spk2", "#8a4f1a"), ("spk3", "#4f1a8a")):
            self.meeting_tree.tag_configure(tag, foreground=color)
        scroll = ttk.Scrollbar(tree_frame, orient="vertical",
                               command=self.meeting_tree.yview)
        self.meeting_tree.configure(yscrollcommand=scroll.set)
        self.meeting_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        log_head = ttk.Frame(page)
        log_head.pack(fill="x")
        ttk.Label(log_head, text="库原始输出").pack(side="left")
        ttk.Button(log_head, text="清空",
                   command=lambda: self._clear_source_log("rtasr")).pack(side="right")
        self.meeting_log_text = tk.Text(page, state="disabled", height=6, wrap="none",
                                        font=("Menlo", 10))
        self.meeting_log_text.pack(fill="both", expand=False)
        self.meeting_log_text.tag_configure("log_rtasr", foreground="#1e6b3a")
        self.meeting_log_text.tag_configure("log_rtasr_err", foreground="#b00020")
        self.meeting_log_text.tag_configure("log_rtasr_api", foreground="#444444")
        self.meeting_state_var = tk.StringVar(value="Idle")
        self.meeting_state_label = ttk.Label(page, textvariable=self.meeting_state_var,
                                             foreground="#666")
        self.meeting_state_label.pack(anchor="w")
        self.notebook.add(page, text="会议")
        self._apply_meeting_controls()

    def _meeting_set_state(self, state=None, text=None, error=False):
        """Update the meeting status line + button state machine (unified entry point for user actions/worker results)."""
        if state is not None:
            self._meeting_state = state
        if text is None:
            text = MEETING_STATE_LABELS.get(self._meeting_state, self._meeting_state)
        self.meeting_state_var.set(text)
        label = getattr(self, "meeting_state_label", None)
        if label is not None:
            label.configure(foreground="#b00020" if error else "#666")
        self._apply_meeting_controls()

    def _apply_meeting_controls(self):
        """Refresh meeting control buttons/audio source dropdown availability per the state machine (skipped when the page has not been built)."""
        buttons = getattr(self, "_meeting_buttons", None)
        if buttons:
            states = meeting_button_states(self._meeting_state)
            for name, button in buttons.items():
                if name in states:
                    button.configure(state=states[name])
        combo = getattr(self, "meeting_source_combo", None)
        if combo is not None:
            combo.configure(
                state="readonly" if self._meeting_state == MEETING_STATE_IDLE
                else "disabled")

    def _meeting_source_value(self):
        """Current "Audio source" dropdown value → capture source (falls back to mic when the widget has not been built)."""
        combo = getattr(self, "meeting_source_combo", None)
        if combo is None:
            return MEETING_AUDIO_SOURCES[0][1]
        try:
            return meeting_source_value(self._meeting_source_var.get())
        except tk.TclError:
            return MEETING_AUDIO_SOURCES[0][1]

    def _voice_record_addr(self):
        """Current recording device address: first in the ready device list (same source as the voice page); None when no ready devices."""
        keys = device_ready_keys(self.devices)
        return keys[0] if keys else None

    def _meeting_start_capture(self, addr, source):
        """Capture seam: select dm device microphone or system sound/mix capture per the explicit `source`.

        `source` is passed in by the worker thread from the command payload (Tk variables must not be accessed across threads); `mic`
        uses the existing dm.start_record path (failures still raise to the worker for rollback).
        """
        if source != "mic":
            return self._meeting_start_system_capture(source)
        if self._meeting_closed:
            # No longer touch dm after the window closes (prevents use-after-free of destroyed handles); the worker rolls back and cleans up accordingly.
            self._queue_lib_log("rtasr_api", "start_record skipped: closing")
            return -1
        rc = self.dm.start_record(self.handle, addr)
        self._queue_lib_log("rtasr_api", f"dm.start_record addr={addr} rc={rc}")
        return rc

    def _meeting_start_system_capture(self, source):
        """System sound/mix capture: CaptureLib handle + audio callback writing directly to rtasr; returns rc.

        The handle is registered before `start` (the failure path uniformly goes through `_meeting_release_capture` to stop and
        destroy); `-33/-26/-30/-28` are returned as-is, and the worker reports them on the status line with guidance.
        On `start` failure, cache the library-side `last_error` first (release's stop -21 overwrites
        `last_error`, so error text must use the cache taken at the moment of failure).
        """
        if self._meeting_closed:
            self._queue_lib_log(
                "rtasr_api", f"capture start skipped: closing (source={source})")
            return -1
        cap = getattr(self, "capture", None)
        if cap is None:
            self._queue_lib_log("rtasr_err", "capture 库不可用，无法采集系统声音")
            return -26
        try:
            handle = cap.create(self._on_capture_audio, self._on_capture_event)
        except Exception as exc:  # noqa: BLE001 binding exceptions return a fallback code
            self._queue_lib_log("rtasr_err", f"capture.create {exc}")
            return -99
        self._meeting_capture = handle
        try:
            rc = cap.start(handle, {"source": source})
        except Exception as exc:  # noqa: BLE001
            self._meeting_capture_last_error = f"capture.start {exc}"
            self._queue_lib_log("rtasr_err", f"capture.start {exc}")
            self._meeting_release_capture()
            return -99
        self._queue_lib_log(
            "rtasr_api",
            f"capture.start source={source} "
            f"handle={getattr(handle, 'value', handle)} rc={rc}")
        if rc != 0:
            self._meeting_capture_last_error = cap.last_error()
            self._meeting_release_capture()
        else:
            self._meeting_capture_last_error = ""
        return rc

    def _meeting_release_capture(self):
        """Stop and destroy the system capture handle (silent on failure; idempotent).

        stop blocks until the capture worker exits (instant normally; up to 8s on the error path); the reference is cleared before
        stopping, ensuring repeated calls/the window-close safety net never destroy twice.
        """
        handle = getattr(self, "_meeting_capture", None)
        if handle is None:
            return
        self._meeting_capture = None
        cap = getattr(self, "capture", None)
        if cap is None:
            return
        for name in ("stop", "destroy"):
            rc = None
            try:
                rc = getattr(cap, name)(handle)
            except Exception as exc:  # noqa: BLE001
                self._queue_lib_log("rtasr_err", f"capture.{name} {exc}")
            finally:
                self._queue_lib_log("rtasr_api", f"capture.{name} rc={rc}")

    def _meeting_stop_capture(self, addr):
        """Capture seam: if a system capture handle exists, stop+destroy it; otherwise stop dm recording (silent on failure)."""
        if getattr(self, "_meeting_capture", None) is not None:
            self._meeting_release_capture()
            return
        self._voice_stop_record_quiet(addr)

    def _meeting_capture_error_text(self, rc, source):
        """Capture start failure → status line text (mic reports the dm error; system capture adds permission/version guidance).

        System capture prefers the `last_error` cached at the moment of start failure (release's stop -21
        overwrites the library-side error); falls back to the current `last_error()` when there is no cache.
        """
        if source == "mic":
            return f"录音启动失败: {self.dm.last_error()}"
        cap = getattr(self, "capture", None)
        if cap is None:
            return f"录音启动失败（{source}）: 采集库不可用"
        detail = getattr(self, "_meeting_capture_last_error", "")
        if not detail:
            detail = cap.last_error()
        return (f"录音启动失败（{source}）: {detail}；"
                f"{meeting_capture_guidance(rc, source)}")

    # ---- System capture callbacks (capture worker thread; Tk always goes back to the main thread) ----
    def _on_capture_audio(self, data, size, _user):
        """System capture audio callback: copies PCM and writes it directly to rtasr; exceptions must never propagate."""
        try:
            raw = c.string_at(data, size) if data and size else b""
            meeting = getattr(self, "_meeting_session", None)
            if (meeting is None or self.voice is None
                    or getattr(self, "_meeting_closed", False)):
                return
            with self._voice_io_lock:
                if meeting.get("finishing"):
                    meeting["late_dropped"] = meeting.get("late_dropped", 0) + 1
                    return
                if self.voice.put_audio("rtasr", meeting["handle"], raw) != 0:
                    meeting["put_err"] = meeting.get("put_err", 0) + 1
        except Exception as exc:  # noqa: BLE001 callback thread must not raise
            try:
                self._queue_lib_log("rtasr_err", f"capture put_audio err {exc}")
            except Exception:  # noqa: BLE001
                pass

    def _on_capture_event(self, raw, _user):
        """System capture event callback: error goes to the meeting error log; started/stopped go to the API log."""
        try:
            text = raw.decode("utf-8", "replace") if raw else "{}"
            try:
                msg = json.loads(text)
            except ValueError:
                msg = {}
            if str(msg.get("event") or "") == "error":
                self._queue_lib_log("rtasr_err", f"capture error: {text}")
            else:
                self._queue_lib_log(
                    "rtasr_api",
                    f"capture {msg.get('event')} source={msg.get('source')}")
        except Exception as exc:  # noqa: BLE001 callback thread must not raise
            try:
                self._queue_lib_log("rtasr_err", f"capture event err {exc}")
            except Exception:  # noqa: BLE001
                pass

    def _meeting_start(self):
        if self._meeting_closed:
            return
        addr = self._voice_record_addr()
        reason = meeting_start_guard(self._voice_session,
                                     addr in device_ready_keys(self.devices),
                                     self._voice_available)
        if reason:
            self._queue_lib_log("key", f"meeting start rejected: {reason}")
            self._meeting_set_state(text=reason)
            return
        # In-flight start window: the session object is not ready; window close/mutual exclusion/disconnect are handled as pending states.
        self._meeting_pending_start = True
        self._meeting_pending_addr = addr
        self._meeting_pending_dropped = 0
        self._meeting_abort_pending = False
        # The capture source is read on the main thread, then passed to the worker with the command payload (Tk variables must not be accessed across threads).
        source = self._meeting_source_value()
        self._meeting_set_state(MEETING_STATE_STOPPING)  # Transition (re-entrancy guard)
        self._meeting_submit(
            "start", addr=addr, source=source,
            language=MEETING_LANGUAGES[self.meeting_lang_combo.current()][1],
            role_type=MEETING_ROLE_TYPES[self.meeting_role_combo.current()][1])

    def _meeting_stop(self):
        session = getattr(self, "_meeting_session", None)
        if session is None or session.get("finishing"):
            return
        session["finishing"] = True
        self._meeting_set_state(MEETING_STATE_STOPPING)
        self._meeting_submit("stop", session=session)

    def _meeting_export(self):
        """Export segmented TXT: `logs/meeting_<timestamp>.txt`, keeping the most recent MEETING_EXPORT_KEEP files."""
        if not self._meeting_rows:
            self._meeting_set_state(text="暂无可导出分段")
            return
        text = meeting_export_text(self._meeting_rows)
        name = (f"meeting_{time.strftime('%Y%m%d_%H%M%S')}"
                f"_{int(time.time() * 1000) % 1000:03d}.txt")
        path = LOG_DIR / name
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            self._queue_lib_log("rtasr_err", f"meeting export failed: {exc}")
            self._meeting_set_state(text=f"导出失败: {exc}", error=True)
            return
        prune_pcm_dumps(LOG_DIR, pattern=MEETING_EXPORT_GLOB, keep=MEETING_EXPORT_KEEP)
        self._queue_lib_log("rtasr_api",
                            f"meeting export={path} rows={len(self._meeting_rows)}")
        self._meeting_set_state(text=f"已导出 {len(self._meeting_rows)} 段 → {path.name}")

    def _meeting_append_row(self, row):
        """Append one row to the segment list and scroll to the bottom (skipped when the page is not built)."""
        tree = getattr(self, "meeting_tree", None)
        if tree is None:
            return
        iid = tree.insert("", "end", values=row, tags=(meeting_speaker_tag(row[1]),))
        tree.see(iid)

    def _meeting_refresh_stats(self):
        self.meeting_stats_var.set(
            f"段数 {len(self._meeting_rows)}  "
            f"字数 {sum(len(row[2]) for row in self._meeting_rows)}")

    def _meeting_tick(self, generation=None):
        """Refresh the timer every second while Running (mm:ss, minutes not capped).

        Generation check: after a restart, an old chain must not renew the timer even if it is still alive (a tick already queued within the STOPPING window),
        preventing multiple coexisting chains from causing timer callbacks to proliferate without bound.
        """
        if generation is None:
            generation = self._meeting_tick_gen
        if (self._meeting_state != MEETING_STATE_RUNNING
                or generation != self._meeting_tick_gen):
            return
        elapsed_ms = (time.monotonic() - self._meeting_started) * 1000
        self.meeting_timer_var.set(meeting_time_text(elapsed_ms))
        self.after(MEETING_TICK_MS, lambda: self._meeting_tick(generation))

    # ---------------- meeting worker (blocking sdk calls) ----------------
    def _meeting_submit(self, op, **payload):
        """Main thread: enqueue the command into the worker queue (the only thread that calls the rtasr sdk, avoiding UI blocking)."""
        if self._meeting_thread is None:
            self._start_meeting_worker()
        self._meeting_cmds.put({"op": op, **payload})

    def _start_meeting_worker(self):
        if self._meeting_thread is not None:
            return
        self._meeting_thread = threading.Thread(target=self._meeting_worker, daemon=True)
        self._meeting_thread.start()

    def _meeting_worker(self):
        """Meeting worker: executes blocking calls serially; results are rendered back on the main thread via `_meeting_ui`.

        start: create(rtasr) → start → capture seam; on any failure, roll back with destroy and reply with an error.
        stop: end → stop (≤15s grace) → destroy (holding `_voice_io_lock`), with the rc merged into the reply.
        """
        while True:
            cmd = self._meeting_cmds.get()
            op = cmd["op"]
            session = cmd.get("session")
            handle = None
            try:
                if op == "start":
                    try:
                        handle = self.voice.create(
                            "rtasr",
                            {"language": cmd["language"], "role_type": cmd["role_type"]},
                            self._on_meeting_event)
                        rc = self.voice.start("rtasr", handle)
                    except Exception as exc:  # noqa: BLE001
                        self._queue_lib_log("rtasr_err", f"rtasr start 异常 {exc}")
                        self._rollback_meeting_engine(handle)
                        self._meeting_ui.put({"op": "error", "name": "start",
                                              "error": str(exc)})
                        continue
                    if rc != 0:
                        self._queue_lib_log(
                            "rtasr_err", f"rtasr.start rc={rc}: {self.voice.last_error()}")
                        self._rollback_meeting_engine(handle)
                        self._meeting_ui.put({"op": "error", "name": "start", "rc": rc,
                                              "error": self.voice.last_error()})
                        continue
                    cap_rc = self._meeting_start_capture(cmd["addr"], cmd["source"])
                    if cap_rc != 0:
                        detail = self._meeting_capture_error_text(
                            cap_rc, cmd["source"])
                        self._queue_lib_log(
                            "rtasr_err",
                            f"meeting start capture rc={cap_rc}: {detail}")
                        self._rollback_meeting_engine(handle)
                        self._meeting_ui.put({
                            "op": "error", "name": "start", "rc": cap_rc,
                            "error": detail})
                        continue
                    self._meeting_ui.put({"op": "started", "session": {
                        "addr": cmd["addr"], "language": cmd["language"],
                        "role_type": cmd["role_type"],
                        "source": cmd["source"], "handle": handle,
                        "started": time.monotonic(), "put_err": 0}})
                elif op == "stop":
                    handle = session.get("handle") if session else None
                    rcs = {}
                    if handle is not None:
                        for name in ("end", "stop", "destroy"):
                            rc = None
                            try:
                                if name == "destroy":
                                    with self._voice_io_lock:
                                        rc = self.voice.destroy("rtasr", handle)
                                else:
                                    rc = getattr(self.voice, name)("rtasr", handle)
                            except Exception as exc:  # noqa: BLE001
                                self._queue_lib_log("rtasr_err", f"rtasr.{name} {exc}")
                            finally:
                                rcs[name] = rc
                                self._queue_lib_log("rtasr_api", f"rtasr.{name} rc={rc}")
                    self._meeting_ui.put({"op": "stopped", "session": session,
                                          "rcs": rcs})
            except Exception as exc:  # noqa: BLE001  the worker must not die
                if op == "start" and handle is not None:
                    # Outer exceptions such as ones from the capture seam: an already-created handle must be rolled back to prevent session leaks.
                    self._rollback_meeting_engine(handle)
                self._meeting_ui.put({"op": "error", "name": op, "error": str(exc),
                                      "session": session})

    def _rollback_meeting_engine(self, handle):
        """start failure rollback: destroy the rtasr handle that was already created (skipped when there is no handle; exceptions do not block)."""
        if handle is None:
            return
        rc = None
        try:
            rc = self.voice.destroy("rtasr", handle)
        except Exception as exc:  # noqa: BLE001
            self._queue_lib_log("rtasr_err", f"rtasr.destroy {exc}")
        finally:
            self._queue_lib_log("rtasr_api", f"rtasr.destroy rc={rc}")

    # ---------------- meeting events/worker results (callback thread → main thread) ----------------
    def _on_meeting_event(self, kind, raw, _user):
        """RTASR event callback (engine dispatch thread): only enqueue into the UI queue; Tk always runs back on the main thread."""
        self._meeting_events.put((kind, bytes(raw) if raw else b""))

    def _drain_meeting_events(self):
        """Main thread consumes RTASR events: raw JSON goes into the meeting log pane; result appends a segment row."""
        while True:
            try:
                kind, raw = self._meeting_events.get_nowait()
            except queue.Empty:
                return
            self._queue_lib_log("rtasr", raw.decode("utf-8", "replace") if raw else "{}")
            try:
                msg = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                msg = {}
            if kind == VOICE_EVENT_RESULT:
                if msg.get("status") != 1:
                    continue  # RTASR intermediate frame (type=1): the raw JSON is already in the log, so no row is created
                row = meeting_row_from_event(msg)
                self._meeting_rows.append(row)
                self._meeting_append_row(row)
                self._meeting_refresh_stats()
            elif kind == VOICE_EVENT_ERROR:
                self._meeting_set_state(
                    text=f"错误: {msg.get('data') or msg.get('code')}", error=True)

    def _drain_meeting_ui(self):
        """Main thread consumes meeting worker results: start/stop/exceptions are applied to the state machine and messages."""
        while True:
            try:
                msg = self._meeting_ui.get_nowait()
            except queue.Empty:
                return
            self._handle_meeting_ui(msg)

    def _handle_meeting_ui(self, msg):
        op = msg.get("op")
        if op == "started":
            self._meeting_pending_start = False
            self._meeting_pending_addr = None
            session = msg.get("session") or {}
            self._meeting_session = session
            self._meeting_started = session.get("started", time.monotonic())
            self.meeting_timer_var.set("00:00")
            if self._meeting_closed or self._meeting_abort_pending:
                # Window close/disconnect has already happened: do not enter Running, wrap up directly (disconnect skips stopping the recording).
                if self._meeting_abort_pending:
                    session["abort"] = True
                self._meeting_abort_pending = False
                session["finishing"] = True
                self._meeting_set_state(
                    MEETING_STATE_STOPPING,
                    text="设备断开，会议转写终止" if session.get("abort")
                    else "正在停止会议转写")
                self._meeting_submit("stop", session=session)
                return
            self._meeting_set_state(MEETING_STATE_RUNNING)
            self._queue_lib_log(
                "rtasr_api",
                f"meeting start addr={session.get('addr')} "
                f"source={session.get('source', 'mic')} "
                f"language={session.get('language')} role_type={session.get('role_type')} "
                f"handle={getattr(session.get('handle'), 'value', session.get('handle'))}")
            self._meeting_tick_gen = getattr(self, "_meeting_tick_gen", 0) + 1
            self._meeting_tick()
        elif op == "stopped":
            session = msg.get("session") or {}
            if session and not session.get("abort"):
                self._meeting_stop_capture(session.get("addr"))
            elif getattr(self, "_meeting_capture", None) is not None:
                # abort (device disconnected): stopping the dm recording may be skipped, but the system capture handle must be released.
                self._meeting_release_capture()
            self._meeting_session = None
            rcs = msg.get("rcs") or {}
            note = " ".join(f"{name}={rc}" for name, rc in rcs.items())
            self._meeting_set_state(
                MEETING_STATE_IDLE, text=f"已停止（{note}）" if note else "已停止")
        elif op == "error":
            self._meeting_pending_start = False
            self._meeting_pending_addr = None
            self._meeting_abort_pending = False
            session = msg.get("session") or {}
            if msg.get("name") == "stop" and session and not session.get("abort"):
                self._meeting_stop_capture(session.get("addr"))
            elif getattr(self, "_meeting_capture", None) is not None:
                # Other error paths (a failed start is already released within the seam): safety net to clean up leftover handles.
                self._meeting_release_capture()
            self._meeting_session = None
            rc = msg.get("rc")
            label = f"rc={rc} " if rc is not None else ""
            self._meeting_set_state(
                MEETING_STATE_IDLE,
                text=f"{msg.get('name')} 失败 {label}{msg.get('error')}", error=True)

    def _on_meeting_connection_lost(self, code, addr_s, raw):
        """Disconnect events (0x43/995/1007): a matching meeting session / in-flight start is finalized via abort."""
        meeting = getattr(self, "_meeting_session", None)
        if meeting is None:
            pending_addr = getattr(self, "_meeting_pending_addr", None)
            if (getattr(self, "_meeting_pending_start", False) and pending_addr
                    and meeting_connection_matches(pending_addr, code, addr_s, raw)):
                # In-flight start with no session to stop: set the abort flag and wrap up directly after the worker replies.
                self._meeting_abort_pending = True
            return
        if self.voice is None or meeting.get("finishing"):
            return
        if not meeting_connection_matches(meeting["addr"], code, addr_s, raw):
            return
        meeting["finishing"] = True
        meeting["abort"] = True
        self._meeting_set_state(MEETING_STATE_STOPPING, text="设备断开，会议转写终止")
        self._meeting_submit("stop", session=meeting)

    def _wait_meeting_stopped(self, timeout):
        """On close, wait for the meeting worker to finish (bounded): an in-flight start waits for the reply; a late session is sent a compensating stop."""
        deadline = time.monotonic() + timeout
        while (self._meeting_pending_start
               or self._meeting_session is not None):
            session = self._meeting_session
            if session is not None and not session.get("finishing"):
                self._meeting_stop()  # start reply arrives late: send a compensating wrap-up
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                msg = self._meeting_ui.get(timeout=min(0.1, remaining))
            except queue.Empty:
                continue
            self._handle_meeting_ui(msg)

    # ---------------- OCR page (general/translation/table/document) ----------------
    def _build_ocr_page(self):
        """OCR page: image selection + mode/target language + start/cancel + four result sections + raw library output."""
        page = ttk.Frame(self.notebook, padding=8)
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(4, 2))
        ttk.Label(bar, text="OCR", font=("Helvetica", 11, "bold")).pack(side="left")
        self.ocr_state_label = ttk.Label(bar, textvariable=self.ocr_state_var,
                                         foreground="#2c3e50")
        self.ocr_state_label.pack(side="left", padx=12)
        self._ocr_buttons = {}
        for name, text, cmd in (("choose", "选择图片…", self._ocr_choose_image),
                                ("start", "开始识别", self._ocr_start),
                                ("cancel", "取消", self._ocr_cancel),
                                ("export", "导出 Excel", self._ocr_export_table)):
            self._ocr_buttons[name] = ttk.Button(bar, text=text, command=cmd)
        # Toolbar layout: Select image… | Mode | Target language | Start recognition/Cancel/Export.
        self._ocr_buttons["choose"].pack(side="left", padx=(0, 6))
        ttk.Label(bar, text="模式").pack(side="left")
        self.ocr_mode_var = tk.StringVar(value=OCR_MODES[0][0])
        self.ocr_mode_combo = ttk.Combobox(
            bar, textvariable=self.ocr_mode_var, state="readonly", width=6,
            values=[label for label, _ in OCR_MODES])
        self.ocr_mode_combo.current(0)
        self.ocr_mode_combo.pack(side="left", padx=(2, 8))
        self.ocr_mode_combo.bind("<<ComboboxSelected>>",
                                 lambda _e: self._ocr_on_mode_change())
        self.ocr_target_label = ttk.Label(bar, text="目标语言")
        self.ocr_target_label.pack(side="left")
        self.ocr_target_var = tk.StringVar(value=OCR_TRANSLATE_TARGETS[0][0])
        self.ocr_target_combo = ttk.Combobox(
            bar, textvariable=self.ocr_target_var, state="readonly", width=6,
            values=[label for label, _ in OCR_TRANSLATE_TARGETS])
        self.ocr_target_combo.current(0)
        self.ocr_target_combo.pack(side="left", padx=(2, 8))
        for name in ("start", "cancel", "export"):
            self._ocr_buttons[name].pack(side="left", padx=(0, 6))

        paned = ttk.Panedwindow(page, orient="vertical")
        paned.pack(fill="both", expand=True, pady=(6, 0))
        body = ttk.Panedwindow(paned, orient="horizontal")

        # Left: file information (path/size/magic-number format; pixels are not loaded, avoiding a PIL dependency).
        left = ttk.Frame(body)
        ttk.Label(left, text="文件信息", font=("Helvetica", 11, "bold")).pack(anchor="w")
        self.ocr_file_info_var = tk.StringVar(value="未选择图片")
        ttk.Label(left, textvariable=self.ocr_file_info_var, justify="left",
                  wraplength=280).pack(anchor="w", pady=(4, 0))
        body.add(left, weight=2)

        # Right: four result panes (switched in the same cell via tkraise: general text/translation pairs/table summary/document pages).
        right = ttk.Frame(body)
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)
        self.ocr_general_frame = self._ocr_build_text_frame(
            right, "ocr_general_text", "通用识别（按段落输出）")
        self.ocr_translate_frame = self._ocr_build_tree_frame(
            right, "ocr_translate_tree", "翻译（原文 / 译文）",
            ("source", "target"), ("原文", "译文"), (320, 320))
        self.ocr_table_frame = self._ocr_build_tree_frame(
            right, "ocr_table_tree", "表格（cells 摘要）",
            ("table", "row", "col", "text"), ("表", "行", "列", "文本"),
            (50, 50, 50, 500))
        self.ocr_document_frame = self._ocr_build_document_frame(right)
        for frame in (self.ocr_general_frame, self.ocr_translate_frame,
                      self.ocr_table_frame, self.ocr_document_frame):
            frame.grid(row=0, column=0, sticky="nsew")
        body.add(right, weight=5)
        paned.add(body, weight=8)

        # Bottom: raw library output (raw JSON of logs and document events with source=ocr).
        log = ttk.Frame(paned)
        log_head = ttk.Frame(log)
        log_head.pack(fill="x")
        ttk.Label(log_head, text="库原始输出", font=("Helvetica", 11, "bold")).pack(
            side="left")
        ttk.Button(log_head, text="清空",
                   command=lambda: self._clear_source_log("ocr")).pack(side="right")
        log_scroll_x = ttk.Scrollbar(log, orient="horizontal")
        log_scroll_x.pack(side="bottom", fill="x")
        log_frame = ttk.Frame(log)
        log_frame.pack(fill="both", expand=True)
        self.ocr_log_text = tk.Text(log_frame, state="disabled", height=7, wrap="none",
                                    font=("Menlo", 10))
        log_scroll_y = ttk.Scrollbar(log_frame, orient="vertical",
                                     command=self.ocr_log_text.yview)
        log_scroll_x.configure(command=self.ocr_log_text.xview)
        self.ocr_log_text.configure(yscrollcommand=log_scroll_y.set,
                                    xscrollcommand=log_scroll_x.set)
        self.ocr_log_text.pack(side="left", fill="both", expand=True)
        log_scroll_y.pack(side="right", fill="y")
        self.ocr_log_text.tag_configure("log_ocr", foreground="#1a5276")
        self.ocr_log_text.tag_configure("log_ocr_api", foreground="#444444")
        self.ocr_log_text.tag_configure("log_ocr_err", foreground="#b00020")
        paned.add(log, weight=4)

        ttk.Label(page, text="表格结果可导出 Excel（src/logs/ocr_table_<时间戳>.xlsx，"
                             "保留最近 20 个）；文档模式逐页上报，运行中可取消。",
                  foreground="#666").pack(anchor="w", pady=(8, 0))

        def place_sashes(attempt=0):
            # Upper area about 2/3, log about 1/3: retry briefly if layout is not complete yet, ignoring failures (cosmetic only).
            try:
                self.update_idletasks()
                height = paned.winfo_height()
                if height > 1:
                    paned.sashpos(0, int(height * 2 / 3))
                elif attempt < 5:
                    self.after(50, lambda: place_sashes(attempt + 1))
            except tk.TclError:
                pass

        self.after_idle(place_sashes)
        self.notebook.add(page, text="OCR")
        self._ocr_show_result(self._ocr_mode_value())
        self._apply_ocr_controls()

    def _ocr_build_text_frame(self, parent, attr, title):
        """General result pane: read-only multiline text (one paragraph per line)."""
        frame = ttk.Frame(parent)
        ttk.Label(frame, text=title, font=("Helvetica", 11, "bold")).pack(anchor="w")
        text_frame = ttk.Frame(frame)
        text_frame.pack(fill="both", expand=True, pady=(2, 0))
        widget = tk.Text(text_frame, state="disabled", wrap="word", height=12)
        scroll = ttk.Scrollbar(text_frame, orient="vertical", command=widget.yview)
        widget.configure(yscrollcommand=scroll.set)
        widget.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        setattr(self, attr, widget)
        return frame

    def _ocr_build_tree_frame(self, parent, attr, title, columns, headings, widths):
        """Translation/table result pane: read-only table (column widths set as needed)."""
        frame = ttk.Frame(parent)
        ttk.Label(frame, text=title, font=("Helvetica", 11, "bold")).pack(anchor="w")
        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill="both", expand=True, pady=(2, 0))
        tree = ttk.Treeview(tree_frame, columns=columns, show="headings")
        for column, text, width in zip(columns, headings, widths):
            tree.heading(column, text=text)
            tree.column(column, width=width, anchor="w",
                        stretch=(column == columns[-1]))
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        setattr(self, attr, tree)
        return frame

    def _ocr_build_document_frame(self, parent):
        """Document result pane: per-page progress + list of page items."""
        frame = ttk.Frame(parent)
        head = ttk.Frame(frame)
        head.pack(fill="x")
        ttk.Label(head, text="文档识别（逐页）",
                  font=("Helvetica", 11, "bold")).pack(side="left")
        self.ocr_document_progress_var = tk.StringVar(value="等待开始…")
        ttk.Label(head, textvariable=self.ocr_document_progress_var,
                  foreground="#666").pack(side="left", padx=8)
        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill="both", expand=True, pady=(2, 0))
        self.ocr_document_tree = ttk.Treeview(
            tree_frame, columns=("page", "text"), show="headings")
        for column, text, width in (("page", "页", 50), ("text", "文本", 640)):
            self.ocr_document_tree.heading(column, text=text)
            self.ocr_document_tree.column(column, width=width, anchor="w",
                                          stretch=(column == "text"))
        scroll = ttk.Scrollbar(tree_frame, orient="vertical",
                               command=self.ocr_document_tree.yview)
        self.ocr_document_tree.configure(yscrollcommand=scroll.set)
        self.ocr_document_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return frame

    def _ocr_warnings(self) -> list[str]:
        """Library warning for a failed load (persistently displayed, not overwritten by later status updates)."""
        return ["OCR 库不可用"] if self._ocr_available is False else []

    def _ocr_set_state(self, state=None, text=None, error=False):
        """Update the OCR status line + button state machine (the single entry point for user actions/worker results)."""
        if state is not None:
            self._ocr_state = state
        if text is None:
            text = OCR_STATE_LABELS.get(self._ocr_state, self._ocr_state)
        warnings = self._ocr_warnings()
        if warnings:
            text = f"{text} [{' '.join(warnings)}]"
        self.ocr_state_var.set(text)
        label = getattr(self, "ocr_state_label", None)
        if label is not None:
            label.configure(foreground="#b00020" if error else "#2c3e50")
        self._apply_ocr_controls()

    def _ocr_mode_value(self) -> str:
        """Current mode value (falls back to general when the control is not built)."""
        combo = getattr(self, "ocr_mode_combo", None)
        if combo is None:
            return OCR_MODE_GENERAL
        try:
            return OCR_MODES[combo.current()][1]
        except (tk.TclError, IndexError):
            return OCR_MODE_GENERAL

    def _ocr_target_value(self) -> str:
        """Current translation target language value (falls back to cn when the control is not built)."""
        combo = getattr(self, "ocr_target_combo", None)
        if combo is None:
            return OCR_TRANSLATE_TARGETS[0][1]
        try:
            return OCR_TRANSLATE_TARGETS[combo.current()][1]
        except (tk.TclError, IndexError):
            return OCR_TRANSLATE_TARGETS[0][1]

    def _apply_ocr_controls(self):
        """Refresh the availability of OCR controls according to the state machine (skipped when the page is not built)."""
        buttons = getattr(self, "_ocr_buttons", None)
        if not buttons:
            return
        mode = self._ocr_mode_value()
        enabled = ocr_mode_enabled(mode)
        states = ocr_button_states(
            self._ocr_state, self._ocr_image_path is not None, mode,
            has_table=self._ocr_table_payload is not None)
        for name, button in buttons.items():
            if name in states:
                button.configure(state=states[name])
        combo = getattr(self, "ocr_target_combo", None)
        if combo is not None:
            combo.configure(
                state="readonly" if enabled["translate_target"] else "disabled")
        label = getattr(self, "ocr_target_label", None)
        if label is not None:
            label.configure(
                foreground="#2c3e50" if enabled["translate_target"] else "#999")

    def _ocr_show_result(self, mode):
        """Raise the result pane corresponding to the mode (skipped when not built)."""
        frames = {"general": getattr(self, "ocr_general_frame", None),
                  "translate": getattr(self, "ocr_translate_frame", None),
                  "table": getattr(self, "ocr_table_frame", None),
                  "document": getattr(self, "ocr_document_frame", None)}
        frame = frames.get(mode)
        if frame is not None:
            frame.tkraise()

    def _ocr_on_mode_change(self):
        self._ocr_show_result(self._ocr_mode_value())
        self._apply_ocr_controls()

    def _ocr_choose_image(self):
        """Select an image and fill in the file information (pixels are not loaded; avoids a PIL dependency)."""
        if self._ocr_state != OCR_STATE_IDLE:
            return
        try:
            path = filedialog.askopenfilename(
                title="选择 OCR 图片", filetypes=list(OCR_IMAGE_FILETYPES))
        except tk.TclError:
            return
        if path:
            self._ocr_set_image(path)

    def _ocr_set_image(self, path):
        """Record the image path (extension whitelist + magic-number detection); warn in the status line if reading fails."""
        target = pathlib.Path(path)
        suffix = target.suffix.lower()
        if suffix not in OCR_IMAGE_SUFFIXES:
            self._ocr_set_state(text=f"不支持的图片后缀: {suffix or '（无）'}",
                                error=True)
            return
        try:
            size = target.stat().st_size
            with target.open("rb") as fh:
                head = fh.read(16)
        except OSError as exc:
            self._ocr_set_state(text=f"图片读取失败: {exc}", error=True)
            return
        self._ocr_image_path = str(target)
        fmt = image_magic_format(head)
        self.ocr_file_info_var.set(ocr_file_info_text(target, size, fmt))
        self._ocr_set_state(text=f"已选择图片（{fmt}）")

    def _ocr_start(self):
        """Main thread: validate and submit recognition commands (all sdk calls go through the worker)."""
        if self._ocr_closed or self._ocr_state != OCR_STATE_IDLE:
            return
        if self.ocr is None:
            self._ocr_set_state(text="OCR 库不可用，无法识别", error=True)
            return
        path = self._ocr_image_path
        if not path:
            self._ocr_set_state(text="请先选择图片", error=True)
            return
        mode = self._ocr_mode_value()
        if mode in (OCR_MODE_GENERAL, OCR_MODE_TABLE):
            request = {"image_path": path}
        elif mode == OCR_MODE_TRANSLATE:
            request = {"images": [{"image_path": path}], "t_from": "auto",
                       "t_to": self._ocr_target_value()}
        else:
            request = {"images": [{"image_path": path}]}
        self._ocr_table_payload = None
        self._ocr_document_pages = 0
        self._ocr_document_item_count = 0
        self._ocr_clear_results()
        self._ocr_session = {"mode": mode}
        self._ocr_set_state(OCR_STATE_RUNNING,
                            text=f"识别中（{self.ocr_mode_var.get()}）…")
        self._ocr_submit("run", mode=mode, request=request)

    def _ocr_cancel(self):
        """Cancel document recognition (submit document_cancel; the outcome is finalized via the ERROR(-21) event)."""
        if (self._ocr_state != OCR_STATE_RUNNING
                or self._ocr_mode_value() != OCR_MODE_DOCUMENT):
            return
        self._ocr_set_state(OCR_STATE_CANCELLING, text="正在取消…")
        self._ocr_submit("cancel")

    def _ocr_clear_results(self):
        """Clear the four result areas before starting recognition."""
        widget = getattr(self, "ocr_general_text", None)
        if widget is not None:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.configure(state="disabled")
        for name in ("ocr_translate_tree", "ocr_table_tree", "ocr_document_tree"):
            tree = getattr(self, name, None)
            if tree is not None:
                tree.delete(*tree.get_children())
        progress = getattr(self, "ocr_document_progress_var", None)
        if progress is not None:
            progress.set("等待开始…")

    def _ocr_export_table(self):
        """Table Excel export: base64-decode and write `logs/ocr_table_<timestamp>.xlsx` (keep 20 files)."""
        payload = self._ocr_table_payload
        if not payload:
            self._ocr_set_state(text="暂无可导出的表格结果")
            return
        try:
            data = ocr_excel_bytes(payload.get("excel_base64"))
        except ValueError as exc:
            self._queue_lib_log("ocr_err", f"table export decode failed: {exc}")
            self._ocr_set_state(text=f"Excel 解码失败: {exc}", error=True)
            return
        if not data:
            self._ocr_set_state(text="表格结果不包含 Excel 数据")
            return
        path = LOG_DIR / ocr_table_export_name()
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError as exc:
            self._queue_lib_log("ocr_err", f"table export failed: {exc}")
            self._ocr_set_state(text=f"导出失败: {exc}", error=True)
            return
        prune_pcm_dumps(LOG_DIR, pattern=OCR_TABLE_EXPORT_GLOB,
                        keep=OCR_TABLE_EXPORT_KEEP)
        self._queue_lib_log("ocr_api", f"table export={path} bytes={len(data)}")
        self._ocr_set_state(text=f"已导出 {path.name}（{len(data)} 字节）")

    # ---------------- OCR worker (blocking sdk calls) ----------------
    def _ocr_submit(self, op, **payload):
        """Main thread: enqueue commands to the worker queue (the sole OCR sdk calling thread, avoiding UI blocking)."""
        if self._ocr_thread is None:
            self._start_ocr_worker()
        self._ocr_cmds.put({"op": op, **payload})

    def _start_ocr_worker(self):
        if self._ocr_thread is not None:
            return
        self._ocr_thread = threading.Thread(target=self._ocr_worker, daemon=True)
        self._ocr_thread.start()

    def _ocr_worker(self):
        """OCR worker: executes blocking calls serially; the document handle is lazily created on the first document command.

        general/translate/table block synchronously (20s/120s/30s timeouts); in document mode start is asynchronous,
        with results returned to the main thread via PAGE/COMPLETE/ERROR events; the None sentinel exits and finishes by destroying the handle.
        """
        handle = None
        try:
            while True:
                cmd = self._ocr_cmds.get()
                if cmd is None:
                    break
                op = cmd["op"]
                try:
                    if op == "run":
                        mode = cmd["mode"]
                        if mode == OCR_MODE_DOCUMENT:
                            if handle is None:
                                handle = self.ocr.document_create(self._on_ocr_event)
                            rc = self.ocr.document_start(handle, cmd["request"])
                            self._ocr_ui.put({
                                "op": "document_started", "rc": rc,
                                "last_error": self.ocr.last_error()})
                        else:
                            fn = {"general": self.ocr.general,
                                  "translate": self.ocr.translate,
                                  "table": self.ocr.table}[mode]
                            code, payload = fn(cmd["request"])
                            self._ocr_ui.put({
                                "op": "result", "mode": mode, "code": code,
                                "payload": payload,
                                "last_error": self.ocr.last_error()})
                    elif op == "cancel":
                        rc = (self.ocr.document_cancel(handle)
                              if handle is not None else -21)
                        self._ocr_ui.put({"op": "cancel_done", "rc": rc,
                                          "last_error": self.ocr.last_error()})
                except Exception as exc:  # noqa: BLE001  the worker must not die
                    self._ocr_ui.put({"op": "error", "mode": cmd.get("mode"),
                                      "error": str(exc)})
        finally:
            if handle is not None:
                try:
                    self.ocr.document_destroy(handle)
                except Exception as exc:  # noqa: BLE001
                    print(f"[demo] OCR 收尾 destroy 失败: {exc}", file=sys.stderr)

    # ---------------- OCR events/worker results (callback thread → main thread) ----------------
    def _on_ocr_event(self, kind, json_bytes, _user):
        """OCR document event callback (dispatch thread): only enqueues to the UI queue; Tk always goes back to the main thread."""
        self._ocr_events.put((kind, bytes(json_bytes) if json_bytes else b""))

    def _drain_ocr_events(self):
        """Main thread consumes OCR document events: raw JSON goes to the log pane; page/complete/error are rendered."""
        while True:
            try:
                kind, raw = self._ocr_events.get_nowait()
            except queue.Empty:
                return
            self._queue_lib_log("ocr", raw.decode("utf-8", "replace") if raw else "{}")
            try:
                msg = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                msg = {}
            if kind == OCR_EVENT_PAGE:
                data = msg.get("data") or {}
                page = data.get("page")
                self._ocr_document_pages = max(
                    self._ocr_document_pages, int(page or 0))
                for text in ocr_document_items(msg):
                    self._ocr_append_document_row(page, text)
                self.ocr_document_progress_var.set(
                    ocr_document_progress_text(page, data.get("total")))
            elif kind == OCR_EVENT_COMPLETE:
                pages = (msg.get("data") or {}).get("pages")
                if pages is None:
                    pages = self._ocr_document_pages  # fall back to the page event count when the payload is absent
                self._ocr_session = None
                self._ocr_set_state(
                    OCR_STATE_IDLE,
                    text=f"文档识别完成：{pages} 页 / "
                         f"{self._ocr_document_item_count} 条")
            elif kind == OCR_EVENT_ERROR:
                code = msg.get("code")
                self._ocr_session = None
                if code == -21:
                    self._ocr_set_state(OCR_STATE_IDLE, text="已取消")
                else:
                    self._ocr_set_state(
                        OCR_STATE_IDLE,
                        text=f"识别错误 code={code}（{ocr_error_label(code)}）: "
                             f"{msg.get('data')}", error=True)

    def _drain_ocr_ui(self):
        """Main thread consumes OCR worker results: rendering of synchronous results / document start and cancel acknowledgements."""
        while True:
            try:
                msg = self._ocr_ui.get_nowait()
            except queue.Empty:
                return
            op = msg.get("op")
            if op == "result":
                self._ocr_result(msg)
            elif op == "document_started":
                self._ocr_document_started(msg)
            elif op == "cancel_done":
                self._ocr_cancel_done(msg)
            elif op == "error":
                self._ocr_session = None
                self._ocr_set_state(
                    OCR_STATE_IDLE,
                    text=f"{msg.get('mode') or 'OCR'} 调用异常: {msg.get('error')}",
                    error=True)

    def _ocr_result(self, msg):
        """Synchronous API result handling: render the result area on success; on failure return to Idle and provide an error classification."""
        mode = msg.get("mode")
        code = msg.get("code")
        if code != 0:
            self._ocr_session = None
            self._ocr_set_state(
                OCR_STATE_IDLE,
                text=f"{mode or 'OCR'} 识别失败 code={code}"
                     f"（{ocr_error_label(code)}）: {msg.get('last_error')}",
                error=True)
            return
        payload = msg.get("payload") or {}
        if mode == OCR_MODE_GENERAL:
            paragraphs = ocr_general_paragraphs(payload)
            self._render_ocr_general(paragraphs)
            text = f"通用识别完成：{len(paragraphs)} 段"
        elif mode == OCR_MODE_TRANSLATE:
            pairs = ocr_translate_pairs(payload)
            self._render_ocr_translate(pairs)
            text = f"翻译完成：{len(pairs)} 条"
        elif mode == OCR_MODE_TABLE:
            self._ocr_table_payload = payload
            rows = ocr_table_rows(payload)
            excel_len = 0
            if payload.get("excel_base64"):
                try:
                    excel_len = len(ocr_excel_bytes(payload.get("excel_base64")))
                except ValueError:
                    excel_len = 0
            self._render_ocr_table(rows)
            text = f"表格识别完成：{len(rows)} 个单元格（Excel {excel_len} 字节）"
        else:
            text = "识别完成"
        self._ocr_session = None
        self._ocr_set_state(OCR_STATE_IDLE, text=text)
        self._queue_lib_log("ocr_api", text)

    def _ocr_document_started(self, msg):
        """Document start acknowledgement: on failure return to Idle (-31 also triggers an asynchronous ERROR event); on success wait for the first page."""
        rc = msg.get("rc")
        if rc != 0:
            self._ocr_session = None
            self._ocr_set_state(
                OCR_STATE_IDLE,
                text=f"文档识别启动失败 rc={rc}（{ocr_error_label(rc)}）: "
                     f"{msg.get('last_error')}", error=True)
            return
        self.ocr_document_progress_var.set("等待首页结果…")
        self._queue_lib_log("ocr_api", "document_start rc=0")

    def _ocr_cancel_done(self, msg):
        """Cancel acknowledgement: 0 waits for the asynchronous ERROR(-21) to finalize; -21 means not running and is treated as already cancelled.

        Late race: the ERROR(-21) event may be consumed before this acknowledgement and clear the session — in that case do not
        fall back to "cancelling" (otherwise the state gets stuck permanently); stay in the already-returned Idle state.
        """
        rc = msg.get("rc")
        if rc == 0:
            if self._ocr_session is not None:
                self._ocr_set_state(OCR_STATE_CANCELLING, text="取消中…")
        elif rc == -21:
            self._ocr_session = None
            self._ocr_set_state(OCR_STATE_IDLE, text="已取消（未在运行）")
        else:
            self._ocr_set_state(
                OCR_STATE_RUNNING,
                text=f"取消失败 rc={rc}（{ocr_error_label(rc)}）: "
                     f"{msg.get('last_error')}", error=True)

    def _render_ocr_general(self, paragraphs):
        """General result rendering: write paragraphs line by line to the read-only text area; return the number of paragraphs."""
        widget = getattr(self, "ocr_general_text", None)
        if widget is None:
            return len(paragraphs)
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        for text in paragraphs:
            widget.insert("end", f"{text}\n")
        widget.see("end")
        widget.configure(state="disabled")
        return len(paragraphs)

    def _render_ocr_translate(self, pairs):
        """Translation result rendering: write source/translation pairs line by line to the table; return the number of entries."""
        tree = getattr(self, "ocr_translate_tree", None)
        if tree is None:
            return len(pairs)
        tree.delete(*tree.get_children())
        for source, target in pairs:
            tree.insert("", "end", values=(source, target))
        return len(pairs)

    def _render_ocr_table(self, rows):
        """Table result rendering: write cells summaries line by line to the table; return the number of rows."""
        tree = getattr(self, "ocr_table_tree", None)
        if tree is None:
            return len(rows)
        tree.delete(*tree.get_children())
        for row in rows:
            tree.insert("", "end", values=row)
        return len(rows)

    def _ocr_append_document_row(self, page, text):
        """Append a document page entry as one row and scroll to the bottom (skipped when the page is not built)."""
        tree = getattr(self, "ocr_document_tree", None)
        if tree is None:
            return
        iid = tree.insert("", "end",
                          values=("?" if page is None else page, text))
        tree.see(iid)
        self._ocr_document_item_count += 1

    # ---------------- Clipboard page (mspeech-clipboard) ----------------
    def _build_clipboard_page(self):
        """Clipboard page: text read/write, backup/restore, PNG write + delivery test (3s countdown)."""
        page = ttk.Frame(self.notebook, padding=8)
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(4, 2))
        ttk.Label(bar, text="剪贴板", font=("Helvetica", 11, "bold")).pack(side="left")
        self.clipboard_state_label = ttk.Label(
            bar, textvariable=self.clipboard_state_var, foreground="#666")
        self.clipboard_state_label.pack(side="left", padx=12)
        self._clipboard_buttons = {}
        for name, text, cmd in (("read", "读取", self._clipboard_read),
                                ("write", "写入", self._clipboard_write),
                                ("backup", "备份", self._clipboard_backup),
                                ("restore", "还原", self._clipboard_restore),
                                ("write_png", "写 PNG…", self._clipboard_write_png)):
            self._clipboard_buttons[name] = ttk.Button(bar, text=text, command=cmd)
            self._clipboard_buttons[name].pack(side="left", padx=(0, 6))
        ttk.Label(bar, textvariable=self.clipboard_backup_var,
                  foreground="#666").pack(side="left", padx=(8, 0))
        ttk.Button(page, text="清空文本框",
                   command=self._clipboard_clear_text).pack(anchor="w", pady=(4, 0))

        text_frame = ttk.Frame(page)
        text_frame.pack(fill="both", expand=True, pady=(4, 0))
        self.clipboard_text = tk.Text(text_frame, wrap="word", height=10)
        scroll = ttk.Scrollbar(text_frame, orient="vertical",
                               command=self.clipboard_text.yview)
        self.clipboard_text.configure(yscrollcommand=scroll.set)
        self.clipboard_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        # Refresh the availability of "Write/Deliver" immediately when the text changes.
        self.clipboard_text.bind(
            "<KeyRelease>", lambda _e: self._apply_clipboard_controls())

        deliver = ttk.LabelFrame(page, text="投递测试", padding=8)
        deliver.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(deliver)
        row.pack(fill="x")
        ttk.Label(row, text="文本").pack(side="left")
        self.clipboard_deliver_var = tk.StringVar(value="")
        self.clipboard_deliver_entry = ttk.Entry(
            row, textvariable=self.clipboard_deliver_var, width=40)
        self.clipboard_deliver_entry.pack(side="left", padx=(4, 8))
        self.clipboard_deliver_entry.bind(
            "<KeyRelease>", lambda _e: self._apply_clipboard_controls())
        ttk.Label(row, text="模式").pack(side="left")
        self.clipboard_mode_var = tk.StringVar(value=CLIPBOARD_MODES[0][0])
        self.clipboard_mode_combo = ttk.Combobox(
            row, textvariable=self.clipboard_mode_var, state="readonly", width=10,
            values=[label for label, _ in CLIPBOARD_MODES])
        self.clipboard_mode_combo.current(0)
        self.clipboard_mode_combo.pack(side="left", padx=(2, 8))
        ttk.Label(row, text="PostAction").pack(side="left")
        self.clipboard_post_var = tk.StringVar(value=CLIPBOARD_POST_ACTIONS[0][0])
        self.clipboard_post_combo = ttk.Combobox(
            row, textvariable=self.clipboard_post_var, state="readonly", width=10,
            values=[label for label, _ in CLIPBOARD_POST_ACTIONS])
        self.clipboard_post_combo.current(0)
        self.clipboard_post_combo.pack(side="left", padx=(2, 8))
        self._clipboard_buttons["deliver"] = ttk.Button(
            row, text="投递", command=self._clipboard_deliver)
        self._clipboard_buttons["deliver"].pack(side="left")
        ttk.Label(deliver,
                  text=(f"{CLIPBOARD_DELIVER_SECONDS} 秒后投递到当前前台应用，"
                        "请先切换目标窗口；投递依赖辅助功能权限，未授权时按键可能"
                        "被系统静默丢弃"),
                  foreground="#666", wraplength=1000,
                  justify="left").pack(anchor="w", pady=(6, 0))

        self.notebook.add(page, text="剪贴板")
        self._clipboard_set_state(text="空闲")

    def _clipboard_set_state(self, state=None, text=None, error=False):
        """Update the clipboard status line + widget state machine (unified entry point for user actions and delivery results)."""
        if state is not None:
            self._clipboard_state = state
        if text is None:
            text = ("空闲" if self._clipboard_state == CLIPBOARD_STATE_IDLE
                    else "投递中…")
        self.clipboard_state_var.set(text)
        label = getattr(self, "clipboard_state_label", None)
        if label is not None:
            label.configure(foreground="#b00020" if error else "#666")
        self._apply_clipboard_controls()

    def _apply_clipboard_controls(self):
        """Refresh clipboard widget availability based on the state machine and non-empty text (skipped when the page is not built)."""
        buttons = getattr(self, "_clipboard_buttons", None)
        if not buttons:
            return
        has_text = bool(self.clipboard_text.get("1.0", "end-1c"))
        deliver_var = getattr(self, "clipboard_deliver_var", None)
        has_deliver = bool(deliver_var.get()) if deliver_var is not None else False
        states = clipboard_button_states(
            self._clipboard_state, has_text, has_deliver)
        for name, button in buttons.items():
            if name in states:
                button.configure(state=states[name])

    def _clipboard_mode_value(self) -> str:
        """Current delivery mode value (falls back to clipboard when the widget is not built)."""
        combo = getattr(self, "clipboard_mode_combo", None)
        try:
            return CLIPBOARD_MODES[combo.current()][1]
        except (tk.TclError, IndexError, AttributeError):
            return CLIPBOARD_MODES[0][1]

    def _clipboard_post_value(self) -> str:
        """Current PostAction value (falls back to none when the widget is not built)."""
        combo = getattr(self, "clipboard_post_combo", None)
        try:
            return CLIPBOARD_POST_ACTIONS[combo.current()][1]
        except (tk.TclError, IndexError, AttributeError):
            return CLIPBOARD_POST_ACTIONS[0][1]

    def _clipboard_clear_text(self):
        self.clipboard_text.delete("1.0", "end")
        self._apply_clipboard_controls()

    def _clipboard_read(self):
        """Read clipboard → echo text + changeCount (no text content returns an empty string, not an error)."""
        if self.clipboard is None:
            self._clipboard_set_state(text="剪贴板库不可用", error=True)
            return
        try:
            text = self.clipboard.read_text()
            count = self.clipboard.change_count()
        except Exception as exc:  # noqa: BLE001
            self._clipboard_set_state(text=f"读取失败: {exc}", error=True)
            return
        self.clipboard_text.delete("1.0", "end")
        self.clipboard_text.insert("1.0", text)
        self._clipboard_set_state(
            text=clipboard_result_text("读取", 0, change_count=count)
            + (f" 长度={len(text)}" if text else "（无文本内容）"))

    def _clipboard_write(self):
        """Text box content → system clipboard."""
        if self.clipboard is None:
            self._clipboard_set_state(text="剪贴板库不可用", error=True)
            return
        try:
            text = self.clipboard_text.get("1.0", "end-1c")
            rc = self.clipboard.write_text(text)
            error = self.clipboard.last_error() if rc != 0 else ""
            count = self.clipboard.change_count()
        except Exception as exc:  # noqa: BLE001
            self._clipboard_set_state(text=f"写入失败: {exc}", error=True)
            return
        self._clipboard_set_state(
            text=clipboard_result_text("写入", rc, error, change_count=count),
            error=rc != 0)

    def _clipboard_backup(self):
        """Back up all formats of the clipboard's main item (overwrites the old backup; thread-local, must be restored on the same thread)."""
        if self.clipboard is None:
            self._clipboard_set_state(text="剪贴板库不可用", error=True)
            return
        try:
            rc = self.clipboard.backup()
            error = self.clipboard.last_error() if rc != 0 else ""
        except Exception as exc:  # noqa: BLE001
            self._clipboard_set_state(text=f"备份失败: {exc}", error=True)
            return
        if rc == 0:
            self._clipboard_has_backup = True
            self.clipboard_backup_var.set(clipboard_backup_status_text(True))
        self._clipboard_set_state(
            text=clipboard_result_text("备份", rc, error), error=rc != 0)

    def _clipboard_restore(self):
        """One-shot restore of the backup; show a prompt when there is no backup (the library's no-op returns 0, indistinguishable)."""
        if self.clipboard is None:
            self._clipboard_set_state(text="剪贴板库不可用", error=True)
            return
        if not self._clipboard_has_backup:
            self._clipboard_set_state(text="无备份可还原，请先点「备份」", error=True)
            return
        try:
            rc = self.clipboard.restore()
            error = self.clipboard.last_error() if rc != 0 else ""
        except Exception as exc:  # noqa: BLE001
            self._clipboard_set_state(text=f"还原失败: {exc}", error=True)
            return
        if rc == 0:
            self._clipboard_has_backup = False
            self.clipboard_backup_var.set(clipboard_backup_status_text(False))
        self._clipboard_set_state(
            text=clipboard_result_text("还原", rc, error), error=rc != 0)

    def _clipboard_write_png(self):
        """Select a .png file → write_png writes it to the clipboard."""
        if self.clipboard is None:
            self._clipboard_set_state(text="剪贴板库不可用", error=True)
            return
        try:
            path = filedialog.askopenfilename(
                title="选择 PNG 图片", filetypes=list(CLIPBOARD_PNG_FILETYPES))
        except tk.TclError:
            return
        if not path:
            return
        target = pathlib.Path(path)
        if target.suffix.lower() != ".png":
            self._clipboard_set_state(
                text=f"仅支持 PNG（当前后缀 {target.suffix or '无'}）", error=True)
            return
        try:
            data = target.read_bytes()
        except OSError as exc:
            self._clipboard_set_state(text=f"读取图片失败: {exc}", error=True)
            return
        try:
            rc = self.clipboard.write_png(data)
        except Exception as exc:  # noqa: BLE001
            self._clipboard_set_state(text=f"写入 PNG 失败: {exc}", error=True)
            return
        error = self.clipboard.last_error() if rc != 0 else ""
        self._clipboard_set_state(
            text=clipboard_result_text(f"写入 PNG（{len(data)} 字节）", rc, error),
            error=rc != 0)

    def _clipboard_deliver(self):
        """Delivery test: after a 3-second countdown, a short thread executes deliver_text (synchronous blocking)."""
        if self._clipboard_state != CLIPBOARD_STATE_IDLE:
            return
        if self.clipboard is None:
            self._clipboard_set_state(text="剪贴板库不可用", error=True)
            return
        text = self.clipboard_deliver_var.get()
        if not text:
            self._clipboard_set_state(text="请输入要投递的文本", error=True)
            return
        mode = self._clipboard_mode_value()
        post_action = self._clipboard_post_value()
        self._clipboard_set_state(CLIPBOARD_STATE_DELIVERING)
        self._queue_lib_log(
            "clipboard",
            f"deliver schedule mode={mode} post_action={post_action} len={len(text)}")
        self._clipboard_countdown(CLIPBOARD_DELIVER_SECONDS, text, mode, post_action)

    def _clipboard_countdown(self, seconds, text, mode, post_action):
        """Countdown status line (after once per second); when time is up, submit the delivery thread."""
        self._clipboard_set_state(
            text=clipboard_deliver_countdown_text(seconds, mode, post_action))
        if seconds <= 0:
            self._clipboard_deliver_now(text, mode, post_action)
            return
        self._clipboard_countdown_job = self.after(
            1000, lambda: self._clipboard_countdown(
                seconds - 1, text, mode, post_action))

    def _clipboard_deliver_now(self, text, mode, post_action):
        """Short thread executes deliver_text; the result returns to the main thread via `_clipboard_ui`."""
        self._clipboard_countdown_job = None
        payload = clipboard_deliver_payload(mode, post_action)
        lib = self.clipboard
        ui = self._clipboard_ui

        def work():
            try:
                rc = lib.deliver_text(text, payload)
                ui.put((rc, "" if rc == 0 else lib.last_error()))
            except Exception as exc:  # noqa: BLE001 the callback thread must not raise
                ui.put((-99, str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _drain_clipboard_ui(self):
        """Main thread consumes the delivery result: status line text + re-enable widgets."""
        while True:
            try:
                rc, error = self._clipboard_ui.get_nowait()
            except queue.Empty:
                return
            self._clipboard_set_state(
                CLIPBOARD_STATE_IDLE,
                text=clipboard_deliver_result_text(rc, error), error=rc != 0)

    # ---------------- Selection page (mspeech-selection) ----------------
    def _build_selection_page(self):
        """Selection page: permission refresh + listening toggle + event list + get selection now/one-click translation."""
        page = ttk.Frame(self.notebook, padding=8)
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(4, 2))
        ttk.Label(bar, text="划词", font=("Helvetica", 11, "bold")).pack(side="left")
        self.selection_state_label = ttk.Label(
            bar, textvariable=self.selection_state_var, foreground="#666")
        self.selection_state_label.pack(side="left", padx=12)
        self._selection_buttons = {}
        for name, text, cmd in (("refresh", "刷新权限", self._selection_refresh_permissions),
                                ("start", "开始监听", self._selection_start),
                                ("stop", "停止监听", self._selection_stop),
                                ("get", "立即取词", self._selection_get_text),
                                ("translate", "一键翻译", self._selection_translate)):
            self._selection_buttons[name] = ttk.Button(bar, text=text, command=cmd)
            self._selection_buttons[name].pack(side="left", padx=(0, 6))
        ttk.Label(page, textvariable=self.selection_permission_var,
                  foreground="#2c3e50", justify="left",
                  wraplength=1000).pack(anchor="w", pady=(4, 0))
        ttk.Label(page, text=SELECTION_PERMISSION_HINT, foreground="#666",
                  justify="left", wraplength=1000).pack(anchor="w")

        paned = ttk.Panedwindow(page, orient="vertical")
        paned.pack(fill="both", expand=True, pady=(6, 0))

        events = ttk.Frame(paned)
        head = ttk.Frame(events)
        head.pack(fill="x")
        ttk.Label(head, text="划词事件（最多保留 200 条）",
                  font=("Helvetica", 11, "bold")).pack(side="left")
        ttk.Button(head, text="清空",
                   command=self._selection_clear_events).pack(side="right")
        events_frame = ttk.Frame(events)
        events_frame.pack(fill="both", expand=True, pady=(2, 0))
        self.selection_events_text = tk.Text(
            events_frame, state="disabled", wrap="none", height=10, font=("Menlo", 10))
        events_scroll = ttk.Scrollbar(events_frame, orient="vertical",
                                      command=self.selection_events_text.yview)
        self.selection_events_text.configure(yscrollcommand=events_scroll.set)
        self.selection_events_text.pack(side="left", fill="both", expand=True)
        events_scroll.pack(side="right", fill="y")
        paned.add(events, weight=6)

        detail = ttk.Frame(paned)
        ttk.Label(detail, text="取词结果").pack(anchor="w")
        detail_frame = ttk.Frame(detail)
        detail_frame.pack(fill="both", expand=True, pady=(2, 4))
        self.selection_result_text = tk.Text(
            detail_frame, state="disabled", wrap="word", height=5)
        detail_scroll = ttk.Scrollbar(detail_frame, orient="vertical",
                                      command=self.selection_result_text.yview)
        self.selection_result_text.configure(yscrollcommand=detail_scroll.set)
        self.selection_result_text.pack(side="left", fill="both", expand=True)
        detail_scroll.pack(side="right", fill="y")
        ttk.Label(detail, text=f"翻译结果（auto → {SELECTION_TRANSLATE_TO}）").pack(
            anchor="w")
        ttk.Label(detail, textvariable=self.selection_translate_var,
                  foreground="#1e6b3a", justify="left",
                  wraplength=1000).pack(anchor="w", pady=(2, 0))
        paned.add(detail, weight=4)

        self.notebook.add(page, text="划词")
        self._apply_selection_controls()

    def _selection_set_status(self, text=None, error=False):
        """Update the selection status line + widget state machine (unified entry point for user actions/worker results)."""
        if text is None:
            text = "监听中" if self._selection_monitoring else "空闲（未监听）"
        self.selection_state_var.set(text)
        label = getattr(self, "selection_state_label", None)
        if label is not None:
            label.configure(foreground="#b00020" if error else "#666")
        self._apply_selection_controls()

    def _apply_selection_controls(self):
        """Refresh selection widget availability based on the listening/busy state (skipped when the page is not built)."""
        buttons = getattr(self, "_selection_buttons", None)
        if not buttons:
            return
        states = selection_button_states(
            self._selection_monitoring, self._selection_pending)
        for name, button in buttons.items():
            if name in states:
                button.configure(state=states[name])

    def _selection_load_permissions(self):
        """Silently refresh the permission label (on failure, just keep the old value; called after loading/after listening starts)."""
        if self.sel is None:
            return
        try:
            perms = self.sel.check_permissions()
        except Exception:  # noqa: BLE001
            return
        self.selection_permission_var.set(selection_permission_text(perms))

    def _selection_refresh_permissions(self):
        """Refresh permission display + guidance (the query is not dispatched via the main thread, so it can be called directly on the main thread)."""
        if self.sel is None:
            self._selection_set_status(text="划词库不可用", error=True)
            return
        try:
            perms = self.sel.check_permissions()
        except Exception as exc:  # noqa: BLE001
            self._selection_set_status(text=f"权限查询失败: {exc}", error=True)
            return
        self.selection_permission_var.set(selection_permission_text(perms))
        self._selection_set_status(text="权限已刷新")

    def _selection_start(self):
        if self._selection_pending or self._selection_monitoring:
            return
        if self.sel is None:
            self._selection_set_status(text="划词库不可用，无法监听", error=True)
            return
        self._selection_pending = True
        self._selection_set_status(text="正在启动监听…")
        self._selection_submit("monitor_start")

    def _selection_stop(self):
        if self._selection_pending or not self._selection_monitoring:
            return
        self._selection_pending = True
        self._selection_set_status(text="正在停止监听…")
        self._selection_submit("monitor_stop")

    def _selection_get_text(self):
        if self._selection_pending:
            return
        if self.sel is None:
            self._selection_set_status(text="划词库不可用，无法取词", error=True)
            return
        self._selection_pending = True
        self._selection_set_status(text="取词中…（最长 10s）")
        self._selection_submit("get_text")

    def _selection_translate(self):
        """One-click translation: reuse the most recently captured text; if empty, capture the text first inside the worker."""
        if self._selection_pending:
            return
        if self.sel is None:
            self._selection_set_status(text="划词库不可用，无法取词", error=True)
            return
        if self.translator is None:
            self._selection_set_status(text="翻译库不可用，无法翻译", error=True)
            return
        self._selection_pending = True
        self._selection_set_status(text="翻译中…")
        self._selection_submit("translate", text=self._selection_text or None)

    def _selection_clear_events(self):
        widget = getattr(self, "selection_events_text", None)
        if widget is None:
            return
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.configure(state="disabled")

    # ---- selection worker (blocking SDK calls serialized on a single thread) ----
    def _selection_submit(self, op, **payload):
        if self._selection_thread is None:
            self._start_selection_worker()
        self._selection_cmds.put({"op": op, **payload})

    def _start_selection_worker(self):
        if self._selection_thread is not None:
            return
        self._selection_thread = threading.Thread(
            target=self._selection_worker, daemon=True)
        self._selection_thread.start()

    def _selection_worker(self):
        """Selection worker: listening toggle/text capture/translation run serially; results return to the main thread via `_selection_ui`."""
        try:
            while True:
                cmd = self._selection_cmds.get()
                if cmd is None:
                    break
                op = cmd["op"]
                try:
                    if op == "monitor_start":
                        handle = None
                        try:
                            handle = self.sel.monitor_create(
                                self._on_selection_event)
                            rc = self.sel.monitor_start(handle)
                        except Exception as exc:  # noqa: BLE001
                            if handle is not None:
                                try:
                                    self.sel.monitor_destroy(handle)
                                except Exception:  # noqa: BLE001
                                    pass
                            self._selection_ui.put({
                                "op": "monitor_failed", "rc": -99,
                                "error": str(exc)})
                            continue
                        if rc != 0:
                            try:
                                self.sel.monitor_destroy(handle)
                            except Exception:  # noqa: BLE001
                                pass
                            self._selection_ui.put({
                                "op": "monitor_failed", "rc": rc,
                                "error": self.sel.last_error()})
                            continue
                        self._selection_handle = handle
                        self._selection_ui.put({"op": "monitor_started"})
                    elif op == "monitor_stop":
                        handle = self._selection_handle
                        self._selection_handle = None
                        rcs = {}
                        for name in ("stop", "destroy"):
                            if handle is None:
                                rcs[name] = None
                                continue
                            try:
                                rcs[name] = getattr(
                                    self.sel, f"monitor_{name}")(handle)
                            except Exception as exc:  # noqa: BLE001
                                rcs[name] = f"err:{exc}"
                        self._selection_ui.put(
                            {"op": "monitor_stopped", "rcs": rcs})
                    elif op == "get_text":
                        payload = self.sel.get_text()
                        self._selection_ui.put(
                            {"op": "detected", "payload": payload})
                    elif op == "translate":
                        text = cmd.get("text")
                        if not text:
                            payload = self.sel.get_text()
                            self._selection_ui.put(
                                {"op": "payload", "payload": payload})
                            text = str((payload or {}).get("text") or "")
                        if not text:
                            self._selection_ui.put({"op": "translate_empty"})
                            continue
                        code, payload = self.translator.translate_mt(
                            text, "auto", SELECTION_TRANSLATE_TO)
                        self._selection_ui.put({
                            "op": "translated", "code": code,
                            "payload": payload, "text": text})
                except Exception as exc:  # noqa: BLE001  the worker must not die
                    self._selection_ui.put({"op": "error", "error": str(exc)})
        finally:
            # Window-close sentinel exit: if listening, stop + destroy (stop blocks until the native thread exits).
            handle = self._selection_handle
            self._selection_handle = None
            if handle is not None and self.sel is not None:
                for name in ("stop", "destroy"):
                    try:
                        getattr(self.sel, f"monitor_{name}")(handle)
                    except Exception:  # noqa: BLE001
                        pass

    def _on_selection_event(self, json_bytes, _user):
        """Listening event callback (triggered on the main thread's main queue): only enqueues; the 30ms pump renders uniformly."""
        self._selection_events.put(bytes(json_bytes) if json_bytes else b"")

    def _drain_selection_events(self):
        """Main thread consumes listening events: append lines one by one and trim to the limit (scroll to the bottom)."""
        widget = getattr(self, "selection_events_text", None)
        while True:
            try:
                raw = self._selection_events.get_nowait()
            except queue.Empty:
                return
            if widget is None:
                continue
            try:
                msg = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                msg = {}
            widget.configure(state="normal")
            widget.insert("end", selection_event_line(msg) + "\n")
            self._voice_trim_lines(
                widget, keep_lines=SELECTION_EVENT_LOG_MAX_LINES)
            widget.see("end")
            widget.configure(state="disabled")

    def _drain_selection_ui(self):
        """Main thread consumes selection worker results: state machine/captured text/translation results."""
        while True:
            try:
                msg = self._selection_ui.get_nowait()
            except queue.Empty:
                return
            self._handle_selection_ui(msg)

    def _handle_selection_ui(self, msg):
        """Land worker results; only the terminate message clears `_selection_pending` (prevents duplicate enqueueing).

        `payload` is only an intermediate "capture text before translating" message: it renders the captured text but does not clear pending or set a terminal state; the terminal state is given by the subsequent `translated` / `translate_empty`.
        """
        op = msg.get("op")
        if op == "monitor_started":
            self._selection_pending = False
            self._selection_monitoring = True
            self._selection_set_status(text="监听中（取词与翻译可用）")
            self._selection_load_permissions()
        elif op == "monitor_failed":
            self._selection_pending = False
            detail = selection_monitor_error_text(msg.get("rc"))
            if msg.get("error"):
                detail += f"（{msg['error']}）"
            self._selection_set_status(text=detail, error=True)
        elif op == "monitor_stopped":
            self._selection_pending = False
            self._selection_monitoring = False
            rcs = msg.get("rcs") or {}
            note = " ".join(f"{name}={rc}" for name, rc in rcs.items())
            self._selection_set_status(
                text=f"已停止监听（{note}）" if note else "已停止监听")
        elif op == "payload":
            payload = msg.get("payload") or {}
            self._selection_text = str(payload.get("text") or "")
            self._selection_render_result(selection_payload_text(payload))
        elif op == "detected":
            self._selection_pending = False
            payload = msg.get("payload") or {}
            self._selection_text = str(payload.get("text") or "")
            self._selection_render_result(selection_payload_text(payload))
            if self._selection_text:
                self._selection_set_status(
                    text=f"取词完成（{len(self._selection_text)} 字）")
            else:
                self._selection_set_status(text="未检测到选中文本")
        elif op == "translate_empty":
            self._selection_pending = False
            self._selection_set_status(text="未检测到选中文本", error=True)
        elif op == "translated":
            self._selection_pending = False
            code = msg.get("code")
            if code == 0:
                result = join_translation(msg.get("payload") or {})
                self.selection_translate_var.set(result or "（空译文）")
                self._selection_set_status(text=f"翻译完成（{len(result)} 字）")
            else:
                self.selection_translate_var.set("")
                self._selection_set_status(
                    text=f"翻译失败 code={code}（{msg.get('text', '')[:20]}）",
                    error=True)
        elif op == "error":
            self._selection_pending = False
            self._selection_set_status(
                text=f"划词调用异常: {msg.get('error')}", error=True)

    def _selection_render_result(self, text):
        widget = getattr(self, "selection_result_text", None)
        if widget is None:
            return
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _voice_warnings(self) -> list[str]:
        """Library load-failure warning (persistently displayed, not overwritten by later status updates)."""
        warnings = []
        if self._voice_available is False:
            warnings.append("语音库不可用")
        if self._translate_available is False:
            warnings.append("翻译库不可用")
        return warnings

    def _voice_set_state(self, text=None, **parts):
        """Update the status line: after overriding with parts, join `key:value`; text is displayed directly (errors/hints).

        The library load-failure warning is appended at the end of the status line as `[...]`, so no update loses it.
        """
        if text is None:
            self._voice_state.update(parts)
            text = " ".join(f"{key}:{value}" for key, value in self._voice_state.items())
        warnings = self._voice_warnings()
        if warnings:
            text = f"{text} [{' '.join(warnings)}]"
        # Defensive: do not crash even when called early in __init__ (fields not yet initialized) (see __init__ for the ordering guarantees).
        dropped = getattr(self, "_pcm_dropped", 0)
        if dropped:
            text = f"{text} 丢帧:{dropped}"
        self.voice_state_var.set(text)

    def _voice_set_interim(self, text, owner=None):
        """Recognition area interim line: written after deleting the previous interim (if empty, only clear and set owner=None).

        `owner` is the session token that produced this interim; on finalization, ownership decides whether to clear the line (see
        `_handle_final`), avoiding an old session's final being shown together with pending-calibration text or mistakenly clearing another session's text.
        """
        widget = self.voice_text
        widget.configure(state="normal")
        ranges = widget.tag_ranges("interim")
        if ranges:
            widget.delete(str(ranges[0]), str(ranges[-1]))
        if text:
            self._voice_interim_owner = owner
            widget.insert("end", text, "interim")
            widget.see("end")
        else:
            self._voice_interim_owner = None
        widget.configure(state="disabled")

    def _voice_append_final(self, text, clear_interim=True):
        """Recognition area finalization: by default clear the interim line, then append a line with the final label.

        When a late final belongs to a non-active session, pass `clear_interim=False`: only append the old session's text;
        the current active session's interim line must not be cleared.
        """
        widget = self.voice_text
        widget.configure(state="normal")
        if clear_interim:
            ranges = widget.tag_ranges("interim")
            if ranges:
                widget.delete(str(ranges[0]), str(ranges[-1]))
            self._voice_interim_owner = None
        widget.insert("end", f"{text}\n", "final")
        self._voice_trim_lines(widget)
        widget.see("end")
        widget.configure(state="disabled")

    def _voice_append_translation(self, seg_no, text):
        """Append a `[segment number] translation` line to the translation area."""
        widget = self.voice_trans_text
        widget.configure(state="normal")
        widget.insert("end", f"[{seg_no}] {text}\n")
        self._voice_trim_lines(widget)
        widget.see("end")
        widget.configure(state="disabled")

    @staticmethod
    def _voice_trim_lines(widget, keep_lines=200):
        """Text line limit: trim whole lines from the head when the limit is exceeded."""
        line_count = int(widget.index("end-1c").split(".", 1)[0])
        if line_count > keep_lines:
            widget.delete("1.0", f"{line_count - keep_lines + 1}.0")

    # ---------------- quick-transfer page (mspeech-transfer) ----------------
    def _build_transfer_page(self):
        """Quick-transfer page: device/mode + download directory/wired source directory + start/cancel + progress/status/file list."""
        page = ttk.Frame(self.notebook, padding=8)
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(4, 2))
        ttk.Label(bar, text="快传", font=("Helvetica", 11, "bold")).pack(side="left")
        self.transfer_state_label = ttk.Label(
            bar, textvariable=self.transfer_state_var, foreground="#2c3e50",
            justify="left", wraplength=760)
        self.transfer_state_label.pack(side="left", padx=12)
        self._transfer_buttons = {}
        for name, text, cmd in (("start", "开始快传", self._transfer_start),
                                ("cancel", "取消", self._transfer_cancel)):
            self._transfer_buttons[name] = ttk.Button(bar, text=text, command=cmd)
            self._transfer_buttons[name].pack(side="left", padx=(0, 6))

        form = ttk.Frame(page)
        form.pack(fill="x", pady=(2, 0))
        row1 = ttk.Frame(form)
        row1.pack(fill="x")
        ttk.Label(row1, text="设备").pack(side="left")
        self.transfer_device_var = tk.StringVar(value="")
        self.transfer_device_combo = ttk.Combobox(
            row1, textvariable=self.transfer_device_var, state="readonly",
            width=26, values=[])
        self.transfer_device_combo.pack(side="left", padx=(2, 8))
        ttk.Label(row1, text="模式").pack(side="left")
        self.transfer_mode_var = tk.StringVar(value=TRANSFER_MODES[0][0])
        self.transfer_mode_combo = ttk.Combobox(
            row1, textvariable=self.transfer_mode_var, state="readonly", width=10,
            values=[label for label, _ in TRANSFER_MODES])
        self.transfer_mode_combo.current(0)
        self.transfer_mode_combo.pack(side="left", padx=(2, 8))
        ttk.Label(row1, text="（WiFi 走设备 FTP 热点，需设备就绪；有线直拷 MD-REC 目录，无需设备）",
                  foreground="#666").pack(side="left")

        row2 = ttk.Frame(form)
        row2.pack(fill="x", pady=(4, 0))
        ttk.Label(row2, text="下载目录").pack(side="left")
        self.transfer_download_var = tk.StringVar(
            value=self._transfer_default_download_dir())
        self._transfer_default_dir_shown = self.transfer_download_var.get()
        ttk.Entry(row2, textvariable=self.transfer_download_var).pack(
            side="left", fill="x", expand=True, padx=(2, 4))
        self._transfer_buttons["download_browse"] = ttk.Button(
            row2, text="浏览…", command=lambda: self._transfer_choose_dir("download"))
        self._transfer_buttons["download_browse"].pack(side="left")
        channel = effective_channel_id(load_channels_config(), self.build_info)
        self.transfer_download_hint_var = tk.StringVar(value=(
            f"默认随渠道 {channel}：{self._transfer_default_download_dir()}"
            "（WAV/metadata.json 落此目录；清空则用库端同款缺省）"))
        ttk.Label(form, textvariable=self.transfer_download_hint_var,
                  foreground="#888").pack(anchor="w")

        row3 = ttk.Frame(form)
        row3.pack(fill="x", pady=(4, 0))
        ttk.Label(row3, text="有线源目录").pack(side="left")
        self.transfer_source_var = tk.StringVar(value="")
        ttk.Entry(row3, textvariable=self.transfer_source_var).pack(
            side="left", fill="x", expand=True, padx=(2, 4))
        self._transfer_buttons["source_browse"] = ttk.Button(
            row3, text="浏览…", command=lambda: self._transfer_choose_dir("source"))
        self._transfer_buttons["source_browse"].pack(side="left")

        progress_row = ttk.Frame(page)
        progress_row.pack(fill="x", pady=(8, 0))
        self.transfer_progress = ttk.Progressbar(
            progress_row, variable=self.transfer_progress_var, maximum=100)
        self.transfer_progress.pack(side="left", fill="x", expand=True)
        ttk.Label(progress_row, textvariable=self.transfer_current_var,
                  foreground="#2c3e50").pack(side="left", padx=(8, 0))

        ttk.Label(page, text="文件结果（[ok|fail] 文件名 (序号/总数)）",
                  font=("Helvetica", 11, "bold")).pack(anchor="w", pady=(8, 2))
        files_frame = ttk.Frame(page)
        files_frame.pack(fill="both", expand=True)
        self.transfer_files_text = tk.Text(
            files_frame, state="disabled", wrap="none", height=10, font=("Menlo", 10))
        files_scroll = ttk.Scrollbar(files_frame, orient="vertical",
                                     command=self.transfer_files_text.yview)
        self.transfer_files_text.configure(yscrollcommand=files_scroll.set)
        self.transfer_files_text.pack(side="left", fill="both", expand=True)
        files_scroll.pack(side="right", fill="y")

        ttk.Label(page, text="WiFi：连接设备热点会临时切换本机 WiFi（结束后自动断开，"
                            "不删除系统网络配置）；失败 -33 按状态行提示排查权限/热点。"
                            "有线：源目录只读（仅复制/解码，不删除 MD-REC 源文件）。",
                  foreground="#666", justify="left", wraplength=1000).pack(anchor="w", pady=(8, 0))

        self.notebook.add(page, text="快传")
        self._refresh_transfer_devices()
        self._apply_transfer_controls()

    def _transfer_default_download_dir(self):
        """Channel default download directory (displayed value; matches the library-side default: runtime env + compile-time build_channel).

        Library-side `channel::channel_id()` = runtime `MSPEECH_CHANNEL` (when valid), otherwise compile-time
        `build_channel`; when the page is built, `build_info` may not be loaded yet, so after `_load_sdk` the display is
        corrected by `_refresh_transfer_default_dir` according to build_channel. On exception, fall back to
        `~/.Assistant5/OfflineRecordFiles`.
        """
        try:
            return transfer_default_download_dir(
                build_info=getattr(self, "build_info", None))
        except Exception:  # noqa: BLE001
            return str(pathlib.Path.home() / TRANSFER_DEFAULT_APP_DIR
                       / TRANSFER_DOWNLOAD_SUBDIR)

    def _refresh_transfer_default_dir(self):
        """Correct the default directory display after build_info is loaded (only when the user has not modified it manually)."""
        var = getattr(self, "transfer_download_var", None)
        if var is None:
            return
        shown = getattr(self, "_transfer_default_dir_shown", None)
        current = var.get().strip()
        default_dir = self._transfer_default_download_dir()
        if not current or current == shown:
            var.set(default_dir)
        self._transfer_default_dir_shown = default_dir
        hint = getattr(self, "transfer_download_hint_var", None)
        if hint is not None:
            channel = effective_channel_id(load_channels_config(), self.build_info)
            hint.set(f"默认随渠道 {channel}：{default_dir}"
                     "（WAV/metadata.json 落此目录；清空则用库端同款缺省）")

    def _transfer_choose_dir(self, kind):
        """Download directory/wired source directory "Browse…"; canceling the selection keeps the original value."""
        var = self.transfer_download_var if kind == "download" else self.transfer_source_var
        chose = filedialog.askdirectory(
            title="选择下载目录" if kind == "download" else "选择 MD-REC 源目录",
            initialdir=var.get().strip() or None)
        if chose:
            var.set(chose)

    def _refresh_transfer_devices(self):
        """Refresh the quick-transfer page device dropdown based on ready devices (preserve the current selection; skipped when the page is not built)."""
        combo = getattr(self, "transfer_device_combo", None)
        if combo is None:
            return
        previous_key = None
        previous_label = self.transfer_device_var.get()
        for label, key in self._transfer_device_choices:
            if label == previous_label:
                previous_key = key
                break
        ready = device_ready_keys(self.devices)
        choices = [(f"{device_display_name(key, self.devices.get(key) or {})}  [{key}]", key)
                   for key in ready]
        self._transfer_device_choices = choices
        labels = [label for label, _ in choices]
        combo.configure(values=labels)
        chosen = next((label for label, key in choices if key == previous_key), None)
        if chosen is None and labels:
            chosen = labels[0]
        self.transfer_device_var.set(chosen or "")

    def _transfer_selected_key(self):
        """Current device dropdown → session key; returns None when nothing is selected/the selection is stale."""
        label = self.transfer_device_var.get()
        for text, key in self._transfer_device_choices:
            if text == label:
                return key
        return None

    def _transfer_mode_value(self):
        """Current mode dropdown value (falls back to WiFi when the widget is not built)."""
        combo = getattr(self, "transfer_mode_combo", None)
        if combo is None:
            return TRANSFER_MODE_WIFI
        try:
            return TRANSFER_MODES[combo.current()][1]
        except (tk.TclError, IndexError):
            return TRANSFER_MODE_WIFI

    def _transfer_set_status(self, text=None, error=False):
        """Update the quick-transfer status line + widget state machine (unified entry point for user actions/events)."""
        if text is not None:
            self.transfer_state_var.set(text)
        label = getattr(self, "transfer_state_label", None)
        if label is not None:
            label.configure(foreground="#b00020" if error else "#2c3e50")
        self._apply_transfer_controls()

    def _transfer_set_phase(self, phase):
        self._transfer_phase = phase
        self._apply_transfer_controls()

    def _apply_transfer_controls(self):
        """Refresh quick-transfer widget availability based on page state (skipped when the page is not built)."""
        states = transfer_button_states(self._transfer_phase)
        buttons = getattr(self, "_transfer_buttons", None) or {}
        for name, button in buttons.items():
            if name in states:
                button.configure(state=states[name])
        for name in ("mode", "device"):
            combo = getattr(self, f"transfer_{name}_combo", None)
            if combo is not None and name in states:
                combo.configure(state=states[name])

    def _transfer_clear_files(self):
        widget = getattr(self, "transfer_files_text", None)
        if widget is None:
            return
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.configure(state="disabled")

    def _transfer_append_lines(self, lines):
        """Append lines to the file result list and trim to the limit (line counting reuses trim_log_lines semantics)."""
        widget = getattr(self, "transfer_files_text", None)
        lines = [line for line in (lines or []) if line]
        if widget is None or not lines:
            return
        widget.configure(state="normal")
        for line in lines:
            widget.insert("end", line + "\n")
        total = int(widget.index("end-1c").split(".", 1)[0])
        cut = trim_log_lines(total, TRANSFER_LOG_MAX_LINES)
        if cut > 0:
            widget.delete("1.0", f"{cut + 1}.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _transfer_start(self):
        """Start quick transfer: create + start (wifi passes addr / wired passes source_path)."""
        if self._transfer_phase != TRANSFER_STATE_IDLE:
            return
        if self.transfer is None:
            self._transfer_set_status(text="快传库不可用，无法开始", error=True)
            return
        mode = self._transfer_mode_value()
        config = {"mode": mode}
        download_dir = self.transfer_download_var.get().strip()
        if download_dir:
            config["download_dir"] = download_dir
        if mode == TRANSFER_MODE_WIFI:
            key = self._transfer_selected_key()
            if not key:
                self._transfer_set_status(text="请选择就绪设备（WiFi 模式必需）", error=True)
                return
            config["addr"] = key
        else:
            source = self.transfer_source_var.get().strip()
            if not source:
                self._transfer_set_status(text="请选择有线源目录（MD-REC 挂载点）", error=True)
                return
            config["source_path"] = source
        try:
            handle = self.transfer.create(self._on_transfer_event, dm_handle=self.handle)
        except Exception as exc:  # noqa: BLE001
            self._transfer_set_status(text=f"创建传输句柄失败: {exc}", error=True)
            return
        self._transfer_handle = handle
        self._transfer_clear_files()
        self.transfer_progress_var.set(0.0)
        self.transfer_current_var.set("")
        self._transfer_set_phase(TRANSFER_STATE_RUNNING)
        try:
            rc = self.transfer.start(handle, config)
        except Exception as exc:  # noqa: BLE001 binding exceptions must also roll back the handle and page state
            self._queue_lib_log("transfer_err", f"start {exc}")
            self._transfer_set_phase(TRANSFER_STATE_IDLE)
            self._transfer_release_handle()
            self._transfer_set_status(text=f"启动异常: {exc}", error=True)
            return
        self._queue_lib_log(
            "transfer", f"start mode={mode} rc={rc} "
            f"config={json.dumps(config, ensure_ascii=False)}")
        if rc != 0:
            # start rejection (-13/-28/-30) does not start the task: the error event has already been dispatched synchronously on the calling thread
            # (enqueued via the callback and rendered by the pump); release the handle here and return to Idle.
            self._transfer_set_phase(TRANSFER_STATE_IDLE)
            self._transfer_release_handle()

    def _transfer_cancel(self):
        if self._transfer_phase != TRANSFER_STATE_RUNNING:
            return
        handle = self._transfer_handle
        if handle is None or self.transfer is None:
            return
        rc = self.transfer.cancel(handle)
        self._queue_lib_log("transfer", f"cancel rc={rc}")
        if rc == 0:
            self._transfer_set_phase(TRANSFER_STATE_CANCELLING)
            self._transfer_set_status(text="取消中（等待当前文件收尾）…")
        elif rc == -21:
            # Task already finished (done event in flight/already enqueued): log only, do not show a red failure.
            self._queue_lib_log("transfer", "cancel 跳过：任务已结束（-21）")
        else:
            self._transfer_set_status(
                text=f"取消失败 rc={rc}: {self.transfer.last_error()}", error=True)

    def _transfer_release_handle(self):
        """Destroy the transfer handle (single-shot; shared by done/start rejection/window-close safety net)."""
        handle, self._transfer_handle = getattr(self, "_transfer_handle", None), None
        transfer = getattr(self, "transfer", None)
        if handle is None or transfer is None:
            return
        try:
            rc = transfer.destroy(handle)
            self._queue_lib_log("transfer", f"destroy rc={rc}")
        except Exception as exc:  # noqa: BLE001
            self._queue_lib_log("transfer_err", f"destroy {exc}")

    def _on_transfer_event(self, json_bytes, _user):
        """Transfer event callback (worker thread): only parse and enqueue; Tk always renders back on the main thread."""
        raw = json_bytes if isinstance(json_bytes, bytes) else (
            c.string_at(json_bytes) if json_bytes else b"")
        try:
            event = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            event = {}
        self._transfer_events.put(event)

    def _forward_transfer_action(self, addr, code, value):
        """dm `ACTION_SET_FTP_TRANSFER`(0x9C) → the running quick-transfer task (called directly on the callback thread).

        Forward only while a task is in progress (the engine side re-validates action/value/addr); consumption failures are only logged.
        """
        if self._transfer_phase != TRANSFER_STATE_RUNNING:
            return
        handle = self._transfer_handle
        if handle is None or self.transfer is None:
            return
        try:
            rc = self.transfer.notify_device_action(handle, addr, code, value)
            if rc != 0:
                self._queue_lib_log("transfer_err", f"notify_device_action rc={rc}")
        except Exception as exc:  # noqa: BLE001  the callback thread must not throw
            try:
                self._queue_lib_log("transfer_err", f"notify_device_action {exc}")
            except Exception:  # noqa: BLE001
                pass

    def _render_transfer_event(self, event):
        """Main thread renders a single transfer event (queue pump; start rejection events use the same path)."""
        kind = event.get("event") if isinstance(event, dict) else None
        if kind == "state":
            status = event.get("status")
            if status == "done":
                # Final text has already been rendered by completed/error/cancelled; done only reclaims the handle.
                # The order must be "set Idle first, then release": the dm callback thread
                # (_forward_transfer_action) checks phase before fetching the handle; the CPython GIL
                # guarantees the main thread's state change between the two reads is visible to it; callbacks arriving after Idle is set
                # return immediately and never pass a destroyed handle to the library. In-flight callbacks that already passed the phase check
                # are bounded by task teardown ordering (after done there is no more 0x9C wait for this task).
                self._transfer_set_phase(TRANSFER_STATE_IDLE)
                self._transfer_release_handle()
                return
            self.transfer_progress_var.set(float(event.get("progress") or 0))
            current = str(event.get("current_file") or "").strip()
            self.transfer_current_var.set(f"当前：{current}" if current else "")
            self._transfer_set_status(text=transfer_status_text(event))
        elif kind == "file":
            self._transfer_append_lines([transfer_event_line(event)])
        elif kind == "completed":
            # Only write the summary line: failed file names were already rendered one by one by file events, so do not list them again.
            failed_count = len(event.get("failed") or [])
            summary = (f"—— 完成：同步 {event.get('synced')}/{event.get('total')}"
                       + (f"，失败 {failed_count}" if failed_count else ""))
            self._transfer_append_lines([summary])
            self.transfer_current_var.set("")
            self._transfer_set_status(text=transfer_status_text(event))
        elif kind == "cancelled":
            self.transfer_current_var.set("")
            self._transfer_set_status(text=transfer_status_text(event))
        elif kind == "error":
            # Stage-level failure: the status line shows category/details (-33 includes permission guidance); the current file is cleared.
            self.transfer_current_var.set("")
            self._transfer_set_status(text=transfer_status_text(event), error=True)

    def _drain_transfer_events(self):
        """Main thread consumes fast-transfer events (30ms pump invocation; a single exception does not interrupt the pump)."""
        while True:
            try:
                event = self._transfer_events.get_nowait()
            except queue.Empty:
                return
            try:
                self._render_transfer_event(event)
            except Exception as exc:  # noqa: BLE001
                print(f"[demo] 快传事件处理异常: {exc}", file=sys.stderr)

    # ---------------- Library raw output log (thread-safe entry point + main-thread rendering) ----------------
    def _queue_lib_log(self, source, text):
        """Unified entry point for library raw output (callable from worker/callback/main thread): write to disk + enqueue to UI queue."""
        line = format_lib_log_line(time.time(), source, text)
        append_debug_log(line)
        self._lib_log.put((line, _log_tag_for(source)))

    def _drain_lib_log(self):
        """Drain all logs from this round at once, route by source to the speech/synthesis/meeting/OCR log panes (each rendered in one batch)."""
        entries = []
        while True:
            try:
                entries.append(self._lib_log.get_nowait())
            except queue.Empty:
                break
        tts_entries = [(line, tag) for line, tag in entries if tag == "log_tts"]
        meeting_entries = [(line, tag) for line, tag in entries
                           if tag.startswith("log_rtasr")]
        ocr_entries = [(line, tag) for line, tag in entries
                       if tag.startswith("log_ocr")]
        voice_entries = [
            (line, tag) for line, tag in entries
            if tag != "log_tts" and not tag.startswith("log_rtasr")
            and not tag.startswith("log_ocr")]
        self._append_voice_logs(voice_entries)
        self._append_tts_logs(tts_entries)
        self._append_meeting_logs(meeting_entries)
        self._append_ocr_logs(ocr_entries)

    def _append_voice_logs(self, entries):
        widget = getattr(self, "voice_log_text", None)
        if widget is None or not entries:
            return
        widget.configure(state="normal")
        for line, tag in entries:
            widget.insert("end", line + "\n", tag)
        total = int(widget.index("end-1c").split(".")[0])
        cut = trim_log_lines(total, VOICE_LOG_MAX_LINES)
        if cut > 0:
            widget.delete("1.0", f"{cut + 1}.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _append_tts_logs(self, entries):
        widget = getattr(self, "tts_log_text", None)
        if widget is None or not entries:
            return
        widget.configure(state="normal")
        for line, tag in entries:
            widget.insert("end", line + "\n", tag)
        total = int(widget.index("end-1c").split(".")[0])
        cut = trim_log_lines(total, TTS_LOG_MAX_LINES)
        if cut > 0:
            widget.delete("1.0", f"{cut + 1}.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _append_meeting_logs(self, entries):
        widget = getattr(self, "meeting_log_text", None)
        if widget is None or not entries:
            return
        widget.configure(state="normal")
        for line, tag in entries:
            widget.insert("end", line + "\n", tag)
        total = int(widget.index("end-1c").split(".")[0])
        cut = trim_log_lines(total, VOICE_LOG_MAX_LINES)
        if cut > 0:
            widget.delete("1.0", f"{cut + 1}.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _append_ocr_logs(self, entries):
        widget = getattr(self, "ocr_log_text", None)
        if widget is None or not entries:
            return
        widget.configure(state="normal")
        for line, tag in entries:
            widget.insert("end", line + "\n", tag)
        total = int(widget.index("end-1c").split(".")[0])
        cut = trim_log_lines(total, OCR_LOG_MAX_LINES)
        if cut > 0:
            widget.delete("1.0", f"{cut + 1}.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _clear_source_log(self, source):
        """Clear the log pane for the specified source (rtasr=meeting page/tts=synthesis page/ocr=OCR page; everything else goes to the speech page).

        First write a `[cleared]` marker to the file (user action is visible in the file); skip when there is no widget (stub).
        """
        append_debug_log(
            format_lib_log_line(time.time(), source, "[cleared] 用户清空 UI 日志"))
        widget = {"rtasr": getattr(self, "meeting_log_text", None),
                  "tts": getattr(self, "tts_log_text", None),
                  "ocr": getattr(self, "ocr_log_text", None)}.get(
                      source, getattr(self, "voice_log_text", None))
        if widget is None:
            return
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.configure(state="disabled")

    # ---------------- Speech session state machine (key press → recording → IAT → translation) ----------------
    def _on_voice_key(self, addr, key_index, down):
        """Device key events: mapped to the session state machine (key 1/2 only; sessions are serial and mutually exclusive)."""
        phase = "down" if down else "up"
        self._queue_lib_log("key", f"{phase} idx={key_index} addr={addr}")
        if key_index not in (VOICE_KEY_DICTATION, VOICE_KEY_TRANSLATE):
            self._queue_lib_log("key", f"skip: not-1/2 idx={key_index} addr={addr}")
            return
        if self._voice_closed:
            self._queue_lib_log("key", f"skip: closed idx={key_index} addr={addr}")
            return
        session = self._voice_session
        if down:
            if (getattr(self, "_meeting_session", None) is not None
                    or getattr(self, "_meeting_pending_start", False)):
                # Meeting transcription and button sessions share the device recording (single channel): while running or with a start in flight, button presses are rejected.
                self._queue_lib_log(
                    "key", f"skip: meeting-busy idx={key_index} addr={addr}")
                self._queue_lib_log("api", f"key{key_index} ignored: meeting busy")
                self._voice_set_state("会议转写中，请先停止会议转写")
                return
            if session is not None:
                self._queue_lib_log("key", f"skip: busy idx={key_index} addr={addr}")
                self._queue_lib_log("api", f"key{key_index} ignored: session busy")
                self._voice_set_state(f"会话进行中（按键{session['kind']}），请先松开")
                return
            if not self._voice_available:
                self._queue_lib_log(
                    "key", f"skip: voice-lib-unavailable idx={key_index} addr={addr}")
                self._queue_lib_log("api", f"key{key_index} ignored: voice unavailable")
                self._voice_set_state("语音库未加载，无法开始听写/翻译")
                return
            if addr not in device_ready_keys(self.devices):
                self._queue_lib_log("key", f"skip: not-ready idx={key_index} addr={addr}")
                self._queue_lib_log("api", f"key{key_index} ignored: device not ready addr={addr}")
                self._voice_set_state(f"设备未就绪: {addr}")
                return
            self._queue_lib_log("key", f"start idx={key_index} addr={addr}")
            self._voice_start(addr, key_index)
        else:
            if session is None:
                self._queue_lib_log("key", f"up skip: no-session idx={key_index} addr={addr}")
                return
            if session["addr"] != addr:
                self._queue_lib_log("key", f"up skip: addr-mismatch idx={key_index} addr={addr}")
                return
            if session["kind"] != key_index:
                self._queue_lib_log("key", f"up skip: kind-mismatch idx={key_index} addr={addr}")
                return
            self._voice_stop_flow()

    def _voice_stop_record_quiet(self, addr):
        """Ignore stop_record failures (scenarios such as device disconnect must not block session teardown)."""
        try:
            rc = self.dm.stop_record(self.handle, addr)
        except Exception as exc:  # noqa: BLE001
            self._queue_lib_log("error", f"dm.stop_record {exc}")
            print(f"[demo] stop_record 失败: {exc}", file=sys.stderr)
            return
        self._queue_lib_log("api", f"dm.stop_record rc={rc}")

    def _voice_start(self, addr, key_index):
        """Key down: start recording → create an IAT/AIUI session for the recognition language (with user token) → start; roll back on failure."""
        translate = key_index == VOICE_KEY_TRANSLATE
        if translate and not self._translate_available:
            self._queue_lib_log(
                "key", f"skip: translate-lib-unavailable idx={key_index} addr={addr}")
            self._queue_lib_log("api", "voice.create skipped: translator unavailable")
            self._voice_set_state("翻译库未加载，无法开始翻译会话")
            return
        entry = voice_language(getattr(self, "_voice_lang_index", -1)) or VOICE_LANGUAGES[0]
        kind, config = voice_engine_config(entry)
        engine_label = f"{kind}({entry['name']})"
        rc = self.dm.start_record(self.handle, addr)
        self._queue_lib_log("api", f"dm.start_record addr={addr} rc={rc}")
        if rc != 0:
            self._queue_lib_log(
                "session",
                f"start failed stage=start_record addr={addr} rc={rc}: {self.dm.last_error()}")
            self._voice_set_state("录音启动失败（设备未就绪）")
            return
        token = self._voice_token_seq + 1
        self._voice_token_seq = token
        session = {
            "token": token, "addr": addr, "kind": key_index, "translate": translate,
            "engine": kind, "handle": None, "seg_no": 0, "interim": "",
            "finishing": False, "finished": False, "released": False,
            "pending_translations": 0, "seen_final": False,
            "frames": 0, "bytes": 0, "put_err": 0, "late_dropped": 0,
            "pcm_ss": 0, "pcm_n": 0, "pcm_peak": 0, "pcm_windows": [],
        }
        if pcm_dump_enabled():
            session["dump_frames"] = []
            session["dump_bytes"] = 0
        # Identity must be registered before create/start: early events after start (interim) go directly to the session by token.
        self._voice_by_token[token] = session
        handle = None
        try:
            handle = self.voice.create(kind, config, self._on_voice_event, user=token)
        except Exception as exc:  # noqa: BLE001
            self._queue_lib_log("error", f"{kind}.create {exc}")
            self._queue_lib_log(
                "session", f"start failed stage={kind}.create addr={addr}: {exc}")
            self._voice_set_state(f"语音引擎创建失败: {exc}")
            self._rollback_voice_start(session, None, addr)
            return
        session["handle"] = handle
        self._queue_lib_log("api", f"{kind}.create handle={getattr(handle, 'value', handle)}")
        try:
            rc = self.voice.start(kind, handle)
        except Exception as exc:  # noqa: BLE001
            self._queue_lib_log("error", f"{kind}.start {exc}")
            self._queue_lib_log(
                "session", f"start failed stage={kind}.start: {exc}")
            self._voice_set_state(f"语音引擎启动异常: {exc}")
            self._rollback_voice_start(session, handle, addr)
            return
        self._queue_lib_log("api", f"{kind}.start rc={rc}")
        if rc != 0:
            self._queue_lib_log(
                "session",
                f"start failed stage={kind}.start rc={rc}: {self.voice.last_error()}")
            self._voice_set_state(f"语音引擎启动失败 rc={rc}: {self.voice.last_error()}")
            self._rollback_voice_start(session, handle, addr)
            return
        self._voice_session = session
        self._pcm_dropped = 0
        self._queue_lib_log(
            "session",
            f"start kind={'translate' if translate else 'dictation'} addr={addr} "
            f"engine={engine_label} token={token} "
            f"handle={getattr(handle, 'value', handle)} "
            f"cfg={json.dumps(config, ensure_ascii=False)}")
        self._voice_set_state(
            引擎="Listening", 录音="on",
            会话=f"{addr} 键{key_index} {engine_label}")

    def _rollback_voice_start(self, session, handle, addr):
        """Unified rollback on create/start failure: unregister token identity → destroy engine session → stop recording.

        If create fails there is no handle (skip destroy); exceptions from destroy/stop-recording do not block teardown rollback.
        """
        engine = session.get("engine", "iat")
        self._voice_by_token.pop(session.get("token"), None)
        if handle is not None:
            destroy_rc = None
            try:
                destroy_rc = self.voice.destroy(engine, handle)
            except Exception as exc:  # noqa: BLE001
                self._queue_lib_log("error", f"{engine}.destroy {exc}")
            finally:
                self._queue_lib_log("api", f"{engine}.destroy rc={destroy_rc}")
        self._voice_stop_record_quiet(addr)

    def _queue_cloud_cmd(self, priority, cmd):
        """Cloud command enqueue: finish(0) takes priority over translate(1).

        Translation takes up to 300s; if teardown is queued behind a long translation, stop is delayed and the server's final frame arrives first,
        which reproduces the bad ordering where "recognition works but translation produces no result".
        """
        self._cloud_cmds.put((priority, next(self._cloud_seq), cmd))

    def _voice_finish_engine(self, session):
        """voice.end (tail-frame marker) + enqueue worker immediate stop; even if end raises, finish is still guaranteed not to be lost.

        Ordering matches Assistant5 `engine_manager.stop()`: call stop() immediately after END_TAG
        (executed on the worker side), ensuring the server final frame arrives after stop → status=1 terminal result.
        """
        engine = session.get("engine", "iat")
        error = None
        rc = None
        try:
            rc = self.voice.end(engine, session["handle"])
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
            self._queue_lib_log("error", f"{engine}.end {exc}")
        finally:
            self._queue_lib_log("api", f"{engine}.end rc={rc}")
        self._queue_cloud_cmd(0, {"op": "finish", "engine": engine,
                                  "handle": session["handle"], "session": session})
        return error

    def _voice_stop_flow(self):
        """Key up/close: stop recording → tear down the engine (worker performs destroy as a fallback).

        The `finishing` flag ensures repeated calls (key up followed by window close, etc.) enqueue finish only once.
        After end succeeds, release busy immediately (the session identity stays in `_voice_by_token`): key presses during the teardown window
        can start a new session, and late finals reach the old session directly by token; if end raises, keep busy and wait for the finished fallback.
        """
        session = self._voice_session
        if session is None or session.get("finishing"):
            return
        session["finishing"] = True
        self._queue_lib_log("session", f"stop addr={session['addr']}")
        self._voice_stop_record_quiet(session["addr"])
        error = self._voice_finish_engine(session)
        self._voice_set_state(引擎="Finishing", 录音="off")
        if error is not None:
            self._voice_set_state(f"引擎收尾异常（已兜底入队 finish）: {error}")
            return
        self._release_voice_session(session)

    def _voice_abort_flow(self, reason):
        """Disconnect fallback: skip stop_record (the device is unreachable) and tear down the engine session directly.

        A device disconnect also releases busy immediately: the server final may still arrive and goes directly to the old session by token.
        If end raises, do not release (consistent with `_voice_stop_flow`); wait for the worker finished fallback to release.
        """
        session = self._voice_session
        if session is None or session.get("finishing"):
            return
        session["finishing"] = True
        self._queue_lib_log("session", f"abort addr={session['addr']} reason={reason}")
        stats = self._snapshot_pcm_stats(session)
        self._queue_lib_log("pcm", pcm_stats_text(session))
        self._queue_lib_log("pcm", pcm_energy_text(stats))
        self._finish_pcm_dump(session)
        error = self._voice_finish_engine(session)
        if error is not None:
            self._voice_set_state(f"{reason}（end 异常: {error}）")
            return
        self._voice_set_state(reason)
        self._release_voice_session(session)

    def _release_voice_session(self, session):
        """Releasing the key/disconnecting releases busy immediately: the session identity remains in `_voice_by_token`, and the grace period starts from that moment.

        Late finals reach this session directly by token; the identity is retained during translation backfill (pending>0), and is cleared only when it drops to zero and
        finished+seen_final (or the grace period expires) (see `_maybe_clear_voice_session`).
        """
        session["released"] = True
        session["recent_deadline"] = time.monotonic() + LATE_FINAL_GRACE_SECS
        self._voice_session = None
        self._maybe_clear_voice_session(session)

    def _snapshot_pcm_stats(self, session):
        """Hold `_voice_io_lock` to snapshot the level statistics at once (deep copy of the window) for rendering outside the lock.

        Avoids racing with callback threads still in the teardown window that accumulate/append and reading half-updated data.
        """
        with self._voice_io_lock:
            return {
                "pcm_ss": session.get("pcm_ss", 0),
                "pcm_n": session.get("pcm_n", 0),
                "pcm_peak": session.get("pcm_peak", 0),
                "pcm_windows": [list(window) for window in session.get("pcm_windows") or []],
                "dump_bytes": session.get("dump_bytes", 0),
                "dump_truncated": bool(session.get("dump_truncated")),
                "windows_truncated": bool(session.get("windows_truncated")),
            }

    def _finish_pcm_dump(self, session):
        """Main thread: in-memory session PCM → `logs/pcm_<YYYYmmdd>_<HHMMSS>_<ms>.wav` (failures are silent).

        The name has no colons (Windows-safe) and includes milliseconds (two sessions in the same second do not overwrite each other); write only once
        (pop dump_frames); after writing, log the absolute path in the log pane and clean up old dumps.
        Hold `_voice_io_lock` to take the snapshot, avoiding a race with appends from callback threads in the teardown window.
        """
        if session.get("dump_frames") is None:
            return
        with self._voice_io_lock:
            frames = session.pop("dump_frames", None)
        if not frames:
            return
        payload = b"".join(frames)
        name = (f"pcm_{time.strftime('%Y%m%d_%H%M%S')}"
                f"_{int(time.time() * 1000) % 1000:03d}.wav")
        path = LOG_DIR / name
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(PCM_SAMPLE_RATE)
                wav.writeframes(payload[: len(payload) - (len(payload) % 2)])
        except (OSError, wave.Error):
            return
        self._queue_lib_log("pcm", f"dump={path}")
        prune_pcm_dumps(LOG_DIR)

    def _on_voice_connection_lost(self, code, addr_s, raw):
        """Terminate matching speech sessions after 0x43/995/1007 disconnect events (key-up may be missing)."""
        session = self._voice_session
        if session is None or self.voice is None:
            return
        addr = session["addr"]
        if code == EVENT_DISCONNECT:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                payload = {}
            mac = str(payload.get("mac") or "")
            # The addr of 0x43 is the receiver key; the business mac is in the JSON; session keys carry the same mac suffix.
            if receiver_key_of(addr) == addr_s and (not mac or key_mac_suffix(addr) == mac):
                self._voice_abort_flow("设备断开，会话终止")
        elif code == EVENT_USB_HOTPLUG:
            if receiver_key_of(addr) == addr_s:
                self._voice_abort_flow("设备断开，会话终止")
        elif code == EVENT_BLE_REMOVED and addr == addr_s:
            self._voice_abort_flow("设备断开，会话终止")

    def _on_voice_event(self, event_type, json_bytes, user):
        """voice callback (engine dispatch thread): the user token is enqueued with the event; all Tk rendering returns to the main thread."""
        token = int(user) if user else None
        self._voice_events.put((token, event_type, bytes(json_bytes) if json_bytes else b""))

    def _drain_voice_events(self):
        """Main thread consumes voice events: log the raw JSON first, then route result / error by token."""
        while True:
            try:
                token, kind, raw = self._voice_events.get_nowait()
            except queue.Empty:
                return
            self._queue_lib_log("voice", raw.decode("utf-8", "replace") if raw else "{}")
            try:
                msg = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                msg = {}
            if kind == VOICE_EVENT_RESULT:
                self._on_voice_result(token, msg)
            elif kind == VOICE_EVENT_ERROR:
                session = self._voice_by_token.get(token) if token is not None else None
                # The status line may only be written by active (or unknown with no active session): when released or another session is active,
                # errors from the old session must not overwrite the current status line; record them only in the event panel and raw log.
                if session is self._voice_session or (session is None
                                                      and self._voice_session is None):
                    self._voice_set_state(f"引擎错误: {msg.get('data', '')}")
                self._append_event(VOICE_EVENT_ERROR,
                                   session["addr"] if session is not None else "", raw)
                self._trim_event_rows()
            # LOG/PROGRESS/COMPLETE: ignored by the demo (iat/aiui do not produce progress/complete).

    def _on_voice_result(self, token, msg):
        """iat/aiui results are routed by token (no event ordering guarantee across handles; no heuristics).

        - token matches the active session: status=0 updates the interim line; status=1 finalizes and triggers translation segment by segment.
        - token matches a released session: status=1 still finalizes (append recognition + enqueue translation as needed); status=0 is ignored.
        - token unknown (session already cleaned up): status=1 records `late-final dropped: closed`; status=0 is ignored.
        """
        status = msg.get("status")
        raw_text = str(msg.get("rawText") or "")
        session = self._voice_by_token.get(token) if token is not None else None
        if session is None:
            if status == 1:
                self._queue_lib_log(
                    "final", f"late-final dropped: closed raw={raw_text}")
            return
        if session is self._voice_session:
            if status == 0:
                session["interim"] = raw_text
                self._voice_set_interim(raw_text, owner=session["token"])
            elif status == 1:
                self._handle_final(session, raw_text)
            return
        if status == 1:
            self._handle_final(session, raw_text)
        # status=0 for a released session: there is no interim line to update; ignore.

    def _handle_final(self, session, raw_text):
        """status=1 finalization: empty text only sets a flag; non-empty text is appended and translation is enqueued as needed.

        Clearing the recognition-area interim line is decided by ownership: clear when it is active, unowned (no interim), or owned by this
        session (finalization flushes out its own uncalibrated text); when owned by another session (the interim of active B),
        keep it and pass `clear_interim=False` for the appended text.
        """
        active = session is self._voice_session
        session["seen_final"] = True
        session["interim"] = ""
        if active:
            self._voice_set_interim("")
        translate = 1 if session["translate"] else 0
        if not raw_text:
            self._queue_lib_log(
                "final",
                f"seg={session['seg_no']} len=0 translate={translate} decision=skip-empty "
                f"pending={session.get('pending_translations', 0)}")
            self._maybe_clear_voice_session(session)
            return
        clear_interim = (active or self._voice_interim_owner is None
                         or self._voice_interim_owner == session.get("token"))
        self._voice_append_final(raw_text, clear_interim=clear_interim)
        session["seg_no"] += 1
        seg = session["seg_no"]
        if not session["translate"]:
            self._queue_lib_log(
                "final",
                f"seg={seg} len={len(raw_text)} translate=0 decision=skip-notranslate "
                f"pending={session.get('pending_translations', 0)}")
            self._maybe_clear_voice_session(session)
            return
        session["pending_translations"] += 1
        enq_ts = time.time()
        self._queue_cloud_cmd(1, {
            "op": "translate", "text": raw_text,
            "langs": (VOICE_TRANSLATE_FROM, VOICE_TRANSLATE_TO),
            "seg": seg, "session": session, "enq_ts": enq_ts})
        self._queue_lib_log(
            "final",
            f"seg={seg} len={len(raw_text)} translate=1 decision=enqueue "
            f"pending={session['pending_translations']}")
        self._queue_lib_log("mt", f"enqueue seg={seg} enq_ts={enq_ts:.3f}")
        self._maybe_clear_voice_session(session)

    def _maybe_clear_voice_session(self, session):
        """Cleanup of released session identity: retained during translation backfill (pending>0); finished+seen_final
        cleans up immediately (Idle is handled by the cleanup path); otherwise, when the grace period expires, the timer callback performs the fallback cleanup.
        """
        token = session.get("token")
        if token is None or self._voice_by_token.get(token) is not session:
            return
        if not session.get("released"):
            return
        if session.get("pending_translations", 0) > 0:
            if self._voice_session is None:  # Do not overwrite the status line of a new session while it is in progress
                self._voice_set_state(引擎="Finishing(译文回填中)", 录音="off")
            return
        if session.get("finished") and session.get("seen_final"):
            self._clear_voice_session(session)
            return
        remaining = session.get("recent_deadline", 0.0) - time.monotonic()
        if remaining <= 0:
            self._clear_voice_session(session)
            return
        if not session.get("clear_scheduled"):
            session["clear_scheduled"] = True
            self.after(max(1, int(remaining * 1000) + 1),
                       lambda: self._on_voice_deadline(session))

    def _on_voice_deadline(self, session):
        """Grace deadline reached: clear the identity only after the translation has been backfilled (otherwise clean up when the backfill count reaches zero)."""
        token = session.get("token")
        if self._voice_by_token.get(token) is not session:
            return
        if session.get("pending_translations", 0) > 0:
            return
        self._clear_voice_session(session)

    def _clear_voice_session(self, session):
        """Clean up the finished session identity; when there is no new session, restore the dropped-frame counter and the Idle status line."""
        token = session.get("token")
        if token is None or self._voice_by_token.get(token) is not session:
            return
        del self._voice_by_token[token]
        if self._voice_session is None:  # Do not overwrite the status line/dropped-frame counter of a new session in progress
            self._pcm_dropped = 0  # Clear the dropped-frame counter when the session ends (so the status line does not retain stale values)
            self._voice_set_state(引擎="Idle", 录音="off", 会话="-")

    def _drain_cloud_ui(self):
        """Main thread consumes worker results: session teardown / translation append / cloud error notification.

        busy has already been released on release/disconnect; finished only records statistics, marks `finished`, and triggers identity
        cleanup (if end raised an exception without releasing, release based on finished; do not overwrite the new session's status line).
        """
        while True:
            try:
                msg = self._cloud_ui.get_nowait()
            except queue.Empty:
                return
            op = msg.get("op")
            if op == "finished":
                session = msg.get("session")
                if session is not None and not session.get("finished"):
                    self._queue_lib_log(
                        "session",
                        f"finished pending={session.get('pending_translations', 0)} "
                        f"seg_no={session.get('seg_no', 0)}")
                    stats = self._snapshot_pcm_stats(session)
                    self._queue_lib_log("pcm", pcm_stats_text(session))
                    self._queue_lib_log("pcm", pcm_energy_text(stats))
                    self._finish_pcm_dump(session)
                    session["finished"] = True
                    if session is self._voice_session:
                        # Fallback: if end raised an exception and did not release on release/disconnect, still release based on finished.
                        self._release_voice_session(session)
                    self._maybe_clear_voice_session(session)
            elif op == "translation":
                session = msg.get("session")
                tracked = (session is not None
                           and self._voice_by_token.get(session.get("token")) is session)
                if session is None or (session is not self._voice_session
                                       and not tracked):
                    self._queue_lib_log(
                        "translation", f"dropped: no-session seg={msg.get('seg')}")
                    continue
                seg = msg.get("seg")
                if msg.get("code") == 0:
                    text = join_translation(msg.get("payload") or {})
                    self._voice_append_translation(seg, text)
                else:
                    self._voice_append_translation(seg, f"[翻译失败 code={msg.get('code')}]")
                session["pending_translations"] = max(
                    0, session.get("pending_translations", 0) - 1)
                if session.get("pending_translations", 0) == 0:
                    self._maybe_clear_voice_session(session)
            elif op == "cloud_error":
                self._voice_set_state(f"云端调用失败: {msg.get('error')}")

    def _wait_voice_finished(self, timeout):
        """On close, wait for the worker to finish engine teardown (bounded; other UI messages are dropped meanwhile).

        The session may have already been moved out of active on release: take the latest session in the token map that is not finished and match finished by
        identity; if it is still in active (end raised an exception), complete the release as soon as it arrives.
        """
        session = self._voice_session
        if session is None:
            unfinished = [s for s in self._voice_by_token.values()
                          if not s.get("finished")]
            session = unfinished[-1] if unfinished else None
        if session is None or session.get("finished"):
            return True
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                msg = self._cloud_ui.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                return False
            if msg.get("op") == "finished" and msg.get("session") is session:
                session["finished"] = True
                if session is self._voice_session:
                    self._release_voice_session(session)
                return True
        return False

    # ---------------- SDK lifecycle ----------------
    def _load_sdk(self, sdk_dir):
        # Staged engine debug logging (env-gated): locate session stalls; do not override explicit user settings.
        enable_engine_debug_log()
        try:
            self.dm = DeviceManagerLib(sdk_dir)
            # Channel/version (injected at build time; can be overridden by environment variables, see mspeech_dm_build_info_json).
            self.build_info = self.dm.build_info()
            self.build_var.set(build_label_text(self.build_info))
            # Correct the default download directory display value by the compile-time build_channel (dm is not yet loaded when the page is built).
            self._refresh_transfer_default_dir()
            # USB-only builds do not include the BLE sibling library: disable BLE directly to avoid meaningless degradation warnings.
            self.ble_supported = has_ble_library(self.dm.sdk_dir)
            config = DmConfig(
                device_names=None, paired_only=1, enable_usb=1,
                enable_ble=1 if self.ble_supported else 0,
                usb_scan_interval_ms=0, flags=1,
            )
            self.handle = self.dm.create(config, self._on_event)
            ret = self.dm.start(self.handle)
            if ret != 0:
                self._set_status(f"启动失败 ret={ret}: {self.dm.last_error()}", error=True)
            else:
                ble_note = "" if self.ble_supported else "（USB-only：未包含 BLE 库）"
                self._set_status(
                    f"动态库已加载 v{self.dm.abi_version()} @ {self.dm.sdk_dir}{ble_note}，"
                    "正在扫描设备…")
                self._ai_base_url = (os.environ.get("AI_API_BASE_URL")
                                     or "https://chatapi.madaogo.com")
                self._start_cloud_worker()
            # Load the voice/translation libraries independently: failures do not affect each other (dictation needs voice, translation additionally needs translator);
            # A failure only disables the corresponding flow and does not affect device functionality.
            try:
                self.voice = VoiceLib(self.dm.sdk_dir)
                self._voice_available = True
                self._start_meeting_worker()
            except Exception as exc:  # noqa: BLE001
                self.voice = None
                self._voice_available = False
                self._voice_set_state(f"语音库加载失败: {exc}")
            try:
                self.translator = TranslatorLib(self.dm.sdk_dir)
                self._translate_available = True
            except Exception as exc:  # noqa: BLE001
                self.translator = None
                self._translate_available = False
                self._voice_set_state(f"翻译库加载失败: {exc}")
            try:
                self.tts = TtsLib(self.dm.sdk_dir)
                self._tts_available = True
                self._start_tts_worker()
            except Exception as exc:  # noqa: BLE001
                self.tts = None
                self._tts_available = False
                self._tts_set_state(text=f"合成库加载失败: {exc}")
            try:
                self.ocr = OcrLib(self.dm.sdk_dir)
                self._ocr_available = True
                self._start_ocr_worker()
            except Exception as exc:  # noqa: BLE001
                self.ocr = None
                self._ocr_available = False
                self._ocr_set_state(text=f"OCR 库加载失败: {exc}")
            # Load the three desktop libraries independently: a failure only disables the corresponding page/capture source and does not affect other capabilities.
            try:
                self.clipboard = ClipboardLib(self.dm.sdk_dir)
            except Exception as exc:  # noqa: BLE001
                self.clipboard = None
                self._clipboard_set_state(text=f"剪贴板库加载失败: {exc}", error=True)
            try:
                self.sel = SelectionLib(self.dm.sdk_dir)
                self._start_selection_worker()
                self._selection_load_permissions()
            except Exception as exc:  # noqa: BLE001
                self.sel = None
                self._selection_set_status(text=f"划词库加载失败: {exc}", error=True)
            try:
                self.capture = CaptureLib(self.dm.sdk_dir)
            except Exception as exc:  # noqa: BLE001
                self.capture = None
                self._queue_lib_log("rtasr_err", f"采集库加载失败: {exc}")
            try:
                self.transfer = TransferLib(self.dm.sdk_dir)
            except Exception as exc:  # noqa: BLE001
                self.transfer = None
                self._transfer_set_status(text=f"快传库加载失败: {exc}", error=True)
            self._queue_lib_log(
                "boot",
                f"boot sdk_dir={self.dm.sdk_dir} python={sys.version.split()[0]} "
                f"log_file={LOG_FILE}")
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"加载失败：{exc}", error=True)
            messagebox.showerror("动态库加载失败", str(exc))

    def _on_close(self):
        self._queue_lib_log("boot", "shutdown")
        self._cancel_watch()
        # Voice teardown order: reject new sessions → stop the current session → wait for the worker to complete engine destroy (bounded)
        # → stop worker → stop dm.
        self._voice_closed = True
        # Meeting: reject/intercept capture from an in-flight start; in-flight start and running sessions uniformly go through bounded teardown,
        # and only after waiting for the worker acknowledgment (including rollback) are dm.stop/destroy allowed.
        self._meeting_closed = True
        if self._voice_session is not None and self.voice is not None:
            self._voice_stop_flow()
            self._wait_voice_finished(3.0)
        if self._cloud_thread is not None:
            self._cloud_cmds.put((0, next(self._cloud_seq), None))  # Shutdown sentinel (highest priority)
            self._cloud_thread.join(timeout=10)
        # Meeting teardown: both in-flight start and running sessions must wait for the worker acknowledgment (bounded),
        # only then can the dm.stop/destroy below be safely executed.
        if self._meeting_pending_start or self._meeting_session is not None:
            self._meeting_stop()
            self._wait_meeting_stopped(MEETING_CLOSE_WAIT_SECS)
        # System capture safety net: release leftover handles here on exceptional paths (e.g., no session acknowledgment).
        if getattr(self, "_meeting_capture", None) is not None:
            self._meeting_release_capture()
        # Cancel the clipboard delivery countdown (the delivery thread is a daemon and terminates when the process exits).
        job = getattr(self, "_clipboard_countdown_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
            self._clipboard_countdown_job = None
        # Synthesis teardown: enqueue sentinel → stop/destroy handles inside the worker (stop capped at 15s + in-flight
        # command budget, join 20s). After a timeout the daemon worker may still be tearing down: it only operates on the tts
        # library and in-memory queue, and does not touch dm/Tk; it terminates with the main thread when the process exits and must not access dm again.
        if self._tts_thread is not None:
            self._tts_cmds.put(None)
            self._tts_thread.join(timeout=20)
        # OCR teardown: reject new starts → enqueue sentinel (destroy document handles inside the worker).
        # The join may time out while a synchronous call is in flight: the daemon worker thereafter only operates on the OCR library and in-memory queue,
        # and does not touch dm/Tk.
        self._ocr_closed = True
        if self._ocr_thread is not None:
            self._ocr_cmds.put(None)
            self._ocr_thread.join(timeout=OCR_CLOSE_WAIT_SECS)
        # Text-selection teardown: enqueue sentinel → stop/destroy listener handles inside the worker (monitor_stop
        # blocks until the native listener thread exits, and a 15s join covers its upper bound).
        if getattr(self, "_selection_thread", None) is not None:
            self._selection_cmds.put(None)
            self._selection_thread.join(timeout=15)
        # Quick-transfer safety net: cancel + destroy (destroy internally joins with a 3s limit); it must be completed before the
        # dm.stop/destroy below — the worker operates on device handles through the dm command queue.
        transfer_handle = getattr(self, "_transfer_handle", None)
        if transfer_handle is not None and getattr(self, "transfer", None) is not None:
            try:
                self.transfer.cancel(transfer_handle)
            except Exception as exc:  # noqa: BLE001
                print(f"[demo] 快传取消失败: {exc}", file=sys.stderr)
            self._transfer_release_handle()
        try:
            if self.dm and self.handle:
                self.dm.stop(self.handle)
                self.dm.destroy(self.handle)
        except Exception as exc:  # noqa: BLE001
            print(f"[demo] 关闭清理失败: {exc}", file=sys.stderr)
        self.destroy()

    # ---------------- Cloud blocking-call worker ----------------
    def _start_cloud_worker(self):
        if self._cloud_thread is not None:
            return
        self._cloud_thread = threading.Thread(target=self._cloud_worker, daemon=True)
        self._cloud_thread.start()

    def _cloud_worker(self):
        """Execute blocking cloud calls: iat_stop teardown + iat_destroy / translate_mt.

        Commands go through a priority queue: finish(0) takes precedence over translate(1) → teardown is never delayed by a long translation.
        """
        mt_preflight_done = False

        def _net_preflight(url):
            """Network layer timing without sending data (async reference): dns/tcp/tls; on failure err=."""
            import socket
            import ssl

            host = urlparse(url).hostname or ""
            port = urlparse(url).port or 443
            t0 = time.monotonic()
            try:
                infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                t1 = time.monotonic()
                raw = None
                last_exc = None
                for info in infos:  # Multi-address fallback
                    try:
                        raw = socket.create_connection(info[4], timeout=5)
                        break
                    except OSError as exc:
                        last_exc = exc
                if raw is None:
                    raise last_exc or OSError(f"connect failed: {host}:{port}")
                t2 = time.monotonic()
                try:
                    tls = ssl.create_default_context().wrap_socket(
                        raw, server_hostname=host)
                except Exception:
                    raw.close()
                    raise
                t3 = time.monotonic()
                tls.close()
                return (f"dns={int((t1 - t0) * 1000)}ms tcp={int((t2 - t1) * 1000)}ms "
                        f"tls={int((t3 - t2) * 1000)}ms")
            except Exception as exc:  # noqa: BLE001
                return f"err={exc}"

        def _net_preflight_async():
            """Preflight thread: performs its own timing and logging; the main worker does not wait."""
            base_url = self._ai_base_url
            host = urlparse(base_url).hostname or base_url
            proxy = any(os.environ.get(name) for name in (
                "http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY",
                "all_proxy", "ALL_PROXY"))
            timings = _net_preflight(base_url)
            self._queue_lib_log(
                "net",
                f"preflight(async) {host}: {timings}" + (" proxy=env" if proxy else ""))

        while True:
            _priority, _seq, cmd = self._cloud_cmds.get()
            if cmd is None:
                break
            try:
                if cmd["op"] == "finish":
                    try:
                        # Aligned with Assistant5 engine_manager: immediately after END_TAG (already sent by the main thread)
                        # stop—set the stop flag first; only when the server's final frame arrives afterwards does it follow Python semantics
                        # Produce a final result with status=1 (iat_stable) and trigger per-segment translation.
                        # If stop is called after waiting 2s, the server has long since sent the final frame and closed the connection; the final frame is emitted with status=0
                        # emitted (translation never triggers).
                        # Contract: once finishing is set, the callback no longer enters put_audio; destroy and
                        # put_audio are mutually exclusive via _voice_io_lock (stop takes up to 15s and does not hold the lock).
                        engine = cmd.get("engine", "iat")
                        stop_rc = None
                        try:
                            stop_rc = self.voice.stop(engine, cmd["handle"])  # -21 if already completed; ignore
                        except Exception as exc:  # noqa: BLE001
                            self._queue_lib_log("error", f"{engine}.stop {exc}")
                        finally:
                            self._queue_lib_log("api", f"{engine}.stop rc={stop_rc}")
                        destroy_rc = None
                        try:
                            with self._voice_io_lock:
                                destroy_rc = self.voice.destroy(engine, cmd["handle"])
                        except Exception as exc:  # noqa: BLE001
                            self._queue_lib_log("error", f"{engine}.destroy {exc}")
                        finally:
                            self._queue_lib_log("api", f"{engine}.destroy rc={destroy_rc}")
                    finally:
                        # Exceptions from stop/destroy must still let the main thread finish cleanup and return to Idle.
                        self._cloud_ui.put({"op": "finished", "session": cmd["session"]})
                elif cmd["op"] == "translate":
                    seg = cmd.get("seg")
                    enq_ts = cmd.get("enq_ts")
                    wait_ms = int((time.time() - enq_ts) * 1000) if enq_ts else -1
                    first = not mt_preflight_done
                    if first:
                        # Pre-check runs asynchronously and concurrently; never block or delay translate and the subsequent finish:
                        # mt dur_ms(first) is the app's real first-call latency; the net line provides the network
                        # breakdown for the same period (DNS may be shared by both; align by timestamp when reading the logs).
                        mt_preflight_done = True
                        threading.Thread(target=_net_preflight_async, daemon=True).start()
                    self._queue_lib_log("mt", f"start seg={seg} wait_ms={wait_ms}")
                    code, payload = -99, {}
                    started = time.monotonic()
                    try:
                        code, payload = self.translator.translate_mt(cmd["text"], *cmd["langs"])
                        dur_ms = int((time.monotonic() - started) * 1000)
                        payload_text = json.dumps(payload or {}, ensure_ascii=False)
                        self._queue_lib_log("mt", f"code={code} {payload_text}")
                        self._queue_lib_log(
                            "mt",
                            f"done seg={seg} dur_ms={dur_ms} code={code} "
                            f"out_len={len(payload_text)} first={1 if first else 0}")
                    except Exception as exc:  # noqa: BLE001
                        # Translation exceptions must also write back a translation entry: the main thread uses it for pending-=1
                        # and renders the failure marker; otherwise the session would stay forever in Finishing(translating).
                        dur_ms = int((time.monotonic() - started) * 1000)
                        self._queue_lib_log("error", f"mt err {exc}")
                        self._queue_lib_log("mt", f"error seg={seg} dur_ms={dur_ms} {exc}")
                        self._cloud_ui.put({"op": "cloud_error", "error": str(exc)})
                    self._cloud_ui.put({"op": "translation", "seg": cmd["seg"], "code": code,
                                        "payload": payload, "session": cmd["session"]})
            except Exception as exc:  # noqa: BLE001  the worker must not die
                self._cloud_ui.put({"op": "cloud_error", "error": str(exc)})

    # ---------------- Callbacks (dispatch thread) ----------------
    def _on_event(self, code, data, size, addr, _command_id, _user):
        addr_s = addr.decode() if addr else ""
        if code == EVENT_PCM_DATA:
            # Audio frames are written directly to the speech library on the device dispatch thread (the C ABI can be called from any thread; the binding layer copies first),
            # no longer forwarded via main-thread polling (local audio latency drops from up to ~200ms to ~0).
            # Backpressure semantics changed: no 2048-frame limit (the engine channel is unbounded), but sessions are short and the push rate
            # matches the engine feed rate, so nothing actually accumulates; once finishing is set, the callback no longer enters put_audio,
            # and is mutually exclusive with iat/aiui/rtasr.destroy via _voice_io_lock (prevents UAF).
            session = self._voice_session
            meeting = getattr(self, "_meeting_session", None)
            if (session is not None and session["addr"] == addr_s
                    and self.voice is not None):
                with self._voice_io_lock:
                    if session.get("finishing"):
                        session["late_dropped"] = session.get("late_dropped", 0) + 1
                        self._pcm_dropped += 1  # late frames within the finish window
                        return
                    raw = c.string_at(data, size) if data and size else b""
                    try:
                        if self.voice.put_audio(session.get("engine", "iat"),
                                                session["handle"], raw) != 0:
                            session["put_err"] = session.get("put_err", 0) + 1
                            self._pcm_dropped += 1
                        else:
                            # Level instrumentation: start a new window every PCM_WINDOW_FRAMES frames; only count frames written directly and successfully.
                            frame_index = session.get("frames", 0)
                            windows = session.setdefault("pcm_windows", [])
                            if frame_index % PCM_WINDOW_FRAMES == 0 or not windows:
                                windows.append([0, 0])
                                if len(windows) > PCM_WINDOW_MAX:  # Drop the oldest to prevent unbounded memory
                                    del windows[0]
                                    session["windows_truncated"] = True
                            delta_ss, delta_n, delta_peak = pcm_stats_update(0, 0, 0, raw)
                            session["pcm_ss"] = session.get("pcm_ss", 0) + delta_ss
                            session["pcm_n"] = session.get("pcm_n", 0) + delta_n
                            session["pcm_peak"] = max(session.get("pcm_peak", 0), delta_peak)
                            windows[-1][0] += delta_ss
                            windows[-1][1] += delta_n
                            session["frames"] = frame_index + 1
                            session["bytes"] = session.get("bytes", 0) + len(raw)
                            dump = session.get("dump_frames")
                            if dump is not None and not session.get("dump_truncated"):
                                if session.get("dump_bytes", 0) + len(raw) > PCM_DUMP_MAX_BYTES:
                                    session["dump_truncated"] = True  # Truncate when over the limit; no further append
                                else:
                                    dump.append(raw)
                                    session["dump_bytes"] = session.get("dump_bytes", 0) + len(raw)
                    except Exception as exc:  # noqa: BLE001  the callback thread must not raise
                        session["put_err"] = session.get("put_err", 0) + 1
                        self._pcm_dropped += 1
                        self._queue_lib_log("error", f"put_audio err {exc}")
                return
            if (meeting is not None and meeting.get("addr") == addr_s
                    and self.voice is not None):
                with self._voice_io_lock:
                    if meeting.get("finishing"):
                        meeting["late_dropped"] = meeting.get("late_dropped", 0) + 1
                        return
                    raw = c.string_at(data, size) if data and size else b""
                    try:
                        if self.voice.put_audio("rtasr", meeting["handle"], raw) != 0:
                            meeting["put_err"] = meeting.get("put_err", 0) + 1
                    except Exception as exc:  # noqa: BLE001  the callback thread must not raise
                        meeting["put_err"] = meeting.get("put_err", 0) + 1
                        self._queue_lib_log("rtasr_err", f"rtasr put_audio err {exc}")
                return
            if (meeting is None and self.voice is not None
                    and getattr(self, "_meeting_pending_start", False)
                    and addr_s == getattr(self, "_meeting_pending_addr", None)):
                # In-flight start (capture already on, session object not ready): drop and log once.
                if not getattr(self, "_meeting_pending_dropped", 0):
                    self._queue_lib_log("rtasr_api", "drop frame before started")
                self._meeting_pending_dropped = (
                    getattr(self, "_meeting_pending_dropped", 0) + 1)
                return
            return  # PCM for non-voice/meeting sessions: drop with zero copy
        raw = c.string_at(data, size) if data and size else b""
        if code == ACTION_SET_FTP_TRANSFER:
            # Device hotspot ready notification (8-byte little-endian i64): forward to the running fast-transfer task (on the engine side
            # wake the waiter only when action=0x9C/value=1/addr matches); also enqueue to the event panel as usual.
            value = int.from_bytes(raw[:8], "little", signed=True) if len(raw) >= 8 else -1
            self._forward_transfer_action(addr_s, code, value)
        # Only enqueue lightweight data; all Tk operations run in the main-thread drain.
        self._events.put((code, addr_s, raw))

    def _drain_events(self):
        dirty = False
        events_changed = False
        try:
            while True:
                code, addr_s, raw = self._events.get_nowait()
                # Key events are processed before device dispatch.
                if code == EVENT_KEY_DOWN:
                    self._append_event(code, addr_s, raw)
                    events_changed = True
                    value = int.from_bytes(raw[:8], "little", signed=True) if len(raw) >= 8 else -1
                    self._on_voice_key(addr_s, value, down=True)
                    continue
                if code == EVENT_KEY_UP:
                    self._append_event(code, addr_s, raw)
                    events_changed = True
                    value = int.from_bytes(raw[:8], "little", signed=True) if len(raw) >= 8 else -1
                    self._on_voice_key(addr_s, value, down=False)
                    continue
                self._append_event(code, addr_s, raw)
                events_changed = True
                if code == ACTION_AUTHENTICATION:
                    self._remember_authentication(addr_s, raw)
                if code == EVENT_USB_MANAGER_SCAN:
                    self._on_scan_result(addr_s, raw)
                elif code == EVENT_USB_MANAGER_CONNECTED:
                    self._on_dongle_connected(addr_s, raw)
                elif code == EVENT_DISCONNECT:
                    self._on_dongle_disconnected(addr_s, raw)
                elif code == EVENT_USB_HOTPLUG:
                    self._on_receiver_removed(addr_s)
                # Device events such as key presses do not change the device list, avoiding high-frequency list refreshes.
                if code not in (EVENT_KEY_DOWN, EVENT_KEY_UP):
                    dirty = True
                if code in (EVENT_DISCONNECT, EVENT_USB_HOTPLUG, EVENT_BLE_REMOVED):
                    self._on_voice_connection_lost(code, addr_s, raw)
                    self._on_meeting_connection_lost(code, addr_s, raw)
        except queue.Empty:
            pass
        except Exception as exc:  # noqa: BLE001  an exception in a single device event must not interrupt the event pump
            print(f"[demo] 设备事件处理异常: {exc}", file=sys.stderr)
        try:
            # Consume uniformly each round: voice/meeting/tts/ocr events → library logs → worker results
            # (PCM is written directly on the callback thread).
            self._drain_voice_events()
            self._drain_meeting_events()
            self._drain_tts_events()
            self._drain_ocr_events()
            self._drain_selection_events()
            self._drain_transfer_events()
            self._drain_lib_log()
            self._drain_cloud_ui()
            self._drain_tts_ui()
            self._drain_meeting_ui()
            self._drain_ocr_ui()
            self._drain_clipboard_ui()
            self._drain_selection_ui()
            if dirty and self.handle:
                self._read_devices()
            if events_changed:
                self._trim_event_rows()
        except Exception as exc:  # noqa: BLE001  a single exception must not interrupt the event pump
            print(f"[demo] 事件泵异常: {exc}", file=sys.stderr)
        finally:
            self.after(UI_DRAIN_INTERVAL_MS, self._drain_events)

    def _on_scan_result(self, child_key: str, raw: bytes):
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        receiver_key = receiver_key_of(child_key)
        self.scanned[child_key] = {
            "receiver_key": receiver_key,
            "mac": payload.get("mac", ""),
            "device_name": payload.get("device_name", ""),
        }

    # ---------------- Event panel ----------------
    def _append_event(self, code: int, addr_s: str, raw: bytes):
        if self.event_tree is None:
            return
        snap = self.devices.get(addr_s)
        device_name = device_display_name(addr_s, snap) if snap else None
        label, device, payload = describe_event(code, addr_s, raw, device_name)
        self.event_tree.insert(
            "", "end",
            values=(time.strftime("%H:%M:%S"), label, device, payload))
        self._event_total += 1
        self.event_count_var.set(f"共 {self._event_total} 条（最多保留 {EVENT_LOG_MAX_ROWS} 条）")

    def _trim_event_rows(self):
        if self.event_tree is None:
            return
        children = self.event_tree.get_children()
        excess = max(0, len(children) - EVENT_LOG_MAX_ROWS)
        for iid in children[:excess]:
            self.event_tree.delete(iid)
        remaining = self.event_tree.get_children()
        if remaining:
            self.event_tree.see(remaining[-1])

    def _clear_events(self):
        if self.event_tree is not None:
            self.event_tree.delete(*self.event_tree.get_children())
        self._event_total = 0
        if hasattr(self, "event_count_var"):
            self.event_count_var.set("已清空")

    # ---------------- Multi-link receiver paired-device model ----------------
    def _mark_remove_pending(self, receiver_key: str, mac: str):
        self._pending_removals[(receiver_key, mac)] = (
            time.monotonic() + REMOVE_PENDING_TTL_SECONDS)

    def _is_remove_pending(self, receiver_key: str, mac: str) -> bool:
        deadline = self._pending_removals.get((receiver_key, mac))
        if deadline is None:
            return False
        if time.monotonic() >= deadline:
            self._pending_removals.pop((receiver_key, mac), None)
            return False
        return True

    def _consume_remove_pending(self, receiver_key: str, mac: str) -> bool:
        if not self._is_remove_pending(receiver_key, mac):
            return False
        self._pending_removals.pop((receiver_key, mac), None)
        return True

    def _on_dongle_connected(self, addr_s: str, raw: bytes):
        """um CONNECTED(0x42): `{mac, device_name, state}`, state 0=paired / 1=connected."""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        mac = str(payload.get("mac") or "")
        receiver_key = receiver_key_of(addr_s)
        if not mac or self._is_remove_pending(receiver_key, mac):
            return
        entry = self.paired.setdefault(receiver_key, {})
        if payload.get("state") == 2:
            # Connection failed: the device is not in the paired list.
            entry.pop(mac, None)
            return
        name = str(payload.get("device_name") or "")
        previous = entry.get(mac) or {}
        entry[mac] = {
            "mac": mac,
            "device_name": name or previous.get("device_name", ""),
            "state": payload.get("state", -1),
        }

    def _on_dongle_disconnected(self, addr_s: str, raw: bytes):
        """um DISCONNECT(0x43): if removal is confirmed, clear the entry; otherwise mark it as "paired but not connected"."""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        mac = str(payload.get("mac") or "")
        receiver_key = receiver_key_of(addr_s)
        if not mac:
            return
        entry = self.paired.setdefault(receiver_key, {})
        if self._consume_remove_pending(receiver_key, mac):
            entry.pop(mac, None)
            return
        name = str(payload.get("device_name") or "")
        if not name and mac not in entry:
            # Unknown sub-device disconnected: do not add a new entry (aligned with Assistant5 semantics).
            return
        previous = entry.get(mac) or {}
        entry[mac] = {
            "mac": mac,
            "device_name": name or previous.get("device_name", ""),
            "state": 0,
        }

    def _on_receiver_removed(self, addr_s: str):
        """Receiver unplugged: discard its pairing table/scan results (the session and list are cleaned up by the SDK itself)."""
        receiver_key = receiver_key_of(addr_s)
        self.paired.pop(receiver_key, None)
        for key in [item for item in self._pending_removals if item[0] == receiver_key]:
            self._pending_removals.pop(key, None)
        self.scanned = {key: info for key, info in self.scanned.items()
                        if info["receiver_key"] != receiver_key}

    # ---------------- Device list ----------------
    def _read_devices(self):
        """Read the snapshot, incrementally refresh the list, and sync the detail panel (does not actively request refresh)."""
        if not self.handle:
            return
        try:
            devices = self.dm.list_devices(self.handle) or {}
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"读取设备列表失败：{exc}", error=True)
            return
        self.devices = devices
        self._authenticated.intersection_update(devices)
        self._unsynced_queried.intersection_update(devices)
        self._clear_confirmed_optimistic()
        for key in list(self._pending):
            if key not in devices:
                self._pending.pop(key, None)
        self._render_tree()
        self._refresh_transfer_devices()
        self._maybe_query_unsynced_file_count(devices)
        if not self.selected_key:
            return
        snap = self.devices.get(self.selected_key)
        if snap is None:
            self.selected_key = None
            self._clear_detail()
            return
        if self.detail_key != self.selected_key or self.built_kind != self._detail_kind(snap):
            self._build_detail(self.selected_key)
        self._sync_detail_values()

    def _render_tree(self):
        for group in ("__receivers__", "__others__"):
            if not self.tree.exists(group):
                text = "接收器" if group == "__receivers__" else "其他设备"
                self.tree.insert("", "end", iid=group, text=text, open=True)

        desired: dict[str, tuple[str, str]] = {}
        for key, snap in sorted(self.devices.items()):
            parent = "__receivers__" if snap.get("device_type") == "dongle" else "__others__"
            label = device_display_name(key, snap)
            kind = TYPE_LABELS.get(snap.get("device_type"), snap.get("device_type") or "设备")
            conn = CONN_LABELS.get(snap.get("conn_type"), "")
            desired[key] = (parent, f"{label}  [{kind}·{conn}]")

        existing = set()
        for group in ("__receivers__", "__others__"):
            existing.update(self.tree.get_children(group))
        for iid in existing - desired.keys():
            self.tree.delete(iid)
        for key, (parent, text) in desired.items():
            if self.tree.exists(key):
                if self.tree.parent(key) != parent:
                    self.tree.move(key, parent, "end")
                self.tree.item(key, text=text)
            else:
                self.tree.insert(parent, "end", iid=key, text=text)

    def _on_select(self, _event=None):
        selection = self.tree.selection()
        if not selection:
            return
        key = selection[0]
        if key.startswith("__"):
            return
        snap = self.devices.get(key, {})
        if key != self.selected_key or self.built_kind != self._detail_kind(snap):
            self.selected_key = key
            self._build_detail(key)
        self._sync_detail_values()

    @staticmethod
    def _detail_kind(snap: dict) -> str:
        return "dongle" if snap.get("device_type") == "dongle" else "device"

    def _clear_detail(self):
        for child in self.detail.inner.winfo_children():
            child.destroy()
        self.info_vars = {}
        self.paired_tree = None
        self.scan_tree = None
        self.paired_view = {}
        self.detail_key = None
        self.built_kind = None
        for name in ("dpi_var", "rate_var", "effect_var", "brightness_var",
                     "side_index_var", "side_func_var", "color_btn", "color2_btn"):
            setattr(self, name, None)

    # ---------------- Detail panel ----------------
    def _build_detail(self, key):
        self._clear_detail()
        snap = self.devices.get(key, {})
        self.detail_key = key
        self.built_kind = self._detail_kind(snap)
        outer = ttk.Frame(self.detail.inner, padding=12)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text=device_display_name(key, snap),
                  font=("Helvetica", 14, "bold")).pack(anchor="w")
        ttk.Label(outer, text=f"会话 key：{key}", foreground="#888").pack(anchor="w")
        ttk.Separator(outer).pack(fill="x", pady=8)

        if snap.get("device_type") == "dongle":
            self._build_receiver_detail(outer, key)
        else:
            self._build_device_detail(outer, key)

    def _build_device_detail(self, parent, key):
        ttk.Label(parent, text="设备信息", font=("Helvetica", 11, "bold")).pack(anchor="w")
        grid = ttk.Frame(parent)
        grid.pack(fill="x", pady=(4, 12))
        for row, field in enumerate(FIELD_LABELS):
            ttk.Label(grid, text=f"{FIELD_LABELS[field]}：", width=16, anchor="e").grid(
                row=row, column=0, sticky="e", pady=2)
            var = tk.StringVar(value="—")
            self.info_vars[field] = var
            ttk.Label(grid, textvariable=var).grid(row=row, column=1, sticky="w", pady=2)

        ttk.Separator(parent).pack(fill="x", pady=6)
        ttk.Label(parent, text="属性设置", font=("Helvetica", 11, "bold")).pack(anchor="w")

        # DPI
        dpi_row = ttk.Frame(parent)
        dpi_row.pack(fill="x", pady=4)
        ttk.Label(dpi_row, text="DPI", width=10).pack(side="left")
        self.dpi_var = tk.StringVar(value="")
        dpi_combo = ttk.Combobox(dpi_row, textvariable=self.dpi_var, width=10,
                                 values=[str(v) for v in DPI_OPTIONS])
        dpi_combo.pack(side="left")
        # Mark as pending after user selection; polling read-back must not snap the dropdown back to the device's old value.
        dpi_combo.bind("<<ComboboxSelected>>", lambda _e: self._mark_pending("dpi"))
        dpi_combo.bind("<KeyRelease>", lambda _e: self._mark_pending("dpi"))
        ttk.Button(dpi_row, text="设置 DPI",
                   command=lambda: self._apply_dpi(key)).pack(side="left", padx=8)

        # Report rate
        rate_row = ttk.Frame(parent)
        rate_row.pack(fill="x", pady=4)
        ttk.Label(rate_row, text="回报率", width=10).pack(side="left")
        self.rate_var = tk.StringVar(value="")
        rate_combo = ttk.Combobox(rate_row, textvariable=self.rate_var, width=10,
                                  values=[str(v) for v in POLLING_RATE_OPTIONS])
        rate_combo.pack(side="left")
        rate_combo.bind("<<ComboboxSelected>>", lambda _e: self._mark_pending("polling_rate"))
        rate_combo.bind("<KeyRelease>", lambda _e: self._mark_pending("polling_rate"))
        ttk.Button(rate_row, text="设置回报率",
                   command=lambda: self._apply_rate(key)).pack(side="left", padx=8)

        # Lighting (effect / color 1 / color 2 / brightness)
        light_row = ttk.Frame(parent)
        light_row.pack(fill="x", pady=4)
        ttk.Label(light_row, text="灯效", width=6).pack(side="left")
        self.effect_var = tk.StringVar(value="单色")
        effect_combo = ttk.Combobox(light_row, textvariable=self.effect_var, width=6,
                                    state="readonly", values=list(LIGHT_EFFECTS))
        effect_combo.pack(side="left")
        effect_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_effect_change())

        ttk.Label(light_row, text="颜色").pack(side="left", padx=(8, 2))
        self.color1 = list(BREATH_MODE_DEFAULT_COLORS[0])
        self.color2 = list(BREATH_MODE_DEFAULT_COLORS[1])
        self.color_btn = tk.Button(light_row, width=9, command=lambda: self._pick_color(1))
        self.color_btn.pack(side="left", padx=(0, 2))
        self.color2_btn = tk.Button(light_row, width=9, command=lambda: self._pick_color(2))
        self.color2_btn.pack(side="left")

        ttk.Label(light_row, text="亮度", width=5).pack(side="left", padx=(8, 2))
        self.brightness_var = tk.StringVar(value="高")
        brightness_combo = ttk.Combobox(light_row, textvariable=self.brightness_var, width=5,
                                        state="readonly", values=list(LED_BRIGHTNESS_LEVELS))
        brightness_combo.pack(side="left")
        brightness_combo.bind("<<ComboboxSelected>>",
                              lambda _e: self._mark_pending("light_brightness"))
        ttk.Button(light_row, text="应用灯光", command=lambda: self._apply_light(key)).pack(
            side="left", padx=8)
        self._paint_color_buttons()
        self._update_color_controls()

        # Side buttons
        side_row = ttk.Frame(parent)
        side_row.pack(fill="x", pady=4)
        ttk.Label(side_row, text="侧键功能", width=10).pack(side="left")
        self.side_index_var = tk.StringVar(value="侧键1")
        ttk.Combobox(side_row, textvariable=self.side_index_var, width=8, state="readonly",
                     values=list(SIDE_KEY_INDEXES)).pack(side="left")
        self.side_func_var = tk.StringVar(value="标准按键")
        ttk.Combobox(side_row, textvariable=self.side_func_var, width=10, state="readonly",
                     values=list(SIDE_KEY_FUNCS)).pack(side="left", padx=8)
        ttk.Button(side_row, text="应用侧键", command=lambda: self._apply(lambda: self.dm.set_custom_key(
            self.handle, key, SIDE_KEY_FUNCS[self.side_func_var.get()],
            SIDE_KEY_INDEXES[self.side_index_var.get()]), "设置侧键",
            refresh_key=key)).pack(side="left")

        ttk.Button(parent, text="刷新该设备信息",
                   command=lambda: self._refresh_selected(key)).pack(anchor="w", pady=10)
        if should_query_unsynced_file_count(self.devices.get(key) or {}):
            ttk.Button(parent, text="查询未同步文件数",
                       command=lambda: self._query_unsynced_file_count(key)).pack(
                anchor="w", pady=(0, 10))

    def _build_receiver_detail(self, parent, key):
        ttk.Label(parent, text="接收器信息", font=("Helvetica", 11, "bold")).pack(anchor="w")
        grid = ttk.Frame(parent)
        grid.pack(fill="x", pady=(4, 12))
        for row, field in enumerate(RECEIVER_FIELD_LABELS):
            ttk.Label(grid, text=f"{RECEIVER_FIELD_LABELS[field]}：", width=16, anchor="e").grid(
                row=row, column=0, sticky="e", pady=2)
            var = tk.StringVar(value="—")
            self.info_vars[field] = var
            ttk.Label(grid, textvariable=var).grid(row=row, column=1, sticky="w", pady=2)

        ttk.Separator(parent).pack(fill="x", pady=6)
        ttk.Label(parent, text="已配对设备", font=("Helvetica", 11, "bold")).pack(anchor="w")
        self.paired_tree = ttk.Treeview(parent, show="tree", height=5, selectmode="browse")
        self.paired_tree.pack(fill="x", pady=4)
        btn_row = ttk.Frame(parent)
        btn_row.pack(fill="x", pady=2)
        ttk.Button(btn_row, text="移除选中设备",
                   command=lambda: self._remove_selected_paired(key)).pack(side="left")
        ttk.Button(btn_row, text="重置配对信息(清空配对)",
                   command=lambda: self._reset_pairing(key)).pack(side="left", padx=8)

        ttk.Separator(parent).pack(fill="x", pady=6)
        ttk.Label(parent, text="扫描并配对", font=("Helvetica", 11, "bold")).pack(anchor="w")
        ttk.Button(parent, text="开启扫描(30s)", command=lambda: self._start_scan(key)).pack(
            anchor="w", pady=4)
        self.scan_tree = ttk.Treeview(parent, show="tree", height=5, selectmode="browse")
        self.scan_tree.pack(fill="x", pady=4)
        ttk.Button(parent, text="配对新设备",
                   command=lambda: self._pair_selected(key)).pack(anchor="w")

    # ---------------- Detail value sync ----------------
    def _detail_theme(self, key, snap):
        """Prefer the local optimistic value after lighting settings, to avoid reverting to the old value before the refresh read-back."""
        optimistic = self._optimistic_theme.get(key)
        if optimistic is not None:
            return optimistic
        return snap.get("theme")

    def _mark_pending(self, *fields):
        """Record attributes the user has selected but not yet sent; skip these controls during polling read-back."""
        if self.selected_key:
            self._pending.setdefault(self.selected_key, set()).update(fields)

    def _is_pending(self, key, field) -> bool:
        return field in self._pending.get(key, ())

    def _optimistic_attr(self, key, field, device_value):
        """After a successful set and before device read-back confirms, hold the dropdown with the local optimistic value."""
        optimistic = self._optimistic_attrs.get(key)
        if optimistic and field in optimistic:
            return optimistic[field]
        return device_value

    def _commit_attr(self, key, field, value):
        """After a successful send, register the optimistic value and clear the pending flag."""
        self._optimistic_attrs.setdefault(key, {})[field] = value
        self._pending.get(key, set()).discard(field)

    def _sync_detail_values(self):
        if not self.selected_key or not self.info_vars:
            return
        snap = self.devices.get(self.selected_key)
        if not snap:
            return
        theme = self._detail_theme(self.selected_key, snap)
        receiver = snap.get("receiver") or {}
        for field, var in self.info_vars.items():
            if field == "light":
                var.set(self._format_light(theme))
                continue
            if field == "light_brightness":
                var.set(self._format_brightness(theme))
                continue
            value = snap.get(field)
            if value is None and field in receiver:
                value = receiver.get(field)
            var.set("—" if value is None else str(value))

        self._sync_light_controls(theme)
        if self.dpi_var is not None and not self._is_pending(self.selected_key, "dpi"):
            dpi = self._optimistic_attr(self.selected_key, "dpi", snap.get("dpi"))
            self.dpi_var.set("" if dpi is None else str(dpi))
        if self.rate_var is not None and not self._is_pending(self.selected_key, "polling_rate"):
            rate = self._optimistic_attr(self.selected_key, "polling_rate", snap.get("polling_rate"))
            self.rate_var.set("" if rate is None else str(rate))
        if self.paired_tree is not None:
            self._refresh_paired(self.selected_key)
        if self.scan_tree is not None:
            self._refresh_scan(self.selected_key)

    def _sync_light_controls(self, theme):
        key = self.selected_key
        if (self.effect_var is not None and isinstance(theme, dict)
                and not self._is_pending(key, "light_effect")):
            label = LIGHT_EFFECT_LABELS.get(theme.get("light_effect"))
            if label in LIGHT_EFFECTS:
                self.effect_var.set(label)
            self._update_color_controls()
        if self.brightness_var is not None and not self._is_pending(key, "light_brightness"):
            level = theme_brightness_level(theme)
            if level is not None:
                self.brightness_var.set(LED_BRIGHTNESS_LEVEL_TO_LABEL[level])
        if self.color_btn is not None and not self._is_pending(key, "color1"):
            color = theme_primary_color(theme)
            if color is not None:
                self.color1 = color
            self._paint_color_buttons()

    def _update_color_controls(self):
        """Breathing requires two colors; single color uses only one; colors are unavailable when off."""
        if self.color_btn is None:
            return
        effect = self.effect_var.get() if self.effect_var is not None else "单色"
        if effect == "呼吸":
            self.color_btn.configure(state="normal")
            self.color2_btn.configure(state="normal")
        elif effect == "关闭":
            self.color_btn.configure(state="disabled")
            self.color2_btn.configure(state="disabled")
        else:
            self.color_btn.configure(state="normal")
            self.color2_btn.configure(state="disabled")

    def _on_effect_change(self):
        self._mark_pending("light_effect")
        self._update_color_controls()

    def _paint_color_buttons(self):
        for btn, color in ((self.color_btn, self.color1), (self.color2_btn, self.color2)):
            if btn is None or color is None:
                continue
            hex_color = "#{:02x}{:02x}{:02x}".format(*[int(v) for v in color[:3]])
            btn.configure(text=hex_color.upper(), bg=hex_color,
                          fg="#000000" if sum(color[:3]) > 382 else "#ffffff")

    @staticmethod
    def _format_light(theme) -> str:
        if not isinstance(theme, dict):
            return "—"
        effect = LIGHT_EFFECT_LABELS.get(theme.get("light_effect"), theme.get("light_effect"))
        rgb = theme.get("rgb")
        text = str(effect)
        if rgb:
            text += " RGB({})".format(",".join(str(v) for v in rgb))
        return text

    @staticmethod
    def _format_brightness(theme) -> str:
        level = theme_brightness_level(theme)
        if level is None:
            return "—"
        return LED_BRIGHTNESS_LEVEL_TO_LABEL[level]

    def _refresh_paired(self, receiver_key):
        """Paired devices = Ready sub-sessions ∪ the pairing table reported by receiver events.

        Ready sub-sessions give the devices that are "currently connected" (with full information); the event model fills in
        devices that are "paired but currently offline" — relying only on the session list would make these devices impossible to remove/reset.
        """
        if self.paired_tree is None:
            return
        view, labels = paired_entries(receiver_key, self.devices, self.paired)
        self.paired_view = view
        self._sync_tree(self.paired_tree, labels)

    def _refresh_scan(self, receiver_key):
        desired = {}
        for child_key, info in sorted(self.scanned.items()):
            if info["receiver_key"] != receiver_key:
                continue
            desired[child_key] = f"{info['mac']}  {info['device_name']}"
        self._sync_tree(self.scan_tree, desired)

    @staticmethod
    def _sync_tree(tree, desired: dict):
        """Incrementally update the child items while preserving the user's selection (a full delete+insert of the table clears the selection and makes items unclickable)."""
        existing = set(tree.get_children())
        for iid in existing - desired.keys():
            tree.delete(iid)
        for iid, text in desired.items():
            if tree.exists(iid):
                if tree.item(iid, "text") != text:
                    tree.item(iid, text=text)
            else:
                tree.insert("", "end", iid=iid, text=text)

    # ---------------- Refresh scheduling ----------------
    def _remember_authentication(self, key, raw):
        value = int.from_bytes(raw[:8], "little", signed=True) if len(raw) >= 8 else -1
        if value == 1:
            self._authenticated.add(key)
        else:
            self._authenticated.discard(key)

    def _maybe_query_unsynced_file_count(self, devices):
        if not self.handle or self.dm is None:
            return
        for key, snapshot in devices.items():
            if (key in self._authenticated
                    and key not in self._unsynced_queried
                    and should_query_unsynced_file_count(snapshot)):
                self._request_unsynced_file_count(key)

    def _request_unsynced_file_count(self, key, force=False):
        if not self.handle or self.dm is None:
            return False
        snapshot = self.devices.get(key) or {}
        if not should_query_unsynced_file_count(snapshot):
            if force:
                self._set_status("当前设备不支持未同步文件数查询", error=True)
            return False
        if key not in self._authenticated:
            if force:
                self._set_status("设备尚未完成鉴权，请稍后再试", error=True)
            return False
        if not force and key in self._unsynced_queried:
            return False
        try:
            rc = self.dm.get_unsynced_file_count(self.handle, key)
        except Exception as exc:  # noqa: BLE001
            self._queue_lib_log("unsynced_err", f"get_unsynced_file_count {exc}")
            if force:
                self._set_status(f"查询未同步文件数失败：{exc}", error=True)
            return False
        if rc != 0:
            detail = self.dm.last_error()
            self._queue_lib_log(
                "unsynced_err", f"get_unsynced_file_count rc={rc}: {detail}")
            if force:
                self._set_status(
                    f"查询未同步文件数失败 rc={rc}: {detail}", error=True)
            return False
        self._unsynced_queried.add(key)
        if force:
            self._set_status("已请求查询未同步文件数，等待设备回读…")
        return True

    def _query_unsynced_file_count(self, key):
        self._request_unsynced_file_count(key, force=True)

    def _refresh_all(self):
        """Refresh the list and request a refresh of each device's information one by one."""
        self._read_devices()
        keys = [k for k, snap in self.devices.items() if snap.get("device_type") != "dongle"]
        for key in keys:
            self._clear_edits(key)
        count = self._request_refresh(keys)
        self._set_status(f"已刷新列表，并向 {count} 个设备请求刷新信息")

    def _clear_edits(self, key):
        """On explicit refresh, discard local pending/optimistic values and trust the device read-back."""
        self._pending.pop(key, None)
        self._optimistic_attrs.pop(key, None)
        self._optimistic_theme.pop(key, None)

    def _refresh_selected(self, key):
        snap = self.devices.get(key) or {}
        if snap.get("device_type") == "dongle":
            self._set_status("接收器无设备协议 refresh，信息由接收器三查获取")
            return
        self._clear_edits(key)
        self._request_refresh([key])
        self._set_status("已请求刷新该设备信息，等待设备回读…")

    def _request_refresh(self, keys) -> int:
        if not self.handle:
            return 0
        count = 0
        for key in keys:
            try:
                self.dm.refresh(self.handle, key)
                count += 1
            except Exception as exc:  # noqa: BLE001
                self._set_status(f"请求刷新失败({key})：{exc}", error=True)
        self._read_devices()
        self._start_watch()
        return count

    def _start_watch(self):
        self._watch_deadline = time.monotonic() + REFRESH_WATCH_SECONDS
        if self._watch_job is None:
            self._watch_job = self.after(REFRESH_POLL_INTERVAL_MS, self._watch_tick)

    def _watch_tick(self):
        self._read_devices()
        if time.monotonic() < self._watch_deadline:
            self._watch_job = self.after(REFRESH_POLL_INTERVAL_MS, self._watch_tick)
        else:
            self._watch_job = None
            if self._optimistic_theme or self._optimistic_attrs:
                # Polling window has ended; trust the device read-back.
                self._optimistic_theme.clear()
                self._optimistic_attrs.clear()
                self._read_devices()

    def _cancel_watch(self):
        if self._watch_job is not None:
            try:
                self.after_cancel(self._watch_job)
            except tk.TclError:
                pass
            self._watch_job = None
        self._watch_deadline = 0.0

    def _clear_confirmed_optimistic(self):
        """Once the device read-back matches the local optimistic value, remove the optimistic override."""
        for key, theme in list(self._optimistic_theme.items()):
            snap = self.devices.get(key)
            if snap is None:
                del self._optimistic_theme[key]
                continue
            actual = snap.get("theme")
            if not isinstance(actual, dict):
                continue
            if (actual.get("light_effect") == theme.get("light_effect")
                    and theme_primary_color(actual) == theme.get("rgb")
                    and theme_brightness_level(actual) == theme_brightness_level(theme)):
                del self._optimistic_theme[key]
        for key, attrs in list(self._optimistic_attrs.items()):
            snap = self.devices.get(key)
            if snap is None:
                del self._optimistic_attrs[key]
                continue
            for field in list(attrs):
                if snap.get(field) == attrs[field]:
                    del attrs[field]
            if not attrs:
                del self._optimistic_attrs[key]

    # ---------------- Operations ----------------
    def _pick_color(self, which: int):
        target = self.color1 if which == 1 else self.color2
        hex_color = "#{:02x}{:02x}{:02x}".format(*[int(v) for v in target[:3]])
        _, picked = colorchooser.askcolor(color=hex_color)
        if not picked:
            return
        color = [int(picked[i:i + 2], 16) for i in (1, 3, 5)]
        if which == 1:
            self.color1 = color
            self._mark_pending("color1")
        else:
            self.color2 = color
            self._mark_pending("color2")
        self._paint_color_buttons()

    def _apply_dpi(self, key):
        try:
            value = int(self.dpi_var.get())
        except ValueError:
            self._set_status("DPI 取值无效，请从下拉框选择", error=True)
            return
        self._apply(lambda: self.dm.set_dpi(self.handle, key, value), "设置 DPI",
                    refresh_key=key, on_success=lambda: self._commit_attr(key, "dpi", value))

    def _apply_rate(self, key):
        try:
            value = int(self.rate_var.get())
        except ValueError:
            self._set_status("回报率取值无效，请从下拉框选择", error=True)
            return
        self._apply(lambda: self.dm.set_polling_rate(self.handle, key, value), "设置回报率",
                    refresh_key=key,
                    on_success=lambda: self._commit_attr(key, "polling_rate", value))

    def _apply_light(self, key):
        effect = self.effect_var.get()
        led_type = LIGHT_EFFECTS.get(effect, 1)
        level = LED_BRIGHTNESS_LEVELS.get(self.brightness_var.get(), DEFAULT_LED_BRIGHTNESS)
        colors = [self.color1, self.color2] if led_type == 3 else [self.color1]
        _led_type, duration, rgb = build_led_payload(led_type, level, colors)

        def action():
            return self.dm.set_led_rgb(self.handle, key, _led_type, duration, rgb)

        def optimistic():
            snap = self.devices.get(key)
            if snap is None:
                return
            self._optimistic_theme[key] = {
                "light_effect": _led_type,
                "rgb": list(colors[0]) if led_type != 0 else [],
                "brightness": LED_BRIGHTNESS_LEVEL_TO_RGB.get(level, 255),
            }
            self._pending.get(key, set()).difference_update(
                ("light_effect", "light_brightness", "color1", "color2"))
            self._sync_detail_values()

        self._apply(action, f"应用灯光({effect})", refresh_key=key, on_success=optimistic)

    def _remove_selected_paired(self, receiver_key):
        selection = self.paired_tree.selection()
        if not selection:
            self._set_status("请先在「已配对设备」中选择一个设备", error=True)
            return
        iid = selection[0]
        entry = self.paired_view.get(iid)
        if entry is None:
            self._set_status("该条目已过期，请刷新列表后重试", error=True)
            return
        label = f"{entry['name']} ({entry['mac']})" if entry["mac"] else str(entry["name"])
        if not messagebox.askyesno("移除配对", f"确认移除已配对设备？\n{label}"):
            return
        mac = entry["mac"]
        # Connected sub-devices use session disconnect: the mac is derived by the SDK from the session record,
        # avoiding a mac mismatch between the list snapshot and the receiver pairing table; offline devices can only be removed by mac.
        if entry["key"] is not None:
            action = lambda: self.dm.disconnect(self.handle, entry["key"])
        else:
            try:
                mac_bytes = mac_str_to_bytes(mac)
            except ValueError:
                self._set_status(f"设备 MAC 无效：{mac!r}", error=True)
                return
            action = lambda: self.dm.remove_dongle_device(
                self.handle, receiver_key, mac_bytes)

        def on_success():
            self.paired.get(receiver_key, {}).pop(mac, None)
            self._mark_remove_pending(receiver_key, mac)
            self._refresh_paired(receiver_key)

        self._apply(action, f"移除已配对设备 {mac}", on_success=on_success)

    def _reset_pairing(self, receiver_key):
        if not messagebox.askyesno("重置配对信息",
                                   "确认清空该接收器的全部配对信息？\n"
                                   "（含当前离线、未在列表中显示的已配对设备）"):
            return

        def on_success():
            self.paired.pop(receiver_key, None)
            for key in [k for k in self._pending_removals if k[0] == receiver_key]:
                self._pending_removals.pop(key, None)
            self._refresh_paired(receiver_key)

        # Receiver reset is a whole-unit command (RESET_DEVICE): it does not depend on individual macs, and works for offline devices as well.
        self._apply(lambda: self.dm.reset_dongle_device(self.handle, receiver_key),
                    "重置配对信息", on_success=on_success)

    def _start_scan(self, receiver_key):
        self.scanned = {k: v for k, v in self.scanned.items() if v["receiver_key"] != receiver_key}
        self._refresh_scan(receiver_key)
        ret = self.dm.scan_dongle_device(self.handle, receiver_key, DONGLE_SCAN_MS, DONGLE_SCAN_RSSI)
        self._set_status(f"扫描指令已下发 ret={ret}，等待被发现设备…" if ret == 0
                         else f"扫描失败 ret={ret}: {self.dm.last_error()}", error=ret != 0)

    def _pair_selected(self, receiver_key):
        selection = self.scan_tree.selection()
        if not selection:
            self._set_status("请先在扫描结果中选择一个设备", error=True)
            return
        info = self.scanned.get(selection[0])
        if not info:
            return
        self._apply(lambda: self.dm.connect_dongle_device(
            self.handle, receiver_key, mac_str_to_bytes(info["mac"])),
            f"配对新设备 {info['mac']}")

    def _apply(self, action, label, refresh_key=None, on_success=None):
        try:
            ret = action()
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"{label} 失败：{exc}", error=True)
            return
        if isinstance(ret, int) and ret != 0:
            self._set_status(f"{label} 失败 ret={ret}: {self.dm.last_error()}", error=True)
            return
        self._set_status(f"{label} 已下发")
        if on_success is not None:
            try:
                on_success()
            except Exception as exc:  # noqa: BLE001
                print(f"[demo] on_success 失败: {exc}", file=sys.stderr)
        if refresh_key:
            self._request_refresh([refresh_key])
        else:
            self._read_devices()
            # Receiver operations such as pairing/removal are asynchronous; poll and wait for events to update the list.
            self._start_watch()

    def _set_status(self, message, error=False):
        self.status_var.set(message)
        self.status_label.configure(foreground="#c0392b" if error else "#2c3e50")


def main(argv=None):
    parser = argparse.ArgumentParser(description="MSpeech SDK 交互式 UI Demo")
    parser.add_argument("--sdk-dir", default=None, help="mspeech_sdk 产物目录（默认自动查找）")
    args = parser.parse_args(argv)
    app = App(sdk_dir=args.sdk_dir)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
