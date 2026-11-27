# UIdemo — MSpeech SDK 交互式 Demo

基于 tkinter 的简易设备管理界面，演示统一 SDK（`device_manager`）的完整能力。

## 运行

```bash
python src/app.py
# 默认加载仓库 sdk；打包/独立运行时可用 --sdk-dir 指定
python src/app.py --sdk-dir /path/to/mspeech_sdk
```

启动后自动完成：加载动态库 → 设置 `MSPEECH_SDK_DIR` → `create` + `start`
自动扫描/连接/握手/鉴权/refresh → 刷新设备列表。

无硬件冒烟（不弹窗、不依赖设备）：

```bash
python tests/test_sdk_loader.py
```

USB-only 产物（不含 `libmspeech_ble.*`）也可直接运行：启动时会自动把
`enable_ble` 置 0 并在状态栏标注「USB-only：未包含 BLE 库」。

## Windows 运行与差异

```powershell
python src\app.py
python src\test_sdk_loader.py
```

- 本仓库 `sdk/windows_x64/` 与 `sdk/windows_x86/` 已预置 14 个 SDK DLL 与
  `libusb-1.0.dll`，无需构建；32 位 Python 会自动选择 `windows_x86`（不含离线 ASR）。
- 桌面四页为真实 Windows 实现：剪贴板备份/还原保留原始 DIB 与注册格式 PNG；划词支持
  拖拽/双击/Shift+单击（UIA 优先、剪贴板链回退，回调在库内取词线程）；采集使用 WASAPI
  loopback 并按端点实际采样率重采样；快传使用 netsh WiFi + FTP。
- BLE（D1 决策）：名称白名单为空时不上报、不自动连接任何设备；默认 mspeech 渠道名单为空，
  宿主需在 `DmConfig.device_names` 或渠道配置提供名称白名单后才会发现已配对设备。
- 真实按键投递、Paint 图片保真、Notepad 划词、BLE 显式断开/无关外设、WiFi 同名 profile
  保真属于手动验证项，需按「已知边界」逐项执行，不能以编译或冒烟替代。

## 目录

```text
src/
├── app.py              # tkinter 主界面
├── sdk_loader.py       # 统一的动态库加载文件（路径定位 + ctypes 绑定）
├── constants.py        # 展示标签与可选值
├── config/channels.json  # 渠道配置（VID/PID、BLE 名称与特征值）
└── mspeech_sdk/        # 官方 ctypes 绑定包（`import mspeech_sdk`）

tests/
├── test_sdk_loader.py  # 无硬件冒烟
├── selftest_voice_flow.py  # 语音流程自测（真实设备音频，无 UI）
├── selftest_tts_flow.py    # 合成流程自测（真实云端 + 默认输出设备，无 UI）
├── selftest_meeting_flow.py # 会议转写自测（设备麦克风 + 云端 RTASR，无 UI）
├── selftest_ocr_flow.py    # OCR 四链路自测（单图 → 通用/翻译/表格/文档，无 UI）
├── selftest_capture_flow.py # 采集库自测（mic/loopback/mix → PCM 落 WAV，无 UI）
├── selftest_transfer_flow.py # 快传自测（wired 离线全链路门禁 / wifi 真机手册，无 UI）
├── fixtures/transfer/  # 快传 selftest 的 opus fixture（随仓库提交）
└── logs/               # 自测输出（运行期生成，不提交）
```

> 源码模式的动态库来自仓库根 `sdk/`；打包分发时把 `sdk/<平台>/` 复制为包内
> `mspeech_sdk/<平台>/`，`sdk_loader.py` 会优先使用本目录副本。

## 界面说明

- 左侧设备列表按 **接收器 / 其他设备** 分组，条目名称为 `{pno}_{mac}`（形如
  `1044_FF49XXXXXXXX`）。
- 选中普通设备（鼠标/键盘/麦克风等）：展示固件版本、MAC、PNO、电量、DPI、
  回报率、灯光与**灯光亮度**等；可设置 **DPI、回报率、灯光（灯效/颜色/亮度）、
  侧键功能**。
  - 灯效「呼吸」支持选择**两个颜色**交替呼吸（两色相同退化为单色呼吸），
    下发 `set_led_rgb(type=3, duration=3000, 2 个颜色)`，与 Assistant5/固件一致。
  - 灯光亮度采用「按档位缩放 RGB」语义（低 ×1/3、中 ×2/3、高 ×1），设备回读时
    由 `theme.rgb` 的档位值（85/170/255）换算出当前亮度并同步到界面。
  - 设备信息面板中的各下拉框（DPI/回报率/灯效/亮度）随快照同步为设备**实际值**。
  - 型号 `1042` 就绪后自动查询一次 `get_unsynced_file_count`，在设备信息中展示
    **未同步文件数**；也可点「查询未同步文件数」强制刷新。
