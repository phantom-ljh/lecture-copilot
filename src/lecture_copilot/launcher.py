"""Local product entry point; reuse setup checks and the existing ASGI application."""
import argparse
import signal
import socket
import tempfile
from pathlib import Path

from pydantic import ValidationError

FEATURES = ('ingestion', 'asr', 'translation', 'summary')


def run_server(server, listener):
    # Uvicorn restores and replays console signals after lifespan cleanup. The
    # Windows default SIGBREAK action exits 3 even after a successful shutdown;
    # translate that replay to the same interrupt outcome as Ctrl+C.
    console_break = getattr(signal, 'SIGBREAK', None)
    previous = None
    if console_break is not None:
        def interrupted(signum, frame):
            raise KeyboardInterrupt
        previous = signal.signal(console_break, interrupted)
    try:
        try:
            server.run(sockets=[listener])
        except KeyboardInterrupt:
            return 130
        return 0 if server.started else 1
    finally:
        if console_break is not None:
            signal.signal(console_break, previous)


def port_number(value):
    try:
        number = int(value)
        if 1 <= number <= 65535:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('端口必须为 1–65535。')


def database_paths(config, directory=None):
    """Explicit directory wins; retain separately configured databases otherwise."""
    root = Path(directory).expanduser() if directory is not None else Path.home() / 'LectureCopilot'
    return {
        name: (getattr(config, name) if directory is None and name in config.model_fields_set
               else root / filename).expanduser().resolve()
        for name, filename in (('course_database_path', 'courses.sqlite3'),
                               ('session_database_path', 'sessions.sqlite3'))
    }


def prepare_storage(paths):
    for parent in {path.parent for path in paths.values()}:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Check writability without opening, changing or migrating private databases.
        with tempfile.TemporaryFile(dir=parent):
            pass
    for path in paths.values():
        if path.exists() and not path.is_file():
            raise OSError('database target is not a file')


def main(argv=None):
    parser = argparse.ArgumentParser(description='启动 Lecture Copilot 服务端。')
    parser.add_argument('--network', action='store_true', help='联网模式：必须配置 HTTPS origin 和访问口令，由反向代理提供 TLS。')
    parser.add_argument('--host', choices=['127.0.0.1', '0.0.0.0'], default='127.0.0.1',
                        help='服务器监听地址；0.0.0.0 仅允许用于显式联网模式。')
    parser.add_argument('--profile', type=Path, help='显式读取本地 JSON 配置；不会自动搜索或修改环境文件。')
    parser.add_argument('--data-dir', type=Path, help='课件和课堂数据库目录；显式覆盖两项数据库配置。')
    parser.add_argument('--port', type=port_number, default=8000)
    parser.add_argument('--check-only', action='store_true', help='仅显示路径和配置检查；不建目录或启动服务。')
    parser.add_argument('--require', action='append', choices=FEATURES, default=[],
                        help='启动前必须通过配置检查的功能，可重复；未选择的功能不会阻止启动。')
    args = parser.parse_args(argv)
    try:
        from lecture_copilot import config
        from lecture_copilot.setup_checks import build_report
        effective = config.Settings()
        profile_directory = None
        if args.profile is not None:
            from lecture_copilot.profile import apply
            effective, profile_directory = apply(effective, args.profile)
        paths = database_paths(effective, args.data_dir if args.data_dir is not None else profile_directory)
        report = build_report(effective)
        if args.network != (effective.network_origin is not None) or (args.host != '127.0.0.1' and not args.network):
            print('联网模式必须同时设置 --network、HTTPS origin 和访问口令；公开监听需 --network。')
            return 2
    except (ValidationError, ValueError, UnicodeError):
        print('配置值无效，请检查本地 profile、LECTURE_COPILOT_ 环境变量和 .env；未输出配置内容。')
        return 2
    except (OSError, RuntimeError):
        print('无法读取配置或访问数据目录，请检查 --profile 和 --data-dir。')
        return 2

    print(report.note)
    for component in report.components:
        print(f'{component.title}：' + ('配置存在，运行未验证' if component.available else '需要设置'))
        if component.id in args.require and not component.available:
            for issue in component.issues:
                print(f'  {issue.message}')
            for action in component.actions:
                print(f'  {action}')
    print(f'课件数据库：{paths["course_database_path"]}')
    print(f'课堂数据库：{paths["session_database_path"]}')
    if any(not item.available for item in report.components if item.id in args.require):
        return 1
    if args.check_only:
        return 0

    # Reserve the actual socket, eliminating a check-then-bind race. Never select
    # another port silently or expose the private workspace to the local network.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((args.host, args.port))
        except OSError:
            print(f'无法监听本机端口 {args.port}；请关闭占用程序或指定 --port。')
            return 1
        try:
            prepare_storage(paths)
        except OSError:
            print('数据目录不可写或数据库路径无效；请检查权限或更换 --data-dir。')
            return 2
        # All routes retain references to this one shared settings object. Update
        # it before Uvicorn imports the application; model configuration is retained.
        for name, path in paths.items():
            setattr(effective, name, path)
        for name in type(effective).model_fields:
            setattr(config.settings, name, getattr(effective, name))
        import uvicorn
        server = uvicorn.Server(uvicorn.Config('lecture_copilot.main:app', host=args.host,
            port=args.port, workers=1, proxy_headers=False, access_log=False))
        address = effective.network_origin or f'http://127.0.0.1:{args.port}'
        print(f'服务启动后打开 {address}/；按 Ctrl+C 停止。', flush=True)
        return run_server(server, listener)


if __name__ == '__main__':
    raise SystemExit(main())
