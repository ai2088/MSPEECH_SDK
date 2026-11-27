# sdk/ — prebuilt SDK artifacts

Single source of the prebuilt binaries shipped with this repository. Version **1.0.1**.

## Layout

```text
sdk/
├── include/            # C ABI headers (18 files, source of truth)
├── macos_arm64/        # macOS, Apple Silicon (thin arm64)
├── macos_x64/          # macOS, Intel (thin x86_64)
├── windows_x64/        # Windows, x86_64
├── windows_x86/        # Windows, x86 (32-bit)
└── linux_arm64/        # Linux, aarch64 (USB/protocol/Opus only)
```

Each platform directory is a flat, self-contained bundle. The `<os>_<arch>` naming is
what the loaders and `mspeech_device_manager` expect; keep it when re-packaging.

| | macOS | Windows | Linux |
|---|---|---|---|
| library suffix | `libmspeech_*.dylib` | `mspeech_*.dll` | `libmspeech_*.so` |
| device manager | `libmspeech_device_manager.dylib` | `mspeech_device_manager.dll` | `libmspeech_device_manager.so` |
| runtime deps | `libusb-1.0.dylib` | `libusb-1.0.dll` | static (none) |
| desktop libs | native | native | stubs, return `-26` |
| ICO decode | yes | yes | disabled (Opus only) |
| BLE | CoreBluetooth | WinRT | stub |
| offline ASR | not shipped | not shipped (`-Arch x86` forces `-NoAsr`) | not shipped |

## Libraries (16)

Device stack:

| Library | Purpose |
|---|---|
| `mspeech_usb` | USB dongle scan / open / interrupt read-write |
| `mspeech_pcm` | Opus decode (+ ICO decode on macOS/Windows) |
| `mspeech_ble` | BLE scan / connect / notify / write |
| `mspeech_framework` | Protocol framing, crypto, OTA, device command surface |
| `mspeech_usb_manager` | Multi-dongle management (scan/connect/remove/reset, OTA) |
| `mspeech_device_manager` | Unified device SDK: `create → start` scans, connects, handshakes, authenticates, refreshes |

Cloud:

| Library | Purpose |
|---|---|
| `mspeech_voice` | Speech-to-text: `iat`, `aiui`, `rtasr`, `ost` |
| `mspeech_translator` | Language detect, machine translation, AI translation (SSE) |
| `mspeech_tts` | Text-to-speech, speaker list, audition, in-library playback |
| `mspeech_ocr` | OCR: general, translate, table, document |

Desktop:

| Library | Purpose |
|---|---|
| `mspeech_clipboard` | Clipboard text/PNG write, read, backup/restore, deliver |
| `mspeech_selection` | Selection capture + global monitor |
| `mspeech_capture` | System audio capture: mic / loopback / mix, 16 kHz mono |
| `mspeech_transfer` | Device recording transfer: WiFi (FTP) and wired |
| `mspeech_input` | Key injection + raw keyboard monitor |
| `mspeech_screen` | Display/window enumeration and RGBA capture |

`mspeech_device_manager` loads `mspeech_ble`, `mspeech_usb`, `mspeech_pcm` and
`mspeech_usb_manager` at runtime from the same directory (`libloading`). Point
`MSPEECH_SDK_DIR` at the directory that contains the `<os>_<arch>/` folders (scripts may
also pass the platform directory directly — the Python loaders normalize both).

## Headers

`sdk/include/` mirrors the exported C ABI. Every `mspeech_*` symbol is declared there;
`mspeech_errors.h` holds the shared error codes, `mspeech_*_abi_version()` identifies
the ABI of each library.

| Header | Header | Header |
|---|---|---|
| `mspeech_usb.h` | `mspeech_pcm.h` | `mspeech_ble.h` |
| `mspeech_framework.h` | `mspeech_usb_manager.h` | `mspeech_device_manager.h` |
| `mspeech_voice.h` | `mspeech_translator.h` | `mspeech_tts.h` |
| `mspeech_ocr.h` | `mspeech_clipboard.h` | `mspeech_selection.h` |
| `mspeech_capture.h` | `mspeech_transfer.h` | `mspeech_input.h` |
| `mspeech_screen.h` | `mspeech_asr.h`* | `mspeech_errors.h` |

`*` `mspeech_asr.h` documents the optional offline ASR ABI; no ASR binary is shipped in
this repository.

## Loading rules

Python (`src/mspeech_sdk/_loader.py` and `src/sdk_loader.py`):

1. `MSPEECH_SDK_DIR` if set;
2. `<repo>/sdk/<os>_<arch>/` (32-bit Python on Windows resolves to `windows_x86`);
3. current working directory (bindings only).

Windows: add the platform directory to the DLL search path (`os.add_dll_directory`) or
`libusb-1.0.dll` will not resolve for `mspeech_usb.dll`. The bundled loaders do this.

macOS: libraries use `@rpath` install names; load them by absolute path (ctypes does).

## Rebuilding

These binaries are produced by the Rust implementation of the stack and committed
here. Do not patch them by hand; rebuild and replace the whole platform directory so
all sibling libraries stay ABI-compatible.

## Build provenance

Binaries in this repository were rebuilt on 2026-11-27 from source commit `90688cf`:

- `macos_arm64/`, `macos_x64/` — universal build (`build-macos-universal.sh --release`),
  thin arm64 / x86_64 slices.
- `windows_x64/` — `build-windows.ps1 -Release` (`x86_64-pc-windows-msvc`).
- `windows_x86/` — `build-windows.ps1 -Release -Arch x86` (`i686-pc-windows-msvc`,
  libusb `x86-windows`, ICO `bleaudio_32.lib`; offline ASR intentionally excluded).