- **刷新列表**会重新读取列表并逐个对设备下发 `refresh_device_info`；由于该指令
  是异步多步查询，界面会在数秒窗口内轮询回读直到拿到新值（灯光等属性的展示
  不会停留在旧缓存）。
- 选中接收器：展示接收器型号、固件版本、MAC；列出**已配对设备**，支持
  移除单个已配对设备、重置配对信息、开启扫描并配对**新设备**。
  - 已配对设备 = 当前已连接的子会话 ∪ 接收器上报的配对表（`um` 0x42/0x43
    事件），因此**已配对但当前离线**的设备同样会列出（标记为 `[已配对]`），
    可以单独移除；只靠会话列表看不到这些设备，曾导致「移除/重置不生效」。
  - 移除已连接设备走子会话 `disconnect`（mac 由 SDK 按会话记录推导）；移除
    离线设备按接收器配对表的 mac 下发 `remove_dongle_device`。移除后 15s 内
    忽略接收器对同一 mac 的重复上报（冷静期），避免刚移除的设备立即复活。
  - **重置配对信息**调用 `mspeech_dm_reset_dongle_device`（透传 usb_manager
    `RESET_DEVICE`）：一次性清空接收器的全部配对，含离线/未在列表中显示的
    设备，不再用「逐个移除可见设备」近似。
- 底部**设备主动上报事件**面板实时展示设备上抛事件：按键按下/抬起、电量与
  充电（≥5000mV 标记充电中）、握手/鉴权、连接/断开/移除、OTA、热插拔等；
  事件行含时间、事件名、设备（`{pno}_{mac}`）与解码后的负载，最多保留 500 条。

## 语音页

主区域 Notebook 的「语音」标签页：顶部状态行（引擎/录音/会话），下方为可拖分栏的三区——
**识别文本**（interim 灰色临时行 + final 黑色定稿行）、**翻译译文**（`[段号] 译文` 逐段追加）、
**库原始输出**（voice 事件原始 JSON、MT `code=...` + 响应 JSON、API 返回码；右上角「清空」，
最多保留 500 行、单条超长截断）。

- **识别语言**下拉（11 项）：普通话/英语/粤语/四川话/东北话走 `iat`（`language`/`accent` 配置），
  江西话/山西话/客家话/苏州话/国语(台湾)/维吾尔语走 `aiui`（`scene` 配置）；决定会话启动的
  识别引擎（`<engine>_start`）并在状态行标注 `iat/aiui(语言名)`，翻译流程不受影响。
- **按键1（索引1）语音听写**：按下后 `start_record` 采 PCM → IAT 识别，松开收尾；
  final 逐行写入识别区。
- **按键2（索引2）语音翻译**：同听写链路，final 再逐段 MT（`auto → en`）并把译文
  按段追加到译文区；会话串行互斥，译文回填完成后才回 Idle。
- 会话要求设备已就绪（快照含 `product_no` 型号与 `mac`，即列表中的 `{pno}_{mac}`），
  且语音/翻译库已加载；否则状态行提示「设备未就绪 / 语音库（翻译库）不可用」。
- PCM 由设备回调线程直写语音库（C ABI 任意线程可调、绑定层先拷贝）：仅该设备
  语音会话期间写入，其余 PCM 零拷贝丢弃；收尾窗口内的迟到帧与写入失败计入状态行
  「丢帧:N」。主线程 30ms 事件泵只处理渲染与设备事件，本地音频延迟不再受泵节奏影响。
- 日志栏的全部行（库原始输出 + 按键/会话/终帧决策/翻译耗时/网络预检埋点）同时追加
  写入 `src/logs/voice_debug.log`（超过 5MB 单次轮转为 `voice_debug.log.1`）；
  复测遇到语音/翻译异常时将该文件提供给开发者定位。
