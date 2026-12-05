# VideoCaptioner CLI

## 安装

```bash
pip install videocaptioner          # CLI + GUI 桌面版
```

免费功能（转录、必应/谷歌翻译）无需任何配置，安装后直接使用。
需要桌面版时运行 `videocaptioner-gui`、`videocaptioner gui`，或直接运行无参数的 `videocaptioner`。

---

## 快速开始

```bash
# 语音转字幕（免费）
videocaptioner transcribe video.mp4 --asr bijian

# 翻译字幕（免费必应翻译）
videocaptioner subtitle input.srt --translator bing --target-language en

# 全流程：转录 → 优化 → 翻译 → 合成
videocaptioner process video.mp4 --asr bijian --translator bing --target-language ja

# 给视频加字幕
videocaptioner synthesize video.mp4 -s subtitle.srt --subtitle-mode hard

# 根据字幕生成配音音轨（默认 Edge TTS，无需 API key）
videocaptioner dub subtitle.srt -o dub.wav

# 全流程：视频 → 转录 → 翻译 → 配音视频
videocaptioner process video.mp4 --translator bing --to zh-Hans \
  --dub-only
```

---

## 命令

### `transcribe` — 语音转字幕

将音视频文件转为字幕文件。支持 mp3/wav/mp4/mkv 等格式，视频自动提取音频。

```bash
videocaptioner transcribe <文件> [选项]
```

| 选项 | 说明 |
|------|------|
| `--asr` | ASR 引擎：`bijian`(默认,免费) `jianying`(免费) `whisper-api` `whisper-cpp`。bijian/jianying 仅支持中英文，其他语言用 whisper-api 或 whisper-cpp |
| `--language CODE` | 源语言 ISO 639-1 代码，如 `zh` `en` `ja`，或 `auto`（默认） |
| `--word-timestamps` | 输出词级时间戳（配合字幕断句使用） |
| `--whisper-api-key` | Whisper API 密钥（仅 `--asr whisper-api`） |
| `--whisper-api-base` | Whisper API 地址 |
| `--whisper-model` | Whisper 模型名（whisper-api 默认 whisper-1，whisper-cpp 默认 large-v2） |
| `-o PATH` | 输出文件或目录路径 |
| `--format` | 输出格式：`srt`(默认) `ass` `txt` `json` |

#### 本地 Faster-Whisper 模型

`faster-whisper` 引擎通过配置文件启用（不在 `--asr` 选项中）。模型以 CTranslate2 格式存放在项目模型目录的 `faster-whisper-<模型名>/` 子目录下。开发模式下模型目录为 `AppData/models/`，pip 安装模式下为 `platformdirs.user_data_path("VideoCaptioner") / "models"`。以下以开发模式为例：

```toml
[transcribe]
asr = "faster-whisper"
language = "ja"

[transcribe.faster_whisper]
model = "kotoba-whisper-v2.0-faster"
model_dir = ""          # 留空则使用 AppData/models
device = "cpu"
```

`kotoba-whisper-v2.0-faster` 是 `kotoba-tech` 发布的日语蒸馏模型（基于 Whisper large-v3，速度约为 large-v3 的 6 倍）。可从 Hugging Face 镜像站下载后放入：

```
AppData/models/faster-whisper-kotoba-whisper-v2.0-faster/
├── config.json
├── model.bin
├── preprocessor_config.json
├── tokenizer.json
└── vocabulary.json
```

隐藏参数 `--fw-model` / `--fw-model-dir` 可临时覆盖上述两项配置。

---

### `subtitle` — 字幕优化与翻译

处理字幕文件，支持三个步骤：

1. **断句** — 按语义重新分割字幕（LLM）
2. **优化** — 修正 ASR 错误、标点、格式（LLM）
3. **翻译** — 翻译到其他语言（LLM / 必应 / 谷歌）

默认开启优化和断句，翻译默认关闭。指定 `--translator` 或 `--target-language` 自动开启翻译。

```bash
videocaptioner subtitle <字幕文件> [选项]
```

