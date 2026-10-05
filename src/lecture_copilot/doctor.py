"""Offline CLI for setup presence checks, with explicit required-feature exit codes."""
import argparse
import json
from pathlib import Path

from pydantic import ValidationError


def main(argv=None):
    parser = argparse.ArgumentParser(description='检查本地依赖和配置，不加载模型或联网。')
    parser.add_argument('--json', action='store_true', help='输出机器可读的 JSON')
    parser.add_argument('--profile', type=Path, help='检查显式本地启动配置；不创建数据目录。')
    parser.add_argument('--require', action='append', default=[],
                        choices=['ingestion', 'asr', 'translation', 'summary'],
                        help='需要的功能，可重复；任一配置检查失败时返回 1。不指定时仅报告，返回 0。')
    args = parser.parse_args(argv)
    try:
        from lecture_copilot.config import Settings
        from lecture_copilot.setup_checks import build_report
        config = Settings()
        if args.profile is not None:
            from lecture_copilot.profile import apply
            config, _ = apply(config, args.profile)
        report = build_report(config)
    except (ValidationError, ValueError, OSError, RuntimeError):
        message = '配置值无效或无法读取，请检查配置文件、LECTURE_COPILOT_ 环境变量和 .env；未输出配置内容。'
        print(json.dumps({'error': 'invalid_settings', 'message': message}, ensure_ascii=False)
              if args.json else message)
        return 2
    if args.json:
        print(report.model_dump_json())
    else:
        print(report.note)
        for item in report.components:
            print(f'\n{item.title} ({item.id})：' + ('配置检查通过，运行未验证' if item.available else '需要设置'))
            for issue in item.issues:
                print(f'  - {issue.message}')
            if not item.available:
                for action in item.actions:
                    print(f'  {action}')
    return int(any(not item.available for item in report.components if item.id in args.require))


if __name__ == '__main__':
    raise SystemExit(main())
