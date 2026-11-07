"""Explicit pinned CPU summary server; no download or public binding."""
import argparse
import importlib.metadata
import os
import sys
from pathlib import Path

from lecture_copilot.free_models import MODELS, validate_files
from lecture_copilot.launcher import port_number

RUNTIME_VERSION = '0.3.36'


def command(directory, port=8088, threads=2, context=8192):
    if port not in range(1, 65536) or threads not in (2, 4) or context not in (8192, 16384, 32768):
        raise ValueError('unsupported server configuration')
    model = next(m for m in MODELS if m.id == 'summary')
    directory = Path(directory).expanduser().resolve()
    if importlib.metadata.version('llama-cpp-python') != RUNTIME_VERSION:
        raise ValueError('unverified runtime version')
    validate_files(model, directory)
    return [sys.executable, '-m', 'llama_cpp.server', '--model', str(directory / model.weight_filename),
            '--model_alias', 'lecture-local', '--host', '127.0.0.1', '--port', str(port),
            '--n_gpu_layers', '0', '--n_threads', str(threads), '--n_threads_batch', str(threads),
            '--n_ctx', str(context)]


def main(argv=None):
    parser = argparse.ArgumentParser(description='启动免费 CPU 摘要服务，仅监听本机，不下载模型。')
    parser.add_argument('--model-directory', type=Path, required=True)
    parser.add_argument('--port', type=port_number, default=8088)
    parser.add_argument('--threads', type=int, choices=[2, 4], default=2)
    parser.add_argument('--context', type=int, choices=[8192, 16384, 32768], default=8192)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args(argv)
    try:
        launch = command(args.model_directory, args.port, args.threads, args.context)
    except (OSError, ValueError, importlib.metadata.PackageNotFoundError):
        print('未启动：请安装固定版本 summary-server 依赖及完整、正确的摘要模型。')
        return 1
    if args.check_only:
        print('版本与权重核验通过；推理、质量和内存需求尚未由此检查验证。')
        return 0
    print(f'启动本机 CPU 摘要服务 127.0.0.1:{args.port}', flush=True)
    os.execv(sys.executable, launch)


if __name__ == '__main__':
    raise SystemExit(main())
