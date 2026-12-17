"""Tests for Paperless-ngx REST client, idempotency, overwrite protection, and dry-run."""

from __future__ import annotations

import copy
import json

from paperless_beleg_ocr.config import Config
from paperless_beleg_ocr.ocr_client import BelegOcrClient
from paperless_beleg_ocr.paperless_client import PaperlessClient
from paperless_beleg_ocr.pipeline import process_document

from .fixtures import (
    SAMPLE_KASSENBON,
    SAMPLE_KONTOAUSZUG,
    SAMPLE_LOHNABRECHNUNG,
    SAMPLE_OTHER,
    SAMPLE_RECHNUNG,
    MockLlamaTransport,
    MockPaperlessTransport,
    make_png_bytes,
)


def _make_base_doc(doc_id: int = 42, **overrides: object) -> dict[str, object]:
    doc: dict[str, object] = {
        "id": doc_id,
        "title": "",
        "correspondent": None,
        "document_type": None,
        "created": "",
        "tags": [],
        "custom_fields": [],
    }
    doc.update(overrides)
    return doc


def test_paperless_client_pagination_and_case_insensitive_entity_reuse() -> None:
    pl_transport = MockPaperlessTransport(
        tags=[{"id": 1, "name": "inbox"}, {"id": 2, "name": "Finance"}],
        correspondents=[
            {"id": 10, "name": "nordlicht software gmbh"},
            {"id": 11, "name": "Alpenwerk GmbH"},
        ],
        document_types=[{"id": 20, "name": "rechnung"}],
        page_size=1,  # force multi-page pagination on every list endpoint
    )
    client = PaperlessClient("http://paperless:8000", "test-token", transport=pl_transport)

    assert len(client.list_tags()) == 2
    assert client.ensure_correspondent("Nordlicht Software GmbH", create=True) == 10
    assert client.ensure_document_type("Rechnung", create=True) == 20
    # Zero POSTs because both matched case-insensitively across paginated results
    assert not any(r.method == "POST" for r in pl_transport.requests)


def test_end_to_end_invoice_creates_custom_fields_and_note() -> None:
    pl_transport = MockPaperlessTransport(
        documents={42: _make_base_doc(42)},
        files={42: (make_png_bytes(), "invoice.png")},
    )
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])

    config = Config(paperless_token="secret-test-token", locale="de", doc_class_tags=True)
    outcome = process_document(
        42,
        config=config,
        paperless=PaperlessClient(
            "http://paperless:8000", "secret-test-token", transport=pl_transport
        ),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )

    assert outcome.action == "updated"
    assert outcome.doc_type == "rechnung"
    assert outcome.verification is not None
    assert outcome.verification.status == "verified"

    updated = pl_transport.documents[42]
    assert updated["created"] == "2026-11-15"
    assert updated["title"] == "Nordlicht Software GmbH - Rechnung - RE-2026-0142"

    # Verify custom fields created with proper Paperless monetary format & EUR currency
    cf_by_id = {cf["id"]: cf for cf in pl_transport.custom_fields}
    values_by_name = {
        cf_by_id[item["field"]]["name"]: item["value"] for item in updated["custom_fields"]
    }
    assert values_by_name["Bruttobetrag"] == "EUR3079.63"
    assert values_by_name["Nettobetrag"] == "EUR2609.00"
    assert values_by_name["MwSt-Betrag"] == "EUR470.63"
    assert values_by_name["Rechnungsnummer"] == "RE-2026-0142"
    assert values_by_name["IBAN"] == "DE89370400440532013000"
    assert values_by_name["USt-IdNr."] == "DE123456789"
    assert values_by_name["Beleg-OCR Status"] == "verified"

    gross_spec = next(cf for cf in pl_transport.custom_fields if cf["name"] == "Bruttobetrag")
    assert gross_spec["data_type"] == "monetary"
    assert gross_spec["extra_data"] == {"default_currency": "EUR"}

    tag_names = {t["name"] for t in pl_transport.tags if t["id"] in updated["tags"]}
    assert tag_names == {"beleg-ocr:done", "beleg-ocr:verified", "beleg-ocr:rechnung"}

    # Verify structured note + raw JSON block
    assert len(pl_transport.notes[42]) == 1
    note_text = pl_transport.notes[42][0]["note"]
    assert "3.079,63 EUR" in note_text
    assert '"invoice_number": "RE-2026-0142"' in note_text
    assert "OEM SDK" in note_text

    # Verify zero outbound headers contain klaracase
    for req in pl_transport.requests + ocr_transport.requests:
        for k, v in req.headers.items():
            assert "klaracase" not in k.lower()
            assert "klaracase" not in v.lower()


