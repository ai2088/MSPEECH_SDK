# -*- encoding: utf-8 -*-
"""UI display constants and selectable values (aligned with assistant5's device categories and attribute semantics)."""
import base64
import ntpath
import posixpath
import sys


def console_marks(pass_mark="✓", fail_mark="✗"):
    """Fall back to ASCII markers when the console cannot encode ✓/✗ (e.g. Windows GBK)."""
    encoding = sys.stdout.encoding or "utf-8"
    try:
        pass_mark.encode(encoding)
        fail_mark.encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return "PASS", "FAIL"
    return pass_mark, fail_mark

# Device type labels (the snapshot's device_type field).
TYPE_LABELS = {
    "dongle": "接收器",
    "mouse": "鼠标",
    "keyboard": "键盘",
    "mic": "麦克风",
    "other": "其他",
}

# Connection type labels (the snapshot's conn_type field).
CONN_LABELS = {
    -1: "蓝牙",
    0: "未知",
    1: "接收器(单联)",
    2: "接收器(多联)",
    3: "有线",
}

# Attribute name → Chinese label. `light_brightness` is a derived field (converted from the theme's rgb level).
FIELD_LABELS = {
    "mac": "MAC 地址",
    "version": "固件版本",
    "product_no": "产品型号(PNO)",
    "battery": "电量",
    "dpi": "DPI",
    "polling_rate": "回报率",
    "light": "灯光",
    "light_brightness": "灯光亮度",
    "led_intensity": "电源指示灯",
    "work_mode": "工作模式",
    "flip_page": "翻页模式",
    "laser_mode": "激光模式",
    "touchpad_sensitivity": "触控板灵敏度",
    "unsynced_file_count": "未同步文件数",
    "low_battery": "低电量",
}

RECEIVER_FIELD_LABELS = {
    "dongle_product_no": "接收器型号(PNO)",
    "dongle_version": "接收器固件版本",
    "dongle_mac": "接收器 MAC",
    "receiver_addr": "接收器地址",
}

DPI_OPTIONS = [400, 800, 1200, 1600, 2000, 2400, 3200, 4800, 6400]
POLLING_RATE_OPTIONS = [125, 250, 500, 1000]

# Light effect type (`set_led_rgb`'s `led_type`): 0 power-save/off, 1 single color, 3 breathing.
LIGHT_EFFECTS = {"关闭": 0, "单色": 1, "呼吸": 3}
LIGHT_EFFECT_LABELS = {0: "关闭", 1: "单色", 3: "呼吸"}
# Breathing two-color alternation: firmware accepts at most 2 colors at a time, interval 3000ms (aligned with Assistant5).
DEFAULT_LIGHT_DURATION = 3000
BREATH_MODE_DEFAULT_COLORS = [[0, 255, 255], [255, 0, 0]]

# Side key (`set_custom_key`). custom_type: 2 standard key / 4 offline recording.
SIDE_KEY_INDEXES = {"侧键1": 1, "侧键2": 2, "侧键3": 3}
SIDE_KEY_FUNCS = {"标准按键": 2, "离线录音": 4}

# Light brightness: Assistant5 semantics are "scale RGB by level" rather than a separate command—
# 0 low (×1/3) / 1 medium (×2/3) / 2 high (×1). On device read-back, the level is inferred from whether the rgb contains
# 85/170/255 (see mspeech-device-manager core.rs theme_json).
LED_BRIGHTNESS_LEVELS = {"低": 0, "中": 1, "高": 2}
LED_BRIGHTNESS_FACTORS = {0: 1 / 3, 1: 2 / 3, 2: 1.0}
LED_BRIGHTNESS_RGB_TO_LEVEL = {85: 0, 170: 1, 255: 2}
LED_BRIGHTNESS_LEVEL_TO_LABEL = {0: "低", 1: "中", 2: "高"}
LED_BRIGHTNESS_LEVEL_TO_RGB = {0: 85, 1: 170, 2: 255}
DEFAULT_LED_BRIGHTNESS = 2

