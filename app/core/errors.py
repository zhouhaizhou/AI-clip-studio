USER_MESSAGES = {
    "INPUT_NOT_FOUND": "源视频不存在或无法访问，请重新上传。",
    "INPUT_UNSUPPORTED_FORMAT": "当前视频格式暂不支持，请上传 MP4 或 MOV。",
    "INPUT_TOO_LONG": "当前视频超过本阶段处理时长限制，请裁短后上传。",
    "MEDIA_NO_AUDIO": "没有检测到音轨，无法生成字幕和高光，请换文件。",
    "FFPROBE_FAILED": "视频探测失败，可重试或更换文件。",
    "AUDIO_EXTRACT_FAILED": "音频提取失败，可以重试。",
    "ASR_FAILED": "转写失败，可以重试一次。",
    "LLM_SCHEMA_INVALID": "高光分析结果异常，系统会自动重试。",
    "HIGHLIGHT_EMPTY": "没有找到足够适合短视频的片段，请调整内容类型或换视频。",
    "CROP_FAILED": "裁切分析失败，已回退居中裁切。",
    "RENDER_FAILED": "视频渲染失败，可以重新生成。",
    "STORAGE_WRITE_FAILED": "产物写入失败，可以重试。",
    "TASK_CANCELLED": "任务已取消。",
}


def user_message(code: str) -> str:
    return USER_MESSAGES.get(code, "处理失败，请重试。")


class AcsError(Exception):
    def __init__(self, code: str, message: str = ""):
        self.code = code
        self.message = message or code
        self.user_message = user_message(code)
        super().__init__(f"{code}: {self.message}")