| 选项 | 说明 |
|------|------|
| `--translator` | 翻译服务：`llm`(默认) `bing`(免费) `google`(免费) |
| `--target-language CODE` | 目标语言 BCP 47 代码：`zh-Hans` `en` `ja` `ko` `fr` `de` 等 |
| `--no-optimize` | 跳过优化 |
| `--no-translate` | 跳过翻译 |
| `--no-split` | 跳过断句 |
| `--reflect` | 反思式翻译（仅 LLM，质量更高但更慢） |
| `--layout` | 双语布局：`target-above` `source-above` `target-only` `source-only` |
| `--prompt TEXT` | 自定义提示词（辅助 LLM 优化/翻译） |
| `--api-key` | LLM API 密钥（或设置 `OPENAI_API_KEY` 环境变量） |
| `--api-base` | LLM API 地址（或设置 `OPENAI_BASE_URL` 环境变量） |
| `--model` | LLM 模型名（如 gpt-4o-mini） |

#### 自动读取同名 NFO 元数据

字幕文件同目录下若有同名 `.nfo` 文件（Kodi 风格），且启用了 LLM 优化或 LLM 翻译，程序会自动提取其中的标题与演员名并注入提示词，帮助保持人名与标题一致：

```xml
<movie>
  <title>MIDA-849</title>
  <actor><name>川口桜</name></actor>
  <actor><name>森日向子</name></actor>
</movie>
```

支持 UTF-8（含 BOM）、GBK/GB18030，以及带 BOM 的 UTF-16/UTF-32 编码；文件缺失、无法解析，或未提供标题与演员时跳过，不影响正常流程。

匹配规则是「将文件扩展名替换为 `.nfo`」：GUI 使用视频文件同名的 `.nfo`；CLI 使用字幕文件同名的 `.nfo`（字幕与视频同 stem 时即命中视频旁的 NFO）。若字幕被重命名（如 `【字幕】MIDA-849-xxx.srt`）或输出到其他目录，则不会命中。标题与演员名会做长度/数量限制（标题 200 字符、演员前 20 个），并剥离控制字符与尖括号。

#### 增强上下文翻译

启用 `enhanced_context` 后，**仅 LLM 翻译**（`--translator llm`）会：

1. 把全文字幕作为只读参考注入每次请求，改善跨段指代与断句衔接；
2. 翻译前扫描全文自动抽取术语表，每批只注入本批实际出现的术语；
3. 合并用户手动维护的术语表（手动条目优先）。

术语表每行一条，分隔符支持 `=`、`=>` 或制表符，`#` 开头为注释，最多 200 条。全文参考超过 30000 字符时会保留首尾两段并插入 `[...reference truncated...]` 标记（同时记录警告）；自动术语抽取也只基于这段参考文本。由于参考文本会随每个批次重复发送，输入 token 约等于「min(全文长度, 30000) × 批次数」，长视频的耗时与费用会明显上升；字幕量较小时（数万字以内）成本可控。GUI 的「重新翻译选中行」只会以选中行为上下文。

代价是每次请求的输入 token 与翻译耗时增加。GUI 中对应「字幕优化与翻译 → 设置 → 增强上下文」开关和术语表输入框。

```toml
[subtitle]
enhanced_context = true
glossary = """
川口桜=川口樱
MIDA=米达
"""
```

---

### `synthesize` — 字幕合成到视频

将字幕烧录到视频中，支持美观的样式化字幕。

```bash
videocaptioner synthesize <视频> -s <字幕> [选项]
```

| 选项 | 说明 |
|------|------|
| `-s FILE` | **必填**，字幕文件 |
| `--subtitle-mode` | `soft`(默认,嵌入轨道) 或 `hard`(烧录画面) |
| `--quality` | 视频质量：`ultra`(CRF18) `high`(CRF23) `medium`(默认,CRF28) `low`(CRF32) |
| `--layout` | 双语字幕布局 |
| `--style NAME` | 样式预设（运行 `videocaptioner style` 查看） |
| `--style-override JSON` | 内联 JSON 覆盖样式字段，如 `'{"outline_color": "#ff0000"}'` |
| `--render-mode` | 渲染模式：`ass`(默认,描边样式) 或 `rounded`(圆角背景) |
| `--font-file PATH` | 自定义字体文件 (.ttf/.otf) |

#### 字幕样式

VideoCaptioner 支持两种渲染模式，让字幕更美观：

**ASS 模式**（默认）— 传统描边/阴影样式，支持自定义字体、颜色、描边宽度：
```bash
# 使用动漫风格预设
videocaptioner synthesize video.mp4 -s sub.srt --subtitle-mode hard --style anime

# 自定义红色描边
videocaptioner synthesize video.mp4 -s sub.srt --subtitle-mode hard \
  --style-override '{"outline_color": "#ff0000", "font_size": 48}'
```