# Receiver multi-pairing operations.
DONGLE_SCAN_MS = 30000
DONGLE_SCAN_RSSI = 80
# Paired device status (the state field of the um CONNECTED event).
PAIRED_STATE_LABELS = {0: "已配对", 1: "已连接", 2: "连接失败"}
# Cool-down period after an explicit removal: duplicate reports from the receiver for that mac are ignored during this period (consistent with the SDK side).
REMOVE_PENDING_TTL_SECONDS = 15.0

# Panel for events actively reported by the device.
EVENT_LOG_MAX_ROWS = 500

# Polling window for the device info refresh: refresh_device_info is an asynchronous multi-step command,
# reading the snapshot immediately returns stale cache, so re-read by polling within a small window (stops naturally if the event arrives earlier).
REFRESH_WATCH_SECONDS = 8.0
REFRESH_POLL_INTERVAL_MS = 250

# Main-thread event pump interval (PCM is written directly from the callback thread; this value only affects rendering/device events).
UI_DRAIN_INTERVAL_MS = 30

# Device manager event codes (mspeech_device_manager.h).
EVENT_USB_HOTPLUG = 995
EVENT_DEVICE_SINGLE = 996
EVENT_DEVICE_MULTI = 997
EVENT_DEVICE_INFO = 1000
EVENT_DEVICE_HOTPLUG = 1001
EVENT_PCM_DATA = 1002
EVENT_BLE_REMOVED = 1007
EVENT_BLE_CONNECTED = 1008

# framework event/action/info codes (mspeech_framework.h).
EVENT_BLE_CONNECTED_FW = 0x03
EVENT_BLE_DISCONNECTED_FW = 0x04
EVENT_KEY_DOWN = 0x06
EVENT_KEY_UP = 0x07
EVENT_LASER = 0x08
ACTION_BATTERY = 0x11
ACTION_HANDSHAKE = 0x14
ACTION_START_RECORD = 0x15
ACTION_STOP_RECORD = 0x16
ACTION_AUTHENTICATION = 0x17
# Device FTP hotspot status (quick transfer: value=1 means the device hotspot is ready; UIdemo forwards it to running tasks).
ACTION_SET_FTP_TRANSFER = 0x9C
ACTION_GET_UNSYNCED_FILE_COUNT = 0x9D

# usb_manager event codes (mspeech_constants.py).
EVENT_USB_MANAGER_SCAN = 0x41
EVENT_USB_MANAGER_CONNECTED = 0x42
EVENT_DISCONNECT = 0x43
EVENT_USB_MANAGER_PRODUCT_NO = 0x47

# Event code → display name (the code space is shared by framework event/action/info codes + device_manager extension codes
# + usb_manager event codes; colliding numeric values are shown side by side for easier troubleshooting).
EVENT_LABELS = {
    0x01: "设备到达/左键",
    0x02: "设备事件",
    0x03: "BLE 已连接",
    0x04: "BLE 已断连",
    0x05: "自检结束",
    0x06: "按键按下",
    0x07: "按键抬起",
    0x08: "激光事件",
    0x09: "Agent 按键事件",
    0x11: "电量/充电上报",
    0x12: "DPI 上报",
    0x13: "DPI 设置回执",
    0x14: "握手成功",
    0x15: "开始录音",
    0x16: "停止录音",
    0x17: "鉴权结果",
    0x18: "灯光设置回执",
    0x19: "振动设置回执",
    0x1A: "侧键设置回执",
    0x1C: "OTA 开始",
    0x1D: "OTA 进度",
    0x1E: "OTA 结束",
    0x1F: "回报率设置回执",
    0x40: "回报率上报/转发数据",
    0x41: "扫描到可配对设备",
    0x42: "接收器连接状态/背光回执",
    0x43: "设备断开/移除（或激光回执）",
    0x44: "接收器 OTA 开始",
    0x45: "接收器 OTA 进度",
    0x46: "接收器 OTA 结束",
    0x47: "接收器型号上报/音量回执",
    0x48: "接收器数据帧",
    0x9C: "设备 FTP 热点状态",
    0x9D: "未同步文件数",
    995: "接收器热插拔",
    996: "单联子设备上线",
    997: "多联子设备上线",
    1000: "设备就绪/信息刷新",
    1001: "子设备热插拔",
    1002: "录音 PCM 数据",
    1007: "BLE 设备移除",
    1008: "BLE 已连接",
}

