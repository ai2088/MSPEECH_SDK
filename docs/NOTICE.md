# Third-party notices

[简体中文](../NOTICE.md) | **English**

This repository distributes **prebuilt binaries**. The MIT license in `LICENSE` covers
the Python code and documentation authored here; it does **not** relicense the
third-party components embedded in or shipped next to the binaries. Their terms are
summarized below.

## Shipped as separate dynamic libraries

### libusb 1.0 — LGPL-2.1-or-later

- Files: `sdk/macos_arm64/libusb-1.0.dylib`, `sdk/macos_x64/libusb-1.0.dylib`,
  `sdk/windows_x64/libusb-1.0.dll`
- Project: https://libusb.info/
- The library is dynamically linked and distributed as an unmodified, separate file so
  it can be replaced by the user. Source code is available from the upstream project.

## Statically linked into the binaries

### Opus 1.5.2 — BSD-3-Clause (Xiph.Org Foundation)

- Embedded in `mspeech_pcm` on every platform.
- Project: https://opus-codec.org/
- Copyright (c) 2001-2023 Xiph.Org Foundation and contributors. Redistribution and use
  in source and binary forms, with or without modification, are permitted provided that
  the copyright notice, conditions and disclaimer are retained.

### iFlytek ICO audio decoder — proprietary

- Embedded in `mspeech_pcm` on macOS and Windows (Linux builds exclude it).
- ICO is a proprietary iFlytek ("讯飞") audio codec. It is **not** covered by this
  repository's MIT license. Distributing or using binaries that contain it requires the
  applicable iFlytek license/permission. Users who cannot accept those terms should
  build or obtain a variant without ICO (Opus-only).

### Rust and other open-source crates

- The libraries are compiled from the Rust implementation of the MSpeech stack and
  statically include third-party crates under permissive licenses, predominantly
  MIT OR Apache-2.0 (for example `serde`, `serde_json`, `tokio`, `reqwest`, `rustls`,
  `thiserror`, `cpal`, `windows`, `objc2`, `libloading`), plus BSD-style licenses where
  applicable. Full license texts are available from the respective upstream crates.

## Not distributed / not required

- `libMDSign` (iFlytek signing helper) is **not** included: the cloud signing path is
  implemented inside `mspeech_voice` / `mspeech_translator` / `mspeech_tts` /
  `mspeech_ocr`.
- Offline ASR (`sherpa-onnx`, Apache-2.0) is not shipped; `mspeech_asr.h` is documented
  for reference only.
- System frameworks (CoreBluetooth, CoreAudio, ScreenCaptureKit, WASAPI, UI Automation,
  etc.) are part of the operating system and are linked at runtime, not distributed.

## Trademarks

"MSpeech" and any product names mentioned here are used for identification only. All
trademarks belong to their respective owners.