**圆角背景模式** — 现代圆角矩形背景，支持自定义背景色、圆角半径、内边距：
```bash
# 使用圆角背景
videocaptioner synthesize video.mp4 -s sub.srt --subtitle-mode hard --render-mode rounded

# 自定义白字红底
videocaptioner synthesize video.mp4 -s sub.srt --subtitle-mode hard \
  --style-override '{"text_color": "#ffffff", "bg_color": "#ff000099", "corner_radius": 12}'
```

运行 `videocaptioner style` 查看所有预设及其参数。样式选项仅对硬字幕（`--subtitle-mode hard`）生效。

---

### `dub` — 字幕配音

根据字幕时间轴生成配音音轨，可选把音轨写回视频。普通 SRT 可直接使用；多说话人可在字幕文本里写：

```text
[Alice] 你好，今天开始测试。
Bob: This line uses another voice.
```

```bash
# Edge TTS（默认，无需 API key，依赖网络）
videocaptioner dub input.srt \
  --preset edge-cn-female \
  -o output.wav

# SiliconFlow CosyVoice2
videocaptioner dub input.srt \
  --preset siliconflow-cn-female \
  --tts-api-key "$VIDEOCAPTIONER_TTS_API_KEY" \
  -o output.wav

# Gemini TTS
videocaptioner dub input.srt \
  --preset gemini-en-friendly \
  --tts-api-key "$VIDEOCAPTIONER_TTS_API_KEY" \
  -o output.wav

# 多说话人音色映射，并输出视频
videocaptioner dub input.srt --video video.mp4 \
  --speaker-voice Alice=anna \
  --speaker-voice Bob=benjamin \
  -o video_dubbed.mp4
```

| 选项 | 说明 |
|------|------|
| `--preset` | 配音预设：如 `siliconflow-cn-female`、`gemini-en-friendly`、`edge-cn-female` |
| `--tts-api-key` | TTS API key。SiliconFlow/Gemini 需要；Edge TTS 不需要 |
| `--voice` | 默认音色。SiliconFlow 可用 `anna`、`alex`、`benjamin`；Gemini 使用 `Kore`、`Achird`；Edge 可用 `xiaoxiao`、`yunxi` 或完整 voice ID |
| `--speak auto/first/second` | 双语字幕时选择朗读第一行还是第二行 |
| `--speaker-voice NAME=VOICE` | 给字幕中的说话人指定音色，可重复 |
| `--speaker-clone NAME=AUDIO\|TEXT` | SiliconFlow 音色克隆参考音频与对应文本 |
| `--clone-audio` / `--clone-text` | 给默认说话人使用 SiliconFlow 音色克隆；Gemini/Edge 不支持 |
| `--timing balanced/strict/natural/none` | 时间轴策略：默认平衡；`strict` 更贴字幕；`natural` 更保留自然语速 |
| `--adapt-length` | 使用 LLM 缩短明显过长的台词 |
| `--audio-mode replace/mix/duck` | 输出视频时替换原声、混合原声，或压低原声作为背景 |

命令会额外生成 `*.dubbing.json` 报告，记录每句使用的说话人、音色、生成时长、变速倍数和时间轴 warning。

---

### `process` — 全流程处理

一键完成：转录 → 断句 → 优化 → 翻译 → 合成。支持上述所有命令的参数。

```bash
videocaptioner process <音视频文件> [选项]
```

额外选项：

| 选项 | 说明 |
|------|------|
| `--no-synthesize` | 跳过视频合成（只输出字幕） |
| `--dub` | 在转录/处理字幕后生成配音音轨或配音视频 |
| `--dub-only` | 只输出配音结果，跳过字幕烧录/嵌入 |

示例：

```bash
# 英文视频配成中文视频
videocaptioner process talk.mp4 \
  --asr bijian \
  --translator bing --to zh-Hans \
  --dub-only \
  --timing strict

# 中文视频配成英文视频
videocaptioner process input.mp4 \
  --translator bing --to en \
  --dub-only \
  --preset gemini-en-friendly \
  --tts-api-key "$VIDEOCAPTIONER_TTS_API_KEY"
```

音频文件自动跳过合成步骤。

---

### `download` — 下载在线视频

```bash
videocaptioner download <URL> [-o 目录]
```

支持 YouTube、B站等 yt-dlp 支持的平台。

---

### `style` — 查看字幕样式

```bash
videocaptioner style
```

列出所有可用样式预设及其配置参数，包括 ASS 和圆角背景两种模式。

