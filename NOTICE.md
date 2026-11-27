# 第三方组件声明

**简体中文** | [English](docs/NOTICE.md)

本仓库分发的是**预编译二进制**。`LICENSE` 中的 MIT 许可证仅覆盖本仓库编写的
Python 代码与文档，**不**替代或重新授权二进制内嵌或随包分发的第三方组件；
这些组件的条款摘要如下。

## 以独立动态库形式分发

### libusb 1.0 — LGPL-2.1-or-later

- 文件：`sdk/macos_arm64/libusb-1.0.dylib`、`sdk/macos_x64/libusb-1.0.dylib`、
  `sdk/windows_x64/libusb-1.0.dll`
- 项目主页：https://libusb.info/
- 该库以动态链接方式使用，并作为未修改的独立文件分发，用户可以自行替换；
  源代码可从上游项目获取。

## 静态链接进二进制

### Opus 1.5.2 — BSD-3-Clause（Xiph.Org Foundation）

- 内嵌于所有平台的 `mspeech_pcm`。
- 项目主页：https://opus-codec.org/
- Copyright (c) 2001-2023 Xiph.Org Foundation and contributors. 允许以源码或二进制
  形式再分发和使用，无论是否修改，前提是保留版权声明、条件与免责声明。

### 讯飞 ICO 音频解码器 — 专有

- 内嵌于 macOS 与 Windows 的 `mspeech_pcm`（Linux 构建不包含）。
- ICO 是讯飞（iFlytek）的专有音频编解码算法，**不**受本仓库 MIT 许可证覆盖。
  分发或使用包含该组件的二进制需要相应的讯飞授权/许可。无法接受这些条款的用户
  应自行构建或获取不含 ICO 的版本（仅 Opus）。

### Rust 及其它开源 crate

- 这些库由 MSpeech 设备栈的 Rust 实现编译而来，静态包含以宽松许可证发布的第三方
  crate，主要为 MIT OR Apache-2.0（例如 `serde`、`serde_json`、`tokio`、`reqwest`、
  `rustls`、`thiserror`、`cpal`、`windows`、`objc2`、`libloading`），以及适用的
  BSD 类许可证。完整许可证文本可从各上游 crate 获取。

## 未随包分发 / 非必需

- `libMDSign`（讯飞签名辅助库）**不**随包分发：云端签名流程已实现在
  `mspeech_voice` / `mspeech_translator` / `mspeech_tts` / `mspeech_ocr` 内部。
- 离线 ASR（`sherpa-onnx`，Apache-2.0）不随包分发；`mspeech_asr.h` 仅作参考文档。
- 系统框架（CoreBluetooth、CoreAudio、ScreenCaptureKit、WASAPI、UI Automation 等）
  属于操作系统的一部分，运行时链接，不再分发。

## 商标

"MSpeech" 及本文提及的产品名称仅用于标识。所有商标归其各自所有者所有。
