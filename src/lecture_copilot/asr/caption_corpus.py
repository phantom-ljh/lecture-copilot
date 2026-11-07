"""Import reviewed-source local media and plain WebVTT as provisional ASR references."""
import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import wave
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field

from lecture_copilot.asr.collect import AudioFile, AudioFiles
from lecture_copilot.asr.evaluation import (
    EvaluationCorpus,
    EvaluationSample,
    Provenance,
    StrictModel,
    fingerprint,
    read_model,
)


class CaptionSource(StrictModel):
    schema_version: Literal['1'] = '1'
    source_id: str = Field(pattern=r'^[a-z0-9-]{1,80}$')
    title: str = Field(min_length=1, max_length=200)
    page_url: str = Field(pattern=r'^https://', max_length=500)
    media_url: str = Field(pattern=r'^https://', max_length=500)
    captions_url: str = Field(pattern=r'^https://', max_length=500)
    license_url: str = Field(pattern=r'^https://', max_length=500)
    license_id: str = Field(min_length=1, max_length=80)
    attribution: str = Field(min_length=1, max_length=300)
    permission_note: str = Field(min_length=1, max_length=400)
    usage: Literal['noncommercial-local-evaluation', 'noncommercial-local-training-and-evaluation']
    training_approved: bool = Field(default=False, strict=True)
    reference_reviewed: Literal[False] = False
    language: Literal['en'] = 'en'
    subject: str = Field(min_length=1, max_length=80)
    accent: Literal['unverified'] = 'unverified'
    speaker_id: str = Field(min_length=1, max_length=200)
    media_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    captions_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


def timestamp(value: str) -> float:
    if not re.fullmatch(r'\d{2,3}:\d{2}:\d{2}\.\d{3}', value):
        raise ValueError('expected HH:MM:SS.mmm timestamp')
    hours, minutes, seconds = value.split(':')
    if int(minutes) >= 60 or float(seconds) >= 60:
        raise ValueError('invalid timestamp')
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse_vtt(data: bytes) -> list[Cue]:
    """Intentionally narrow: preserve labels/markup rather than silently clean references."""
    if len(data) > 4 * 1024 * 1024:
        raise ValueError('captions exceed 4 MiB')
    text = data.decode('utf-8-sig').replace('\r\n', '\n')
    blocks = re.split(r'\n\s*\n', text.strip())
    if not blocks or blocks.pop(0) != 'WEBVTT':
        raise ValueError('expected plain WEBVTT header')
    cues = []
    for block in blocks:
        lines = block.splitlines()
        if '-->' not in lines[0]:
            lines = lines[1:]  # Optional cue identifier.
        if len(lines) < 2 or ' --> ' not in lines[0]:
            raise ValueError('unsupported caption block')
        parts = lines[0].split(' --> ')
        if len(parts) != 2:
            raise ValueError('invalid cue timing')
        start, end = map(timestamp, parts)
        reference = '\n'.join(lines[1:])
        if (end <= start or (cues and start < cues[-1].end)
                or not reference.strip() or len(reference) > 20000 or '\x00' in reference
                or '<' in reference or '>' in reference or '&' in reference):
            raise ValueError('overlapping, empty, or marked-up cues need explicit review')
        cues.append(Cue(start, end, reference))
        if len(cues) > 20000:
            raise ValueError('too many cues')
    if not cues:
        raise ValueError('no captions')
    return cues


def select_cues(cues: list[Cue], start: float, seconds: float) -> list[Cue]:
    if not math.isfinite(start) or start < 0 or not math.isfinite(seconds) or not 1 <= seconds <= 30:
        raise ValueError('start must be nonnegative; clip budget must be 1–30 seconds')
    chosen = []
    for cue in cues:
        if cue.start < start:
            continue
        if cue.end - (chosen[0].start if chosen else cue.start) > seconds:
            break
        chosen.append(cue)
    if not chosen:
        raise ValueError('no complete cues in selected range')
    return chosen


def file_hash(path: Path, limit: int) -> str:
    digest = hashlib.sha256()
    total = 0
    with path.open('rb') as handle:
        while chunk := handle.read(1024 * 1024):
            total += len(chunk)
            if total > limit:
                raise ValueError('source exceeds size budget')
            digest.update(chunk)
    if not total:
        raise ValueError('empty source')
    return digest.hexdigest()


