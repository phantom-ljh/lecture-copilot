"""Text-free, source-bound caption comparison during natural audio replay."""
import copy
import hashlib
import io
import math
import wave
from pathlib import Path

from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.asr.caption_corpus import CaptionSource, parse_vtt
from lecture_copilot.asr.evaluation import read_model


class CaptionReference:
    def __init__(self, cues, frames, chunk_seconds, offset=0):
        if (not math.isfinite(offset) or offset < 0 or not 0 < frames <= 16000 * 3600
                or chunk_seconds not in (10, 15, 30) or not cues
                or offset + frames / 16000 > cues[-1].end):
            raise ValueError('caption timeline must cover bounded audio')
        self.references = []
        self.items = []
        self.attempts = 0
        self.source = None
        for start in range(0, frames, chunk_seconds * 16000):
            samples = min(chunk_seconds * 16000, frames - start)
            left, right = offset + start / 16000, offset + (start + samples) / 16000
            selected = [c for c in cues if left <= (c.start + c.end) / 2 < right]
            words = normalize(' '.join(c.text for c in selected)).split()
            if len(words) > 2000:
                raise ValueError('caption window exceeds scoring budget')
            self.references.append(words)
            self.items.append({'sequence': len(self.items), 'sample_count': samples,
                'reference_words': len(words), 'caption_cues': len(selected),
                'boundary_crossing_cues': sum(c.start < left or c.end > right for c in selected),
                'status': 'not_attempted', 'errors': None})

    def snapshot(self):
        completed = [item for item in self.items if item['status'] == 'completed']
        totals = {key: sum(item['errors'][key] for item in completed)
                  for key in ('reference_units', 'substitutions', 'deletions', 'insertions')}
        count = totals['reference_units']
        return {'schema_version': '1', 'scope': 'segmented_publisher_caption_comparison',
            'assignment_policy': 'cue-midpoint-half-open-v1', 'source': copy.deepcopy(self.source),
            'personally_audio_reviewed': False, 'translation_quality_verified': False,
            'expected_chunks': len(self.items), 'scored_chunks': len(completed),
            'failed_chunks': sum(item['status'] == 'failed' for item in self.items),
            'interrupted_chunks': sum(item['status'] == 'interrupted' for item in self.items),
            'counts': totals,
            'segmented_word_error_rate': sum(totals[k] for k in
                ('substitutions', 'deletions', 'insertions')) / count if count else None,
            'chunks': copy.deepcopy(self.items),
            'note': '官方字幕比较，按字幕中点归属分段；切句及字幕差异会影响分数。非整段全局 WER、非人工核验准确率。评分开销包含在 ASR 服务等待中。'}


def load(captions, source_path, frames, chunk_seconds, offset=0):
    source = read_model(Path(source_path), CaptionSource)
    with Path(captions).open('rb') as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    if hashlib.sha256(data).hexdigest() != source.captions_sha256:
        raise ValueError('caption source hash mismatch')
    reference = CaptionReference(parse_vtt(data), frames, chunk_seconds, offset)
    reference.source = {'source_id': source.source_id, 'page_url': source.page_url,
        'attribution': source.attribution, 'license_id': source.license_id,
        'captions_sha256': source.captions_sha256, 'declared_media_sha256': source.media_sha256,
        'media_hash_verified_by_replay': False, 'audio_offset_seconds': offset,
        'audio_duration_seconds': frames / 16000}
    return reference


class ScoringASR:
    def __init__(self, service, reference):
        self.service, self.reference = service, reference

    def transcribe(self, filename, data, language):
        reference = self.reference
        sequence = reference.attempts
        if sequence >= len(reference.items):
            raise ValueError('unexpected replay chunk')
        item = reference.items[sequence]
        with wave.open(io.BytesIO(data)) as audio:
            if audio.getnframes() != item['sample_count']:
                raise ValueError('caption/audio window mismatch')
        reference.attempts += 1
        try:
            result = self.service.transcribe(filename, data, language)
            measured = errors(reference.references[sequence], normalize(result.raw_text).split())
            item['errors'] = measured.model_dump()
            item['status'] = 'completed'
            return result
        except KeyboardInterrupt:
            item['status'] = 'interrupted'
            raise
        except Exception:
            item['status'] = 'failed'
            raise