# Event codes whose payload is an 8-byte little-endian i64 (others are handled as JSON/bytes).
EVENT_INT64_CODES = {
    0x01, 0x02, 0x05, 0x06, 0x07, 0x08, 0x09,
    0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x18, 0x19, 0x1A,
    0x1C, 0x1D, 0x1E, 0x1F, 0x40, 0x9C, 0x9D,
    996, 997, 1000,
}

# Event codes whose payload is JSON.
EVENT_JSON_CODES = {0x41, 0x42, 0x43}

# ==================== Voice flow ====================
VOICE_KEY_DICTATION = 1        # Button 1: voice dictation
VOICE_KEY_TRANSLATE = 2        # Button 2: voice translation
# Recognition language table (voice page dropdown; index matches the Assistant5 cloud language numbers):
# engine=iat uses the language/accent config, engine=aiui uses scene (see voice_engine_config).
VOICE_LANGUAGES = [
    {"index": 0,  "name": "普通话",     "engine": "iat",  "language": "zh_cn", "accent": "mandarin",   "scene": ""},
    {"index": 1,  "name": "英语",       "engine": "iat",  "language": "en_us", "accent": "mandarin",   "scene": ""},
    {"index": 2,  "name": "粤语",       "engine": "iat",  "language": "zh_cn", "accent": "cantonese",  "scene": ""},
    {"index": 3,  "name": "四川话",     "engine": "iat",  "language": "zh_cn", "accent": "lmz",        "scene": ""},
    {"index": 4,  "name": "东北话",     "engine": "iat",  "language": "zh_cn", "accent": "dongbeiese", "scene": ""},
    {"index": 20, "name": "江西话",     "engine": "aiui", "language": "",      "accent": "",           "scene": "nanchang"},
    {"index": 21, "name": "山西话",     "engine": "aiui", "language": "",      "accent": "",           "scene": "taiyuan"},
    {"index": 22, "name": "客家话",     "engine": "aiui", "language": "",      "accent": "",           "scene": "kejia"},
    {"index": 23, "name": "苏州话",     "engine": "aiui", "language": "",      "accent": "",           "scene": "suzhou"},
    {"index": 25, "name": "国语(台湾)", "engine": "aiui", "language": "",      "accent": "",           "scene": "taiwan"},
    {"index": 92, "name": "维吾尔语",   "engine": "aiui", "language": "",      "accent": "",           "scene": "weiyu"},
]


def voice_language(index):
    """Return the language table entry by index; returns None if not found."""
    for entry in VOICE_LANGUAGES:
        if entry["index"] == index:
            return entry
    return None


def voice_engine_config(entry):
    """Return (kind, config): iat → {"language","accent"}; aiui → {"scene"}."""
    if entry["engine"] == "aiui":
        return "aiui", {"scene": entry["scene"]}
    return "iat", {"language": entry["language"], "accent": entry["accent"]}


# Grace period during which a late final from that session is still accepted after finished (covers the arrival-order race between the two UI queues).
LATE_FINAL_GRACE_SECS = 1.0
VOICE_TRANSLATE_FROM = "auto"  # Translation source language (auto-detect)
VOICE_TRANSLATE_TO = "en"      # Translation target language
VOICE_LOG_MAX_LINES = 500      # Max number of lines in the library log (oldest are trimmed when exceeded)
VOICE_LOG_LINE_LIMIT = 500     # Max characters per log entry (truncated when exceeded)
VOICE_SEEK_READY_SECONDS = 30  # Self-test: max wait for the device to become ready
VOICE_SELFTEST_RECORD_SECONDS = 15  # Self-test: recording duration
# voice event types (matches the mspeech-voice C ABI enum)
VOICE_EVENT_LOG = 0
VOICE_EVENT_RESULT = 1
VOICE_EVENT_ERROR = 2
VOICE_EVENT_PROGRESS = 3
VOICE_EVENT_COMPLETE = 4

