"""Bounded snapshot export with full source evidence and sample-relative positions."""
from lecture_copilot.capture.exporting import TranscriptExport
from lecture_copilot.capture.models import RATE


class NotesExport(TranscriptExport):
    def __init__(self, capture, language, format):
        self.capture, self.language, self.format = capture, language, format
        self.data = bytearray()
        self.sequence = 0
        self.counts = dict.fromkeys(('missing_transcript', 'pending', 'completed'), 0)
        if format == 'json':
            self.write('{"schema_version":"1","kind":"classroom_extractive_notes",'
                       '"time_basis":"sample_offset_seconds","sample_rate":16000,"capture":')
            self.json(capture.model_dump(mode='json'))
            self.write(',"requested_language":')
            self.json(language)
            self.write(',"entries":[')
        else:
            self.write(f'课堂原文摘录\n标题：{capture.title}\n录制 ID：{capture.capture_id}\n'
                       f'录制状态：{capture.state}\n识别语言：{language}\n'
                       '每段最多选择六条原句，未入选内容不代表不重要；不保证覆盖全部知识点。\n'
                       '时间为采样音频位置；ASR 原文及时间未经人工核实。\n'
                       '中断录制可能缺少未保存声音。JSON 保留完整转录与来源证据。\n')

    def append(self, transcript, notes):
        chunk = self.capture.chunks[self.sequence]
        state = 'completed' if notes else 'pending' if transcript else 'missing_transcript'
        self.counts[state] += 1
        highlights = [] if notes is None else [
            {'segment_index': h.segment_index,
             'start_seconds': chunk.start_sample / RATE + h.start_seconds,
             'end_seconds': chunk.start_sample / RATE + h.end_seconds,
             'text': h.text} for h in notes.result.highlights]
        if self.format == 'json':
            if self.sequence:
                self.write(',')
            self.json({'sequence': self.sequence, 'state': state,
                       'transcript': transcript.model_dump(mode='json') if transcript else None,
                       'notes': notes.model_dump(mode='json') if notes else None,
                       'classroom_highlights': highlights})
        else:
            self.write(f'\n===== 音频段 {self.sequence + 1} · {chunk.start_sample / RATE:.5f} 秒起 =====\n')
            if notes is None:
                self.write('[尚未保存转录；不代表静音]\n' if transcript is None else '[已有原文，尚未生成摘录]\n')
            else:
                self.write(f'可选原句：{notes.result.eligible_segment_count}；'
                           f'未入选：{notes.result.omitted_segment_count}\n')
                if not highlights:
                    self.write('[无可摘录原句；请查看 JSON 中的原文与警告]\n')
                if 'timestamp_recovery' in notes.result.warnings:
                    self.write('[时间戳经过恢复，定位需复核]\n')
                for h in highlights:
                    self.write(f'[{h["start_seconds"]:.5f}–{h["end_seconds"]:.5f} 秒 · '
                               f'原句索引 {h["segment_index"]}]\n{h["text"]}\n')
        self.sequence += 1

    def finish(self):
        if self.sequence != self.capture.chunk_count:
            raise ValueError('incomplete export traversal')
        if self.format == 'json':
            self.write('],"counts":')
            self.json(self.counts)
            self.write('}')
        else:
            self.write(f'\n已生成摘录：{self.counts["completed"]} / {self.sequence} 段。\n')
        return bytes(self.data)
