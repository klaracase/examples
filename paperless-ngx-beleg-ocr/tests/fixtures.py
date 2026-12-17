"""100% synthetic test fixtures and in-memory HTTP transports for Paperless & llama-server."""

from __future__ import annotations

import io
import json
import urllib.parse
from dataclasses import dataclass
from typing import Any

from paperless_beleg_ocr.ocr_client import HttpResponse

# ---------------------------------------------------------------------------
# 100% synthetic German accounting fixtures matching beleg-ocr/schema.py 1:1
# ---------------------------------------------------------------------------

SAMPLE_RECHNUNG: dict[str, Any] = {
    "doc_type": "rechnung",
    "invoice_number": "RE-2026-0142",
    "issue_date": "15.11.2026",
    "service_period": "01.11.2026 - 30.11.2026",
    "vendor_name": "Nordlicht Software GmbH",
    "vendor_address": "Beispielweg 12, 20095 Hamburg",
    "vendor_ust_id": "DE123456789",
    "vendor_steuernummer": "48/123/45678",
    "vendor_iban": "DE89 3704 0044 0532 0130 00",
    "vendor_bic": "COBADEFFXXX",
    "customer_name": "Musterbau AG",
    "customer_address": "Werkstraße 8, 80331 München",
    "reverse_charge": False,
    "skonto_note": "2% Skonto bei Zahlung innerhalb von 10 Tagen",
    "line_items": [
        {
            "position": 1,
            "description": "Cloud-Lizenz Paket Pro",
            "quantity": 2,
            "unit": "Monat",
            "unit_price_cents": 120000,
            "vat_rate_pct": 19,
            "net_cents": 240000,
        },
        {
            "position": 2,
            "description": "Fachbuch Buchhaltung Kompakt",
            "quantity": 1,
            "unit": "Stück",
            "unit_price_cents": 20900,
            "vat_rate_pct": 7,
            "net_cents": 20900,
        },
    ],
    "vat_breakdown": [
        {"rate_pct": 19, "net_cents": 240000, "vat_cents": 45600, "gross_cents": 285600},
        {"rate_pct": 7, "net_cents": 20900, "vat_cents": 1463, "gross_cents": 22363},
    ],
    "total_net_cents": 260900,
    "total_vat_cents": 47063,
    "total_gross_cents": 307963,
    "currency": "EUR",
}

SAMPLE_KONTOAUSZUG: dict[str, Any] = {
    "doc_type": "kontoauszug",
    "bank_name": "Sparkasse Beispielstadt",
    "account_holder": "Musterbau AG",
    "iban": "DE12500105170648489890",
    "bic": "BYLADEM1001",
    "statement_number": "11/2026",
    "period_start": "01.11.2026",
    "period_end": "30.11.2026",
    "opening_balance_cents": 125000,
    "closing_balance_cents": 265537,
    "transactions": [
        {
            "booking_date": "16.11.2026",
            "value_date": "16.11.2026",
            "counterparty": "Nordlicht Software GmbH",
            "purpose_lines": ["RE-2026-0142", "Kundennummer 9001"],
            "amount_cents": -307963,
        },
        {
            "booking_date": "20.11.2026",
            "value_date": "20.11.2026",
            "counterparty": "Alpenwerk GmbH",
            "purpose_lines": ["Abschlagszahlung Projekt 44"],
            "amount_cents": 450000,
        },
        {
            "booking_date": "30.11.2026",
            "value_date": "30.11.2026",
            "counterparty": "Sparkasse Beispielstadt",
            "purpose_lines": ["Kontoführungsentgelt 11/2026"],
            "amount_cents": -1500,
        },
    ],
    "currency": "EUR",
}

SAMPLE_KASSENBON: dict[str, Any] = {
    "doc_type": "kassenbon",
    "merchant_name": "Gasthof Zum Goldenen Anker",
    "merchant_address": "Marktplatz 4, 90402 Nürnberg",
    "tax_id": "DE298765432",
    "date": "14.11.2026",
    "time": "19:42",
    "receipt_number": "BON-2026-4418",
    "tse_serial": "TSE-DEMO-0001-ABCD",
    "items": [
        {
            "description": "Tagesmenü",
            "quantity": 2,
            "unit_price_cents": 2250,
            "gross_cents": 4500,
            "vat_rate_pct": 7,
            "vat_code": "B",
        },
        {
            "description": "Mineralwasser & Kaffee",
            "quantity": 2,
            "unit_price_cents": 950,
            "gross_cents": 1900,
            "vat_rate_pct": 19,
            "vat_code": "A",
        },
    ],
    "vat_breakdown": [
        {"rate_pct": 7, "net_cents": 4206, "vat_cents": 294, "gross_cents": 4500},
        {"rate_pct": 19, "net_cents": 1597, "vat_cents": 303, "gross_cents": 1900},
    ],
    "total_gross_cents": 6400,
    "payment_method": "EC-Karte",
    "is_bewirtungsbeleg": True,
    "tip_cents": 600,
    "total_with_tip_cents": 7000,
    "bewirtung_anlass": "Projektbesprechung Q4",
    "bewirtung_teilnehmer": "Max Beispiel, Anna Muster",
    "currency": "EUR",
}