# ==================== Speech Synthesis (TTS) ====================
# tts event types (matches the mspeech-tts C ABI enum)
TTS_EVENT_LOG = 0
TTS_EVENT_ERROR = 1
TTS_EVENT_PLAYBACK_STATE = 2
TTS_EVENT_SEGMENT_PROGRESS = 3
TTS_EVENT_COMPLETE = 4

# TTS page state machine (button availability mapping: see app.tts_button_states).
TTS_STATE_IDLE = "idle"                  # Idle (can preview/synthesize/play)
TTS_STATE_LOADING = "loading"            # Loading the voice list
TTS_STATE_SYNTHESIZING = "synthesizing"  # Synthesizing only (writing to disk)
TTS_STATE_PLAYING = "playing"            # Playing/previewing
TTS_STATE_PAUSED = "paused"              # Playback paused
TTS_STATE_STOPPING = "stopping"          # Stopping, awaiting convergence

# Status line text includes an operation hint (explains why the control buttons are greyed out).
TTS_STATE_LABELS = {
    TTS_STATE_IDLE: "空闲（可试听/播放/合成落盘）",
    TTS_STATE_LOADING: "加载发音人…（请稍候）",
    TTS_STATE_SYNTHESIZING: "合成中（可停止）",
    TTS_STATE_PLAYING: "播放中（可暂停/停止）",
    TTS_STATE_PAUSED: "已暂停（可继续/停止）",
    TTS_STATE_STOPPING: "停止中（请稍候）",
}

# Voice gender display (cloud/built-in values: female/male/child).
TTS_GENDER_LABELS = {"female": "女声", "male": "男声", "child": "童声"}
TTS_FILTER_ALL = "全部"

# Synthesis page default text and log limit.
TTS_DEFAULT_TEXT = "你好，这是 MSpeech 语音合成演示。"
TTS_LOG_MAX_LINES = 500

# Synthesis parameters (0-100, default 50): the request's speed/volume/pitch fields.
TTS_PARAM_DEFAULTS = {"speed": 50, "volume": 50, "pitch": 50}
TTS_PARAM_LABELS = {"speed": "语速", "volume": "音量", "pitch": "音调"}
# Synthesis output: timestamp naming same as the voice page PCM dump, keep the most recent 20 `tts_<digits...>.wav`;
# The leading `[0-9]` character constraint excludes `tts_selftest_*.wav` (the self-test script prunes its own files, so the Demo does not delete them by mistake).
TTS_DUMP_GLOB = "tts_[0-9]*.wav"
TTS_DUMP_MAX_BYTES = 50 * 1024 * 1024

# ==================== Meetings (RTASR real-time transcription) ====================
# All tuples are (label, value): label is shown in the dropdown, value is submitted to the cloud/reused.
MEETING_LANGUAGES = (("中文", "cn"), ("英语", "en"))
MEETING_ROLE_TYPES = (("通用", 1), ("客服", 2))
# Audio source (label, value): device microphone goes through dm.start_record (existing path);
# System sound/mix goes through mspeech-capture (CaptureLib audio callback writes directly to rtasr).
MEETING_AUDIO_SOURCES = (("设备麦克风", "mic"), ("系统声音", "loopback"), ("混音", "mix"))
# The glob leading character [0-9] excludes meeting_selftest_*.txt (self-test evidence is not pruned by the Demo, aligned with TTS_DUMP_GLOB).
MEETING_EXPORT_GLOB = "meeting_[0-9]*.txt"
MEETING_EXPORT_KEEP = 20


