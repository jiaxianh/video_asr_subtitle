"""
视频字幕翻译项目配置
"""
import os

# 项目根目录
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))

# 视频源目录（可修改为本地路径或外部存储路径）
VIDEO_SOURCE_DIR = "/Volumes/UBUNTU 16_0/1.31用户采访/1.31 半身（纯访谈）"

# 输出目录（相对于项目根目录）
SRT_DIR = os.path.join(PROJECT_ROOT, "srt")
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "output")
TEMP_AUDIO_DIR = os.path.join(PROJECT_ROOT, "temp_audio")

# 进度记录文件（支持断点续处理）
PROGRESS_FILE = os.path.join(PROJECT_ROOT, "progress.json")

# Whisper API 限制 25MB
WHISPER_MAX_FILE_MB = 25
# 每段音频约 10 分钟（16kHz 64kbps MP3 约 4.8MB/10min）
AUDIO_SEGMENT_MINUTES = 10