SAMPLE_LOHNABRECHNUNG: dict[str, Any] = {
    "doc_type": "lohnabrechnung",
    "employer_name": "Musterbau AG",
    "employer_address": "Werkstraße 8, 80331 München",
    "employee_name": "Erika Beispiel",
    "personal_number": "00421",
    "payroll_month": "11/2026",
    "tax_class": "I",
    "tax_id": "12345678901",
    "sv_number": "12150685B001",
    "health_insurer": "Beispielkasse Nord",
    "employee_iban": "DE02120300000000202051",
    "earnings": [
        {"code": "001", "label": "Gehalt", "amount_cents": 460000},
        {"code": "200", "label": "Vermögenswirksame Leistungen", "amount_cents": 20000},
    ],
    "total_gross_cents": 480000,
    "lohnsteuer_cents": 78500,
    "soli_cents": 0,
    "kirchensteuer_cents": 5750,
    "total_taxes_cents": 84250,
    "kv_cents": 38400,
    "rv_cents": 44640,
    "av_cents": 6240,
    "pv_cents": 9120,
    "total_social_cents": 98400,
    "net_payout_cents": 297350,
    "currency": "EUR",
}

SAMPLE_OTHER: dict[str, Any] = {
    "doc_type": "other",
    "document_category": "vertrag",
    "title": "Wartungsvertrag 2026",
    "issuer_name": "Nordlicht Software GmbH",
    "date": "02.11.2026",
    "summary": "Jährlicher Software-Wartungsvertrag ohne Rechnungsbetrag.",
}


# ---------------------------------------------------------------------------
# Synthetic image & PDF byte builders
# ---------------------------------------------------------------------------


def make_png_bytes(width: int = 32, height: int = 32) -> bytes:
    """Create a small valid RGB PNG byte buffer via Pillow."""
    from PIL import Image

    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_pdf_bytes(num_pages: int = 1) -> bytes:
    """Create a valid minimal multi-page PDF using Pillow."""
    from PIL import Image

    pages = [Image.new("RGB", (200, 280), color=(255, 255, 255)) for _ in range(num_pages)]
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# In-memory HTTP mock transports
# ---------------------------------------------------------------------------


@dataclass
class RecordedRequest:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None


