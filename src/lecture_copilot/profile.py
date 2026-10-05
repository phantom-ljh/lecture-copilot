"""Explicit, bounded local runtime profiles; no credentials or automatic acquisition."""
import argparse
import json
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.summaries.provider import summary_available

MAX_PROFILE_BYTES = 16 * 1024
LocalPath = Annotated[str, Field(min_length=1, max_length=2000, pattern=r'^[^\x00-\x1f\x7f]+$')]


class LocalProfile(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    schema_version: Literal['1'] = '1'
    asr_model_path: LocalPath | None = None
    translation_model_path: LocalPath | None = None
    data_dir: LocalPath | None = None
    summary_endpoint: str | None = Field(default=None, max_length=2000)
    summary_model_name: str | None = Field(default=None, max_length=200)

    @model_validator(mode='after')
    def local_only(self):
        fields = self.model_fields_set
        if 'data_dir' in fields and self.data_dir is None:
            raise ValueError('data directory cannot be null')
        if ('summary_endpoint' in fields) != ('summary_model_name' in fields):
            raise ValueError('summary endpoint and model must be provided together')
        if ((self.summary_endpoint is not None or self.summary_model_name is not None)
                and not summary_available(self.summary_endpoint, self.summary_model_name)):
            raise ValueError('local summary configuration required')
        if not (fields - {'schema_version'}):
            raise ValueError('profile must explicitly configure a feature or data directory')
        return self


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate profile key')
        value[key] = item
    return value


def load(path):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise ValueError('profile must be a regular local file')
    with path.open('rb') as stream:
        data = stream.read(MAX_PROFILE_BYTES + 1)
    if len(data) > MAX_PROFILE_BYTES:
        raise ValueError('profile exceeds budget')
    profile = LocalProfile.model_validate(json.loads(data.decode('utf-8'), object_pairs_hook=unique_object))
    values = profile.model_dump(exclude_unset=True)
    values.pop('schema_version', None)
    for name in ('asr_model_path', 'translation_model_path', 'data_dir'):
        if values.get(name) is not None:
            selected = Path(values[name]).expanduser()
            values[name] = (selected if selected.is_absolute() else path.parent / selected).resolve()
    return values


def apply(config, path):
    values = load(path)
    directory = values.pop('data_dir', None)
    # Revalidate complete effective settings rather than bypassing type/range rules.
    effective = type(config)(**{**config.model_dump(), **values}, _env_file=None)
    # Retain which original database fields were explicitly selected: the launcher's
    # stable default must not become a cwd-relative default merely through copying.
    effective.__pydantic_fields_set__ = config.model_fields_set | set(values)
    return effective, directory


def save(path, values):
    profile = LocalProfile.model_validate(values)
    payload = (profile.model_dump_json(exclude_unset=True, indent=2) + '\n').encode('utf-8')
    if len(payload) > MAX_PROFILE_BYTES:
        raise ValueError('profile exceeds budget')
    path = Path(path).expanduser().absolute()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description='保存显式本地启动配置；不下载或加载模型。')
    parser.add_argument('--output', type=Path, required=True, help='新 JSON 文件；已有文件不会覆盖。')
    parser.add_argument('--asr-model', type=Path)
    parser.add_argument('--translation-model', type=Path)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--summary-endpoint')
    parser.add_argument('--summary-model')
    args = parser.parse_args(argv)
    try:
        values = {'schema_version': '1'}
        for option, field in (('asr_model', 'asr_model_path'), ('translation_model', 'translation_model_path'),
                              ('data_dir', 'data_dir')):
            if getattr(args, option) is not None:
                values[field] = str(getattr(args, option).expanduser().resolve())
        if args.summary_endpoint is not None: values['summary_endpoint'] = args.summary_endpoint
        if args.summary_model is not None: values['summary_model_name'] = args.summary_model
        path = save(args.output, values)
    except FileExistsError:
        print('配置文件已存在；请选择新文件，不会覆盖已有配置。')
        return 1
    except (ValueError, OSError, RuntimeError):
        print('配置无效或文件无法保存；请检查路径及本机摘要设置，未输出配置内容。')
        return 2
    print(f'配置已保存：{path}；未验证模型兼容性或运行质量。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
