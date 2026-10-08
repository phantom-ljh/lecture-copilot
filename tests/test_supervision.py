import hashlib
import json
import wave

import pytest

from lecture_copilot.asr.audio import AudioError
from lecture_copilot.asr.collect import AudioFile, AudioFiles
from lecture_copilot.asr.evaluation import (
    EvaluationCorpus,
    EvaluationRuns,
    EvaluationSample,
    fingerprint,
)
from lecture_copilot.asr.supervision import (
    ImportEvidence,
    ReviewRevision,
    ReviewRevisions,
    SourceRange,
    SupervisionPlan,
    adjacent_repetition,
    export,
    text_hash,
    triage,
)


@pytest.fixture
def data(tmp_path):
    samples, files, ranges = [], [], []
    for i in range(2):
        name = f'clip-{i}.wav'
        p = tmp_path / name
        with wave.open(str(p), 'wb') as h:
            h.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            h.writeframes(bytes([i, 0]) * 32000)
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        samples.append(EvaluationSample(sample_id=str(i), audio_sha256=sha,
            duration_seconds=2.0, reference=f'Publisher sentence {i}.', accent='unverified',
            subject='fixture', speaker_id='fixture', provenance={'dataset':'fixture',
            'item':'synthetic', 'permission_note':'synthetic contract evidence only'}))
        files.append(AudioFile(sample_id=str(i), path=name))
        ranges.append(SourceRange(sample_id=str(i), source_start_seconds=i*4.0,
            source_end_seconds=i*4.0+2, cue_count=1, audio_sha256=sha))
    corpus = EvaluationCorpus(corpus_id='fixture', evidence_kind='synthetic', samples=samples)
    mapping = AudioFiles(files=files)
    evidence = ImportEvidence(schema_version='1', kind='public_caption_import',
        source={'source_id':'fixture', 'title':'Synthetic fixture',
            'page_url':'https://example.org/source', 'media_url':'https://example.org/media',
            'captions_url':'https://example.org/captions', 'license_url':'https://example.org/license',
            'license_id':'synthetic', 'attribution':'fixture', 'permission_note':'fixture',
            'usage':'noncommercial-local-training-and-evaluation', 'training_approved':True,
            'subject':'fixture', 'speaker_id':'fixture', 'media_sha256':'a'*64, 'captions_sha256':'b'*64},
        ranges=ranges, corpus_sha256=fingerprint(corpus), audio_files_sha256=fingerprint(mapping),
        reference_reviewed=False, training_performed=False, quality_verified=False,
        split='evaluation-only', transformations=[], limitations=[])
    plan = SupervisionPlan(corpus_sha256=fingerprint(corpus), reference_policy='publisher-caption-accepted',
        decision_note='Synthetic contract test', usage='noncommercial-local-training',
        train_ids=['0'], development_ids=['1'], heldout_media_sha256='a'*64,
        heldout_ranges=[{'sample_id':'heldout','source_start_seconds':100.0,
                        'source_end_seconds':102.0,'cue_count':1,'audio_sha256':'c'*64}])
    return corpus, mapping, evidence, plan, tmp_path


def test_export_accepted_publisher_references_preserves_originals(data):
    corpus, mapping, evidence, plan, root = data
    before = corpus.model_dump_json()
    report = export(corpus, mapping, evidence, plan, root, root/'out')
    manifest = json.loads((root/'out/dataset.json').read_text())
    assert [r['split'] for r in manifest['rows']] == ['train','development']
    assert manifest['rows'][0]['reference_basis'] == 'publisher-caption-accepted'
    assert manifest['rows'][0]['text'] == corpus.samples[0].reference
    assert report['publisher_caption_accepted_samples'] == 2
    assert report['audio_reviewed_samples'] == 0
    assert not report['model_training_performed'] and not report['independent_test_verified']
    assert corpus.model_dump_json() == before
    assert (root/'out/audio/clip-001.wav').read_bytes() == (root/'clip-0.wav').read_bytes()


