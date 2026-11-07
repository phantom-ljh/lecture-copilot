"""Optional CPU-only last-decoder-layer training smoke run; never activates a model."""
import argparse
import io
import json
import math
import os
import time
import wave
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from lecture_copilot.asr.caption_corpus import CaptionSource, file_hash
from lecture_copilot.asr.collect import AudioFile, read_audio
from lecture_copilot.asr.evaluation import EvaluationCorpus, fingerprint, read_model
from lecture_copilot.asr.supervision import ReviewRevisions, SourceRange, SupervisionPlan, text_hash


def load_dataset(path: Path):
    with path.open('rb') as handle:
        content = handle.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        raise ValueError('dataset exceeds 4 MiB')
    data = json.loads(content)
    if (data.get('kind') != 'supervised_asr_dataset' or data.get('schema_version') != '1'
            or data.get('model_training_performed') is not False):
        raise ValueError('expected an exported supervision dataset')
    plan = SupervisionPlan.model_validate(data['plan'])
    source = CaptionSource.model_validate(data['source'])
    if not source.training_approved or source.usage != 'noncommercial-local-training-and-evaluation':
        raise ValueError('source has no approved noncommercial training usage')
    original = read_model(path.parent / 'original-corpus.json', EvaluationCorpus)
    if fingerprint(original) != plan.corpus_sha256:
        raise ValueError('original corpus differs from training plan')
    samples = {s.sample_id: s for s in original.samples}
    rows = data['rows']
    identifiers = [r['sample_id'] for r in rows]
    if len(identifiers) != len(set(identifiers)) or set(identifiers) != set(samples):
        raise ValueError('dataset rows differ from original corpus')
    partitions = [*plan.train_ids, *plan.development_ids]
    if len(partitions) != len(set(partitions)) or set(partitions) != set(samples):
        raise ValueError('invalid training/development partition')
    revisions = ReviewRevisions.model_validate(data['revisions']) if data['revisions'] else None
    reviewed = {r.sample_id: r for r in revisions.revisions} if revisions else {}
    if revisions and (revisions.corpus_sha256 != fingerprint(original)
                      or len(reviewed) != len(revisions.revisions) or not set(reviewed) <= set(samples)):
        raise ValueError('invalid review lineage')
    if not set(plan.disputed_ids) <= set(reviewed):
        raise ValueError('unresolved disputed reference')
    ranges = []
    for row in rows:
        sample = samples[row['sample_id']]
        if sample.provenance.dataset != source.source_id:
            raise ValueError('row provenance differs from approved source')
        revision = reviewed.get(sample.sample_id)
        expected = revision.replacement if revision else sample.reference
        if revision and (revision.audio_sha256 != sample.audio_sha256
                         or revision.original_reference_sha256 != text_hash(sample.reference)):
            raise ValueError('review audio/reference differs from original')
        split = 'train' if sample.sample_id in plan.train_ids else 'development'
        if (row['split'] != split or row['text'] != expected
                or row['original_reference'] != sample.reference
                or row['reference_sha256'] != text_hash(expected)
                or row['audio_sha256'] != sample.audio_sha256
                or row['reference_basis'] != (revision.method if revision else plan.reference_policy)
                or abs(row['duration_seconds'] - sample.duration_seconds) > 1 / 16000):
            raise ValueError('training row differs from source/reference revision')
        interval = SourceRange.model_validate(row['source_range'])
        if (interval.sample_id != sample.sample_id or interval.audio_sha256 != sample.audio_sha256
                or abs(interval.source_end_seconds - interval.source_start_seconds
                       - sample.duration_seconds) > .02):
            raise ValueError('invalid supervision source range')
        ranges.append(interval)
        if source.media_sha256 == plan.heldout_media_sha256:
            for heldout in plan.heldout_ranges:
                if (interval.source_start_seconds < heldout.source_end_seconds + plan.separation_seconds
                        and interval.source_end_seconds > heldout.source_start_seconds - plan.separation_seconds):
                    raise ValueError('training/development overlaps heldout ranges')
        read_audio(path.parent.resolve(), AudioFile(sample_id=sample.sample_id, path=row['audio']), sample)
    ordered = sorted(ranges, key=lambda r: r.source_start_seconds)
    if any(a.source_end_seconds > b.source_start_seconds for a, b in pairwise(ordered)):
        raise ValueError('training/development ranges overlap')
    return data, original