- 引擎侧分阶段调试日志默认开启：启动时 `setdefault` `MSPEECH_VOICE_DEBUG=1` 与
  `MSPEECH_VOICE_DEBUG_LOG=<src>/logs/voice_engine_debug.log`（用户显式设置不被
  覆盖）；该文件 >5MB 时启动单次轮转为 `.1`。用于定位会话卡在 auth / connect /
  首帧 / 音频帧写 / recv 哪一段（每行 `<HH:MM:SS.mmm> [iat|capi] phase=... k=v`，
  慢写额外记 `WARN phase=ws_write_slow`）。
- 每次会话收尾在日志栏追加 `[pcm] energy rms=.. peak=.. windows=[..]` 电平埋点
  （每 ~1s 一窗、最多保留 120 窗，默认开启）；需要留证时用
  `UIDEMO_PCM_DUMP=1 python src/app.py` 启动：会话 PCM 另存为
  `src/logs/pcm_<日期>_<时间>_<毫秒>.wav`（无冒号，Windows 安全；16000Hz/
  单声道/16bit，保留最近 20 个），日志栏给出 `[pcm] dump=/绝对路径`。单会话转储
  累计超 50MB 或窗口超限时截断，energy 行附 ` windows+` / ` dump=truncated` 标记。

无 UI 自测（真实设备；安静环境无识别文本属正常）：

```bash
python tests/selftest_voice_flow.py --flow all --record-seconds 15
# 识别语言 index 见 src/constants.py VOICE_LANGUAGES（默认 0 普通话；如 22=客家话）
python tests/selftest_voice_flow.py --flow a --language 22
```

门槛：就绪设备（快照含型号+MAC）→ `{engine}_start rc==0`（engine=iat/aiui，非 -31/-99）→
PCM 帧数 > 0 → stop/end 在 deadline 内收敛 → 无 voice ERROR / put_audio 失败 / 清理绑定异常；
flow b/all 另含直接 MT 检查（`你好，世界` auto→en 须返回 0 与英文译文；
`-30/-31` 云端/鉴权不可达时打印 `[SKIP]` 并以非 0 退出）。

依赖：`sdk/<os>_<arch>/` 已含 `libmspeech_voice.*` 与 `libmspeech_translator.*`
（另有 5 个设备层兄弟库）；语音/翻译库独立加载，缺一时仅对应能力禁用并给出状态提示。

## 合成页（TTS）

主区域 Notebook 的「合成」标签页：顶部状态行（空闲/加载发音人/合成中/播放中/已暂停/停止中）与
「刷新发音人」按钮，下方为可拖分栏——上方**发音人列表 + 控制区**，下方**库原始输出**
（source=`tts`，右上角「清空」，最多 500 行；同时追加到 `logs/voice_debug.log`）。

- **发音人列表**：展示序号/名称/性别/语言/头像 URL（仅文本展示，不下载图片）；支持按名称
  子串、性别、语言筛选；选中发音人即把其 `audition_text` 回填到合成文本框（可编辑；同一选中
  不覆盖手动修改）；「试听」或双击试听选中发音人（按文本框当前内容 + 语速/音量/音调参数播放）。
- **语速 / 音量 / 音调**：0-100 滑块（默认 50），随试听/播放/合成请求一并下发。
- **合成落盘**：仅合成模式（不播放），PCM 经音频回调累计，`complete` 后写
  `src/logs/tts_<日期>_<时间>_<毫秒>.wav`（16000Hz/单声道/16bit，无冒号 Windows 安全，
  保留最近 20 个；与 voice 页 PCM dump 同款命名/裁剪模式），状态行给出时长与文件名。
- **播放 / 暂停 / 继续 / 停止**：合成并播放走库内全局播放器（自动抢占）；按钮为两行布局
  （试听/播放/合成落盘 · 暂停/继续/停止），可用性由库事件 `playback_state`
  （started/paused/resumed/completed/stopped）驱动，停止后回空闲；播放设备
  打开失败时库上报 ERROR(-32) 并自动停播。
- 线程模型：所有 sdk 调用（拉发音人 / start / play / stop 等）走独立 worker 线程
  （试听等价 `play`，以便携带语速等参数；C ABI 的 `mspeech_tts_audition` 由真机自测脚本覆盖）；
  事件与音频回调只入队/累计内存，主线程 30ms 事件泵统一渲染，回调线程不触碰 Tk。
