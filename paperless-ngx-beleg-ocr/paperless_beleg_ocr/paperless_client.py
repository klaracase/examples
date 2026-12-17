"""Paperless-ngx REST API client with pagination and cached entity lookups."""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Iterator
from typing import Any

from .ocr_client import HttpResponse, HttpTransport, UrllibTransport


class PaperlessApiError(RuntimeError):
    """Raised when the Paperless-ngx REST API returns an unexpected error."""


class PaperlessClient:
    """Thin, zero-dependency Paperless-ngx REST API client."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_seconds: float = 30.0,
        transport: HttpTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.transport: HttpTransport = transport or UrllibTransport()

        self._tags_cache: list[dict[str, Any]] | None = None
        self._correspondents_cache: list[dict[str, Any]] | None = None
        self._document_types_cache: list[dict[str, Any]] | None = None
        self._custom_fields_cache: list[dict[str, Any]] | None = None

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
        }
        if self.token:
            headers["Authorization"] = f"Token {self.token}"
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _url(self, path_or_url: str) -> str:
        if path_or_url.startswith(("http://", "https://")):
            return path_or_url
        return f"{self.base_url}{path_or_url}"

    def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> HttpResponse:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        try:
            resp = self.transport.request(
                method,
                self._url(path_or_url),
                headers=self._headers(json_body=payload is not None),
                body=body,
                timeout=self.timeout_seconds,
            )
        except ConnectionError as exc:
            raise PaperlessApiError(str(exc)) from exc

        if resp.status < 200 or resp.status >= 300:
            snippet = resp.body.decode("utf-8", errors="replace")[:300]
            raise PaperlessApiError(
                f"Paperless API {method} {path_or_url} failed with HTTP {resp.status}: {snippet}"
            )
        return resp

    def _paginate(self, path: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        next_url: str | None = path
        seen: set[str] = set()
        while next_url:
            if next_url in seen:
                break
            seen.add(next_url)
            resp = self._request("GET", next_url)
            data = resp.json()
            if isinstance(data, list):
                results.extend(item for item in data if isinstance(item, dict))
                break
            page_items = data.get("results") or []
            results.extend(item for item in page_items if isinstance(item, dict))
            raw_next = data.get("next")
            next_url = str(raw_next) if raw_next else None
        return results

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------

    def get_document(self, doc_id: int) -> dict[str, Any]:
        resp = self._request("GET", f"/api/documents/{doc_id}/")
        data = resp.json()
        if not isinstance(data, dict):
            raise PaperlessApiError(f"Expected document object for ID {doc_id}")
        return data

    def download_document(self, doc_id: int, *, original: bool = True) -> tuple[bytes, str]:
        query = "?original=true" if original else ""
        resp = self._request("GET", f"/api/documents/{doc_id}/download/{query}")
        disposition = resp.headers.get("content-disposition", "")
        filename = _extract_filename(disposition) or f"document-{doc_id}.pdf"
        return resp.body, filename

    def iter_documents(
        self,
        *,
        tag_name: str | None = None,
        limit: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        params: dict[str, str] = {"ordering": "id"}
        if tag_name:
            params["tags__name__iexact"] = tag_name
        query = urllib.parse.urlencode(params)
        next_url: str | None = f"/api/documents/?{query}"
        seen: set[str] = set()
        yielded = 0

        while next_url:
            if next_url in seen:
                break
            seen.add(next_url)
            resp = self._request("GET", next_url)
            data = resp.json()
            items = data if isinstance(data, list) else (data.get("results") or [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                yield item
                yielded += 1
                if limit is not None and yielded >= limit:
                    return
            if isinstance(data, list):
                break
            raw_next = data.get("next")
            next_url = str(raw_next) if raw_next else None

    def patch_document(self, doc_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        resp = self._request("PATCH", f"/api/documents/{doc_id}/", payload=payload)
        data = resp.json()
        if not isinstance(data, dict):
            raise PaperlessApiError(f"Unexpected PATCH response for document {doc_id}")
        return data

    def add_note(self, doc_id: int, note: str) -> Any:
        resp = self._request("POST", f"/api/documents/{doc_id}/notes/", payload={"note": note})
        return resp.json()

    # ------------------------------------------------------------------
    # Entity caches and case-insensitive lookup / creation
    # ------------------------------------------------------------------

    def list_tags(self) -> list[dict[str, Any]]:
        if self._tags_cache is None:
            self._tags_cache = self._paginate("/api/tags/?page_size=200")
        return list(self._tags_cache)

    def list_correspondents(self) -> list[dict[str, Any]]:
        if self._correspondents_cache is None:
            self._correspondents_cache = self._paginate("/api/correspondents/?page_size=200")
        return list(self._correspondents_cache)

    def list_document_types(self) -> list[dict[str, Any]]:
        if self._document_types_cache is None:
            self._document_types_cache = self._paginate("/api/document_types/?page_size=200")
        return list(self._document_types_cache)

    def list_custom_fields(self) -> list[dict[str, Any]]:
        if self._custom_fields_cache is None:
            self._custom_fields_cache = self._paginate("/api/custom_fields/?page_size=200")
        return list(self._custom_fields_cache)

    def find_tag(self, name: str) -> dict[str, Any] | None:
        return _find_by_name(self.list_tags(), name)

    def find_correspondent(self, name: str) -> dict[str, Any] | None:
        return _find_by_name(self.list_correspondents(), name)

    def find_document_type(self, name: str) -> dict[str, Any] | None:
        return _find_by_name(self.list_document_types(), name)

    def find_custom_field(self, name: str) -> dict[str, Any] | None:
        return _find_by_name(self.list_custom_fields(), name)

    def tag_names_for_ids(self, tag_ids: list[int]) -> set[str]:
        id_to_name = {
            int(t["id"]): str(t["name"]) for t in self.list_tags() if "id" in t and "name" in t
        }
        return {id_to_name[tid] for tid in tag_ids if tid in id_to_name}

    def ensure_tag(self, name: str, *, create: bool) -> int | None:
        existing = self.find_tag(name)
        if existing is not None:
            return int(existing["id"])
        if not create:
            return None
        resp = self._request("POST", "/api/tags/", payload={"name": name})
        created = resp.json()
        if self._tags_cache is not None:
            self._tags_cache.append(created)
        return int(created["id"])

    def ensure_correspondent(self, name: str, *, create: bool) -> int | None:
        existing = self.find_correspondent(name)
        if existing is not None:
            return int(existing["id"])
        if not create:
            return None
        resp = self._request("POST", "/api/correspondents/", payload={"name": name})
        created = resp.json()
        if self._correspondents_cache is not None:
            self._correspondents_cache.append(created)
        return int(created["id"])

    def ensure_document_type(self, name: str, *, create: bool) -> int | None:
        existing = self.find_document_type(name)
        if existing is not None:
            return int(existing["id"])
        if not create:
            return None
        resp = self._request("POST", "/api/document_types/", payload={"name": name})
        created = resp.json()
        if self._document_types_cache is not None:
            self._document_types_cache.append(created)
        return int(created["id"])

    def ensure_custom_field(
        self,
        name: str,
        data_type: str,
        *,
        create: bool,
        default_currency: str | None = None,
    ) -> int | None:
        existing = self.find_custom_field(name)
        if existing is not None:
            return int(existing["id"])
        if not create:
            return None
        payload: dict[str, Any] = {"name": name, "data_type": data_type}
        if data_type == "monetary" and default_currency:
            payload["extra_data"] = {"default_currency": default_currency}
        resp = self._request("POST", "/api/custom_fields/", payload=payload)
        created = resp.json()
        if self._custom_fields_cache is not None:
            self._custom_fields_cache.append(created)
        return int(created["id"])


def _find_by_name(items: list[dict[str, Any]], target: str) -> dict[str, Any] | None:
    needle = target.strip().casefold()
    for item in items:
        name = item.get("name")
        if isinstance(name, str) and name.strip().casefold() == needle:
            return item
    return None


def _extract_filename(content_disposition: str) -> str | None:
    if not content_disposition:
        return None
    m_star = re.search(r"filename\*=UTF-8''([^;]+)", content_disposition, flags=re.IGNORECASE)
    if m_star:
        return urllib.parse.unquote(m_star.group(1)).strip().strip('"')
    m_plain = re.search(r'filename="?([^";]+)"?', content_disposition, flags=re.IGNORECASE)
    if m_plain:
        return m_plain.group(1).strip()
    return None
