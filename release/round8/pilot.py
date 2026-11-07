"""Verify the pilot wheel or generate the private, endurance-tested preview profile."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

WHEEL = Path(__file__).resolve().with_name("lecture_copilot-0.1.0rc7-py3-none-any.whl")
EXPECTED = "7aad4a753297cc1cfa1c7a308bafa5a19d69597932109ea1b8636112a57f1a2b"


def main():
    parser = argparse.ArgumentParser(description="Lecture Copilot 私人课堂试点")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify", help="离线核对服务端程序")
    prepare = commands.add_parser("prepare", help="生成经过耐久测试的预览配置")
    prepare.add_argument("--directory", required=True)
    prepare.add_argument("--origin", required=True)
    args = parser.parse_args()
    if not WHEEL.is_file() or sha256(WHEEL.read_bytes()).hexdigest() != EXPECTED:
        parser.exit(1, "服务端程序缺失或 SHA-256 不符，请重新解压交付包。\n")
    if args.command == "verify":
        print("服务端程序 RC7 校验通过。")
        return 0
    sys.path.insert(0, str(WHEEL))
    try:
        from lecture_copilot.deployment import main as deploy
    except ImportError:
        parser.exit(1, "请使用已安装本包及基础依赖的服务器 Python 环境。\n")
    return deploy(["--directory", args.directory, "--origin", args.origin,
                   "--preview-mode", "text-bounded"])


if __name__ == "__main__":
    raise SystemExit(main())