- 依赖：`sdk/<os>_<arch>/` 含 `libmspeech_tts.*`（另有 5 个设备层兄弟库）；播放需默认
  输出设备（无设备时返回 -32），鉴权 `serial_no` 需一台就绪设备（缺失时 -31，状态行与日志栏
  给出错误码）；合成库独立加载，缺库时仅禁用合成页并给出状态提示。

无 UI 自测（真实云端 + 默认输出设备；需已连接就绪设备）：

```bash
python tests/selftest_tts_flow.py
```

门槛：找到就绪设备 → 发音人列表 code==0 且非本地回退 → 试听 started 且 stop 收敛 →
仅合成 200+ 字落 WAV（时长 > 0、无 ERROR）→ 播放 started → 暂停 1s → 继续 → completed →
中途停止（stop rc==0、二次 stop -21、无迟到 completed）。

## 会议页（RTASR）

主区域 Notebook 的「会议」标签页：顶部工具行（**语言** / **role_type** / **音频源** 下拉、
**开始转写** / **停止** / **导出 TXT** 按钮、计时 `mm:ss` 与段数/字数统计），下方为可拖分栏——
**分段列表**（时间/说话人/文本三列，按说话人着色）与**库原始输出**（source=`rtasr`，右上角「清空」）。

- 功能：云端 RTASR 实时转写；**语言**下拉中文 `cn` / 英语 `en`，**role_type** 下拉通用 1 /
  客服 2（默认 1），随 `voice.create("rtasr", {"language": ..., "role_type": ...})` 提交会话参数。
- **音频源**下拉（默认设备麦克风）：`设备麦克风` 走 `dm.start_record`（设备 PCM 经 dm 1002
  事件直写）；`系统声音`（ScreenCaptureKit 回环）与 `混音`（mic+回环，不降级）经
  `CaptureLib` 音频回调（采集线程）直写 `rtasr.put_audio`。macOS 系统声音需「屏幕录制」
  权限、混音另需「麦克风」权限（系统设置→隐私与安全性），回环需 macOS 13+（`-26`）；
  Windows 无系统权限门控、WASAPI 回环无版本限制；采集会话占用 `-28`。系统采集句柄在
  停止/掉线/关窗收尾时 `stop`+`destroy` 释放。
- **开始转写**：要求语音库已加载、无语音会话、设备已就绪（快照含型号+MAC），否则状态行给出拒绝
  原因（库不可用 / 语音会话进行中 / 设备未就绪）；成功后按**音频源**选择上述采集路径。
- **分段列表仅收 final 子段**（`status==1`）：一个完整帧可切出多个说话人子段，逐条建行；时间取
  子段 `bg`（毫秒 → `mm:ss`，分钟不封顶），`spk` 缺失时显示通用「说话人」。RTASR 中间帧
  （`type=1`）只进库原始输出栏，不建行。
- **停止**：`end → stop（≤15s 宽限）→ destroy` 后停采集回 Idle；设备断开/关窗时对运行中会话与
  在途 start 走 abort 兜底收尾。
- **录音互斥**（设备麦克风单路）：会议转写中（含在途 start）按键 1/2 听写/翻译被拒（日志
  `skip: meeting-busy`，状态提示「会议转写中，请先停止会议转写」）；语音会话进行中开始会议同样
  被拒并提示「语音会话进行中，请先结束再开始会议转写」。
- **导出**：写 `src/logs/meeting_<日期>_<时间>_<毫秒>.txt`（无冒号 Windows 安全，保留最近
  20 个），每行 `[mm:ss] 说话人N：文本`；无分段时提示「暂无可导出分段」不落盘。裁剪 glob 为
  `meeting_[0-9]*.txt`，不匹配自测留证 `meeting_selftest_*.txt`。
- 线程模型：所有阻塞 sdk 调用（create/start/end/stop/destroy）走独立 worker 线程；事件回调只入队，
  主线程 30ms 事件泵统一渲染，回调线程不触碰 Tk。
- 依赖：`sdk/<os>_<arch>/` 含 `libmspeech_voice.*`（RTASR 引擎）与
  `libmspeech_capture.*`（系统声音/混音；另有 5 个设备层兄弟库，缺 capture 时仅设备麦克风
  源可用）；鉴权 `serial_no` 需一台就绪设备（缺失时 start 以 -31 拒绝），云端不可达时
  输出错误分类与提示。

