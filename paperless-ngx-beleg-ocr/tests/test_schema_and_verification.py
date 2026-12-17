"""Tests for official prompt parity, exact schema parsing, and deterministic verification."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from paperless_beleg_ocr.prompts import (
    OFFICIAL_PROMPT_SHA256,
    OFFICIAL_PROMPT_TEXT,
    load_prompt,
    prompt_sha256,
)
from paperless_beleg_ocr.schema import (
    KassenbonDoc,
    KontoauszugDoc,
    LohnabrechnungDoc,
    OtherDoc,
    RechnungDoc,
    SchemaError,
    extract_json_object,
    format_paperless_monetary,
    merge_page_documents,
    normalize_date_to_iso,
    parse_accounting_doc,
    parse_model_output,
    validate_iban,
)
from paperless_beleg_ocr.verification import verify_document

from .fixtures import (
    SAMPLE_KASSENBON,
    SAMPLE_KONTOAUSZUG,
    SAMPLE_LOHNABRECHNUNG,
    SAMPLE_OTHER,
    SAMPLE_RECHNUNG,
)


def test_official_prompt_matches_canonical_sha256(tmp_path: Path) -> None:
    assert prompt_sha256(OFFICIAL_PROMPT_TEXT) == OFFICIAL_PROMPT_SHA256
    assert "doc_type" in load_prompt()

    override = tmp_path / "custom_prompt.txt"
    override.write_text("Custom prompt override\n", encoding="utf-8")
    assert load_prompt(override) == "Custom prompt override"


def test_parse_all_four_accounting_schemas_and_other_exact_fields() -> None:
    rechnung = parse_accounting_doc(SAMPLE_RECHNUNG)
    assert isinstance(rechnung, RechnungDoc)
    assert rechnung.invoice_number == "RE-2026-0142"
    assert rechnung.vendor_iban == "DE89370400440532013000"
    assert rechnung.total_gross_cents == 307963
    assert len(rechnung.line_items) == 2
    assert len(rechnung.vat_breakdown) == 2
    assert set(rechnung.to_dict().keys()) == set(SAMPLE_RECHNUNG.keys())

    konto = parse_accounting_doc(SAMPLE_KONTOAUSZUG)
    assert isinstance(konto, KontoauszugDoc)
    assert konto.opening_balance_cents == 125000
    assert konto.closing_balance_cents == 265537
    assert konto.transactions[0].amount_cents == -307963
    assert set(konto.to_dict().keys()) == set(SAMPLE_KONTOAUSZUG.keys())

    bon = parse_accounting_doc(SAMPLE_KASSENBON)
    assert isinstance(bon, KassenbonDoc)
    assert bon.is_bewirtungsbeleg is True
    assert bon.tip_cents == 600
    assert bon.total_with_tip_cents == 7000
    assert set(bon.to_dict().keys()) == set(SAMPLE_KASSENBON.keys())

    lohn = parse_accounting_doc(SAMPLE_LOHNABRECHNUNG)
    assert isinstance(lohn, LohnabrechnungDoc)
    assert lohn.payroll_month == "11/2026"
    assert lohn.net_payout_cents == 297350
    assert set(lohn.to_dict().keys()) == set(SAMPLE_LOHNABRECHNUNG.keys())

    other = parse_accounting_doc(SAMPLE_OTHER)
    assert isinstance(other, OtherDoc)
    assert other.document_category == "vertrag"
    assert set(other.to_dict().keys()) == set(SAMPLE_OTHER.keys())


def test_extract_json_handles_fences_think_blocks_and_rejects_bad_payloads() -> None:
    wrapped = f"<think>checking totals</think>\n```json\n{json.dumps(SAMPLE_RECHNUNG)}\n```\n"
    doc = parse_model_output(wrapped)
    assert isinstance(doc, RechnungDoc)
    assert doc.total_gross_cents == 307963

    with pytest.raises(SchemaError):
        extract_json_object("")

    with pytest.raises(SchemaError):
        extract_json_object("not json at all")

    with pytest.raises(SchemaError):
        parse_accounting_doc({"doc_type": "unknown_type"})

    bad_bool = copy.deepcopy(SAMPLE_RECHNUNG)
    bad_bool["total_gross_cents"] = True
    with pytest.raises(SchemaError):
        parse_accounting_doc(bad_bool)


def test_verification_passes_for_all_valid_accounting_documents() -> None:
    for payload in (SAMPLE_RECHNUNG, SAMPLE_KONTOAUSZUG, SAMPLE_KASSENBON, SAMPLE_LOHNABRECHNUNG):
        doc = parse_accounting_doc(payload)
        res = verify_document(doc)
        assert res.status == "verified", f"Expected verified for {doc.doc_type}, got {res.issues}"
        assert res.status_tag == "beleg-ocr:verified"
        assert res.issues == []

    other_res = verify_document(parse_accounting_doc(SAMPLE_OTHER))
    assert other_res.status == "other"
    assert other_res.status_tag is None


def test_verification_flags_arithmetic_and_iban_mismatches() -> None:
    # Invoice net + vat != gross
    bad_inv = copy.deepcopy(SAMPLE_RECHNUNG)
    bad_inv["total_gross_cents"] = 308000
    res_inv = verify_document(parse_accounting_doc(bad_inv))
    assert res_inv.status == "check"
    assert res_inv.status_tag == "beleg-ocr:check"
    assert any("totals mismatch" in issue for issue in res_inv.issues)

    # Invoice invalid IBAN Mod-97
    bad_iban = copy.deepcopy(SAMPLE_RECHNUNG)
    bad_iban["vendor_iban"] = "DE00370400440532013000"
    res_iban = verify_document(parse_accounting_doc(bad_iban))
    assert res_iban.status == "check"
    assert any("IBAN" in issue for issue in res_iban.issues)

    # Invoice reverse charge with non-zero VAT
    bad_rc = copy.deepcopy(SAMPLE_RECHNUNG)
    bad_rc["reverse_charge"] = True
    res_rc = verify_document(parse_accounting_doc(bad_rc))
    assert res_rc.status == "check"
    assert any("Reverse-charge" in issue for issue in res_rc.issues)

    # Bank statement S/H balance mismatch (wrong sign on debit!)
    bad_bank = copy.deepcopy(SAMPLE_KONTOAUSZUG)
    bad_bank["transactions"][0]["amount_cents"] = 307963
    res_bank = verify_document(parse_accounting_doc(bad_bank))
    assert res_bank.status == "check"
    assert any("Bank balance mismatch" in issue for issue in res_bank.issues)

    # Hospitality receipt tip mismatch
    bad_tip = copy.deepcopy(SAMPLE_KASSENBON)
    bad_tip["total_with_tip_cents"] = 7100
    res_tip = verify_document(parse_accounting_doc(bad_tip))
    assert res_tip.status == "check"
    assert any("total_with_tip_cents" in issue for issue in res_tip.issues)

    # Payroll net mismatch
    bad_pay = copy.deepcopy(SAMPLE_LOHNABRECHNUNG)
    bad_pay["net_payout_cents"] = 300000
    res_pay = verify_document(parse_accounting_doc(bad_pay))
    assert res_pay.status == "check"
    assert any("Payroll net mismatch" in issue for issue in res_pay.issues)

    # Multi-page truncation forces check
    trunc_res = verify_document(
        parse_accounting_doc(SAMPLE_RECHNUNG),
        truncated_pages=True,
        pages_processed=2,
        total_pages=4,
    )
    assert trunc_res.status == "check"
    assert any("2 of 4 pages" in issue for issue in trunc_res.issues)


def test_merge_multipage_invoice_and_bank_statement() -> None:
    page1_inv = copy.deepcopy(SAMPLE_RECHNUNG)
    page1_inv["line_items"] = [SAMPLE_RECHNUNG["line_items"][0]]
    page1_inv["vat_breakdown"] = []
    page1_inv["total_net_cents"] = None
    page1_inv["total_vat_cents"] = None
    page1_inv["total_gross_cents"] = None

    page2_inv = {
        "doc_type": "rechnung",
        "line_items": [SAMPLE_RECHNUNG["line_items"][1]],
        "vat_breakdown": SAMPLE_RECHNUNG["vat_breakdown"],
        "total_net_cents": SAMPLE_RECHNUNG["total_net_cents"],
        "total_vat_cents": SAMPLE_RECHNUNG["total_vat_cents"],
        "total_gross_cents": SAMPLE_RECHNUNG["total_gross_cents"],
        "currency": "EUR",
    }
    merged_inv = merge_page_documents(
        [parse_accounting_doc(page1_inv), parse_accounting_doc(page2_inv)]
    )
    assert isinstance(merged_inv, RechnungDoc)
    assert len(merged_inv.line_items) == 2
    assert merged_inv.invoice_number == "RE-2026-0142"
    assert verify_document(merged_inv).status == "verified"

    page1_bank = copy.deepcopy(SAMPLE_KONTOAUSZUG)
    page1_bank["transactions"] = SAMPLE_KONTOAUSZUG["transactions"][:2]
    page1_bank["closing_balance_cents"] = None

    page2_bank = {
        "doc_type": "kontoauszug",
        "period_end": "30.11.2026",
        "closing_balance_cents": SAMPLE_KONTOAUSZUG["closing_balance_cents"],
        "transactions": [SAMPLE_KONTOAUSZUG["transactions"][2]],
        "currency": "EUR",
    }
    merged_bank = merge_page_documents(
        [parse_accounting_doc(page1_bank), parse_accounting_doc(page2_bank)]
    )
    assert isinstance(merged_bank, KontoauszugDoc)
    assert len(merged_bank.transactions) == 3
    assert verify_document(merged_bank).status == "verified"


def test_iban_date_and_monetary_helpers() -> None:
    assert validate_iban("DE89 3704 0044 0532 0130 00") is True
    assert validate_iban("DE12500105170648489890") is True
    assert validate_iban("DE02120300000000202051") is True
    assert validate_iban("DE00370400440532013000") is False
    assert validate_iban("DE89370400") is False

    assert normalize_date_to_iso("15.11.2026") == "2026-11-15"
    assert normalize_date_to_iso("2026-11-15") == "2026-11-15"
    assert normalize_date_to_iso("11/2026") == "2026-11-01"
    assert normalize_date_to_iso("31.02.2026") is None
    assert normalize_date_to_iso(None) is None

    assert format_paperless_monetary(310471, "EUR") == "EUR3104.71"
    assert format_paperless_monetary(-4500, "EUR") == "EUR-45.00"
    assert format_paperless_monetary(990, "CHF") == "CHF9.90"
