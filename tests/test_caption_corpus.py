import hashlib
import json
import shutil
import subprocess
import wave

import pytest

from lecture_copilot.asr.caption_corpus import CaptionSource, build, parse_vtt, select_cues
from lecture_copilot.asr.collect import AudioFiles, read_audio
from lecture_copilot.asr.evaluation import EvaluationCorpus

VTT = b'WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nSPEAKER: Hello.\n\n00:00:01.000 --> 00:00:02.000\nA second line.\n'


def source(media, captions):
    return CaptionSource(source_id='fixture', title='Synthetic fixture',
        page_url='https://example.org/source', media_url='https://example.org/media',
        captions_url='https://example.org/captions', license_url='https://example.org/license',
        license_id='synthetic-test-only', attribution='Synthetic fixture',
        permission_note='Synthetic contract fixture; not public model evidence',
        usage='noncommercial-local-evaluation', subject='fixture', speaker_id='fixture',
        media_sha256=hashlib.sha256(media.read_bytes()).hexdigest(),
        captions_sha256=hashlib.sha256(captions.read_bytes()).hexdigest())


def inputs(tmp_path):
    media = tmp_path / 'source.wav'
    with wave.open(str(media), 'wb') as handle:
        handle.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        handle.writeframes(b'\x01\x00' * 32000)
    captions = tmp_path / 'captions.vtt'
    captions.write_bytes(VTT)
    return media, captions, source(media, captions)


def test_whole_cues_preserve_labels_and_line_breaks():
    cues = parse_vtt(VTT.replace(b'SPEAKER: Hello.', b'SPEAKER: Hello.\n[LAUGHTER]'))
    assert cues[0].text == 'SPEAKER: Hello.\n[LAUGHTER]'
    assert select_cues(cues, .5, 1) == [cues[1]]
    assert select_cues(cues, 0, 1) == [cues[0]]


@pytest.mark.parametrize('bad', [
    b'not VTT', b'WEBVTT\n\nNOTE something',
    VTT.replace(b'00:00:01.000 -->', b'00:00:00.500 -->'),
    VTT.replace(b'00:00:02.000', b'00:60:02.000'),
    VTT.replace(b'Hello.', b'<b>Hello.</b>'),
    VTT.replace(b'Hello.', b'Hello &amp; goodbye'),
    VTT.replace(b'00:00:01.000\nSPEAKER', b'00:00:00.000\nSPEAKER'),
    b'WEBVTT\n\n', b'x' * (4 * 1024 * 1024 + 1),
])
def test_reject_ambiguous_or_unbounded_captions(bad):
    with pytest.raises(ValueError):
        parse_vtt(bad)


@pytest.mark.parametrize('start,seconds', [(float('nan'), 1), (0, float('inf')), (-1, 2), (0, 31), (9, 1)])
def test_invalid_ranges(start, seconds):
    with pytest.raises(ValueError):
        select_cues(parse_vtt(VTT), start, seconds)


def test_hash_mismatch_and_overlap_create_no_output(tmp_path):
    media, captions, catalog = inputs(tmp_path)
    output = tmp_path / 'out'
    with pytest.raises(ValueError, match='overlap'):
        build(catalog, media, captions, output, [0, .5], 2)
    captions.write_bytes(VTT + b'\n')
    with pytest.raises(ValueError, match='caption hash'):
        build(catalog, media, captions, output, [0], 2)
    assert not output.exists()


def test_failure_cleans_stage(tmp_path, monkeypatch):
    media, captions, catalog = inputs(tmp_path)
    output = tmp_path / 'out'
    def fail(*args):
        raise subprocess.TimeoutExpired('ffmpeg', 60)
    monkeypatch.setattr('lecture_copilot.asr.caption_corpus.extract', fail)
    with pytest.raises(subprocess.TimeoutExpired):
        build(catalog, media, captions, output, [0], 2)
    assert not output.exists()
    assert not list(tmp_path.glob('caption-corpus-*'))


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='FFmpeg unavailable')
def test_real_extraction_collect_compatible_and_no_overwrite(tmp_path):
    media, captions, catalog = inputs(tmp_path)
    output = tmp_path / 'out'
    report = build(catalog, media, captions, output, [0], 2)
    corpus = EvaluationCorpus.model_validate_json((output / 'corpus.json').read_text())
    mapping = AudioFiles.model_validate_json((output / 'audio-files.json').read_text())
    assert read_audio(output.resolve(), mapping.files[0], corpus.samples[0])
    assert corpus.samples[0].reference == 'SPEAKER: Hello.\nA second line.'
    assert corpus.samples[0].duration_seconds == 2
    assert 'UNREVIEWED' in corpus.samples[0].provenance.permission_note
    assert not report['training_performed'] and not report['reference_reviewed']
    assert report['ranges'][0]['source_end_seconds'] == 2
    assert json.loads((output / 'import-report.json').read_text()) == report
    with pytest.raises(ValueError, match='new'):
        build(catalog, media, captions, output, [0], 2)


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='FFmpeg unavailable')
def test_truncated_media_is_not_a_valid_corpus(tmp_path):
    media, captions, _ = inputs(tmp_path)
    captions.write_bytes(VTT.replace(b'00:00:02.000', b'00:00:03.000'))
    with pytest.raises(ValueError, match='truncated'):
        build(source(media, captions), media, captions, tmp_path / 'out', [0], 3)
    assert not (tmp_path / 'out').exists()