---

### `config` — 配置管理

```bash
videocaptioner config show              # 查看配置
videocaptioner config set <key> <value> # 设置配置项
videocaptioner config get <key>         # 获取配置项
videocaptioner config path              # 配置文件路径
videocaptioner config init              # 交互式初始化
videocaptioner config init --non-interactive --profile dubbing
videocaptioner config init --print-template
```

---

### `doctor` — 环境诊断

```bash
videocaptioner doctor          # 检查依赖和配置
videocaptioner doctor --json   # Agent/CI 友好的 JSON 输出
```

会检查 Python、FFmpeg/FFprobe、yt-dlp、配置文件、ASR、LLM、翻译和配音关键配置。缺失项会给出对应修复命令。

---

## 配置

配置优先级：命令行参数 > 环境变量 > 配置文件 > 默认值。

### 环境变量

| 变量 | 说明 |
|------|------|
| `OPENAI_API_KEY` | LLM API 密钥 |
| `OPENAI_BASE_URL` | LLM API 地址 |
| `OPENAI_MODEL` | LLM 模型名 |
| `VIDEOCAPTIONER_DUB_PRESET` | 配音预设 |
| `VIDEOCAPTIONER_TTS_API_KEY` | 配音 TTS API 密钥 |
| `VIDEOCAPTIONER_TTS_API_BASE` | 配音 TTS API 地址 |
| `VIDEOCAPTIONER_TTS_MODEL` | 配音 TTS 模型 |
| `VIDEOCAPTIONER_TTS_VOICE` | 配音默认音色 |
| `VIDEOCAPTIONER_TTS_WORKERS` | 并发 TTS 请求数 |
| `VIDEOCAPTIONER_DUB_TIMING` | 配音时间轴策略 |
| `VIDEOCAPTIONER_DUB_AUDIO_MODE` | 原声处理方式 |
| `VIDEOCAPTIONER_TTS_MAX_SPEED` | 配音最大变速倍数 |
| `VIDEOCAPTIONER_TTS_REWRITE_TOO_LONG` | 是否启用 LLM 缩短过长台词 |

### 配置文件

位置：`~/.config/videocaptioner/config.toml`（macOS/Linux）

推荐先运行：

```bash
videocaptioner config init
videocaptioner doctor
```

非交互环境可以这样初始化：

```bash
videocaptioner config init --non-interactive --profile dubbing \
  --translator bing \
  --timing balanced --audio-mode replace
```

```toml
[llm]
api_key = "sk-xxx"
api_base = "https://api.openai.com/v1"
model = "gpt-4o-mini"
reasoning_effort = "auto"    # auto/minimal/low/medium/high
structured_output = false    # 要求模型以 JSON 对象返回

[transcribe]
asr = "bijian"

[subtitle]
optimize = true
split = true

[translate]
service = "bing"

[dubbing]
preset = "edge-cn-female"
api_key = ""
voice = "xiaoxiao"
timing = "balanced"
audio_mode = "replace"
tts_workers = 5
```

`reasoning_effort` 与 `structured_output` 会应用到统一 LLM 客户端的调用（字幕优化、翻译、术语抽取）：

- `reasoning_effort`：思考强度。`auto` 不发送该参数；`off` 发送 `thinking: {"type": "disabled"}` 以关闭思考；`minimal`/`low`/`medium`/`high` 发送 `reasoning_effort`。服务不支持某个参数时会自动去掉并重试（日志会提示），具体支持的值取决于服务端（例如部分网关只接受 `low`/`high`/`max`）。
- `structured_output`：仅对要求 JSON 输出的任务生效（优化、翻译、术语抽取）；断句等纯文本任务保持原输出格式。服务不支持 `response_format` 时会自动去掉并重试。

配音改写（`dubbing`）使用独立的客户端，暂不受这两个选项影响。

运行 `videocaptioner config show` 查看完整配置项。

---

## 通用选项

| 选项 | 说明 |
|------|------|
| `-v` / `--verbose` | 详细输出 |
| `-q` / `--quiet` | 静默模式，仅输出结果路径（适合管道使用） |
| `--config FILE` | 指定配置文件 |

## 退出码

| 码 | 含义 |
|----|------|
| 0 | 成功 |
| 1 | 一般错误 |
| 2 | 参数/配置错误 |
| 3 | 输入文件不存在 |
| 4 | 依赖缺失（FFmpeg 等） |
| 5 | 运行时错误（API 失败等） |
