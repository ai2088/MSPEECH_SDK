# MSpeech SDK

**简体中文** | [English](docs/README.md)

MSpeech 设备栈与云端能力的预编译 SDK，附带官方 Python（ctypes）绑定和交互式
tkinter 演示程序（UIDemo）。**本仓库不包含 Rust 源码**，只提供编译好的动态库与
调用它们的 Python 层。

```
sdk/<os>_<arch>/   预编译动态库
sdk/include/       C ABI 头文件
src/               Python 绑定（mspeech_sdk）+ UIDemo
tests/             无硬件冒烟、设备/云端自测与 fixture
docs/              英文文档（README、NOTICE）与中文 Demo 手册
```

版本：**1.0.1**

---

## 内容一览

| 能力域 | 动态库 | 说明 |
|---|---|---|
| 设备底座 | `mspeech_usb`、`mspeech_pcm`、`mspeech_ble`、`mspeech_framework`、`mspeech_usb_manager` | USB 接收器扫描/打开/读写、Opus 与 ICO 音频解码、BLE 传输、协议帧/加密/OTA、多联接收器管理 |
| 统一设备 SDK | `mspeech_device_manager` | `create → 回调 → start` 即完成扫描、连接、握手、鉴权与信息刷新；USB 与 BLE 共用一套设备模型 |
| 云端能力 | `mspeech_voice`、`mspeech_translator`、`mspeech_tts`、`mspeech_ocr` | 语音转文字（iat / aiui / rtasr / ost）、文本翻译、语音合成（库内播放）、OCR（通用/翻译/表格/文档） |
| 桌面能力 | `mspeech_clipboard`、`mspeech_selection`、`mspeech_capture`、`mspeech_transfer`、`mspeech_input`、`mspeech_screen` | 剪贴板读写/备份、划词取词与全局监听、系统声音采集（mic/loopback/mix）、设备录音快传、按键注入、屏幕/窗口截图 |

- Python 绑定：`src/mspeech_sdk/`，每个库一个模块，`argtypes` 与 `sdk/include/*.h` 对齐。
- 演示程序：`src/app.py`，含设备管理、听写与翻译、语音合成、会议转写、OCR、
  剪贴板、划词、采集、快传等页面。

## 平台支持

| 平台 | 目录 | 说明 |
|---|---|---|
| macOS 11+（Apple Silicon） | `sdk/macos_arm64/` | USB + BLE + Opus + ICO；桌面能力为原生实现 |
| macOS 11+（Intel） | `sdk/macos_x64/` | 同上（thin x86_64 切片） |
| Windows 10/11（x64） | `sdk/windows_x64/` | USB + BLE（WinRT）+ Opus + ICO；桌面能力为原生实现 |
| Windows 10/11（x86） | `sdk/windows_x86/` | 与 x64 同一套库的 32 位构建（`-Arch x86`） |
| Linux（arm64） | `sdk/linux_arm64/` | USB + 协议 + Opus，ICO 关闭；BLE 为 stub；桌面能力返回 `-26`（不支持） |

每个平台目录都是自包含的：`mspeech_device_manager` 运行时从同目录加载兄弟库
（`MSPEECH_SDK_DIR` 可指定目录）。

## 环境要求

- Python **3.12+**，需要 `tkinter`（官方安装包自带；Linux 需安装 `python3-tk`）。
- 不依赖任何第三方 Python 包，绑定只用标准库。
- 部分能力需要系统授权：
  - macOS：辅助功能 / 输入监控（划词、按键注入）、屏幕录制（loopback/mix 采集、
    屏幕 OCR）、麦克风（采集）。
  - Windows：采集无显式授权；UIPI 会阻止向提权窗口注入。

## 快速开始

```bash
git clone <本仓库> MSPEECH_SDK
cd MSPEECH_SDK

# macOS / Linux
python3 src/app.py

# Windows
python src\app.py
```

Demo 会自动定位 `sdk/<os>_<arch>/`、设置 `MSPEECH_SDK_DIR`，创建 device_manager
并开始扫描。使用其它副本时可用 `--sdk-dir /path/to/sdk` 或环境变量
`MSPEECH_SDK_DIR` 指定。

无硬件冒烟（不弹窗、不依赖设备）：

```bash
python3 tests/test_sdk_loader.py

# 或使用 uv（读取仓库内 uv.lock）
uv run python tests/test_sdk_loader.py
```

USB-only 产物（不含 `libmspeech_ble.*`）同样可运行：Demo 会自动关闭 BLE 并在
状态栏提示。

## 自测

`tests/` 下是无硬件冒烟与设备/云端自测：

