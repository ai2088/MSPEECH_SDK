# MSpeech SDK

[简体中文](../README.md) | **English**

Prebuilt MSpeech device & cloud SDK binaries, an official Python (ctypes) binding, and
an interactive tkinter demo (UIDemo). **This repository contains no Rust source code** —
it ships the compiled dynamic libraries plus the Python layer that drives them.

```
sdk/<os>_<arch>/   prebuilt dynamic libraries
sdk/include/       C ABI headers
src/               Python binding (mspeech_sdk) + UIDemo
tests/             hardware-free smoke test, device/cloud self-tests and fixtures
docs/              English docs (README, NOTICE) and the Chinese demo manual
```

Version: **1.0.1**

---

## What is included

| Area | Libraries | What it does |
|---|---|---|
| Device stack | `mspeech_usb`, `mspeech_pcm`, `mspeech_ble`, `mspeech_framework`, `mspeech_usb_manager` | USB dongle scan/open/read/write, Opus + ICO audio decode, BLE transport, protocol framing/crypto/OTA, multi-dongle management |
| Unified device SDK | `mspeech_device_manager` | `create → callback → start`: scans, connects, handshakes, authenticates and refreshes devices. USB and BLE share one device model. |
| Cloud | `mspeech_voice`, `mspeech_translator`, `mspeech_tts`, `mspeech_ocr` | Speech-to-text (iat / aiui / rtasr / ost), text translation, text-to-speech (with in-library playback), OCR (general / translate / table / document) |
| Desktop | `mspeech_clipboard`, `mspeech_selection`, `mspeech_capture`, `mspeech_transfer`, `mspeech_input`, `mspeech_screen` | Clipboard read/write/backup, word selection & global monitor, system audio capture (mic/loopback/mix), device recording transfer, key injection, screen/window capture |

Python binding: `src/mspeech_sdk/` — one module per library, `argtypes` matched to
`sdk/include/*.h`.
Demo: `src/app.py` — device management, dictation & translation, TTS, meeting
transcription, OCR, clipboard, word selection, capture and transfer pages.

## Platform support

| Platform | Directory | Notes |
|---|---|---|
| macOS (Apple Silicon) | `sdk/macos_arm64/` | USB + BLE + Opus + ICO; desktop libraries implemented with native APIs |
| macOS (Intel) | `sdk/macos_x64/` | Same as above (thin x86_64 slices) |
| Windows 10/11 (x64) | `sdk/windows_x64/` | USB + BLE (WinRT) + Opus + ICO; desktop libraries implemented with native APIs |
| Windows 10/11 (x86) | `sdk/windows_x86/` | Same set as x64, 32-bit build (`-Arch x86`) |
| Linux (arm64) | `sdk/linux_arm64/` | USB + protocol + Opus, ICO disabled; BLE is a stub; desktop libraries return `-26` (unsupported) |

Every platform directory is self-contained: the device manager loads its sibling
libraries from the same directory at runtime (`MSPEECH_SDK_DIR`).

## Requirements

- Python **3.12+** with `tkinter` (bundled with the official installers; on Linux install
  `python3-tk`).
- No third-party Python packages are required — the binding uses only the standard library.
- Hardware access may need OS permissions:
  - macOS: Accessibility / Input Monitoring (selection & key injection), Screen Recording
    (loopback/mix capture, OCR from screen), Microphone (capture).
  - Windows: no explicit permission prompts for capture; elevation is blocked by UIPI.

## Quick start

```bash
git clone <this repo> MSPEECH_SDK
cd MSPEECH_SDK

# macOS / Linux
python3 src/app.py

# Windows
python src\app.py
```

The demo locates `sdk/<os>_<arch>/` automatically, exports `MSPEECH_SDK_DIR`, creates
the device manager and starts scanning. Use `--sdk-dir /path/to/sdk` (or the
`MSPEECH_SDK_DIR` environment variable) to point at another copy.

Hardware-free smoke test (does not open a window, does not need a device):

```bash
python3 tests/test_sdk_loader.py

# or with uv (uses the committed lock file)
uv run python tests/test_sdk_loader.py
```

USB-only products (no `libmspeech_ble.*`) still run; the demo disables BLE
automatically and notes it in the status bar.

## Self-tests

`tests/` holds the hardware-free smoke test and the device/cloud self-tests:

