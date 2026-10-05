"""Read-only setup checks; never import optional engines, load weights or contact servers."""
import importlib.util
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from lecture_copilot.asr.provider import MODEL_FILES as ASR_MODEL_FILES
from lecture_copilot.config import Settings
from lecture_copilot.summaries.provider import summary_available
from lecture_copilot.translation.provider import MODEL_FILES as TRANSLATION_MODEL_FILES


class SetupIssue(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: Literal['missing_package', 'missing_ffmpeg', 'missing_model_path', 'missing_model_file',
                  'unreadable_model_path', 'invalid_summary_config']
    message: str


class ComponentSetup(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: Literal['ingestion', 'asr', 'translation', 'summary']
    title: str
    available: bool
    issues: list[SetupIssue]
    actions: list[str]


class SetupReport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: Literal['1'] = '1'
    scope: Literal['configuration_presence_only'] = 'configuration_presence_only'
    inference_tested: Literal[False] = False
    server_contacted: Literal[False] = False
    components: list[ComponentSetup]
    note: str = '仅检查依赖与配置是否存在；未加载模型、联系模型服务或测试准确率。'


def package_present(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, OSError):
        return False


def package_issues(names: tuple[str, ...]) -> list[SetupIssue]:
    return [SetupIssue(code='missing_package', message=f'缺少可发现的 Python 依赖：{name}。')
            for name in names if not package_present(name)]


def model_issues(path: Path | None, names: tuple[str, ...]) -> list[SetupIssue]:
    if path is None:
        return [SetupIssue(code='missing_model_path', message='尚未配置本地模型目录。')]
    try:
        return [SetupIssue(code='missing_model_file', message=f'模型目录缺少文件：{name}。')
                for name in names if not (path / name).is_file()]
    except OSError:
        return [SetupIssue(code='unreadable_model_path', message='本地模型目录无法检查。')]


def component(identifier, title, issues, actions):
    return ComponentSetup(id=identifier, title=title, available=not issues,
                          issues=issues, actions=actions)


def asr_setup(config: Settings) -> ComponentSetup:
    issues = package_issues(('faster_whisper',)) + model_issues(config.asr_model_path, ASR_MODEL_FILES)
    if not shutil.which('ffmpeg'):
        issues.append(SetupIssue(code='missing_ffmpeg', message='PATH 中未找到 FFmpeg。'))
    return component('asr', '原文识别', issues, [
        '在运行本服务的 Python 环境安装：python -m pip install -e ".[asr]"',
        '安装 FFmpeg 并加入 PATH。',
        '免费公开模型安装：python -m lecture_copilot.free_models install asr --directory storage/models/whisper-small（先安装 .[models]）。',
        '设置 LECTURE_COPILOT_ASR_MODEL_PATH 为完整的本地 CTranslate2 Whisper 模型目录；修改后重启服务。',
    ])


def build_report(config: Settings) -> SetupReport:
    ingestion = component('ingestion', '课件解析', package_issues(
        ('docling', 'docling_core', 'pypdfium2', 'docx', 'pptx', 'openpyxl')), [
        '在运行本服务的 Python 环境安装：python -m pip install -e ".[ingestion]"',
        '当前解析保留文档来源；扫描 PDF 的 OCR 尚未支持。',
    ])
    translation = component('translation', '英译中文',
        package_issues(('ctranslate2', 'sentencepiece'))
        + model_issues(config.translation_model_path, TRANSLATION_MODEL_FILES), [
        '在运行本服务的 Python 环境安装：python -m pip install -e ".[translation]"',
        '免费公开模型安装：python -m lecture_copilot.free_models install translation --directory storage/models/opus-mt-en-zh（先安装 .[models]）。',
        '设置 LECTURE_COPILOT_TRANSLATION_MODEL_PATH 为本地兼容 Marian 模型目录；修改后重启服务。',
        '当前翻译方向为英语到简体中文；模型权重许可需单独核对。',
    ])
    summary = component('summary', '中文摘要', [] if summary_available(
        config.summary_endpoint, config.summary_model_name) else [SetupIssue(
            code='invalid_summary_config', message='本地摘要接口和模型名称尚未完整配置，或接口不符合回环地址规则。')], [
        '可复用 llama.cpp 的 llama-server；先启动支持中文与 JSON 输出的本地模型。',
        '设置 LECTURE_COPILOT_SUMMARY_ENDPOINT 为 http://127.0.0.1:8080/v1/chat/completions。',
        '设置 LECTURE_COPILOT_SUMMARY_MODEL_NAME 为服务的模型路由名称；修改后重启本应用。',
        '配置检查不会确认模型服务在线；完整接入步骤见仓库 docs/local_setup.md。',
    ])
    return SetupReport(components=[ingestion, asr_setup(config), translation, summary])
