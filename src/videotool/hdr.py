"""Optional, metadata-driven HDR to SDR preparation for OpenCV extraction.

FFmpeg's tonemap filter requires linear floating-point RGB. The filter graph
below follows https://ffmpeg.org/ffmpeg-filters.html#tonemap and #zscale.
Only explicitly tagged BT.2020 PQ/HLG video is accepted; SDR exposure correction
is a separate operation. FFmpeg and ffprobe are optional external executables.
"""

from contextlib import contextmanager
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


class HDRConversionError(RuntimeError):
    """An actionable failure while inspecting or preparing HDR video."""


def _tools(ffmpeg_path=None):
    suffix = ".exe" if os.name == "nt" else ""
    if ffmpeg_path is not None:
        candidate = Path(os.path.expanduser(os.fspath(ffmpeg_path)))
        if candidate.is_dir():
            candidate = candidate / ("ffmpeg" + suffix)
        ffmpeg = str(candidate.resolve()) if candidate.is_file() else shutil.which(str(candidate))
    else:
        ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HDRConversionError(
            "HDR处理需要 FFmpeg 和 ffprobe。请安装含 zscale/libzimg 与 tonemap 的"
            " FFmpeg，将其 bin 目录加入 PATH，或用 --ffmpeg 指定 ffmpeg 可执行文件。"
            "无需HDR处理时可使用 --hdr off。")
    sibling = Path(ffmpeg).parent / ("ffprobe" + suffix)
    ffprobe = str(sibling) if sibling.is_file() else shutil.which("ffprobe")
    if not ffprobe:
        raise HDRConversionError(
            "找不到 ffprobe；请把 ffprobe 与 ffmpeg 放在同一目录，"
            "或将 ffprobe 所在目录加入 PATH。")
    return str(ffmpeg), str(ffprobe)


def _run(command, action, timeout=None):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace",
                                shell=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HDRConversionError("{}失败: {}".format(action, exc)) from exc
    if result.returncode:
        detail = (result.stderr or "未提供错误详情").strip()[-2000:]
        raise HDRConversionError(
            "{}失败: {}\n请确认视频完整，且 FFmpeg 支持 zscale/libzimg、"
            "tonemap 和 FFV1 编码。".format(action, detail))
    return result.stdout


def _probe(video_path, ffprobe):
    output = _run([ffprobe, "-v", "error", "-select_streams", "v:0",
                   "-show_streams", "-of", "json", str(video_path)],
                  "读取HDR元数据", timeout=30)
    try:
        stream = json.loads(output)["streams"][0]
        if not isinstance(stream, dict):
            raise TypeError("invalid stream")
        return stream
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise HDRConversionError("ffprobe 未返回有效视频流，无法判断HDR格式。") from exc


def _peak(stream):
    """Use mastering/MaxCLL metadata, otherwise the transfer's reference peak."""
    for field in ("max_content", "max_luminance"):
        for side_data in stream.get("side_data_list", []):
            try:
                nits = float(Fraction(str(side_data[field])))
                if math.isfinite(nits) and nits > 0:
                    return max(1.0, nits / 100.0)
            except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
                continue
    # PQ represents absolute luminance up to 10,000 nit; HLG's reference
    # display is 1,000 nit. Linear values are relative to 100-nit SDR white.
    return 100.0 if stream["color_transfer"] == "smpte2084" else 10.0


def _filter(stream):
    if stream.get("color_primaries") != "bt2020":
        raise HDRConversionError(
            "检测到PQ/HLG，但缺少受支持的 BT.2020 色域信息；"
            "请保留原视频色彩元数据，或先在视频编辑器中导出 BT.709 SDR。")
    matrices = {"bt2020nc": "2020_ncl", "bt2020c": "2020_cl"}
    ranges = {"tv": "limited", "pc": "full"}
    matrix = matrices.get(stream.get("color_space"))
    color_range = ranges.get(stream.get("color_range"))
    if matrix is None or color_range is None:
        raise HDRConversionError(
            "PQ/HLG视频的色彩矩阵或范围缺失/不受支持，无法安全转换。"
            "请使用保留 BT.2020 矩阵与色彩范围元数据的原视频，"
            "或先在视频编辑器中导出 BT.709 SDR。")
    return (
        "zscale=pin=2020:tin={transfer}:min={matrix}:rin={range}:t=linear:npl=100,"
        "format=gbrpf32le,zscale=p=709,"
        "tonemap=tonemap=mobius:param=0.3:desat=2:peak={peak:g},"
        "zscale=t=709:m=709:r=limited:dither=error_diffusion,"
        "format=yuv444p,sidedata=mode=delete"
    ).format(transfer=stream["color_transfer"], matrix=matrix,
             range=color_range, peak=_peak(stream))


@contextmanager
def prepare_video(video_path, mode="off", ffmpeg_path=None):
    """Yield a video path, optionally tone mapping tagged PQ/HLG to SDR.

    ``off`` yields the original object without invoking external tools.
    ``auto`` probes metadata, converting BT.2020 PQ/HLG and passing SDR through.
    ``on`` requires identifiable PQ/HLG and refuses to guess missing colour tags.

    Converted video lives only inside this context. FFV1 encoding is lossless
    after tone mapping/8-bit quantization; no further chroma subsampling is used.
    Original frame timestamps are passed through. FFmpeg bakes display rotation
    into the pixels and clears rotation/HDR metadata, matching OpenCV's default
    visible orientation. Audio is omitted from this extraction-only intermediate.
    """
    if mode not in ("off", "auto", "on"):
        raise HDRConversionError("HDR模式必须为 off、auto 或 on。")
    if mode == "off":
        yield video_path
        return
    ffmpeg, ffprobe = _tools(ffmpeg_path)
    source = Path(video_path).expanduser().resolve()
    stream = _probe(source, ffprobe)
    transfer = stream.get("color_transfer")
    if transfer not in ("smpte2084", "arib-std-b67"):
        if mode == "on":
            raise HDRConversionError(
                "未检测到PQ/HLG传递函数（color_transfer={}），不能猜测HDR格式。"
                "若为普通SDR视频请使用 --hdr off；若为HDR请使用保留色彩元数据的原视频。"
                .format(transfer or "unknown"))
        print("HDR: 未检测到PQ/HLG元数据，保留原视频（未执行HDR转SDR）。", flush=True)
        yield video_path
        return
    graph = _filter(stream)
    print("HDR: 检测到 {} / BT.2020，正在转换为 BT.709 SDR 临时视频 ..."
          .format("PQ" if transfer == "smpte2084" else "HLG"), flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="videotool_sdr_") as directory:
            target = Path(directory) / "sdr.mkv"
            # Default autorotation matches OpenCV's visible orientation. No -r
            # or fps filter: passthrough retains variable frame timing/count.
            command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                       "-y", "-i", str(source), "-map", "0:v:0", "-an", "-sn", "-dn",
                       "-vf", graph, "-fps_mode", "passthrough", "-enc_time_base", "demux",
                       "-c:v", "ffv1",
                       "-level", "3", "-pix_fmt", "yuv444p", "-color_primaries", "bt709",
                       "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
                       "-map_metadata", "-1", "-metadata:s:v:0", "rotate=0", str(target)]
            _run(command, "HDR转SDR")
            if not target.is_file() or target.stat().st_size == 0:
                raise HDRConversionError("HDR转换未生成有效临时视频，请检查 FFmpeg 输出。")
            yield str(target)
    except OSError as exc:
        raise HDRConversionError("无法创建或清理HDR临时视频: {}".format(exc)) from exc
