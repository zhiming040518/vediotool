# videotool

A CLI tool to convert video files to image sequences.

## Installation

### 方法一：pip 在线安装（推荐，需 pip >= 22）

```bash
pip install git+https://github.com/zhiming040518/vediotool.git
```

### 方法二：git clone + 本地安装（网络受限环境）

```bash
git clone git@github.com:zhiming040518/vediotool.git
cd vediotool
pip install .
```

### 方法三：如果 pip 有代理/SSL 问题

```bash
git clone git@github.com:zhiming040518/vediotool.git
cd vediotool
python setup.py install        # 或 python setup.py develop
```

> `python setup.py install` 完全不走 pip 网络栈，适合内网/代理环境。

### 方法四：没有 git？直接下载 zip

浏览器打开 https://github.com/zhiming040518/vediotool → Code → Download ZIP，解压后：

```bash
cd vediotool
python setup.py install
```

---

## Usage

### 命令行模式

```bash
videotool -<opt> <value> [-o <output_dir>] [-n <name>] [--format <fmt>] [<video> ...]
```

| Option | Description |
|--------|-------------|
| `-f N` | Extract one frame every N frames |
| `-t N` | Extract exactly N evenly-spaced frames |
| `-o DIR` | Output directory (default: `<video_name>_frames/` in the same folder as the video). **Required for multi-video.** |
| `-n NAME` | Output image filename prefix (default: `frame`). e.g. `-n pic` → `pic_000001.jpg` |
| `--format` | Output image format: `jpg` (default) or `png` |
| `--exposure off/auto/manual` | 抽帧曝光校正：关闭 / 自动 / 手动，默认关闭 |
| `--ev EV` | 曝光补偿，范围 `-4` 到 `4`；正值提亮，负值压暗，未指定模式时进入手动模式 |
| `--gamma G` | Gamma，范围 `0.1` 到 `5`，默认 `1`；大于 `1` 提亮，小于 `1` 压暗 |
| `--strength S` | 自动曝光校正强度，范围 `0` 到 `1`，默认 `1`；单独指定时开启自动校正 |
| `--hdr off/auto/on` | 手机 HDR 转 SDR，默认关闭；`auto` 检测后转换，`on` 要求已识别的 PQ/HLG HDR |
| `--ffmpeg PATH` | 指定 `ffmpeg` 可执行文件路径；`ffprobe` 需在同目录或 PATH 中 |

### 手机拍摄视频的曝光校正

校正作用于**抽出的图片**，保留原视频，帧数、文件名和输出尺寸保持原抽帧规则。命令行模式默认关闭曝光校正和 HDR 转换。

```bash
# 偏暗/偏亮：自动估计各帧亮度并校正
videotool -f 10 --exposure auto -o ./corrected phone.mp4

# 较弱的自动校正
videotool -f 10 --exposure auto --strength 0.5 phone.mp4

# 手动提亮 1 档；EV 只指定一次即自动进入 manual 模式
videotool -t 100 --ev 1 -o ./brightened phone.mp4

# 压暗 1 档，或用 Gamma 调整中间亮度
videotool -f 10 --ev -1 phone.mp4
videotool -f 10 --exposure manual --gamma 1.3 phone.mp4

# 原视频播放正常、抽帧发白：检测手机 PQ/HLG HDR 后转 SDR
videotool -f 10 --hdr auto -o ./sdr phone.mov

# 使用便携版 FFmpeg（路径有空格时加引号）
videotool -f 10 --hdr auto --ffmpeg "C:/Tools/ffmpeg/bin/ffmpeg.exe" phone.mov

# HDR 转 SDR 后再进行曝光校正，也支持多个视频
videotool -f 10 --hdr auto --exposure auto -o ./all_frames a.mov b.mp4
```

普通曝光校正使用 NumPy/OpenCV，无需 FFmpeg。自动模式按每帧采样亮度估计曝光，正常亮度保留小幅死区，自动补偿限制在 ±2 EV 内；`--strength 0` 关闭自动部分。手动 EV 在线性光空间调整，Gamma 定义为 `output = input ** (1 / gamma)`。自动模式也可叠加 `--ev` / `--gamma` 微调；使用 `--exposure off` 时不能同时指定调整参数。

自动模式按帧估计，不做跨帧亮度平滑。需要同一视频的所有抽帧使用完全相同的参数时，可选择 `--exposure manual --ev ... --gamma ...`。纯黑或过曝成纯白的区域无法恢复已经丢失的真实细节，校正也不会消除高 ISO 拍摄噪声。

**HDR 转 SDR 的额外要求：**