| Script | Needs |
|---|---|
| `tests/test_sdk_loader.py` | nothing (no window, no device) |
| `tests/selftest_transfer_flow.py --mode wired` | nothing (uses the bundled opus fixture) |
| `tests/selftest_voice_flow.py`, `selftest_tts_flow.py`, `selftest_meeting_flow.py` | a connected device and cloud access |
| `tests/selftest_ocr_flow.py --image PATH` | cloud access (image input) |
| `tests/selftest_capture_flow.py` | microphone / loopback permissions |

Outputs (WAV/TXT/XLSX logs) are written to `tests/logs/` and are git-ignored.
The detailed manual is `docs/zh-CN/UIDEMO.md` (Chinese).

## Python API

```python
import sys
sys.path.insert(0, "src")

from mspeech_sdk import DeviceManagerLib, DmConfig

def on_event(code, data, data_len, json_text, json_len, user):
    print(code, json_text.decode() if json_text else "")

dm = DeviceManagerLib()        # locates <repo>/sdk/<os>_<arch>/ and sets MSPEECH_SDK_DIR
handle = dm.create(DmConfig(enable_usb=1, enable_ble=1, paired_only=1), on_event)
dm.start(handle)
# ...
dm.stop(handle)
dm.destroy(handle)
```

If you ship the SDK next to an application, set `MSPEECH_SDK_DIR` to the directory that
contains the `<os>_<arch>/` folders (or let the loader do it as shown above).

Module map: `mspeech_usb_manager`, `mspeech_device_manager`, `mspeech_framework`,
`mspeech_voice`, `mspeech_translator`, `mspeech_tts`, `mspeech_ocr`,
`mspeech_clipboard`, `mspeech_selection`, `mspeech_capture`, `mspeech_transfer`,
`mspeech_screen`. Each exposes `<Name>Lib` plus the constants/`argtypes` of its C ABI.

## C / C++ integration

1. Include the headers from `sdk/include/`.
2. Link (or load) the libraries from `sdk/<os>_<arch>/`.
3. Keep all sibling libraries together and point `MSPEECH_SDK_DIR` at that directory —
   `mspeech_device_manager` resolves its five dependencies at runtime.
4. On Windows keep `libusb-1.0.dll` next to the SDK DLLs and add the directory to the
   DLL search path (`os.add_dll_directory` / `SetDllDirectory`), otherwise the device
   manager cannot load `mspeech_usb.dll`.

Exported symbols are prefixed `mspeech_<lib>_` (for example `mspeech_dm_*`,
`mspeech_voice_*`). Every library exposes `abi_version()` and `last_error()`.
See `sdk/include/mspeech_errors.h` for the shared error codes.

## Documents

| Document | Language | Contents |
|---|---|---|
| [`README.md`](README.md) | English | This file — overview, platform matrix, quick start, Python/C integration |
| [`../README.md`](../README.md) | 简体中文 | 中文主说明（默认） |
| [`NOTICE.md`](NOTICE.md) | English | Third-party notices |
| [`../NOTICE.md`](../NOTICE.md) | 简体中文 | 第三方组件声明 |
| [`zh-CN/UIDEMO.md`](zh-CN/UIDEMO.md) | 简体中文 | UIDemo 完整手册（界面、页面、自测脚本、已知边界） |
| [`../sdk/README.md`](../sdk/README.md) | English | Artifact layout, library map, loading rules |

## Notes and limitations

- The `mspeech` channel ships with an **empty BLE name whitelist**: no BLE device is
  reported or auto-connected until the host provides `DmConfig.device_names` (or a
  channel configuration). USB dongles are unaffected.
- Linux builds are USB/protocol/Opus only: BLE is a stub and ICO decoding is disabled.
- The Windows x86 bundle matches x64 (offline ASR is not packaged here for either arch).
  32-bit Python automatically selects `windows_x86` (pointer-width detection).
- Hardware-dependent behavior (real key delivery, WiFi hotspot transfer, BLE pairing)
  must be verified on real devices; the bundled self-tests cover the software paths.
- The compiled libraries contain build-time path strings from their build machines.
  They are inert data (panic/log locations), contain no credentials, and can be ignored.

## Third-party components

See [`NOTICE.md`](NOTICE.md) (Chinese: [`../NOTICE.md`](../NOTICE.md)). In short:
`libusb-1.0` (LGPL-2.1, dynamically linked and shipped next
to the libraries), Opus (BSD-3-Clause, statically linked), and the iFlytek ICO audio
decoder (proprietary, statically linked into `mspeech_pcm` on macOS/Windows).

## License

The Python code and documentation in this repository are released under the MIT
License — see `LICENSE`. The prebuilt binaries are distributed under the terms
described in [`NOTICE.md`](NOTICE.md).
