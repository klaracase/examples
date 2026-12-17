"""Local OpenAI-compatible HTTP client for llama-server running klaracase/beleg-ocr-0.8b."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .prompts import load_prompt
from .renderer import RenderedPage
from .schema import AccountingDoc, SchemaError, merge_page_documents, parse_model_output


@dataclass(frozen=True)
class HttpResponse:
    """Minimal HTTP response returned by a pluggable transport."""

    status: int
    body: bytes
    headers: dict[str, str]

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class HttpTransport(Protocol):
    """Transport interface allowing unit tests to mock HTTP cleanly."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse: ...


class UrllibTransport:
    """Zero-dependency stdlib HTTP transport (never sets a custom branded User-Agent)."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse:
        req = urllib.request.Request(
            url=url,
            data=body,
            headers=dict(headers or {}),
            method=method.upper(),
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_headers = {k.lower(): v for k, v in resp.headers.items()}
                return HttpResponse(status=int(resp.status), body=resp.read(), headers=raw_headers)
        except urllib.error.HTTPError as exc:
            err_body = exc.read() if exc.fp is not None else b""
            raw_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            return HttpResponse(status=int(exc.code), body=err_body, headers=raw_headers)
        except urllib.error.URLError as exc:
            raise ConnectionError(f"HTTP connection failed for {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise ConnectionError(f"HTTP request timed out for {url}") from exc


class OcrClientError(RuntimeError):
    """Raised when llama-server cannot be reached or returns an invalid payload."""


class BelegOcrClient:
    """Calls a local llama-server OpenAI-compatible vision endpoint."""

    def __init__(
        self,
        base_url: str,
        *,
        model: str = "beleg-ocr-0.8b",
        api_key: str = "local",
        timeout_seconds: float = 180.0,
        max_tokens: int = 2048,
        prompt_path: Path | None = None,
        transport: HttpTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_tokens = max_tokens
        self.prompt = load_prompt(prompt_path)
        self.transport: HttpTransport = transport or UrllibTransport()

    @property
    def completions_url(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    @property
    def health_url(self) -> str:
        root = self.base_url
        for suffix in ("/v1/chat/completions", "/chat/completions", "/v1"):
            if root.endswith(suffix):
                root = root[: -len(suffix)]
                break
        return f"{root.rstrip('/')}/health"

    def health(self) -> bool:
        """Return True when llama-server reports HTTP 200 on /health."""
        try:
            resp = self.transport.request("GET", self.health_url, timeout=5.0)
        except ConnectionError:
            return False
        return resp.status == 200

    def extract_page(self, page: RenderedPage) -> AccountingDoc:
        """Run OCR extraction on a single rendered page image."""
        encoded = base64.b64encode(page.image_bytes).decode("ascii")
        payload = {
            "model": self.model,
            "temperature": 0.0,
            "max_tokens": self.max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{page.mime_type};base64,{encoded}"},
                        },
                        {"type": "text", "text": self.prompt},
                    ],
                }
            ],
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            resp = self.transport.request(
                "POST",
                self.completions_url,
                headers=headers,
                body=json.dumps(payload).encode("utf-8"),
                timeout=self.timeout_seconds,
            )
        except ConnectionError as exc:
            raise OcrClientError(str(exc)) from exc

        if resp.status == 503:
            raise OcrClientError(
                "llama-server returned 503 (model is still downloading or loading weights)."
            )
        if resp.status < 200 or resp.status >= 300:
            snippet = resp.body.decode("utf-8", errors="replace")[:300]
            raise OcrClientError(f"llama-server returned HTTP {resp.status}: {snippet}")

        try:
            parsed = resp.json()
            content = parsed["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise OcrClientError(f"Unexpected llama-server response envelope: {exc}") from exc

        if not isinstance(content, str):
            raise OcrClientError("llama-server message content is not a string")

        try:
            return parse_model_output(content)
        except SchemaError as exc:
            raise OcrClientError(f"Page {page.page_number} schema parse error: {exc}") from exc

    def extract_pages(self, pages: list[RenderedPage]) -> AccountingDoc:
        """Run extraction across one or more pages and merge into one AccountingDoc."""
        if not pages:
            raise OcrClientError("No pages provided for OCR extraction")
        extracted = [self.extract_page(page) for page in pages]
        try:
            return merge_page_documents(extracted)
        except SchemaError as exc:
            raise OcrClientError(f"Failed to merge multi-page OCR output: {exc}") from exc