class MockLlamaTransport:
    """Mock llama-server OpenAI-compatible HTTP transport."""

    def __init__(
        self,
        responses: list[str] | None = None,
        *,
        health_status: int = 200,
        completions_status: int = 200,
        connection_error: str | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.health_status = health_status
        self.completions_status = completions_status
        self.connection_error = connection_error
        self.requests: list[RecordedRequest] = []
        self._call_index = 0

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse:
        self.requests.append(RecordedRequest(method, url, dict(headers or {}), body))
        if self.connection_error:
            raise ConnectionError(self.connection_error)

        if url.endswith("/health"):
            payload = (
                {"status": "ok"}
                if self.health_status == 200
                else {"error": {"message": "Loading model"}}
            )
            return HttpResponse(
                status=self.health_status,
                body=json.dumps(payload).encode("utf-8"),
                headers={"content-type": "application/json"},
            )

        if self.completions_status != 200:
            return HttpResponse(
                status=self.completions_status,
                body=json.dumps({"error": {"message": "server error"}}).encode("utf-8"),
                headers={"content-type": "application/json"},
            )

        if not self.responses:
            content = json.dumps(SAMPLE_RECHNUNG)
        else:
            idx = min(self._call_index, len(self.responses) - 1)
            content = self.responses[idx]
            self._call_index += 1

        envelope = {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
        }
        return HttpResponse(
            status=200,
            body=json.dumps(envelope).encode("utf-8"),
            headers={"content-type": "application/json"},
        )


class MockPaperlessTransport:
    """In-memory Paperless-ngx REST API simulator with real pagination support."""

    def __init__(
        self,
        *,
        documents: dict[int, dict[str, Any]] | None = None,
        files: dict[int, tuple[bytes, str]] | None = None,
        tags: list[dict[str, Any]] | None = None,
        correspondents: list[dict[str, Any]] | None = None,
        document_types: list[dict[str, Any]] | None = None,
        custom_fields: list[dict[str, Any]] | None = None,
        page_size: int = 50,
    ) -> None:
        self.documents: dict[int, dict[str, Any]] = {
            k: dict(v) for k, v in (documents or {}).items()
        }
        self.files: dict[int, tuple[bytes, str]] = dict(files or {})
        self.tags: list[dict[str, Any]] = [dict(x) for x in (tags or [])]
        self.correspondents: list[dict[str, Any]] = [dict(x) for x in (correspondents or [])]
        self.document_types: list[dict[str, Any]] = [dict(x) for x in (document_types or [])]
        self.custom_fields: list[dict[str, Any]] = [dict(x) for x in (custom_fields or [])]
        self.notes: dict[int, list[dict[str, Any]]] = {}
        self.page_size = page_size
        self.requests: list[RecordedRequest] = []

    def _next_id(self, items: list[dict[str, Any]]) -> int:
        return max((int(i["id"]) for i in items), default=0) + 1

    def _paginated_response(
        self,
        items: list[dict[str, Any]],
        parsed: urllib.parse.ParseResult,
        query: dict[str, list[str]],
    ) -> HttpResponse:
        page = int(query.get("page", ["1"])[0])
        size = min(int(query.get("page_size", [str(self.page_size)])[0]), self.page_size)
        start = (page - 1) * size
        end = start + size
        chunk = items[start:end]
        next_url: str | None = None
        if end < len(items):
            next_params = {k: v[0] for k, v in query.items()}
            next_params["page"] = str(page + 1)
            next_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{urllib.parse.urlencode(next_params)}"
        body = {"count": len(items), "next": next_url, "previous": None, "results": chunk}
        return HttpResponse(
            200, json.dumps(body).encode("utf-8"), {"content-type": "application/json"}
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse:
        self.requests.append(RecordedRequest(method.upper(), url, dict(headers or {}), body))
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        payload = json.loads(body.decode("utf-8")) if body else None

        # Document download
        if method == "GET" and path.startswith("/api/documents/") and path.endswith("/download/"):
            doc_id = int(path.split("/")[3])
            data, filename = self.files.get(doc_id, (make_png_bytes(), f"doc-{doc_id}.png"))
            return HttpResponse(
                200,
                data,
                {"content-disposition": f'attachment; filename="{filename}"'},
            )

        # Document notes
        if method == "POST" and path.startswith("/api/documents/") and path.endswith("/notes/"):
            doc_id = int(path.split("/")[3])
            entry = {"id": len(self.notes.get(doc_id, [])) + 1, "note": payload["note"]}
            self.notes.setdefault(doc_id, []).append(entry)
            return HttpResponse(
                200,
                json.dumps(self.notes[doc_id]).encode("utf-8"),
                {"content-type": "application/json"},
            )

        # Single document GET / PATCH
        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "documents":
            doc_id = int(parts[2])
            if doc_id not in self.documents:
                return HttpResponse(
                    404, b'{"detail":"Not found."}', {"content-type": "application/json"}
                )
            if method == "GET":
                return HttpResponse(
                    200,
                    json.dumps(self.documents[doc_id]).encode("utf-8"),
                    {"content-type": "application/json"},
                )
            if method == "PATCH":
                self.documents[doc_id].update(payload)
                return HttpResponse(
                    200,
                    json.dumps(self.documents[doc_id]).encode("utf-8"),
                    {"content-type": "application/json"},
                )

        # Document list GET
        if method == "GET" and path == "/api/documents/":
            docs = [self.documents[k] for k in sorted(self.documents)]
            tag_filter = query.get("tags__name__iexact", [None])[0]
            if tag_filter:
                needle = tag_filter.casefold()
                matching_ids = {
                    int(t["id"]) for t in self.tags if str(t.get("name", "")).casefold() == needle
                }
                docs = [d for d in docs if set(d.get("tags") or []) & matching_ids]
            return self._paginated_response(docs, parsed, query)

        # Entity endpoints
        collections: dict[str, list[dict[str, Any]]] = {
            "/api/tags/": self.tags,
            "/api/correspondents/": self.correspondents,
            "/api/document_types/": self.document_types,
            "/api/custom_fields/": self.custom_fields,
        }
        if path in collections:
            store = collections[path]
            if method == "GET":
                return self._paginated_response(store, parsed, query)
            if method == "POST":
                created = dict(payload)
                created["id"] = self._next_id(store)
                store.append(created)
                return HttpResponse(
                    201,
                    json.dumps(created).encode("utf-8"),
                    {"content-type": "application/json"},
                )

        return HttpResponse(
            404, b'{"detail":"Unhandled route"}', {"content-type": "application/json"}
        )
