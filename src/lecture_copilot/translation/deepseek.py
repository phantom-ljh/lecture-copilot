"""Optional DeepSeek-compatible translation provider.

This module is only exercised when the operator explicitly selects the DeepSeek
translation engine and supplies an API key. Local Marian translation remains the
default and no user transcript is sent to an external service otherwise.
"""

import json
import time
import urllib.error
import urllib.request

from lecture_copilot.translation.models import (
    TranslationChunk,
    TranslationFailed,
    TranslationRequest,
    TranslationResult,
    TranslationTimeout,
    text_hash,
)

SYSTEM_PROMPT = (
    "Translate the following English text into Simplified Chinese. "
    "Preserve numbers, formulas, and proper names. Return only the translation."
)


class DeepSeekTranslationProvider:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        timeout_seconds: int = 60,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    def translate(self, text: str) -> TranslationResult:
        TranslationRequest(text=text)
        started = time.monotonic()
        payload = json.dumps(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": text},
                ],
                "temperature": 0,
                "stream": False,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise TranslationFailed() from exc
        except (TimeoutError, urllib.error.URLError) as exc:
            raise TranslationTimeout() from exc
        except (OSError, ValueError, KeyError, IndexError) as exc:
            raise TranslationFailed() from exc

        try:
            translated = data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise TranslationFailed() from exc
        if not translated:
            raise TranslationFailed("remote translation returned no content")

        return TranslationResult(
            source_text=text,
            source_sha256=text_hash(text),
            translated_text=translated,
            chunks=[TranslationChunk(source_text=text, translated_text=translated)],
            engine="deepseek-api",
            engine_version="deepseek-api",
            model_name=self.model,
            model_sha256=None,
            tokenizer_sha256=None,
            inference_seconds=time.monotonic() - started,
        )