def test_bank_statement_receipt_payroll_and_other_mappings() -> None:
    cases = [
        (101, SAMPLE_KONTOAUSZUG, "Kontoauszug", "2026-11-30", "verified"),
        (102, SAMPLE_KASSENBON, "Kassenbon", "2026-11-14", "verified"),
        (103, SAMPLE_LOHNABRECHNUNG, "Lohnabrechnung", "2026-11-01", "verified"),
        (104, SAMPLE_OTHER, None, "2026-11-02", "other"),
    ]
    for doc_id, sample, expected_dtype, expected_date, expected_status in cases:
        pl_transport = MockPaperlessTransport(documents={doc_id: _make_base_doc(doc_id)})
        ocr_transport = MockLlamaTransport(responses=[json.dumps(sample)])
        outcome = process_document(
            doc_id,
            config=Config(paperless_token="tok"),
            paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
            ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
        )
        assert outcome.action == "updated"
        assert outcome.verification is not None
        assert outcome.verification.status == expected_status

        doc = pl_transport.documents[doc_id]
        assert doc["created"] == expected_date
        if expected_dtype is None:
            assert doc["document_type"] is None
        else:
            dtype = next(d for d in pl_transport.document_types if d["id"] == doc["document_type"])
            assert dtype["name"] == expected_dtype

        cf_by_id = {cf["id"]: cf["name"] for cf in pl_transport.custom_fields}
        cf_vals = {cf_by_id[e["field"]]: e["value"] for e in doc["custom_fields"]}
        if doc_id == 101:
            assert cf_vals["IBAN"] == "DE12500105170648489890"
            assert "S" in pl_transport.notes[doc_id][0]["note"]
            assert "H" in pl_transport.notes[doc_id][0]["note"]
        elif doc_id == 102:
            assert cf_vals["Bruttobetrag"] == "EUR70.00"
            assert cf_vals["Nettobetrag"] == "EUR58.03"
            assert cf_vals["MwSt-Betrag"] == "EUR5.97"
        elif doc_id == 103:
            assert cf_vals["Bruttobetrag"] == "EUR4800.00"
            assert cf_vals["Nettobetrag"] == "EUR2973.50"
            assert cf_vals["IBAN"] == "DE02120300000000202051"
        elif doc_id == 104:
            assert set(cf_vals.keys()) == {"Beleg-OCR Status"}
            assert cf_vals["Beleg-OCR Status"] == "other"


def test_idempotency_skip_and_force_replaces_stale_check_tag() -> None:
    pl_transport = MockPaperlessTransport(
        documents={7: _make_base_doc(7, tags=[1, 2, 3])},
        tags=[
            {"id": 1, "name": "inbox"},
            {"id": 2, "name": "beleg-ocr:done"},
            {"id": 3, "name": "beleg-ocr:check"},
        ],
    )
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])

    # Default run skips already-processed document without calling llama-server
    skipped = process_document(
        7,
        config=Config(paperless_token="tok", force=False),
        paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )
    assert skipped.action == "skipped"
    assert len(ocr_transport.requests) == 0

    # --force re-processes and replaces stale beleg-ocr:check with beleg-ocr:verified
    forced = process_document(
        7,
        config=Config(paperless_token="tok", force=True),
        paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )
    assert forced.action == "updated"
    tag_names = {
        t["name"] for t in pl_transport.tags if t["id"] in pl_transport.documents[7]["tags"]
    }
    assert "inbox" in tag_names
    assert "beleg-ocr:done" in tag_names
    assert "beleg-ocr:verified" in tag_names
    assert "beleg-ocr:check" not in tag_names