def meeting_time_text(ms):
    """Milliseconds → mm:ss (minutes are not capped; negative values treated as 0)."""
    total = max(0, int(ms)) // 1000
    minutes, seconds = divmod(total, 60)
    return f"{minutes:02d}:{seconds:02d}"


def meeting_speaker_text(spk):
    """spk value → display name; None/empty string → generic "Speaker" (0 is valid and is not collapsed to empty)."""
    value = str("" if spk is None else spk).strip()
    return f"说话人{value}" if value else "说话人"


def meeting_export_line(ms, spk, text):
    """Milliseconds + raw spk → export line (formatted uniformly via meeting_export_line_text)."""
    return meeting_export_line_text(meeting_time_text(ms), meeting_speaker_text(spk), text)


def meeting_export_line_text(time_text, speaker_text, text):
    """Rendered time/speaker → single-line text (the single source of formatting for both list rows and export rows)."""
    return f"[{time_text}] {speaker_text}：{text}"


# ==================== OCR (general/translation/table/document) ====================
# Mode value → request construction and result rendering dispatch (see the ocr_* pure functions in app.py).
OCR_MODE_GENERAL = "general"
OCR_MODE_TRANSLATE = "translate"
OCR_MODE_TABLE = "table"
OCR_MODE_DOCUMENT = "document"
OCR_MODES = (
    ("通用", OCR_MODE_GENERAL),
    ("翻译", OCR_MODE_TRANSLATE),
    ("表格", OCR_MODE_TABLE),
    ("文档", OCR_MODE_DOCUMENT),
)

# Translation target language (t_to of chat_ocr); enabled only in translation mode, defaults to Chinese cn.
OCR_TRANSLATE_TARGETS = (
    ("中文", "cn"), ("英语", "en"), ("日语", "ja"), ("韩语", "ko"),
)

# Image selection filter (shared by filedialog filetypes and suffix validation; aligned with the library-side magic-number detection range).
OCR_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".webp")
OCR_IMAGE_FILETYPES = (
    ("图片", "*.png *.jpg *.jpeg *.gif *.bmp *.tiff *.webp"),
    ("所有文件", "*.*"),
)

# OCR page state machine (button availability mapping: see app.ocr_button_states).
OCR_STATE_IDLE = "idle"
OCR_STATE_RUNNING = "running"
OCR_STATE_CANCELLING = "cancelling"
OCR_STATE_LABELS = {
    OCR_STATE_IDLE: "空闲",
    OCR_STATE_RUNNING: "识别中",
    OCR_STATE_CANCELLING: "取消中（请稍候）",
}

# OCR document event types (matches the mspeech-ocr C ABI enum)
OCR_EVENT_LOG = 0
OCR_EVENT_PAGE = 1
OCR_EVENT_COMPLETE = 2
OCR_EVENT_ERROR = 3

# Error code → display category (aligned with include/mspeech_ocr.h; reused by the self-test script).
OCR_ERROR_LABELS = {
    -12: "超时",
    -13: "参数/编码非法",
    -20: "句柄非法",
    -21: "尚未运行",
    -25: "缓冲不足",
    -28: "忙",
    -29: "鉴权拒绝",
    -30: "云端失败",
    -31: "设备鉴权上下文缺失",
    -99: "未知错误",
}


def ocr_error_label(code):
    """Error code → category text; unknown codes are output as-is."""
    return OCR_ERROR_LABELS.get(code, f"rc={code}")


OCR_LOG_MAX_LINES = 500

# Table Excel export: keep the most recent 20 `ocr_table_<date>_<time>_<ms>.xlsx` files;
# The glob leading character [0-9] excludes self-test evidence (the self-test writes ocr_selftest_<ts>.xlsx/.txt).
OCR_TABLE_EXPORT_GLOB = "ocr_table_[0-9]*.xlsx"
OCR_TABLE_EXPORT_KEEP = 20