- 从 [FFmpeg 官方下载页](https://ffmpeg.org/download.html) 获取包含 `ffmpeg`、`ffprobe`，并支持 `zscale` / `tonemap` 滤镜的构建。可将可执行文件目录加入 PATH，或使用 `--ffmpeg` 指定。
- `--hdr auto` 仅对识别为 BT.2020、PQ（`smpte2084`）或 HLG（`arib-std-b67`）的视频执行转换；明确的 SDR 视频保持原样。缺少工具时会报安装提示，避免跳过用户已启用的转换。
- `--hdr on` 也要求可靠的 HDR 色彩元数据；未知格式不会猜测。此功能不能恢复拍摄时已经剪切的高光，也不重建 Dolby Vision 动态元数据。
- HDR 转换会完整处理视频并生成临时无损中间文件，长视频会增加耗时和临时磁盘占用；处理结束自动清理。映射后再抽帧，并按用户选项校正曝光。

HDR 滤镜依据 [FFmpeg zscale 与 tonemap 文档](https://ffmpeg.org/ffmpeg-filters.html#tonemap) 实现，转换到 BT.709 SDR 后输出图片。

### 多视频模式（v1.2+）

可以一次指定多个视频文件，所有帧按顺序编号输出到**同一个目录**（此时 `-o` 必填）：

```bash
# 三个视频的帧全部放入 ./all_frames/，全局连续编号
videotool -f 10 -o ./all_frames a.mp4 b.mp4 c.mp4
```

### 交互模式（v1.1+）

如果省略视频路径，程序会进入交互模式，逐步提示你输入：

```bash
# 只指定参数，不指定视频路径 → 自动进入交互模式
videotool -f 10
videotool -t 100

# 已传的输出目录、前缀和校正方式会保留，只提示输入视频路径
videotool -f 10 -o ./frames -n pic --exposure off --hdr off
```

交互流程（单视频）：

1. **提示输入视频源路径** — 可以拖入文件，自动去掉引号。继续添加更多视频或回车结束
2. **提示输入输出路径** — 单视频直接回车默认同级目录；多视频时必填
3. **提示输入文件名前缀** — 直接回车默认 `frame`
4. **提示选择曝光校正** — `[1] 关闭 / [2] 自动 / [3] 手动`，默认关闭；手动时可输入 EV 和 Gamma
5. **提示选择手机 HDR 转 SDR** — `[1] 关闭 / [2] 自动检测 / [3] 开启`，默认关闭

命令行已指定 `-o` 或 `-n` 时，交互流程使用对应值并跳过该项提示。
已指定 `--exposure` 或 `--hdr` 时同样跳过对应模式提示；手动模式仅询问尚未指定的 EV / Gamma。重定向或脚本输入需为新增提示提供答案，或显式指定 `--exposure off --hdr off` 跳过。

在 PowerShell、CMD、Windows Terminal 等真实终端中，所有交互输入支持
`←` / `→` 移动光标、`Home` / `End` 跳转、`Delete` / `Backspace` 编辑，
`↑` / `↓` 调取本次运行内的历史输入。路径输入还可按 `Tab` 补全，
支持含中文、空格或成对引号的路径及 `~` 家目录写法；拖入路径后可继续修改。
路径历史与普通文本历史分开，仅保存在内存中。重定向输入或通过管道传入时使用普通逐行读取。
`Ctrl+C` 或输入结束会取消交互。

更新现有本地安装以启用行编辑依赖：

```bash
python -m pip install -e .
```

```
==================================================
  videotool - Interactive Mode
==================================================

请输入视频源路径 (可输入多个，空行结束): C:\Videos\a.mp4
    [OK] 已添加: C:\Videos\a.mp4
  继续添加第 2 个视频 (直接回车结束): C:\Videos\b.mp4
    [OK] 已添加: C:\Videos\b.mp4
  继续添加第 3 个视频 (直接回车结束): [回车]
  共 2 个视频文件。

请输入输出路径 (多视频模式下必填):
  → C:\Videos\all_frames

请输入输出文件名前缀 (直接回车则默认 "frame"):
  → pic

曝光校正 [1] 关闭 [2] 自动 [3] 手动 (默认 1): 2
手机 HDR 转 SDR [1] 关闭 [2] 自动检测 [3] 开启 (需 FFmpeg，默认 1): 1
```

### Examples

```bash
# 命令行模式：提取每 10 帧
videotool -f 10 video.mp4

# 命令行模式：提取 100 帧
videotool -t 100 video.mp4

# 自定义输出目录和格式
videotool -f 30 -o ./my_frames --format png video.mp4

# 自定义输出文件名前缀 → pic_000001.jpg, pic_000002.jpg, ...
videotool -f 10 -n pic video.mp4

# 多视频模式：三个视频的帧集中到同一目录，全局连续编号
videotool -f 10 -o ./all_frames a.mp4 b.mp4 c.mp4

# 交互模式：只给参数，交互输入路径
videotool -f 10
videotool -t 100
```

## Requirements

- Python >= 3.8
- opencv-python >= 4.5（自动安装）
- numpy >= 1.20（自动安装，用于曝光校正）
- prompt-toolkit >= 3.0.20, < 4（自动安装，用于方向键编辑、会话历史及路径补全）

## Supported Video Formats

All formats supported by OpenCV/FFmpeg, including:
MP4, AVI, MOV, MKV, WMV, FLV, WebM, and more.

> **Windows 中文路径兼容：** v1.1+ 已修复 `cv2.imwrite` 不支持非 ASCII 路径的问题，视频和输出路径可以包含中文等 Unicode 字符。

## Troubleshooting

| 问题 | 解决方法 |
|------|----------|
| `videotool: command not found` | 改用 `python -m videotool` |
| pip SSL / 代理报错 | 用方法三 `python setup.py install` |
| `ImportError: No module named cv2` | `pip install opencv-python` 或 `conda install opencv` |
| 运行了但没有输出图片 | 升级到最新版（v1.1 修复了中文路径和帧数检测问题） |
| 视频帧数无法检测 | v1.1+ 会自动逐帧扫描，稍慢但可正常转换 |
| 路径输入无法用方向键编辑 | 在真实终端运行，并在源码目录执行 `python -m pip install -e .` 安装行编辑依赖；缺依赖时会退回普通输入 |
| `-f` / `-t` 参数报错 | 两者必须为正整数；无效值会在读取视频前提示用法 |
| 手机 HDR 视频抽帧发白 | 安装 FFmpeg 和 ffprobe，使用 `--hdr auto`；普通 Gamma 调整不能替代 HDR 色彩转换 |
| `--hdr` 提示缺少工具或滤镜 | 使用支持 `zscale` / `tonemap` 的 FFmpeg 构建，检查 PATH 或 `--ffmpeg` |
| 交互脚本新增提示后提前结束 | 增加曝光/HDR 两项回答，或传 `--exposure off --hdr off` 跳过模式提示 |

## License

MIT