无 UI 自测（真实设备 + 真实云端 RTASR；需已连接就绪设备；安静环境无转写文本属正常）：

```bash
python tests/selftest_meeting_flow.py --seconds 15 --language cn --role-type 1
```

参数：`--seconds` 采集时长秒（默认 15）、`--language cn|en`（默认 cn）、`--role-type 1|2`
（默认 1）、`--ready-timeout` 等待就绪设备上限秒（默认 30）、`--sdk-dir` SDK 产物目录
（默认自动定位）。

门槛（六项）：`rtasr start rc==0`；final 子段 ≥1（`status==1`）；stop 收敛 ≤5s；导出 TXT 非空
且行数=段数；`put_audio` 无失败；清理调用无绑定异常。就绪设备（快照含型号+MAC）为前置条件，缺失
时按 AUTH/DEVICE -31 分类输出（不伪造通过）；全部门槛通过退出码 0，否则 1。脚本另写
`tests/logs/meeting_selftest_<时间戳>.txt`（每行=一个 final 子段，保留最近 5 个）。

## OCR 页（通用 / 翻译 / 表格 / 文档）

主区域 Notebook 的「OCR」标签页：顶部工具行（**选择图片…** / **模式**（通用/翻译/表格/文档）/
**目标语言**（t_to，默认中文 cn，仅翻译模式启用）/ **开始识别** / **取消**（仅文档模式）
/ **导出 Excel**（仅表格模式且有结果）），主体为可拖分栏——左侧**文件信息**（路径/大小/
魔数格式），右侧按模式切换结果区（通用→文本段落；翻译→原文/译文配对；表格→cells 摘要；
文档→逐页进度 + 页 items 列表），底部**库原始输出**（source=`ocr`，右上角「清空」，
最多 500 行；同时追加到 `logs/voice_debug.log`）。

- 四条链路：通用 `general`（单图识别，段落输出）、翻译 `translate`（chat_ocr，
  `t_from=auto`，目标语言按下拉）、表格 `table`（腾讯表格，cells/Excel）、文档
  `document`（异步句柄，逐页 PAGE 事件 + COMPLETE/ERROR，运行中可取消）。
- 图片校验：后缀白名单 + 魔数探测格式（png/jpg/gif/bmp/tiff/webp，未知按 jpg 提交）；
  请求以 `image_path` 传递（库内鉴权后读取，不加载像素，避免 PIL 依赖）。
- 鉴权上下文：通用/翻译/文档需要就绪设备（快照含型号+MAC，`serial_no` 取自
  device-manager 进程级设备表），缺失时状态行按错误码分类提示；表格链路不需要设备鉴权。
- 表格 Excel 导出：`excel_base64` 解码写 `src/logs/ocr_table_<日期>_<时间>_<毫秒>.xlsx`
  （保留最近 20 个），裁剪 glob 为 `ocr_table_[0-9]*.xlsx`，不匹配自测留证
  `ocr_selftest_*`（截图/Excel/汇总）。
- 线程模型：所有阻塞 sdk 调用（general/translate/table 与 document start/cancel）
  走独立 worker 线程；文档事件回调只入队，主线程 30ms 事件泵统一渲染，回调线程不触碰 Tk。
- 错误码分类（状态行）：-12 超时 / -13 参数 / -20 句柄 / -21 未运行或已取消 /
  -25 缓冲不足 / -28 忙 / -29 鉴权拒绝 / -30 云端失败 / -31 设备鉴权上下文缺失。
- 依赖：`sdk/<os>_<arch>/` 含 `libmspeech_ocr.*`（另有 5 个设备层兄弟库）；
  OCR 库独立加载，缺库时仅禁用 OCR 页并给出状态提示。

无 UI 自测（真实云端；通用/翻译/文档需已连接就绪设备，表格无需设备）：

```bash
python tests/selftest_ocr_flow.py --image /path/to/image.png
python tests/selftest_ocr_flow.py --from-screen   # macOS 全屏截图（screencapture -x）后自测
```

参数：`--image PATH`（与 `--from-screen` 二选一，后者仅 macOS）、`--ready-timeout`
等待就绪设备上限秒（默认 30）、`--document-timeout` 文档链路等待上限秒（默认 120）、
`--sdk-dir` SDK 产物目录（默认自动定位）。Windows 使用 `--image`；`--from-screen`
未移植不属于 OCR SDK 能力缺失。

