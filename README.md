# 俄语视频中文字幕翻译

将俄语采访视频的语音转录并翻译为中文，生成 SRT 字幕文件和带字幕的视频。

## 环境要求

- Python 3.9+
- **ffmpeg**（必须）: 请先安装 `brew install ffmpeg`。若 brew 权限有问题，可执行：
  `sudo chown -R $(whoami) /opt/homebrew` 后再安装
- OpenAI API Key（需设置环境变量 `OPENAI_API_KEY`）

## 安装

```bash
pip install -r requirements.txt
```

## 配置

编辑 `config.py` 中的 `VIDEO_SOURCE_DIR`，设置为视频所在目录路径。

## 使用

```bash
# 设置 API Key
export OPENAI_API_KEY="sk-xxx"

# 处理指定目录下的所有 MP4 视频
python3 subtitle_translator.py /path/to/videos

# 处理单个视频文件
python3 subtitle_translator.py /path/to/video.mp4

# 使用默认目录（config.py 中配置）
python3 subtitle_translator.py

# 仅生成 SRT，不烧录视频
python3 subtitle_translator.py /path/to/videos --skip-burn

# 仅烧录已有 SRT 到视频
python3 subtitle_translator.py /path/to/videos --skip-srt

# 指定输出目录
python3 subtitle_translator.py /path/to/videos --output /path/to/output
```

## 输出

- `srt/`：中文 SRT 字幕文件
- `output/`：带字幕的视频（`.mkv` 格式，内嵌 SRT 轨道，中文字幕兼容性好）
- `temp_audio/`：中间音频文件（可删除）

**播放说明**：推荐使用 VLC 播放 MKV 文件，在播放器中启用字幕轨道即可显示中文。

## 断点续处理

进度保存在 `progress.json`，中断后重新运行会跳过已完成的视频。
