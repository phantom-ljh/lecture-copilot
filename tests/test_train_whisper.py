import json

import pytest
from test_supervision import data as source_fixture

from lecture_copilot.asr.supervision import export
from lecture_copilot.asr.train_whisper import load_dataset, select_trainable_layer, train


@pytest.fixture
def training_data(tmp_path):
    return source_fixture.__wrapped__(tmp_path)


def test_load_preserves_publisher_reference_and_split(training_data):
    corpus,mapping,evidence,plan,root=training_data
    export(corpus,mapping,evidence,plan,root,root/'out')
    manifest, original = load_dataset(root/'out/dataset.json')
    assert manifest['rows'][0]['text']==corpus.samples[0].reference
    assert original==corpus


@pytest.mark.parametrize('tamper', ['label','audio','split','basis','permission','overlap','original','revision'])
def test_tampered_training_dataset_is_rejected(training_data,tamper):
    corpus,mapping,evidence,plan,root=training_data
    export(corpus,mapping,evidence,plan,root,root/'out')
    path=root/'out/dataset.json'
    manifest=json.loads(path.read_text())
    row=manifest['rows'][0]
    if tamper=='label': row['text']='invented'
    if tamper=='audio': row['audio_sha256']='f'*64
    if tamper=='split': row['split']='development'
    if tamper=='basis': row['reference_basis']='human-audio-review'
    if tamper=='permission': manifest['source']['training_approved']=False
    if tamper=='overlap': manifest['plan']['heldout_ranges'][0]['source_start_seconds']=1; manifest['plan']['heldout_ranges'][0]['source_end_seconds']=2
    if tamper=='original': (root/'out/original-corpus.json').write_text('{}')
    if tamper=='revision': manifest['plan']['disputed_ids']=['0']
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError): load_dataset(path)


@pytest.mark.parametrize('kwargs', [{'steps':0},{'steps':101},{'learning_rate':float('nan')},{'seconds':float('inf')}])
def test_invalid_recipe_never_imports_or_loads_model(tmp_path,kwargs):
    with pytest.raises(ValueError): train(tmp_path/'missing',tmp_path/'missing-model',tmp_path/'out',**kwargs)
    assert not (tmp_path/'out').exists()


def test_only_last_decoder_layer_can_update():
    torch=pytest.importorskip('torch')
    from types import SimpleNamespace
    first=torch.nn.Linear(2,2)
    last=torch.nn.Linear(2,2)
    encoder=torch.nn.Linear(2,2)
    class Model(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.layers=torch.nn.ModuleList([first,last,encoder])
            self.model=SimpleNamespace(decoder=SimpleNamespace(layers=[first,last]))
    model=Model()
    selected=select_trainable_layer(model)
    assert all(not p.requires_grad for p in first.parameters())
    assert all(not p.requires_grad for p in encoder.parameters())
    assert all(p.requires_grad for p in last.parameters())
    before={name:p.detach().clone() for name,p in model.named_parameters()}
    optimizer=torch.optim.AdamW(selected,lr=.01)
    loss=last(first(encoder(torch.ones(1,2)))).square().sum()
    loss.backward(); optimizer.step()
    for name,p in model.named_parameters():
        if name.startswith('layers.1.'):
            assert not torch.equal(p,before[name])
        else:
            assert torch.equal(p,before[name])