def test_non_destructive_default_preserves_user_fields_and_overwrite_replaces_them() -> None:
    base_doc = _make_base_doc(
        9,
        title="My Custom Title",
        correspondent=55,
        document_type=66,
        created="2026-01-10",
        tags=[1],
        custom_fields=[{"field": 99, "value": "USER-KEEP"}, {"field": 100, "value": "EUR999.00"}],
    )
    pl_transport = MockPaperlessTransport(
        documents={9: copy.deepcopy(base_doc)},
        tags=[{"id": 1, "name": "important"}],
        correspondents=[{"id": 55, "name": "Existing Vendor"}],
        document_types=[{"id": 66, "name": "Existing Type"}],
        custom_fields=[
            {"id": 99, "name": "Project Code", "data_type": "string"},
            {"id": 100, "name": "Bruttobetrag", "data_type": "monetary"},
        ],
    )
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])

    # Non-destructive default
    process_document(
        9,
        config=Config(paperless_token="tok", overwrite=False),
        paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )
    doc = pl_transport.documents[9]
    assert doc["title"] == "My Custom Title"
    assert doc["correspondent"] == 55
    assert doc["document_type"] == 66
    assert doc["created"] == "2026-01-10"
    cf_map = {entry["field"]: entry["value"] for entry in doc["custom_fields"]}
    assert cf_map[99] == "USER-KEEP"
    assert cf_map[100] == "EUR999.00"  # existing non-empty Bruttobetrag preserved!

    # Now re-run with --force --overwrite
    process_document(
        9,
        config=Config(paperless_token="tok", force=True, overwrite=True),
        paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )
    doc_after = pl_transport.documents[9]
    assert doc_after["title"] == "Nordlicht Software GmbH - Rechnung - RE-2026-0142"
    assert doc_after["created"] == "2026-11-15"
    assert doc_after["correspondent"] != 55
    assert doc_after["document_type"] != 66
    cf_after = {entry["field"]: entry["value"] for entry in doc_after["custom_fields"]}
    assert cf_after[99] == "USER-KEEP"  # unrelated user custom field STILL preserved!
    assert cf_after[100] == "EUR3079.63"


def test_dry_run_makes_zero_write_calls_and_en_locale_maps_english_names() -> None:
    pl_transport = MockPaperlessTransport(documents={12: _make_base_doc(12)})
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])

    outcome = process_document(
        12,
        config=Config(paperless_token="tok", dry_run=True, locale="en"),
        paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )
    assert outcome.action == "dry_run"
    assert outcome.planned_entities["document_type"] == "Invoice"
    assert outcome.planned_entities["custom_fields"]["Gross Amount"] == "EUR3079.63"
    assert outcome.planned_entities["custom_fields"]["VAT ID"] == "DE123456789"
    assert not any(
        req.method in {"POST", "PATCH", "PUT", "DELETE"} for req in pl_transport.requests
    )


def test_tag_filter_and_no_create_entities() -> None:
    pl_transport = MockPaperlessTransport(
        documents={
            1: _make_base_doc(1, tags=[10]),
            2: _make_base_doc(2, tags=[11]),
        },
        tags=[{"id": 10, "name": "archive"}, {"id": 11, "name": "inbox"}],
    )
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])
    cfg = Config(paperless_token="tok", tag_filter=("inbox",), create_entities=False)

    skip = process_document(
        1,
        config=cfg,
        paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )
    assert skip.action == "skipped"

    ran = process_document(
        2,
        config=cfg,
        paperless=PaperlessClient("http://paperless:8000", "tok", transport=pl_transport),
        ocr=BelegOcrClient("http://beleg-ocr:8080/v1", transport=ocr_transport),
    )
    assert ran.action == "updated"
    assert not any(
        req.method == "POST" and not req.url.endswith("/notes/") for req in pl_transport.requests
    )