def select_trainable_layer(model):
    for parameter in model.parameters():
        parameter.requires_grad_(False)
    layer = model.model.decoder.layers[-1]
    for parameter in layer.parameters():
        parameter.requires_grad_(True)
    return list(layer.parameters())


def train(dataset: Path, base_model: Path, output: Path, *, steps: int = 2,
          learning_rate: float = 1e-5, seconds: float = 180) -> dict:
    if not 1 <= steps <= 100 or not math.isfinite(learning_rate) or not 0 < learning_rate <= .001:
        raise ValueError('invalid bounded training recipe')
    if not math.isfinite(seconds) or not 1 <= seconds <= 3600:
        raise ValueError('invalid time budget')
    if output.exists():
        raise ValueError('output directory must be new')
    data, original = load_dataset(dataset)
    # Training is optional and wholly local. No Hub token, remote code or hosted trainer.
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    import numpy as np
    import torch
    import transformers
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    base_model = base_model.resolve()
    required = ['model.safetensors', 'config.json', 'preprocessor_config.json', 'tokenizer_config.json']
    hashes = {name: file_hash(base_model / name, 200 * 1024 * 1024) for name in required}
    torch.manual_seed(0)
    torch.set_num_threads(2)
    processor = WhisperProcessor.from_pretrained(str(base_model), local_files_only=True)
    model = WhisperForConditionalGeneration.from_pretrained(
        str(base_model), local_files_only=True, use_safetensors=True, attn_implementation='eager',
    ).to('cpu')
    if sum(p.numel() for p in model.parameters()) > 40_000_000:
        raise ValueError('initial CPU trainer supports tiny Whisper models only')
    model.config.use_cache = False
    parameters = select_trainable_layer(model)
    def layer_hash():
        import hashlib
        digest = hashlib.sha256()
        for parameter in parameters:
            digest.update(parameter.detach().numpy().tobytes())
        return digest.hexdigest()
    layer_before = layer_hash()
    optimizer = torch.optim.AdamW(parameters, lr=learning_rate)
    batches = {'train': [], 'development': []}
    samples = {s.sample_id: s for s in original.samples}
    for row in data['rows']:
        audio = read_audio(dataset.parent.resolve(),
                           AudioFile(sample_id=row['sample_id'], path=row['audio']), samples[row['sample_id']])
        with wave.open(io.BytesIO(audio), 'rb') as handle:
            array = np.frombuffer(handle.readframes(handle.getnframes()), dtype='<i2').astype('float32') / 32768
        features = processor.feature_extractor(array, sampling_rate=16000, return_tensors='pt').input_features
        labels = processor.tokenizer(row['text'], return_tensors='pt').input_ids
        if labels[0, 0].item() == model.config.decoder_start_token_id:
            labels = labels[:, 1:]
        if not 0 < labels.shape[1] <= model.config.max_target_positions:
            raise ValueError('caption labels exceed model token budget; no silent truncation')
        batches[row['split']].append((features, labels))
    if not batches['train'] or not batches['development']:
        raise ValueError('training and development audio required')

    def development_loss():
        model.eval()
        with torch.no_grad():
            losses = [model(input_features=x, labels=y).loss.item() for x, y in batches['development']]
        if not all(math.isfinite(v) for v in losses):
            raise ValueError('nonfinite development loss')
        return sum(losses) / len(losses)

    before = development_loss()
    begun = time.monotonic()
    losses = []
    for index in range(steps):
        if time.monotonic() - begun >= seconds:
            raise TimeoutError('training budget expired between optimizer steps')
        model.train()
        optimizer.zero_grad(set_to_none=True)
        x, y = batches['train'][index % len(batches['train'])]
        loss = model(input_features=x, labels=y).loss
        if not torch.isfinite(loss).item():
            raise ValueError('nonfinite training loss')
        loss.backward()
        torch.nn.utils.clip_grad_norm_(parameters, 1.0, error_if_nonfinite=True)
        optimizer.step()
        losses.append(loss.item())
    training_seconds = time.monotonic() - begun
    after = development_loss()
    layer_after = layer_hash()
    if layer_before == layer_after:
        raise ValueError('optimizer steps did not change trainable parameters')
    # Do not publish a checkpoint if the base changed during training.
    if any(file_hash(base_model / name, 200 * 1024 * 1024) != sha for name, sha in hashes.items()):
        raise ValueError('base checkpoint changed during training')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='whisper-training-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'result'
        stage.mkdir()
        model.save_pretrained(stage / 'model', safe_serialization=True)
        processor.save_pretrained(stage / 'model')
        if (base_model / 'README.md').is_file():
            with (base_model / 'README.md').open('rb') as handle:
                notice = handle.read(64 * 1024 + 1)
            if len(notice) > 64 * 1024:
                raise ValueError('base model notice exceeds budget')
            (stage / 'model/BASE-MODEL-README.md').write_bytes(notice)
        report = {'schema_version': '1', 'kind': 'whisper_training_smoke',
                  'model_training_performed': True, 'optimizer_steps': steps,
                  'trainable_scope': 'last decoder layer only; encoder and other decoder layers frozen',
                  'trainable_parameters': sum(p.numel() for p in parameters),
                  'trainable_layer_sha256_before': layer_before,
                  'trainable_layer_sha256_after': layer_after,
                  'device': 'cpu', 'threads': 2, 'seed': 0, 'learning_rate': learning_rate,
                  'training_seconds': training_seconds, 'training_losses': losses,
                  'development_loss_before': before, 'development_loss_after': after,
                  'dataset_sha256': file_hash(dataset, 4 * 1024 * 1024),
                  'source': {k: data['source'][k] for k in
                             ['source_id', 'page_url', 'media_sha256', 'captions_sha256',
                              'license_id', 'license_url', 'attribution']},
                  'base_assets_sha256': hashes,
                  'trained_weights_sha256': file_hash(stage / 'model/model.safetensors', 200 * 1024 * 1024),
                  'torch_version': torch.__version__, 'transformers_version': transformers.__version__,
                  'quality_verified': False, 'independent_test_verified': False,
                  'classroom_endurance_verified': False, 'production_model_activated': False,
                  'limitations': ['Two-step smoke training is not evidence of an accuracy improvement.',
                                  'Loss is teacher-forced token loss, not WER or translation quality.',
                                  'Publisher-caption acceptance is not personal audio verification.']}
        (stage / 'training-report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        (stage / 'model/OCW-ATTRIBUTION.txt').write_text(
            data['source']['attribution'] + '\n' + data['source']['page_url'] + '\n'
            + 'Adaptation: CPU last-decoder-layer supervised training.\n'
            + 'Noncommercial use only; CC BY-NC-SA 4.0 or compatible CC terms apply to derivatives.\n'
            + data['source']['license_url'] + '\nNo MIT endorsement. Retain base model notices.\n',
            encoding='utf-8')
        stage.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--base-model', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--steps', type=int, default=2)
    parser.add_argument('--learning-rate', type=float, default=1e-5)
    parser.add_argument('--max-seconds', type=float, default=180)
    args = parser.parse_args()
    try:
        report = train(args.dataset, args.base_model, args.output_dir, steps=args.steps,
                       learning_rate=args.learning_rate, seconds=args.max_seconds)
        print(json.dumps({'optimizer_steps': report['optimizer_steps'], 'quality_verified': False}))
    except KeyboardInterrupt:
        parser.exit(130, 'training interrupted; no model activated\n')
    except Exception:  # noqa: BLE001 - no private transcripts/native diagnostics at CLI boundary.
        parser.exit(2, 'training failed: check local dependencies, source dataset and tiny checkpoint\n')


if __name__ == '__main__':
    main()