def ocr_excel_bytes(text) -> bytes:
    """excel_base64 → bytes; strips the optional `data:...;base64,` prefix, raises ValueError on invalid base64."""
    payload = str(text or "").strip()
    if payload.startswith("data:"):
        marker = payload.find("base64,")
        if marker != -1:
            payload = payload[marker + len("base64,"):]
    return base64.b64decode(payload, validate=True)


# ==================== Clipboard (mspeech-clipboard) ====================
# Delivery test dropdown (label, value): mode / post_action aligned with the mspeech_clipboard.h schema.
CLIPBOARD_MODES = (("剪贴板", "clipboard"), ("Unicode 直输", "unicode"))
CLIPBOARD_POST_ACTIONS = (("无", "none"), ("回车", "enter"), ("Ctrl+Enter", "ctrl_enter"))
CLIPBOARD_PNG_FILETYPES = (("PNG 图片", "*.png"), ("所有文件", "*.*"))
CLIPBOARD_DELIVER_SECONDS = 3  # Delivery countdown seconds (gives the user time to switch to the foreground application)

# ==================== Selection (mspeech-selection) ====================
SELECTION_EVENT_LOG_MAX_LINES = 200  # Max number of event list rows (oldest trimmed when exceeded)
SELECTION_EVENT_TEXT_LIMIT = 80      # First N characters of text in the event row preview
SELECTION_TRANSLATE_TO = "cn"        # One-click translation target language (source language auto=detect)
SELECTION_PERMISSION_HINT = (
    "系统设置 → 隐私与安全性 → 辅助功能 / 输入监控；输入监控授权后需重启本应用")

# ==================== Quick Transfer (mspeech-transfer) ====================
# Mode values (config_json mode field): wifi uses the device FTP hotspot, wired copies the MD-REC directory directly.
TRANSFER_MODE_WIFI = "wifi"
TRANSFER_MODE_WIRED = "wired"
TRANSFER_MODES = (("WiFi 热点", TRANSFER_MODE_WIFI), ("有线拷贝", TRANSFER_MODE_WIRED))

# Page state machine (see transfer_button_states for the button availability mapping).
TRANSFER_STATE_IDLE = "idle"
TRANSFER_STATE_RUNNING = "running"
TRANSFER_STATE_CANCELLING = "cancelling"

# Channel default download directory: `<home>/<app_dir_name>/OfflineRecordFiles`
# (consistent with the default computation in mspeech-core channel.rs / transfer config.rs).
TRANSFER_DEFAULT_APP_DIR = ".Assistant5"
TRANSFER_DOWNLOAD_SUBDIR = "OfflineRecordFiles"

# state event status → status label (statuses not listed are shown as-is).
TRANSFER_STATUS_LABELS = {
    "ftp_enabling": "正在开启设备热点…",
    "connecting_wifi": "正在连接设备热点…",
    "connected_wifi": "设备网络已就绪",
    "connecting_ftp": "正在连接设备 FTP…",
    "syncing": "正在同步录音文件…",
    "completed": "同步完成",
    "cancelled": "已取消",
    "error": "传输失败",
    "done": "传输结束",
}

# -33 permission/hotspot failure guidance (per header: this library has no audio interface and does not trigger extra system authorization;
# the primary path for associating with a hotspot is networksetup/osascript; CoreWLAN is best-effort only and gated by Location Services).
TRANSFER_PERMISSION_HINT = (
    "请检查：① WiFi 是否已关闭（关联设备热点需 osascript 管理员弹窗授权）；"
    "② 设备热点是否已开启；③ 如走 CoreWLAN 可选授予定位服务"
    "（networksetup 主路径不需要）；④ 排查本机所在网络（设备网段 192.168.0.x 冲突）")

TRANSFER_LOG_MAX_LINES = 200  # Max number of file result list rows (oldest trimmed when exceeded)


