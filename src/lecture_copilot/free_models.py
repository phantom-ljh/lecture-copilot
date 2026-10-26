"""Explicit public model acquisition; never called by application inference routes."""
import argparse
import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory


@dataclass(frozen=True)
class FreeModel:
    id: str
    repo: str
    revision: str
    license: str
    files: tuple[str, ...]
    setting: str | None
    weight_sha256: str | None = None
    weight_filename: str = "model.bin"


MODELS = (
    FreeModel('asr', 'Systran/faster-whisper-small',
              '536b0662742c02347bc0e980a01041f333bce120', 'MIT',
              ('model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt', 'README.md'),
              'LECTURE_COPILOT_ASR_MODEL_PATH'),
    FreeModel('translation', 'gaudi/opus-mt-en-zh-ctranslate2',
              'dcd22168f08b99dd34c62bc2195e31dc2f04e90b', 'Apache-2.0',
              ('model.bin', 'config.json', 'shared_vocabulary.json',
               'source.spm', 'target.spm', 'README.md'),
              'LECTURE_COPILOT_TRANSLATION_MODEL_PATH',
              'f24c2bb82368f7de0196882de1d8b644d2aa54ae2439c3142f263de8a64ea2a9'),
    FreeModel('summary', 'Qwen/Qwen2.5-1.5B-Instruct-GGUF',
              '91cad51170dc346986eccefdc2dd33a9da36ead9', 'Apache-2.0',
              ('qwen2.5-1.5b-instruct-q4_k_m.gguf', 'README.md', 'LICENSE'), None,
              '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e',
              'qwen2.5-1.5b-instruct-q4_k_m.gguf'),
    FreeModel('asr-preview-en-experimental', 'Systran/faster-distil-whisper-small.en',
              'ef77d90526ccd62cde3808ee70626a01e5cf83e4', 'MIT',
              ('model.bin', 'config.json', 'tokenizer.json', 'vocabulary.json', 'README.md'),
              'LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH',
              '1187de3982cdcf962a2fb8f797e429fb4651b875b18fe9ce50b58b52fc9072b7'),
    FreeModel('asr-preview-en-base', 'Systran/faster-whisper-base.en',
              '3d3d5dee26484f91867d81cb899cfcf72b96be6c', 'MIT',
              ('model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt', 'README.md'),
              'LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH',
              '2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef'),
)


def download(model: FreeModel, directory: Path):
    """Reuse the upstream SDK; explicit anonymous downloads, no inference service."""
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['HF_HUB_DISABLE_IMPLICIT_TOKEN'] = '1'
    os.environ['HF_HUB_DISABLE_XET'] = '1'
    from huggingface_hub import constants, snapshot_download
    # Also cover SDK imports performed earlier in this CLI process.
    constants.HF_HUB_DISABLE_TELEMETRY = True
    constants.HF_HUB_DISABLE_IMPLICIT_TOKEN = True
    constants.HF_HUB_DISABLE_XET = True
    snapshot_download(repo_id=model.repo, revision=model.revision,
                      allow_patterns=list(model.files), local_dir=str(directory),
                      token=False, endpoint='https://huggingface.co', max_workers=2)


def validate_files(model: FreeModel, directory: Path) -> dict:
    records = {}
    for name in model.files:
        path = directory / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ValueError('missing_or_invalid_file')
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            prefix = stream.read(200)
            if prefix.startswith(b'version https://git-lfs.github.com/spec/v1'):
                raise ValueError('unresolved_lfs_pointer')
            digest.update(prefix)
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        records[name] = {'sha256': digest.hexdigest(), 'bytes': path.stat().st_size}
    if model.weight_sha256 and records[model.weight_filename]['sha256'] != model.weight_sha256:
        raise ValueError('unexpected_weight_hash')
    return records


def install(model: FreeModel, destination: Path, downloader=download) -> Path:
    """Stage and validate first; exclusively create the target, never overwrite."""
    destination = destination.expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('destination_exists')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.lecture-model-', dir=destination.parent) as scratch:
        staging = Path(scratch)
        downloader(model, staging)
        records = validate_files(model, staging)
        manifest = {'schema_version': 1, 'model': asdict(model),
                    'account_required': False, 'paid_service_required': False,
                    'inference_tested': False, 'files': records}
        (staging / 'lecture-model.json').write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        # Exclusive mkdir detects concurrent installations before moving any file.
        destination.mkdir()
        try:
            for name in (*model.files, 'lecture-model.json'):
                shutil.move(str(staging / name), str(destination / name))
        except BaseException:
            shutil.rmtree(destination)
            raise
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description='免费本地模型清单与显式下载；不调用云端推理。')
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('list', help='离线查看已核查的模型清单')
    listing.add_argument('--json', action='store_true')
    acquisition = commands.add_parser('install', help='匿名下载指定模型，不覆盖已有目录')
    acquisition.add_argument('model', choices=[model.id for model in MODELS])
    acquisition.add_argument('--directory', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'list':
        report = {'reviewed_on': '2026-10-19', 'paid_service_required': False,
                  'account_required': False, 'inference_tested': False,
                  'models': [asdict(model) for model in MODELS]}
        if args.json:
            print(json.dumps(report, ensure_ascii=False))
        else:
            print('免费公开权重；服务端运行，无付费 API 或账户要求。此清单不代表课堂质量与速度已通过验收。')
            for model in MODELS:
                print(f'{model.id}: {model.repo} ({model.license}) @ {model.revision}')
        return 0
    model = next(model for model in MODELS if model.id == args.model)
    try:
        directory = install(model, args.directory)
    except FileExistsError:
        print('目标目录已存在；请选择新目录，不会覆盖已有模型。')
        return 1
    except ImportError:
        print('缺少下载依赖；请安装项目的 .[models] 可选依赖。')
        return 1
    except KeyboardInterrupt:
        print('下载已取消，未完成的模型不会标记为可用。')
        return 130
    except Exception:  # noqa: BLE001 — SDK failures may include credentials or private paths.
        print('下载或文件校验失败。请检查网络、磁盘空间和公开仓库可用性；不会改用付费服务。')
        return 1
    print(f'下载与文件校验完成：{directory}；尚未运行模型。')
    if model.setting:
        print(f'请将 {model.setting} 设置为此目录，然后重新运行 doctor。')
    else:
        print(f'请用 llama-server 的 -m 参数加载 {directory / model.files[0]}；接入步骤见本地安装指南。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
