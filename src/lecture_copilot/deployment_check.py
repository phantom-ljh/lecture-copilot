"""Bounded HTTPS deployment checks; no audio upload, model calls or stored records."""
import argparse
import http.client
import http.cookiejar
import json
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from lecture_copilot.config import Settings

MAX_RESPONSE = 512 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Transport:
    def __init__(self, ca_file=None):
        context = ssl.create_default_context(cafile=ca_file)
        self.opener = urllib.request.build_opener(
            NoRedirect(), urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, url, data=None, headers=None):
        request = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            response = self.opener.open(request, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise ValueError('response exceeds check budget')
            return response.code, response.headers, body


def check(origin, token, request):
    # Reuse the application's origin/token validation. Never follow a login redirect.
    Settings(_env_file=None, network_origin=origin, network_access_token=token)
    results = []

    def step(name, path, expected, data=None, validate=None):
        try:
            status, headers, body = request(origin + path, data=data, headers={
                'Origin': origin, 'Content-Type': 'application/x-www-form-urlencoded'})
            passed = status == expected and (validate is None or validate(headers, body))
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError, http.client.HTTPException):
            # No URLs, exception details, credentials, cookies or response bodies in reports.
            passed = False
        results.append({'check': name, 'passed': bool(passed)})
        return passed

    def finish():
        return {'schema_version': '1', 'scope': 'https_access_and_configuration_only',
                'passed': all(r['passed'] for r in results), 'checks': results,
                'model_inference_verified': False, 'browser_microphone_verified': False,
                'endurance_verified': False, 'private_content_included': False}

    if not step('unauthenticated_api_blocked', '/api/v1/health', 401):
        return finish()
    if not step('login', '/network/login', 303, urlencode({'token': token}).encode(),
                lambda h, b: h.get('Location') == '/'):
        return finish()
    try:
        step('authenticated_health', '/api/v1/health', 200,
             validate=lambda h, b: json.loads(b).get('status') == 'ok')
        step('workspace_page', '/', 200,
             validate=lambda h, b: b'classroom-start' in b and 'text/html' in h.get('Content-Type', ''))
        step('classroom_script', '/assets/classroom-live-client.js', 200,
             validate=lambda h, b: b'LectureClassroomLiveClient' in b)

        def configured(headers, body):
            value = json.loads(body)
            # Configuration presence only, not actual model execution/readiness.
            return (value.get('asr_available') is True and value.get('translation_available') is True
                    and value.get('network_mode') is True)

        step('asr_translation_configured', '/ui/config', 200, validate=configured)
    finally:
        step('logout', '/network/logout', 303, b'', lambda h, b: h.get('Location') == '/network/login')
    step('logged_out_api_blocked', '/api/v1/health', 401)
    return finish()


def main(argv=None):
    parser = argparse.ArgumentParser(description='核查 HTTPS 私人工作区；不上传音频、不运行模型、不输出口令。')
    parser.add_argument('--env-file', required=True, help='已有私有部署 .env；口令不通过命令行参数传入。')
    parser.add_argument('--ca-file', help='可选内部 CA 证书；始终验证证书与主机名。')
    args = parser.parse_args(argv)
    try:
        if not Path(args.env_file).is_file():
            raise ValueError('configuration file missing')
        settings = Settings(_env_file=args.env_file)
        if settings.network_origin is None or not settings.network_access_token:
            raise ValueError('network settings required')
        parsed = urlsplit(settings.network_origin)
        if parsed.scheme != 'https':
            raise ValueError('HTTPS required')
        report = check(settings.network_origin, settings.network_access_token.get_secret_value(), Transport(args.ca_file))
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, http.client.HTTPException):
        report = {'passed': False, 'error': '无法读取配置或建立受信任的 HTTPS 检查；未输出敏感信息。'}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
