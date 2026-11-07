"""Bounded bilingual evidence snapshots; ASR and translation remain separate."""
from lecture_copilot.capture.exporting import TranscriptExport
from lecture_copilot.capture.translations import eligibility

LABELS = {'missing_transcript': '尚未转录', 'empty': '原始识别为空',
          'unsupported_language': '仅支持英语译为简体中文',
          'unsupported_text': '原文超出翻译长度或字符限制',
          'pending': '尚未保存译文', 'completed': '已有译文'}


class BilingualExport(TranscriptExport):
    def __init__(self, capture, language, format):
        self.capture, self.language, self.format = capture, language, format
        self.sequence = 0
        self.data = bytearray()
        self.counts = dict.fromkeys(LABELS, 0)
        if format == 'json':
            self.write('{"schema_version":"1","kind":"classroom_bilingual_transcripts",'
                       '"sample_rate":16000,"time_basis":"sample_offset_seconds","capture":')
            self.json(capture.model_dump(mode='json'))
            self.write(',"requested_language":'); self.json(language)
            self.write(',"entries":[')
        else:
            self.write(f'整堂课原文与简体中文译文\n标题：{capture.title}\n录制 ID：{capture.capture_id}\n'
                       f'录制状态：{capture.state}\n识别语言集合：{language}\n'
                       '时间为采样位置，ASR 与机器翻译可能不准确；原文未经纠错。\n'
                       '中断录制可能缺少声音；词句边界未合并或补全；音频需单独下载。\n')

    def append(self, transcript, translation):
        state = 'completed' if translation else eligibility(transcript)
        self.counts[state] += 1
        chunk = self.capture.chunks[self.sequence]
        if self.format == 'json':
            if self.sequence: self.write(',')
            self.json({'sequence': self.sequence, 'state': state,
                       'transcript': transcript.model_dump(mode='json') if transcript else None,
                       'translation': translation.model_dump(mode='json') if translation else None})
        else:
            self.write(f'\n===== 音频段 {self.sequence + 1} · {chunk.start_sample / 16000:.5f}–'
                       f'{(chunk.start_sample + chunk.sample_count) / 16000:.5f} 秒 =====\n'
                       f'状态：{LABELS[state]}\n')
            if transcript:
                self.write('[原始文字开始]\n' + transcript.result.raw_text + '\n[原始文字结束]\n')
                if transcript.result.timestamp_recovery:
                    self.write('[时间戳已恢复；完整原始证据见 JSON]\n')
            if translation:
                self.write('[简体中文机器译文开始]\n' + translation.result.translated_text
                           + '\n[简体中文机器译文结束]\n')
                if any(c.decode_recovery for c in translation.result.chunks):
                    self.write('[译文已分句恢复，请核对术语和句意]\n')
                if translation.result.numeric_review.requires_review:
                    self.write('[数字表面值未完全对应，请人工核对；此提示不代表语义准确性结论]\n')
        self.sequence += 1

    def finish(self):
        if self.sequence != self.capture.chunk_count:
            raise ValueError('incomplete export')
        if self.format == 'json':
            self.write('],"counts":'); self.json(self.counts); self.write('}')
        else:
            self.write('\n' + '；'.join(f'{LABELS[state]}：{count}' for state, count in self.counts.items()) + '\n')
        return bytes(self.data)
