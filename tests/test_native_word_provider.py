import sys
from functools import partial
from types import SimpleNamespace

import pytest
from test_capture import wav

from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.warm_worker import serve_aligned_preview_worker


@pytest.mark.parametrize('damage',[None,'missing','text','range','probability'])
def test_native_words_are_opt_in_exact_and_never_invented(tmp_path,monkeypatch,damage):
    for name in ('model.bin','config.json','tokenizer.json'):
        (tmp_path/name).write_bytes(b'fixture')
    calls=[]
    class Model:
        supported_languages=('en',)
        def __init__(self,*args,**kwargs):pass
        def transcribe(self,samples,**kwargs):
            calls.append(kwargs)
            word=SimpleNamespace(start=0.2,end=0.7,word=' Hello',probability=0.9)
            if damage=='text':word.word=' fabricated'
            if damage=='range':word.end=3.1
            if damage=='probability':word.probability=1.1
            words=None if damage=='missing' else [word]
            return iter([SimpleNamespace(start=0.2,end=0.7,text=' Hello',words=words)]),SimpleNamespace(language='en')
    monkeypatch.setitem(sys.modules,'faster_whisper',SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version',lambda _: 'fixture')
    audio=tmp_path/'input.wav';audio.write_bytes(wav(48000));source,_=inspect_audio(audio.name,audio.read_bytes())
    stable=FasterWhisperProvider(tmp_path).transcribe(audio,source,3,'en')
    assert stable.words is None and 'word_timestamps' not in calls[-1]
    provider=FasterWhisperProvider(tmp_path,include_words=True)
    if damage:
        with pytest.raises((ValueError,AttributeError)):provider.transcribe(audio,source,3,'en')
    else:
        result=provider.transcribe(audio,source,3,'en')
        assert result.words[0].text==result.raw_text==' Hello'
        assert result.words[0].probability==0.9 and result.corrected_text is None
    assert calls[-1]['word_timestamps'] is True and calls[-1]['beam_size']==5
    assert calls[-1]['vad_filter'] is True and calls[-1]['condition_on_previous_text'] is False
    assert len(calls)==2


def test_preview_worker_only_changes_provider_factory(monkeypatch):
    values=[]
    monkeypatch.setattr('lecture_copilot.asr.warm_worker.serve_worker',lambda *args,**kw:values.append((args,kw)))
    serve_aligned_preview_worker('pipe','path')
    args,kwargs=values[0];factory=kwargs['provider_factory']
    assert args==('pipe','path') and isinstance(factory,partial)
    assert factory.func is FasterWhisperProvider and factory.keywords=={'include_words':True}
