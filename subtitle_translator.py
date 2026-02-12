#!/usr/bin/env python3
"""
俄语视频 → 中文字幕翻译脚本

流程：提取音频 → Whisper 转录（俄语）→ GPT 翻译（中文）→ 生成 SRT → 烧录字幕
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from openai import OpenAI

try:
    from pydub import AudioSegment
except ImportError:
    print("请安装 pydub: pip install pydub")
    sys.exit(1)

from config import (
    AUDIO_SEGMENT_MINUTES,
    OUTPUT_DIR,
    PROJECT_ROOT,
    PROGRESS_FILE,
    SRT_DIR,
    TEMP_AUDIO_DIR,
    VIDEO_SOURCE_DIR,
    WHISPER_MAX_FILE_MB,
)


def ensure_dirs(output_dir: str = OUTPUT_DIR):
    """确保输出目录存在"""
    for d in [SRT_DIR, output_dir, TEMP_AUDIO_DIR]:
        os.makedirs(d, exist_ok=True)


def check_ffmpeg():
    """检查 ffmpeg 是否已安装"""
    try:
        subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        print("错误: 未找到 ffmpeg，请先安装: brew install ffmpeg")
        sys.exit(1)


def get_video_files(source_dir: str) -> list[str]:
    """获取源目录下的 MP4 文件列表（排除 ._ 开头的系统文件）"""
    files = []
    for f in sorted(Path(source_dir).iterdir()):
        if f.suffix.lower() != ".mp4":
            continue
        if f.name.startswith("._"):
            continue
        files.append(str(f))
    return files


def extract_audio(video_path: str, audio_path: str) -> bool:
    """从视频提取音频为 MP3（16kHz 单声道，64kbps）"""
    cmd = [
        "ffmpeg",
        "-y",
        "-i", video_path,
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-b:a", "64k",
        "-loglevel", "error",
        audio_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=3600)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        print(f"  提取音频失败: {e}")
        return False


def split_audio_if_needed(audio_path: str) -> list[str]:
    """
    若音频超过 25MB，按时长分割为多个文件，返回分段路径列表。
    每段约 10 分钟，确保每段 < 25MB。
    """
    size_mb = os.path.getsize(audio_path) / (1024 * 1024)
    if size_mb <= WHISPER_MAX_FILE_MB:
        return [audio_path]

    base = Path(audio_path).stem
    parent = Path(audio_path).parent
    segment_ms = AUDIO_SEGMENT_MINUTES * 60 * 1000

    audio = AudioSegment.from_mp3(audio_path)
    segments = []
    for i, start in enumerate(range(0, len(audio), segment_ms)):
        chunk = audio[start : start + segment_ms]
        out_path = str(parent / f"{base}_part{i}.mp3")
        chunk.export(out_path, format="mp3", bitrate="64k")
        segments.append(out_path)

    return segments


def transcribe_audio(client: OpenAI, audio_path: str, language: str = "ru") -> dict:
    """使用 Whisper API 转录音频，返回带 segment 的 verbose_json"""
    with open(audio_path, "rb") as f:
        transcription = client.audio.transcriptions.create(
            model="whisper-1",
            file=f,
            language=language,
            response_format="verbose_json",
            timestamp_granularities=["segment"],
        )
    return transcription


def transcribe_long_audio(
    client: OpenAI, audio_path: str, language: str = "ru"
) -> list[dict]:
    """
    转录完整音频（可能需要分段），合并所有 segments 并调整时间戳偏移。
    返回 [(start, end, text), ...] 列表。
    """
    segment_files = split_audio_if_needed(audio_path)
    all_segments = []
    time_offset = 0.0

    for i, seg_path in enumerate(segment_files):
        result = transcribe_audio(client, seg_path, language)
        segments = getattr(result, "segments", []) or []
        for seg in segments:
            _s = seg["start"] if isinstance(seg, dict) else getattr(seg, "start", 0)
            _e = seg["end"] if isinstance(seg, dict) else getattr(seg, "end", 0)
            _t = seg.get("text", "") if isinstance(seg, dict) else getattr(seg, "text", "") or ""
            start = (_s or 0) + time_offset
            end = (_e or 0) + time_offset
            text = (_t or "").strip()
            if text:
                all_segments.append({"start": start, "end": end, "text": text})
        if len(segment_files) > 1 and i < len(segment_files) - 1:
            time_offset += AUDIO_SEGMENT_MINUTES * 60
        if seg_path != audio_path:
            try:
                os.remove(seg_path)
            except OSError:
                pass

    return all_segments


def translate_segments(
    client: OpenAI, segments: list[dict], source_lang: str = "俄语", target_lang: str = "中文"
) -> list[dict]:
    """使用 GPT 将 segment 文本翻译为目标语言，保持时间戳"""
    if not segments:
        return segments

    batch_size = 30
    translated_lines = []

    for i in range(0, len(segments), batch_size):
        batch = segments[i : i + batch_size]
        texts = [s["text"] for s in batch]
        prompt = (
            f"将以下{source_lang}文本逐行翻译为{target_lang}。"
            "只输出翻译结果，每行对应一个原文，不要添加序号或其它内容，保持行数一致。"
        )
        response = client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": "\n".join(texts)},
            ],
            temperature=0.3,
        )
        lines = (response.choices[0].message.content or "").strip().split("\n")
        translated_lines.extend([ln.strip() for ln in lines])

    result = []
    for i, seg in enumerate(segments):
        translated = translated_lines[i] if i < len(translated_lines) else seg["text"]
        result.append({
            "start": seg["start"],
            "end": seg["end"],
            "text": translated,
        })
    return result


def format_srt_time(seconds: float) -> str:
    """将秒数格式化为 SRT 时间戳 HH:MM:SS,mmm"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _seconds_to_ass_time(seconds: float) -> str:
    """ASS 时间格式 H:MM:SS.cc"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int((seconds % 1) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def srt_to_ass(srt_path: str, ass_path: str):
    """将 SRT 转为 ASS（更好的 MKV 兼容性，VLC 能正确解析）"""
    content = Path(srt_path).read_text(encoding="utf-8")
    ass_header = """[Script Info]
