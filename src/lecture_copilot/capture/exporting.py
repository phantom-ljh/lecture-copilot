"""Raw chunk evidence in sample order, with explicit missing/empty distinctions."""
import json

from lecture_copilot.capture.models import RATE, CaptureDetail
from lecture_copilot.capture.transcripts import ChunkTranscript, Language
from lecture_copilot.sessions.repository import SessionQuota

MAX_EXPORT_BYTES = 32 * 1024 * 1024


class TranscriptExport:
    def __init__(self, capture: CaptureDetail, language: Language, format: str):
        self.capture = capture
        self.language = language
        self.format = format
        self.data = bytearray()
        self.sequence = 0
        self.missing = []
        if format == "json":
            self.write('{"schema_version":"1","kind":"classroom_raw_transcripts",'
                       '"time_basis":"sample_offset_seconds","sample_rate":16000,"capture":')
            self.json(capture.model_dump(mode="json"))
            self.write(',"requested_language":')
            self.json(language)
            self.write(',"transcripts":[')
        else:
            self.write(f"整堂课原始转录\n标题：{capture.title}\n录制 ID：{capture.capture_id}\n"
                       f"录制状态：{capture.state}\n识别语言：{language}\n"
                       "时间为采样音频位置，非课堂墙钟时间；ASR 时间可能不准确。\n"
                       "原文按音频段保存，边界词句未合并、去重、纠错或补全。\n"
                       "中断录制可能缺少未保存声音；JSON 导出保留完整来源与时间戳恢复证据。\n")

    def write(self, text: str):
        block = text.encode("utf-8")
        if len(self.data) + len(block) > MAX_EXPORT_BYTES:
            raise SessionQuota
        self.data.extend(block)

    def json(self, value):
        for text in json.JSONEncoder(ensure_ascii=False, separators=(",", ":"),
                                     allow_nan=False).iterencode(value):
            self.write(text)

    def append(self, transcript: ChunkTranscript | None):
        chunk = self.capture.chunks[self.sequence]
        if transcript is None:
            self.missing.append(self.sequence)
        if self.format == "json":
            if self.sequence:
                self.write(",")
            self.json(transcript.model_dump(mode="json") if transcript else None)
        else:
            self.write(f"\n===== 音频段 {self.sequence + 1} · "
                       f"{chunk.start_sample / RATE:.5f}–"
                       f"{(chunk.start_sample + chunk.sample_count) / RATE:.5f} 秒 =====\n")
            if transcript is None:
                self.write("[尚未保存转录；此处不代表静音]\n")
            else:
                result = transcript.result
                self.write(f"识别来源：{result.engine} / {result.model_name}；"
                           f"检测语言：{result.language}\n")
                if result.timestamp_recovery:
                    self.write("[已恢复时间戳；被拒绝的原始结果请查看 JSON]\n")
                self.write("[原始文字开始]\n")
                self.write(result.raw_text)
                self.write("\n[原始文字结束]\n" if result.raw_text else
                           "[识别结果为空，不代表未转录]\n[原始文字结束]\n")
        self.sequence += 1

    def finish(self) -> bytes:
        if self.sequence != self.capture.chunk_count:
            raise ValueError("incomplete export traversal")
        if self.format == "json":
            self.write('],"missing_sequences":')
            self.json(self.missing)
            self.write(',"completed_count":')
            self.json(self.sequence - len(self.missing))
            self.write(",\"complete\":")
            self.json(not self.missing)
            self.write("}")
        else:
            self.write(f"\n已保存转录：{self.sequence - len(self.missing)} / {self.sequence} 段。\n")
        return bytes(self.data)