| 脚本 | 依赖 |
|---|---|
| `tests/test_sdk_loader.py` | 无（不弹窗、不依赖设备） |
| `tests/selftest_transfer_flow.py --mode wired` | 无（使用仓库自带 opus fixture） |
| `tests/selftest_voice_flow.py`、`selftest_tts_flow.py`、`selftest_meeting_flow.py` | 已连接设备 + 云端 |
| `tests/selftest_ocr_flow.py --image PATH` | 云端（图片输入） |
| `tests/selftest_capture_flow.py` | 麦克风 / 回环采集权限 |

输出（WAV/TXT/XLSX 日志）写入 `tests/logs/`（已 gitignore）。完整手册见
`docs/zh-CN/UIDEMO.md`。

## Python 用法

```python
import sys
sys.path.insert(0, "src")

from mspeech_sdk import DeviceManagerLib, DmConfig

def on_event(code, data, size, key, command_id, user):
    print(code, key.decode() if key else "")

dm = DeviceManagerLib()        # 自动定位 <repo>/sdk/<os>_<arch>/ 并设置 MSPEECH_SDK_DIR
handle = dm.create(DmConfig(enable_usb=1, enable_ble=1, paired_only=1), on_event)
dm.start(handle)
# ...
dm.stop(handle)
dm.destroy(handle)
```

模块列表：`mspeech_usb_manager`、`mspeech_device_manager`、`mspeech_framework`、
`mspeech_voice`、`mspeech_translator`、`mspeech_tts`、`mspeech_ocr`、
`mspeech_clipboard`、`mspeech_selection`、`mspeech_capture`、`mspeech_transfer`、
`mspeech_screen`。每个模块导出 `<Name>Lib` 以及对应 C ABI 的常量与 `argtypes`。

## C / C++ 集成

1. 引入 `sdk/include/` 下的头文件；
2. 链接（或动态加载）`sdk/<os>_<arch>/` 下的库；
3. 保持所有兄弟库在同一目录，并把 `MSPEECH_SDK_DIR` 指向该目录——
   `mspeech_device_manager` 运行时按此加载五个依赖库；
4. Windows 需保证 `libusb-1.0.dll` 与 SDK DLL 同目录，并把该目录加入 DLL 搜索路径
   （`os.add_dll_directory` / `SetDllDirectory`），否则 device_manager 无法加载
   `mspeech_usb.dll`。

导出符号统一为 `mspeech_<lib>_` 前缀（如 `mspeech_dm_*`、`mspeech_voice_*`），
每个库都提供 `abi_version()` 与 `last_error()`；错误码见
`sdk/include/mspeech_errors.h`。

## 文档

| 文档 | 语言 | 内容 |
|---|---|---|
| `README.md` | 简体中文 | 本文件（默认说明） |
| `docs/README.md` | English | 英文主说明（概览、平台矩阵、快速开始、Python/C 集成） |
| `NOTICE.md` | 简体中文 | 第三方组件声明 |
| `docs/NOTICE.md` | English | Third-party notices |
| `docs/zh-CN/UIDEMO.md` | 简体中文 | 完整 Demo 手册（界面、页面、自测脚本、已知边界） |
| `sdk/README.md` | English | 产物目录结构与加载约定 |

## 注意事项与已知边界

- `mspeech` 渠道默认 **BLE 名称白名单为空**：宿主未在 `DmConfig.device_names`
  （或渠道配置）提供白名单前，不会上报或自动连接任何 BLE 设备；USB 接收器不受影响。
- Linux 产物仅覆盖 USB/协议/Opus：BLE 为 stub，ICO 解码关闭。
- Windows x86 包与 x64 内容一致（离线 ASR 两个架构都不随包分发）；32 位 Python
  会按指针宽度自动选择 `windows_x86`。
- 依赖硬件的路径（真实按键投递、WiFi 热点快传、BLE 配对）需在真机验证；
  仓库自带自测覆盖软件链路。
- 预编译库内嵌有构建机的路径字符串（panic/日志位置），属于惰性数据、不含凭据。

## 第三方组件

见 [`NOTICE.md`](NOTICE.md)（英文版：[`docs/NOTICE.md`](docs/NOTICE.md)）。简述：`libusb-1.0`（LGPL-2.1，动态库随包分发）、Opus
（BSD-3-Clause，静态链接）、讯飞 ICO 音频解码器（专有算法，macOS/Windows 的
`mspeech_pcm` 内静态链接）。

## 许可证

本仓库的 Python 代码与文档采用 MIT 许可证，见 `LICENSE`；预编译二进制的分发
条款见 `NOTICE.md`。