def transfer_channel_app_dir(channels_file, channel):
    """channels.json contents + channel id → app_dir_name.

    Channel missing or field not configured → fall back to the `default_channel` directory name, then fall back to `.Assistant5`
    (consistent with the resolution fallback in mspeech-core `channel.rs`).
    """
    channels = (channels_file or {}).get("channels") or {}
    entry = channels.get(channel) if channel else None
    if not isinstance(entry, dict) or not str(entry.get("app_dir_name") or "").strip():
        fallback = str((channels_file or {}).get("default_channel") or "").strip()
        entry = channels.get(fallback) if fallback else None
    app_dir = entry.get("app_dir_name") if isinstance(entry, dict) else None
    return str(app_dir).strip() if str(app_dir or "").strip() else TRANSFER_DEFAULT_APP_DIR


def transfer_home_root(env, is_windows=False):
    """Environment variable mapping → home root: Windows uses `%APPDATA%`, others use `$HOME`; missing/whitespace-only → None."""
    value = str((env or {}).get("APPDATA" if is_windows else "HOME") or "").strip()
    return value or None


def transfer_default_dir(channel_app_dir, home, is_windows=False):
    """Channel default download directory: `<home>/<channel_app_dir>/OfflineRecordFiles` (home is injected for easier testing).

    On Windows the path is joined with `ntpath` (the backslash path is only for display/submission; validity is checked by the library-side stat).
    """
    join = ntpath.join if is_windows else posixpath.join
    return join(str(home), str(channel_app_dir), TRANSFER_DOWNLOAD_SUBDIR)


def transfer_status_text(event):
    """Transfer event (dict after json.loads) → status line text.

    state → `message (progress%)` (falls back to the status label when message is missing); error →
    `Transfer failed rc=..` (-33 includes permission guidance); completed/cancelled → summary;
    file/unknown/None → empty string (file rows go through transfer_event_line).
    """
    if not isinstance(event, dict):
        return ""
    kind = event.get("event")
    if kind == "state":
        status = str(event.get("status") or "")
        label = TRANSFER_STATUS_LABELS.get(status, status)
        text = str(event.get("message") or "").strip() or label
        progress = event.get("progress")
        if isinstance(progress, int):
            text = f"{text}（{progress}%）"
        return text
    if kind == "error":
        code = event.get("code")
        detail = str(event.get("detail") or "").strip()
        text = f"传输失败 rc={code}" + (f"：{detail}" if detail else "")
        if code == -33:
            text += f"；{TRANSFER_PERMISSION_HINT}"
        return text
    if kind == "completed":
        text = f"同步完成 {event.get('synced')}/{event.get('total')}"
        failed = event.get("failed") or []
        if failed:
            text += f"，{len(failed)} 个失败"
        return text
    if kind == "cancelled":
        return f"已取消（已同步 {event.get('synced')}/{event.get('total')}）"
    return ""


def transfer_event_line(event):
    """file event → file result row: `[ok|fail] name (index/total)` (failures include the first line of the reason)."""
    if not isinstance(event, dict) or event.get("event") != "file":
        return ""
    line = (f"[{'ok' if event.get('ok') else 'fail'}] {event.get('name')} "
            f"({event.get('index')}/{event.get('total')})")
    error = str(event.get("error") or "").strip()
    if not event.get("ok") and error:
        line += f"：{error.splitlines()[0]}"
    return line


def transfer_button_states(phase):
    """phase (idle/running/cancelling) → widget availability mapping (keys: start/cancel/browse/mode/device)."""
    if phase == TRANSFER_STATE_RUNNING:
        return {"start": "disabled", "cancel": "normal",
                "download_browse": "disabled", "source_browse": "disabled",
                "mode": "disabled", "device": "disabled"}
    if phase == TRANSFER_STATE_CANCELLING:
        return {"start": "disabled", "cancel": "disabled",
                "download_browse": "disabled", "source_browse": "disabled",
                "mode": "disabled", "device": "disabled"}
    return {"start": "normal", "cancel": "disabled",
            "download_browse": "normal", "source_browse": "normal",
            "mode": "readonly", "device": "readonly"}