门槛（五项）：`general rc==0 且 text 非空`；`translate rc==0 且 items ≥1`；`table rc==0
且 cells/excel 非空且写盘校验`；`document pages ≥1`；清理调用无绑定异常。无就绪设备时
通用/翻译/文档按 DEVICE 鉴权上下文缺失（-31）分类输出（不伪造通过），表格链路仍执行；
全部门槛通过退出码 0，否则 1。脚本写 `tests/logs/ocr_selftest_<时间戳>.xlsx`（Excel 解码写盘
校验）与 `tests/logs/ocr_selftest_<时间戳>.txt`（汇总留证），保留最近 5 个。

## 剪贴板页（mspeech-clipboard）

主区域 Notebook 的「剪贴板」标签页：状态行 + **读取** / **写入** / **备份** / **还原** /
**写 PNG…** 按钮 + 中部文本框（读取回显 / 写入来源），底部**投递测试**（文本输入 +
模式 + PostAction + **投递** 按钮）。

- **读取**：读系统剪贴板文本并回显，状态行显示 `changeCount=N`（无文本内容返回空串，
  不算错误）；**写入**：把文本框内容写入剪贴板（clearContents + setString）。
- **备份 / 还原**：备份当前剪贴板主条目全部格式（覆盖旧备份，库内线程局部状态）；
  还原为一次性消费，还原后状态标签回到「备份: 无」；无备份时点还原给出提示（不调用库侧
  no-op）。Demo 的读写/备份/还原都在主线程成对调用（满足同线程配对语义）。
- **写 PNG…**：选择 `.png` 文件后 `write_png` 写入剪贴板。
- **投递测试**：输入文本 + 模式（剪贴板 / Unicode 直输）+ PostAction（无 / 回车 /
  Ctrl+Enter）；点「投递」后状态行按 `after` 3 秒倒计时，**请先切换到目标窗口**；到点后
  由短线程执行同步 `deliver_text`（剪贴板模式：备份→清空→写入→反读→Cmd+V→200ms→
  清空→还原，任一步失败自动回退 Unicode 直输）。失败 `-30` 状态行给辅助功能权限授权
  路径；合成按键依赖辅助功能权限，未授权时系统可能**静默丢弃**按键（函数仍返回 0），
  页面提示文案已注明。
- 线程模型：读写/备份/还原为快速同步调用（主线程）；`deliver_text` 阻塞走短线程，结果经
  30ms 事件泵回主线程渲染。

## 划词页（mspeech-selection）

主区域 Notebook 的「划词」标签页：权限行（**刷新权限** + 辅助功能/输入监控状态 + 指引），
监听开关（**开始监听** / **停止监听**），事件列表（最多 200 条），取词结果区与翻译结果标签。

- **权限**：`check_permissions` 展示辅助功能 / 输入监控 bool；授权路径为
  系统设置→隐私与安全性→辅助功能 / 输入监控，**输入监控授权后需重启本应用**（页面常驻指引）。
- **监听**：「开始监听」→ `monitor_create` + `monitor_start`；失败 `-33` 显示权限指引、
  `-28` 显示忙提示（进程级单监视器）；「停止监听」→ `monitor_stop` + `monitor_destroy`
  （阻塞至原生监听线程退出）。监听句柄由 worker 持有，关窗哨兵退出时补停销毁。
- **事件列表**：事件回调逐条追加 `[时间] bundle=... method=... 文本前 80 字`，上限 200 条
  自动裁剪最旧（可「清空」）。
- **立即取词**：`get_text`（AX → 剪贴板回退，主线程派发最长 10s）展示
  文本/可编辑/bundle_id/位置/detect_type/method；空文本提示「未检测到选中文本」。
- **一键翻译**：复用最近取词文本（为空则 worker 内先取词）→ `translate_mt(auto → cn)`，
  译文显示在页内标签；翻译库不可用 / 取词为空 / 失败均有状态行提示。
- 线程模型：监听启停/取词/翻译全部走独立 worker 串行执行（取词不可在主线程直调，否则
  主线程派发超时 `-30`）；监听事件回调（主线程主队列）与 worker 结果只入队，30ms 事件泵
  统一渲染。

## 快传页（mspeech-transfer）