ScriptType: v4.00+
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV
Style: Default,PingFang SC,28,&H00FFFFFF,&H00000000,1,2,0,2,20,20,30

[Events]
Format: Layer, Start, End, Style, Text
"""
    lines = ass_header
    blocks = content.strip().split("\n\n")
    for block in blocks:
        parts = block.strip().split("\n")
        if len(parts) < 3:
            continue
        time_line = parts[1]
        if " --> " not in time_line:
            continue
        start_s, end_s = time_line.split(" --> ")
        text = "\n".join(parts[2:]).replace("\n", "\\N")
        start_sec = (
            int(start_s[0:2]) * 3600
            + int(start_s[3:5]) * 60
            + int(start_s[6:8])
            + int(start_s[9:12]) / 1000.0
        )
        end_sec = (
            int(end_s[0:2]) * 3600
            + int(end_s[3:5]) * 60
            + int(end_s[6:8])
            + int(end_s[9:12]) / 1000.0
        )
        lines += f"Dialogue: 0,{_seconds_to_ass_time(start_sec)},{_seconds_to_ass_time(end_sec)},Default,{text}\n"
    Path(ass_path).write_text(lines, encoding="utf-8-sig")


def write_srt(segments: list[dict], srt_path: str):
    """写入 SRT 字幕文件"""
    lines = []
    for i, seg in enumerate(segments, 1):
        start_str = format_srt_time(seg["start"])
        end_str = format_srt_time(seg["end"])
        lines.append(f"{i}\n{start_str} --> {end_str}\n{seg['text']}\n")
    Path(srt_path).write_text("\n".join(lines), encoding="utf-8")


def burn_subtitles(video_path: str, srt_path: str, output_path: str) -> bool:
    """将字幕写入视频。优先尝试 mkvmerge（兼容性最好），否则用 ffmpeg 封装 ASS 到 MKV"""
    srt_abs = os.path.abspath(srt_path)
    out_mkv = output_path.rsplit(".", 1)[0] + ".mkv"
    temp_ass = os.path.join(TEMP_AUDIO_DIR, Path(srt_path).stem + ".ass")

    # 方案 1: mkvmerge 封装（字幕轨道正确设置 default，VLC 可显示）
    mkvmerge = "mkvmerge"
    try:
        srt_to_ass(srt_abs, temp_ass)
        cmd = [
            mkvmerge,
            "-o", out_mkv,
            video_path,
            "--language", "0:chi",
            "--default-track", "0:1",
            temp_ass,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=86400)
        if r.returncode == 0:
            print("  已生成 MKV（mkvmerge），字幕轨道已设为默认")
            return True
        if "not found" in str(r.stderr or "").lower() or "No such file" in str(r.stderr or ""):
            pass
    except FileNotFoundError:
        pass
    except Exception:
        pass

    # 方案 2: ffmpeg + ASS（SRT 转 ASS 后封装，ASS 在 MKV 中兼容性更好）
    srt_to_ass(srt_abs, temp_ass)
    print("  使用 ffmpeg 封装 ASS 字幕...")
    cmd_ff = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-i", temp_ass,
        "-map", "0:v", "-map", "0:a", "-map", "1:s",
        "-c:v", "copy", "-c:a", "copy", "-c:s", "copy",
        "-metadata:s:s:0", "language=chi",
        "-disposition:s:0", "+default",
        "-f", "matroska",
        "-loglevel", "error",
        out_mkv,
    ]
    try:
        r = subprocess.run(cmd_ff, capture_output=True, text=True, timeout=86400)
        if r.returncode == 0:
            print("  已生成 MKV，请用 VLC 播放并启用字幕轨道")
            return True
        print(f"  ffmpeg 失败: {r.stderr or r.returncode}")
    except subprocess.TimeoutExpired:
        print("  处理超时")

    # 方案 3: ffmpeg + 原始 SRT
    print("  回退到 SRT 封装...")
    cmd_srt = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-i", srt_abs,
        "-map", "0:v", "-map", "0:a", "-map", "1:s",
        "-c:v", "copy", "-c:a", "copy", "-c:s", "srt",
        "-metadata:s:s:0", "language=chi",
        "-disposition:s:0", "+default",
        "-f", "matroska",
        "-loglevel", "error",
        out_mkv,
    ]
    try:
        r = subprocess.run(cmd_srt, capture_output=True, text=True, timeout=86400)
        if r.returncode == 0:
            print("  已生成 MKV（SRT），可尝试用 VLC 加载同目录下的 .srt 文件播放")
            return True
    except subprocess.TimeoutExpired:
        pass
    return False


def load_progress() -> dict:
    """加载进度"""
    if os.path.exists(PROGRESS_FILE):
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"completed": [], "skip_srt": [], "skip_burn": []}


def save_progress(progress: dict):
    """保存进度"""
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)


def process_one_video(
    client: OpenAI,
    video_path: str,
    progress: dict,
    skip_srt: bool = False,
    skip_burn: bool = False,
    output_dir: str = OUTPUT_DIR,
) -> bool:
    """处理单个视频：提取音频 → 转录 → 翻译 → SRT → 烧录"""
    base = Path(video_path).stem
    audio_path = os.path.join(TEMP_AUDIO_DIR, f"{base}.mp3")
    srt_path = os.path.join(SRT_DIR, f"{base}.srt")
    output_path = os.path.join(output_dir, f"{base}_subtitled.MP4")

    print(f"\n处理: {base}")

    # 1. 提取音频
    if not os.path.exists(audio_path):
        print("  提取音频...")
        if not extract_audio(video_path, audio_path):
            return False
    else:
        print("  使用已有音频")

    # 2. 转录 + 翻译 + SRT
    if not skip_srt and base not in progress.get("skip_srt", []):
        if not os.path.exists(srt_path):
            print("  转录俄语...")
            segments = transcribe_long_audio(client, audio_path, "ru")
            if not segments:
                print("  无有效转录内容")
                return False
            print("  翻译为中文...")
            segments = translate_segments(client, segments, "俄语", "中文")
            print(f"  写入 SRT ({len(segments)} 条)")
            write_srt(segments, srt_path)
        else:
            print("  已有 SRT，跳过")
    else:
        print("  跳过 SRT 生成")

    if not os.path.exists(srt_path):
        print("  缺少 SRT，无法烧录")
        return False

    # 3. 烧录字幕
    out_mkv = os.path.join(output_dir, f"{base}_subtitled.mkv")
    if not skip_burn and base not in progress.get("skip_burn", []):
        if not os.path.exists(output_path) and not os.path.exists(out_mkv):
            print("  烧录字幕到视频（耗时较长）...")
            if not burn_subtitles(video_path, srt_path, output_path):
                return False
        else:
            print("  已有带字幕视频，跳过")
    else:
        print("  跳过烧录")

    progress.setdefault("completed", []).append(base)
    save_progress(progress)
    print(f"  完成: {base}")
    return True


def main():
    parser = argparse.ArgumentParser(description="俄语视频 → 中文字幕翻译")
    parser.add_argument(
        "source",
        nargs="?",
        default=VIDEO_SOURCE_DIR,
        help="视频目录路径或单个视频文件路径（默认使用 config.py 中的路径）",
    )
    parser.add_argument(
        "--skip-srt",
        action="store_true",
        help="跳过 SRT 生成（仅烧录已有字幕）",
    )
    parser.add_argument(
        "--skip-burn",
        action="store_true",
        help="跳过烧录（仅生成 SRT）",
    )
    parser.add_argument(
        "--output",
        default=OUTPUT_DIR,
        help=f"输出目录路径（默认: {OUTPUT_DIR}）",
    )
    args = parser.parse_args()

    output_dir = os.path.abspath(args.output)

    check_ffmpeg()
    ensure_dirs(output_dir)

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        print("错误: 请设置环境变量 OPENAI_API_KEY")
        sys.exit(1)

    client = OpenAI(api_key=api_key)

    source = os.path.abspath(args.source)

    # 传入的是单个文件
    if os.path.isfile(source):
        if not source.lower().endswith(".mp4"):
            print(f"错误: 不是 MP4 文件: {source}")
            sys.exit(1)
        videos = [source]
    # 传入的是目录
    elif os.path.isdir(source):
        videos = get_video_files(source)
    else:
        print(f"错误: 路径不存在: {source}")
        sys.exit(1)

    if not videos:
        print("未找到 MP4 文件")
        sys.exit(0)

    print(f"共 {len(videos)} 个视频待处理")
    progress = load_progress()

    for video_path in videos:
        base = Path(video_path).stem
        if base in progress.get("completed", []):
            print(f"\n跳过已完成: {base}")
            continue
        process_one_video(client, video_path, progress, args.skip_srt, args.skip_burn, output_dir)

    print("\n全部完成。")


if __name__ == "__main__":
    main()
