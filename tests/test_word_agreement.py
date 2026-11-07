import hashlib
import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture import wav
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.preview import get_preview_runtime
from lecture_copilot.asr.models import TranscriptionResult, TranscriptSegment, TranscriptWord
from lecture_copilot.capture.preview import PreviewRuntime
from lecture_copilot.capture.word_agreement import WordAgreementTracker
from lecture_copilot.config import settings
from lecture_copilot.main import app
from lecture_copilot.translation.models import text_hash


def raw(seconds=3, texts=(' Revenue', ' increased', ' today'), starts=(0.3,0.8,1.3)):
    value = FakeASR().transcribe('preview.wav', wav(seconds*16000), 'en')
    value.words = [TranscriptWord(text=t, start_seconds=a, end_seconds=a+0.3, probability=0.9)
                   for t,a in zip(texts,starts)]
    value.raw_text = ''.join(texts)
    value.segments = [TranscriptSegment(start_seconds=0, end_seconds=seconds, text=value.raw_text)]
    return TranscriptionResult.model_validate(value.model_dump())


def observe(tracker, current, previous, start=0, session='one'):
    return tracker.observe(current,start,session,previous.source.sha256,text_hash(previous.raw_text))


def test_two_window_prefix_preserves_changed_tail_and_raw():
    tracker=WordAgreementTracker();first=raw();second=raw(6,texts=(' Revenue',' increased',' yesterday'))
    initial=tracker.observe(first,0,'one')
    assert initial.matched_word_count == 0
    agreed=observe(tracker,second,first)
    assert agreed.matched_word_count == 2 and agreed.consistent_prefix == ' Revenue increased'
    assert agreed.pending_text == ' yesterday'
    assert agreed.consistent_prefix + agreed.pending_text == second.raw_text
    assert second.corrected_text is None and first.raw_text == ' Revenue increased today'


@pytest.mark.parametrize('damage',['source','text','session','gap','repeat','expired'])
def test_missing_or_stale_acknowledgement_never_confirms(monkeypatch,damage):
    from lecture_copilot.capture import word_agreement as module
    clock=[100.0];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    tracker=WordAgreementTracker();first=raw();tracker.observe(first,0,'one')
    if damage=='expired':clock[0]+=30
    second=raw(3 if damage=='repeat' else 6)
    a=tracker.observe(second,48000 if damage=='gap' else 0,'other' if damage=='session' else 'one',
                      'f'*64 if damage=='source' else first.source.sha256,
                      'f'*64 if damage=='text' else text_hash(first.raw_text))
    assert a.matched_word_count == 0 and a.previous_source_sha256 is None


@pytest.mark.parametrize('damage',['low_probability','timestamp_drift','previous_end','current_edge'])
def test_uncertain_or_unshared_words_stay_pending(damage):
    tracker=WordAgreementTracker();first=raw();tracker.observe(first,0,'one');second=raw(6)
    if damage=='low_probability':second.words[0].probability=0.49
    if damage=='timestamp_drift':second.words[0].start_seconds=0.81;second.words[0].end_seconds=1.11
    if damage=='previous_end':second.words[0].end_seconds=3.01
    if damage=='current_edge':second.words[0].end_seconds=5.7
    a=observe(tracker,second,first)
    assert a.matched_word_count == 0 and a.pending_text == second.raw_text


def test_rolling_window_uses_absolute_word_times():
    tracker=WordAgreementTracker();first=raw(6,starts=(3.1,3.5,4.0));tracker.observe(first,0,'one')
    second=raw(9,starts=(0.1,0.5,1.0));a=observe(tracker,second,first,start=48000)
    assert a.matched_word_count == 3
    tracker.clear();assert tracker.previous is None


def test_interleaved_sessions_never_reuse_other_clients_words():
    tracker = WordAgreementTracker()
    first = raw()
    tracker.observe(first, 0, 'alice')
    tracker.observe(first, 0, 'bob')
    result = observe(tracker, raw(6), first, session='alice')
    assert result.matched_word_count == 0
    assert result.previous_source_sha256 is None


def test_oversized_hypothesis_discards_previous_state():
    tracker = WordAgreementTracker()
    first = raw()
    tracker.observe(first, 0, 'one')
    long = raw(6, texts=(' word',) * 257, starts=(0.1,) * 257)
    result = observe(tracker, long, first)
    assert result.pending_text == long.raw_text
    assert result.matched_word_count == 0
    assert tracker.previous is None


@pytest.mark.parametrize('damage',['text','order','overrun','probability','nan'])
def test_aligned_word_contract_rejects_fabricated_text_or_bad_bounds(damage):
    data=raw().model_dump()
    if damage=='text':data['words'][0]['text']='invented'
    if damage=='order':data['words'][1]['start_seconds']=0.1
    if damage=='overrun':data['words'][0]['end_seconds']=3.01
    if damage=='probability':data['words'][0]['probability']=1.01
    if damage=='nan':data['words'][0]['start_seconds']=float('nan')
    with pytest.raises(ValueError):TranscriptionResult.model_validate(data)


def test_preview_api_acknowledged_agreement_is_ephemeral_and_bound_in_both_frames(monkeypatch,tmp_path):
    value=object.__new__(PreviewRuntime)
    value.asr=SimpleNamespace(transcribe=lambda filename,content,language:raw((len(content)-44)//32000))
    value.translator=FakeTranslator();value._slot=threading.BoundedSemaphore(1)
    value.agreement_enabled=True;value.agreement_tracker=WordAgreementTracker()
    monkeypatch.setitem(app.dependency_overrides,get_preview_runtime,lambda:value)
    monkeypatch.setattr(settings,'session_database_path',tmp_path/'archive.sqlite3')
    session=str(uuid4());previous=None
    with TestClient(app) as client:
        for seconds in (3,6):
            content=wav(seconds*16000);params={'stream':'true','preview_session':session,
                'window_sha256':hashlib.sha256(content).hexdigest()}
            if previous:
                params.update(previous_source_sha256=previous['transcription']['source']['sha256'],
                              previous_text_sha256=text_hash(previous['transcription']['raw_text']))
            response=client.post('/api/v1/audio/preview',params=params,content=content,
                                 headers={'Content-Type':'audio/wav'})
            assert response.status_code==200
            import json
            frames=[json.loads(line)['value'] for line in response.text.splitlines()]
            assert frames[0]['agreement']==frames[1]['agreement']
            assert frames[1]['agreement']['matched_word_count']==(0 if seconds==3 else 3)
            previous=frames[-1]
    assert not (tmp_path/'archive.sqlite3').exists()