主区域 Notebook 的「快传」标签页：**设备**下拉（就绪设备，随列表刷新）+ **模式**
（WiFi 热点 / 有线拷贝）+ **下载目录**（默认随渠道 `<HOME>/<渠道目录>/OfflineRecordFiles`，
可改；清空则用库端同款缺省）+ **有线源目录**（MD-REC 挂载点，**浏览…** 选择）+
**开始快传** / **取消** + 进度条 / 状态行 / 当前文件 + 文件结果列表
（`[ok|fail] 文件名 (序号/总数)`，失败附原因首行）。

- **WiFi 热点**：要求设备已就绪（下拉显示 `{pno}_{mac} [会话 key]`）。开始后经 dm
  `set_ftp_transfer` 开启设备 FTP 热点 → 等待设备 `ACTION_SET_FTP_TRANSFER`(0x9C)
  就绪通知（事件面板可见；通知缺失时 15s 超时后回落读取设备 WiFi 凭证）→ 关联设备
  热点 → FTP 下载 → 逐包解码为 WAV（16k/mono/16bit）→ 删除下载目录内的本地 opus →
  写 `metadata.json` → 自动断开热点（best-effort；仅删除本库创建的临时 profile，
  用户既有网络配置保留）。连接期间本机 WiFi 会临时切到设备热点，结束后由系统自动
  回连原网络。
- **有线拷贝**：选择设备挂载的 MD-REC 根目录，无需设备会话/网络；库只扫描其
  `RECORDS/` 子目录（缺少 RECORDS → `INVALID_SOURCE(-13)`，不扫描根目录其它文件）；
  源目录只读（仅复制/解码，不删除源文件），产出与 metadata 写入下载目录；空 RECORDS
  按「同步完成 0/0」收尾。
- **增量规则**：WiFi 模式本地 WAV 存在或 metadata 已记录即跳过；有线模式仅凭
  metadata 跳过；同目录二次运行零增量。`metadata.json` 与 Assistant5
  （`~/.Assistant5/OfflineRecordFiles`）格式一致、可共目录，写入为原子替换以降低并发
  互踩风险（仍建议避免与 Assistant5 同时运行）。
- **权限与失败引导**：state 行实时显示阶段/进度/当前文件；错误 `-33`（WiFi 关联/FTP
  开关类）分类排查——macOS：① WiFi 是否已关闭（关联设备热点需 osascript **管理员弹窗
  授权**）；② 设备热点是否已开启；③ 如走 CoreWLAN 可选授予**定位服务**（networksetup
  主路径不需要）；④ 本机所在网络（设备网段 192.168.0.x 冲突）。Windows：走 netsh，
  无需管理员提权；同名 WLAN profile 已存在时不删除/不覆盖用户配置，连接失败按提示在
  Windows 设置中处理；本库创建的临时 profile 在结束/失败路径按所有权清理。本库无音频
  接口、不触发额外系统授权；`-30` 为 FTP/解码/系统级失败（原因见状态行）；`-28` 已有
  任务运行中；`-26` 非 macOS/Windows 不支持。
- **取消**：协作取消（当前文件收尾后不再处理后续文件），按钮进入「取消中」；关窗时
  `cancel + destroy` 安全网兜底（destroy 限时 join 3s 后置 detached）。
- 线程模型：`create/start/cancel` 在调用线程快速返回；传输在库内 worker 执行，事件
  回调只入队，主线程 30ms 事件泵统一渲染，回调线程不触碰 Tk。
- 依赖：`sdk/<os>_<arch>/` 含 `libmspeech_transfer.*`（WiFi 模式还需
  `libmspeech_device_manager.*`；有线模式仅用 transfer 库），库独立加载，缺库时仅
  禁用快传页并给出状态提示。

无 UI 自测：

```bash
python tests/selftest_transfer_flow.py --mode wired            # 离线门禁（仓库 fixture）
python tests/selftest_transfer_flow.py --mode wired --source DIR   # 指定源目录
python tests/selftest_transfer_flow.py --mode wifi --addr <device-key>  # 真机手册
```

参数：`--mode wired|wifi`（默认 wired）、`--source DIR`（MD-REC 挂载根，需含
`RECORDS/`；默认把仓库 fixture 复制到临时目录的 `RECORDS/`，与 `--fixture` 互斥）、
`--addr`（wifi 必需，dm 会话 key）、`--timeout`（单次传输等待终局上限秒，默认 120）、
`--ready-timeout`（wifi 等待设备上限秒，默认 30）、`--sdk-dir`（产物目录，默认自动定位）。