def extract(media: Path, destination: Path, start: float, end: float) -> float:
    executable = shutil.which('ffmpeg')
    if not executable:
        raise ValueError('FFmpeg is required')
    subprocess.run([
        executable, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror',
        '-protocol_whitelist', 'file,pipe', '-threads', '1', '-ss', str(start),
        '-i', str(media.resolve()), '-t', str(end - start), '-map', '0:a:0', '-vn',
        '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', '-threads', '1', '-n',
        str(destination),
    ], check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with wave.open(str(destination), 'rb') as audio:
        frames = audio.getnframes()
        if (audio.getnchannels() != 1 or audio.getsampwidth() != 2
                or audio.getframerate() != 16000 or audio.getcomptype() != 'NONE'
                or len(audio.readframes(frames)) != frames * 2):
            raise ValueError('invalid extracted PCM audio')
    duration = frames / 16000
    if abs(duration - (end - start)) > .02:
        raise ValueError('media is truncated or captions are outside its duration')
    return duration


def build(source: CaptionSource, media: Path, captions: Path, output: Path,
          starts: list[float], seconds: float = 30) -> dict:
    if not 1 <= len(starts) <= 128:
        raise ValueError('select 1–128 clips')
    if output.exists():
        raise ValueError('output directory must be new')
    if file_hash(media, 512 * 1024 * 1024) != source.media_sha256:
        raise ValueError('media hash does not match reviewed source')
    if file_hash(captions, 4 * 1024 * 1024) != source.captions_sha256:
        raise ValueError('caption hash does not match reviewed source')
    with captions.open('rb') as handle:
        caption_data = handle.read(4 * 1024 * 1024 + 1)
    if hashlib.sha256(caption_data).hexdigest() != source.captions_sha256:
        raise ValueError('captions changed while importing')
    cues = parse_vtt(caption_data)
    selections = [select_cues(cues, start, seconds) for start in starts]
    ordered = sorted(selections, key=lambda group: group[0].start)
    if any(b[0].start < a[-1].end for a, b in pairwise(ordered)):
        raise ValueError('sample ranges must not overlap')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='caption-corpus-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'corpus'
        stage.mkdir()
        samples, files, ranges = [], [], []
        for index, selected in enumerate(selections):
            identifier = f'clip-{index + 1:03d}'
            filename = identifier + '.wav'
            start, end = selected[0].start, selected[-1].end
            duration = extract(media, stage / filename, start, end)
            sample = EvaluationSample(
                sample_id=identifier, audio_sha256=file_hash(stage / filename, 2 * 1024 * 1024),
                duration_seconds=duration, reference='\n'.join(cue.text for cue in selected),
                accent=source.accent, subject=source.subject, speaker_id=source.speaker_id,
                provenance=Provenance(dataset=source.source_id,
                    item=f'{source.page_url}#t={start:.3f},{end:.3f}',
                    permission_note=source.permission_note + '; subtitle reference UNREVIEWED'),
            )
            samples.append(sample)
            files.append(AudioFile(sample_id=identifier, path=filename))
            ranges.append({'sample_id': identifier, 'source_start_seconds': start,
                           'source_end_seconds': end, 'cue_count': len(selected),
                           'audio_sha256': sample.audio_sha256})
        if file_hash(media, 512 * 1024 * 1024) != source.media_sha256:
            raise ValueError('media changed while importing')
        corpus = EvaluationCorpus(corpus_id=source.source_id, evidence_kind='public', samples=samples)
        mapping = AudioFiles(files=files)
        report = {'schema_version': '1', 'kind': 'public_caption_import',
                  'source': source.model_dump(mode='json'), 'ranges': ranges,
                  'corpus_sha256': fingerprint(corpus), 'audio_files_sha256': fingerprint(mapping),
                  'reference_reviewed': False, 'training_performed': False,
                  'quality_verified': False, 'split': 'evaluation-only',
                  'transformations': ['whole cue selection', 'cue text joined with newline',
                                      'audio resampled to mono 16000 Hz PCM16'],
                  'limitations': ['speaker and sound labels retained; manually review before scoring',
                                  'single lecture; accent unverified; not classroom endurance evidence']}
        for name, value in [('corpus.json', corpus.model_dump(mode='json')),
                            ('audio-files.json', mapping.model_dump(mode='json')),
                            ('import-report.json', report)]:
            (stage / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n',
                                      encoding='utf-8')
        # A failed import never leaves a usable-looking partial corpus.
        stage.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--media', required=True, type=Path)
    parser.add_argument('--captions', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--start', required=True, type=float, action='append')
    parser.add_argument('--clip-seconds', type=float, default=30)
    args = parser.parse_args()
    try:
        report = build(read_model(args.source, CaptionSource), args.media, args.captions,
                       args.output_dir, args.start, args.clip_seconds)
    except (ValueError, OSError, subprocess.SubprocessError, wave.Error) as exc:
        parser.exit(1, f'Caption import failed ({type(exc).__name__}); check local source and ranges.\n')
    print(json.dumps({'samples': len(report['ranges']), 'reference_reviewed': False,
                      'training_performed': False}))


if __name__ == '__main__':
    main()