@pytest.mark.parametrize('change', ['duplicate-split','missing-split','media-permission','stale-hash','overlap','duplicate-mapping','disputed'])
def test_invalid_supervision_rejected_without_output(data, change):
    corpus, mapping, evidence, plan, root = data
    if change == 'duplicate-split': plan.development_ids = ['0']
    if change == 'missing-split': plan.development_ids = ['unknown']
    if change == 'media-permission': evidence.source.training_approved = False
    if change == 'stale-hash': plan.corpus_sha256 = 'c'*64
    if change == 'overlap': plan.heldout_ranges[0].source_start_seconds = 1; plan.heldout_ranges[0].source_end_seconds = 2
    if change == 'duplicate-mapping': mapping.files.append(mapping.files[0])
    if change == 'disputed': plan.disputed_ids = ['0']
    with pytest.raises(ValueError): export(corpus, mapping, evidence, plan, root, root/'out')
    assert not (root/'out').exists()


def review(corpus):
    s = corpus.samples[0]
    return ReviewRevisions(corpus_sha256=fingerprint(corpus), revisions=[ReviewRevision(
        sample_id=s.sample_id, audio_sha256=s.audio_sha256,
        original_reference_sha256=text_hash(s.reference), replacement='Reviewed spoken sentence.',
        reviewer='synthetic fixture reviewer', method='assistant-audio-review',
        reviewed_at='2026-10-08T00:00:00Z', evidence_note='Synthetic contract fixture; no real listening claim')])


def test_disputed_caption_revision_separate_and_source_bound(data):
    corpus, mapping, evidence, plan, root = data
    plan.disputed_ids = ['0']
    revisions = review(corpus)
    report = export(corpus,mapping,evidence,plan,root,root/'out',revisions)
    row = json.loads((root/'out/dataset.json').read_text())['rows'][0]
    assert row['text'] == 'Reviewed spoken sentence.'
    assert row['original_reference'] == corpus.samples[0].reference
    assert row['reference_basis'] == 'assistant-audio-review'
    assert report['audio_reviewed_samples'] == 1


@pytest.mark.parametrize('change', ['corpus','audio','text','duplicate','unknown'])
def test_stale_or_duplicated_review_cannot_override_source(data,change):
    corpus,mapping,evidence,plan,root = data
    revisions = review(corpus)
    if change=='corpus': revisions.corpus_sha256='f'*64
    if change=='audio': revisions.revisions[0].audio_sha256='f'*64
    if change=='text': revisions.revisions[0].original_reference_sha256='f'*64
    if change=='duplicate': revisions.revisions.append(revisions.revisions[0])
    if change=='unknown': revisions.revisions[0].sample_id='unknown'
    with pytest.raises(ValueError): export(corpus,mapping,evidence,plan,root,root/'out',revisions)
    assert not (root/'out').exists()


def test_corrupted_audio_cleaned_and_existing_output_preserved(data):
    corpus,mapping,evidence,plan,root=data
    (root/'clip-1.wav').write_bytes(b'corrupted')
    with pytest.raises(AudioError): export(corpus,mapping,evidence,plan,root,root/'out')
    assert not (root/'out').exists()
    assert not list(root.glob('supervision-*'))
    (root/'out').mkdir()
    (root/'out/keep.txt').write_text('keep')
    with pytest.raises(ValueError): export(corpus,mapping,evidence,plan,root,root/'out')
    assert (root/'out/keep.txt').read_text()=='keep'


def test_repetition_is_a_flag_and_not_a_correction(data):
    corpus,mapping,evidence,_plan,_root=data
    runs=EvaluationRuns(runs=[{'run_id':'fixture','engine':'fixture','model_name':'fixture',
        'engine_version':'1','configuration_note':'synthetic only','predictions':[
            {'sample_id':s.sample_id,'audio_sha256':s.audio_sha256,'status':'completed',
             'raw_text':'the the sentence','inference_seconds':.1} for s in corpus.samples]}])
    before=corpus.model_dump_json()
    report=triage(corpus,mapping,evidence,runs)
    assert len(report['cases'])==2
    assert report['automatic_corrections']==0
    assert report['cases'][0]['flags']['asr_adjacent_repetition']
    assert report['cases'][0]['source_range']['source_start_seconds']==0
    assert corpus.model_dump_json()==before
    assert adjacent_repetition('an algorithm an algorithm')
    assert not adjacent_repetition('an algorithm is a function')