wired 离线门禁（十项）：经 dylib 真实执行四次传输——fixture → WAV 生成（数据段
32000B、时长 ≈1s）、下载目录本地 opus 删除、`RECORDS` 源目录保留、`metadata.json`
记录、二次运行零增量（total 与首次一致）、空 RECORDS `completed total==0`（不报错）、
缺少 RECORDS 返回 `INVALID_SOURCE(-13)`、清理无绑定异常且 `destroy rc==0`；退出码 0/1。
wifi 为真机手册：打印分步指引（设备就绪/WiFi 保持开启或管理员弹窗/可选定位服务/
192.168.0.x 网段排查），真实执行热点开启 → 下载 → 自动断开，门禁为终局事件/记录/
清理，**网络恢复与热点关闭需人工确认**（脚本不伪造自动断言）。

fixture（`fixtures/transfer/CALL_fixture.opus`，50 包 × 40B 设备格式 opus ≈1s）随仓库
提交，仅供 `selftest_transfer_flow.py --mode wired` 离线门禁使用。

## 采集库自测（mspeech-capture）

无 UI 自测（真实音频设备；macOS 的 loopback/mix 需 macOS 13+ 与屏幕录制权限，Windows
WASAPI 无版本/权限门控）：

```bash
python tests/selftest_capture_flow.py --source mic --seconds 10
python tests/selftest_capture_flow.py --source loopback --seconds 10 --expect-tone-hz 440
python tests/selftest_capture_flow.py --source mix --seconds 10 --expect-tone-hz 440
python tests/selftest_capture_flow.py --source mic --device-mic-fallback
```

参数：`--source mic|loopback|mix`（默认 mic）、`--seconds` 采集时长秒（默认 10）、
`--expect-tone-hz HZ`（可选；要求测得主频与期望值相差 ≤ 8.8Hz，44.1kHz 端点被错误按
48kHz 重采样时 440Hz 会变成约 479Hz）、`--device-mic-fallback`（默认关；mic `start -30`
无输入设备时回退已就绪设备麦克风，经 `dm.start_record` + 1002 事件）、
`--ready-timeout` 回退路径等待就绪设备上限秒（默认 30）、`--sdk-dir` SDK 产物目录
（默认自动定位）。

流程/门槛：`check_permissions` 打印麦克风/屏幕录制状态 → `create` + `start` → 采集
`--seconds` 秒（loopback/mix 在开始 1s 后放声：macOS `afplay` Ping/Glass；Windows 用
`winsound` 播放临时 440Hz WAV，探针覆盖采集窗口）→ `stop` + `destroy`；
**帧数 ≥ seconds*50*0.8**；**loopback/mix 记录窗口 RMS > 300 且峰值 > 2000**（阈值按
探针实际系统音量可调，见脚本常量注释；mic 仅展示能量不作门槛）；给出
`--expect-tone-hz` 时另需**主频偏差 ≤ 8.8Hz**；**WAV 落盘非空**
`tests/logs/capture_selftest_<时间戳>_<source>.wav`（16k/mono/16bit，回退路径后缀
`_mic_device`，保留最近 5 个）；**清理调用无绑定异常**。start `-33` 时打印
`[FAIL] 权限不足：...` 并给出对应系统设置路径，不伪造通过。

## 已知边界

- Windows 真机验证状态（2026-10-28）：44.1 kHz WASAPI loopback 与 440Hz 主频门槛已通过；
  Paint 图片保真、Notepad 三类划词手势、BLE 显式断开/无关外设、WiFi 同名 profile 五路径
  仍需人工执行，未验证项不得视为通过。
- Windows 静态 PCM 消费者需同时链接 `static/win32_x64/bleaudio_64.lib`；动态 DLL 不受影响。
- 「已配对但离线」设备由接收器事件（0x42/0x43）驱动；若接收器固件在连接状态
  变化时不回报事件，界面上只会显示当前已连接的设备（此时仍可用「重置配对信息」
  一次性清空全部配对）。
- 事件码空间由 framework / device_manager / usb_manager 共用，个别数值存在
  撞车（如 0x42 既是接收器连接上报、也是 RGB 背光设置回执），面板按事件名并列
  展示，可结合负载形态区分。
- 属性设置仅覆盖已验证的接口；不同设备形态对具体属性支持不一，不支持时会
  在底部状态栏给出错误码。
