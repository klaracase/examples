"""Exact accounting JSON schema matching klaracase/beleg-ocr-0.8b.

All field names match `beleg-ocr/schema.py` and `beleg-ocr/prompt.txt` 1:1.
Monetary values are stored as exact integer minor currency units (`*_cents`).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

DocType = Literal["rechnung", "kontoauszug", "kassenbon", "lohnabrechnung", "other"]
VALID_DOC_TYPES: frozenset[str] = frozenset(
    {"rechnung", "kontoauszug", "kassenbon", "lohnabrechnung", "other"}
)


class SchemaError(ValueError):
    """Raised when model output cannot be parsed into the official accounting schema."""


# ---------------------------------------------------------------------------
# Formatting, date, and IBAN helpers
# ---------------------------------------------------------------------------


def normalize_iban(iban: str) -> str:
    """Return an uppercase IBAN without whitespace."""
    return re.sub(r"\s+", "", iban).upper()


def format_iban_grouped(iban: str) -> str:
    """Format an IBAN in 4-character groups for display."""
    clean = normalize_iban(iban)
    return " ".join(clean[i : i + 4] for i in range(0, len(clean), 4))


def validate_iban(iban: str) -> bool:
    """Validate IBAN structure and ISO 13616 Mod-97 checksum."""
    clean = normalize_iban(iban)
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", clean):
        return False
    if clean.startswith("DE") and len(clean) != 22:
        return False
    rearranged = clean[4:] + clean[:4]
    digits = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return int(digits) % 97 == 1


def normalize_currency(raw: Any, *, default: str = "EUR") -> str:
    """Normalize a 3-letter ISO currency code."""
    if not isinstance(raw, str):
        return default
    cleaned = raw.strip().upper()
    if re.fullmatch(r"[A-Z]{3}", cleaned):
        return cleaned
    return default


def format_amount_de(cents: int, currency: str = "EUR") -> str:
    """Format integer cents into German display format, e.g. `1.234,56 EUR`."""
    negative = cents < 0
    euros, rem = divmod(abs(cents), 100)
    euro_str = f"{euros:,}".replace(",", ".")
    sign = "-" if negative else ""
    return f"{sign}{euro_str},{rem:02d} {currency}"


def format_amount_en(cents: int, currency: str = "EUR") -> str:
    """Format integer cents into English display format, e.g. `1,234.56 EUR`."""
    negative = cents < 0
    euros, rem = divmod(abs(cents), 100)
    sign = "-" if negative else ""
    return f"{sign}{euros:,}.{rem:02d} {currency}"


def format_paperless_monetary(cents: int, currency: str = "EUR") -> str:
    """Format integer cents for Paperless-ngx monetary custom fields (e.g. `EUR3104.71`)."""
    cur = normalize_currency(currency)
    negative = cents < 0
    euros, rem = divmod(abs(cents), 100)
    sign = "-" if negative else ""
    return f"{cur}{sign}{euros}.{rem:02d}"


def normalize_date_to_iso(raw: str | None) -> str | None:
    """Convert `DD.MM.YYYY`, `YYYY-MM-DD`, or `MM/YYYY` into ISO `YYYY-MM-DD`."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None

    m_de = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if m_de:
        day, month, year = int(m_de.group(1)), int(m_de.group(2)), int(m_de.group(3))
        return _safe_iso_date(year, month, day)

    m_iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m_iso:
        year, month, day = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        return _safe_iso_date(year, month, day)

    m_month_de = re.fullmatch(r"(\d{1,2})/(\d{4})", text)
    if m_month_de:
        month, year = int(m_month_de.group(1)), int(m_month_de.group(2))
        return _safe_iso_date(year, month, 1)

    m_month_iso = re.fullmatch(r"(\d{4})-(\d{1,2})", text)
    if m_month_iso:
        year, month = int(m_month_iso.group(1)), int(m_month_iso.group(2))
        return _safe_iso_date(year, month, 1)

    return None


def _safe_iso_date(year: int, month: int, day: int) -> str | None:
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Strict field parsing helpers
# ---------------------------------------------------------------------------


def _as_opt_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _as_opt_iban(value: Any) -> str | None:
    text = _as_opt_str(value)
    if text is None:
        return None
    return normalize_iban(text)


def _as_opt_int(value: Any, *, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise SchemaError(f"Field '{field_name}' must be an integer, got bool")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"[+-]?\d+", value.strip()):
        return int(value.strip())
    raise SchemaError(f"Field '{field_name}' must be an integer, got {value!r}")


def _as_opt_number(value: Any, *, field_name: str) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise SchemaError(f"Field '{field_name}' must be numeric, got bool")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else value
    if isinstance(value, str):
        cleaned = value.strip().replace(",", ".")
        try:
            num = float(cleaned)
            return int(num) if num.is_integer() else num
        except ValueError as exc:
            raise SchemaError(f"Field '{field_name}' must be numeric, got {value!r}") from exc
    raise SchemaError(f"Field '{field_name}' must be numeric, got {value!r}")


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no"}:
            return False
    return default


def _as_list(value: Any, *, field_name: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise SchemaError(f"Field '{field_name}' must be a list, got {type(value).__name__}")
    return value


# ---------------------------------------------------------------------------
# Canonical document dataclasses (1:1 with beleg-ocr/schema.py & prompt.txt)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VatBreakdownRow:
    rate_pct: int | float | None
    net_cents: int | None
    vat_cents: int | None
    gross_cents: int | None


@dataclass(frozen=True)
class InvoiceLineItem:
    position: int | None
    description: str | None
    quantity: int | float | None
    unit: str | None
    unit_price_cents: int | None
    vat_rate_pct: int | float | None
    net_cents: int | None


@dataclass(frozen=True)
class RechnungDoc:
    doc_type: Literal["rechnung"] = "rechnung"
    invoice_number: str | None = None
    issue_date: str | None = None
    service_period: str | None = None
    vendor_name: str | None = None
    vendor_address: str | None = None
    vendor_ust_id: str | None = None
    vendor_steuernummer: str | None = None
    vendor_iban: str | None = None
    vendor_bic: str | None = None
    customer_name: str | None = None
    customer_address: str | None = None
    reverse_charge: bool = False
    skonto_note: str | None = None
    line_items: list[InvoiceLineItem] = field(default_factory=list)
    vat_breakdown: list[VatBreakdownRow] = field(default_factory=list)
    total_net_cents: int | None = None
    total_vat_cents: int | None = None
    total_gross_cents: int | None = None
    currency: str = "EUR"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BankTransaction:
    booking_date: str | None
    value_date: str | None
    counterparty: str | None
    purpose_lines: list[str]
    amount_cents: int | None


@dataclass(frozen=True)
class KontoauszugDoc:
    doc_type: Literal["kontoauszug"] = "kontoauszug"
    bank_name: str | None = None
    account_holder: str | None = None
    iban: str | None = None
    bic: str | None = None
    statement_number: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    opening_balance_cents: int | None = None
    closing_balance_cents: int | None = None
    transactions: list[BankTransaction] = field(default_factory=list)
    currency: str = "EUR"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReceiptLineItem:
    description: str | None
    quantity: int | float | None
    unit_price_cents: int | None
    gross_cents: int | None
    vat_rate_pct: int | float | None
    vat_code: str | None


@dataclass(frozen=True)
class KassenbonDoc:
    doc_type: Literal["kassenbon"] = "kassenbon"
    merchant_name: str | None = None
    merchant_address: str | None = None
    tax_id: str | None = None
    date: str | None = None
    time: str | None = None
    receipt_number: str | None = None
    tse_serial: str | None = None
    items: list[ReceiptLineItem] = field(default_factory=list)
    vat_breakdown: list[VatBreakdownRow] = field(default_factory=list)
    total_gross_cents: int | None = None
    payment_method: str | None = None
    is_bewirtungsbeleg: bool = False
    tip_cents: int | None = None
    total_with_tip_cents: int | None = None
    bewirtung_anlass: str | None = None
    bewirtung_teilnehmer: str | None = None
    currency: str = "EUR"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PayrollEarningItem:
    code: str | None
    label: str | None
    amount_cents: int | None


@dataclass(frozen=True)
class LohnabrechnungDoc:
    doc_type: Literal["lohnabrechnung"] = "lohnabrechnung"
    employer_name: str | None = None
    employer_address: str | None = None
    employee_name: str | None = None
    personal_number: str | None = None
    payroll_month: str | None = None
    tax_class: str | None = None
    tax_id: str | None = None
    sv_number: str | None = None
    health_insurer: str | None = None
    employee_iban: str | None = None
    earnings: list[PayrollEarningItem] = field(default_factory=list)
    total_gross_cents: int | None = None
    lohnsteuer_cents: int | None = None
    soli_cents: int | None = None
    kirchensteuer_cents: int | None = None
    total_taxes_cents: int | None = None
    kv_cents: int | None = None
    rv_cents: int | None = None
    av_cents: int | None = None
    pv_cents: int | None = None
    total_social_cents: int | None = None
    net_payout_cents: int | None = None
    currency: str = "EUR"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OtherDoc:
    doc_type: Literal["other"] = "other"
    document_category: str | None = None
    title: str | None = None
    issuer_name: str | None = None
    date: str | None = None
    summary: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


AccountingDoc = RechnungDoc | KontoauszugDoc | KassenbonDoc | LohnabrechnungDoc | OtherDoc


# ---------------------------------------------------------------------------
# JSON extraction and schema validation
# ---------------------------------------------------------------------------


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a single JSON object from raw LLM output (handles fences and whitespace)."""
    if not raw_text or not raw_text.strip():
        raise SchemaError("Model returned empty response")

    cleaned = raw_text.strip()
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()

    fence_match = re.search(
        r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE
    )
    if fence_match:
        cleaned = fence_match.group(1).strip()
    elif cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    brace_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if brace_match:
        try:
            parsed = json.loads(brace_match.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise SchemaError(f"Malformed JSON object in model output: {exc}") from exc

    raise SchemaError("Could not locate a valid JSON object in model output")


def _parse_vat_breakdown(raw_rows: Any) -> list[VatBreakdownRow]:
    rows: list[VatBreakdownRow] = []
    for idx, entry in enumerate(_as_list(raw_rows, field_name="vat_breakdown")):
        if not isinstance(entry, dict):
            raise SchemaError(f"vat_breakdown[{idx}] must be an object")
        rows.append(
            VatBreakdownRow(
                rate_pct=_as_opt_number(entry.get("rate_pct"), field_name="rate_pct"),
                net_cents=_as_opt_int(entry.get("net_cents"), field_name="net_cents"),
                vat_cents=_as_opt_int(entry.get("vat_cents"), field_name="vat_cents"),
                gross_cents=_as_opt_int(entry.get("gross_cents"), field_name="gross_cents"),
            )
        )
    return rows


def parse_accounting_doc(raw: dict[str, Any]) -> AccountingDoc:
    """Validate and parse a JSON dict into the matching AccountingDoc dataclass."""
    if not isinstance(raw, dict):
        raise SchemaError("Expected a JSON object at top level")

    doc_type = raw.get("doc_type")
    if not isinstance(doc_type, str) or doc_type.strip().lower() not in VALID_DOC_TYPES:
        raise SchemaError(f"Unsupported or missing doc_type: {doc_type!r}")
    normalized_type = doc_type.strip().lower()

    if normalized_type == "rechnung":
        line_items: list[InvoiceLineItem] = []
        for idx, item in enumerate(_as_list(raw.get("line_items"), field_name="line_items")):
            if not isinstance(item, dict):
                raise SchemaError(f"line_items[{idx}] must be an object")
            line_items.append(
                InvoiceLineItem(
                    position=_as_opt_int(item.get("position"), field_name="position"),
                    description=_as_opt_str(item.get("description")),
                    quantity=_as_opt_number(item.get("quantity"), field_name="quantity"),
                    unit=_as_opt_str(item.get("unit")),
                    unit_price_cents=_as_opt_int(
                        item.get("unit_price_cents"), field_name="unit_price_cents"
                    ),
                    vat_rate_pct=_as_opt_number(
                        item.get("vat_rate_pct"), field_name="vat_rate_pct"
                    ),
                    net_cents=_as_opt_int(item.get("net_cents"), field_name="net_cents"),
                )
            )
        return RechnungDoc(
            invoice_number=_as_opt_str(raw.get("invoice_number")),
            issue_date=_as_opt_str(raw.get("issue_date")),
            service_period=_as_opt_str(raw.get("service_period")),
            vendor_name=_as_opt_str(raw.get("vendor_name")),
            vendor_address=_as_opt_str(raw.get("vendor_address")),
            vendor_ust_id=_as_opt_str(raw.get("vendor_ust_id")),
            vendor_steuernummer=_as_opt_str(raw.get("vendor_steuernummer")),
            vendor_iban=_as_opt_iban(raw.get("vendor_iban")),
            vendor_bic=_as_opt_str(raw.get("vendor_bic")),
            customer_name=_as_opt_str(raw.get("customer_name")),
            customer_address=_as_opt_str(raw.get("customer_address")),
            reverse_charge=_as_bool(raw.get("reverse_charge"), default=False),
            skonto_note=_as_opt_str(raw.get("skonto_note")),
            line_items=line_items,
            vat_breakdown=_parse_vat_breakdown(raw.get("vat_breakdown")),
            total_net_cents=_as_opt_int(raw.get("total_net_cents"), field_name="total_net_cents"),
            total_vat_cents=_as_opt_int(raw.get("total_vat_cents"), field_name="total_vat_cents"),
            total_gross_cents=_as_opt_int(
                raw.get("total_gross_cents"), field_name="total_gross_cents"
            ),
            currency=normalize_currency(raw.get("currency")),
        )

    if normalized_type == "kontoauszug":
        transactions: list[BankTransaction] = []
        for idx, tx in enumerate(_as_list(raw.get("transactions"), field_name="transactions")):
            if not isinstance(tx, dict):
                raise SchemaError(f"transactions[{idx}] must be an object")
            raw_purpose = tx.get("purpose_lines")
            if isinstance(raw_purpose, str):
                purpose_lines = [raw_purpose.strip()] if raw_purpose.strip() else []
            else:
                purpose_lines = [
                    str(line).strip()
                    for line in _as_list(raw_purpose, field_name="purpose_lines")
                    if str(line).strip()
                ]
            transactions.append(
                BankTransaction(
                    booking_date=_as_opt_str(tx.get("booking_date")),
                    value_date=_as_opt_str(tx.get("value_date")),
                    counterparty=_as_opt_str(tx.get("counterparty")),
                    purpose_lines=purpose_lines,
                    amount_cents=_as_opt_int(tx.get("amount_cents"), field_name="amount_cents"),
                )
            )
        return KontoauszugDoc(
            bank_name=_as_opt_str(raw.get("bank_name")),
            account_holder=_as_opt_str(raw.get("account_holder")),
            iban=_as_opt_iban(raw.get("iban")),
            bic=_as_opt_str(raw.get("bic")),
            statement_number=_as_opt_str(raw.get("statement_number")),
            period_start=_as_opt_str(raw.get("period_start")),
            period_end=_as_opt_str(raw.get("period_end")),
            opening_balance_cents=_as_opt_int(
                raw.get("opening_balance_cents"), field_name="opening_balance_cents"
            ),
            closing_balance_cents=_as_opt_int(
                raw.get("closing_balance_cents"), field_name="closing_balance_cents"
            ),
            transactions=transactions,
            currency=normalize_currency(raw.get("currency")),
        )

    if normalized_type == "kassenbon":
        items: list[ReceiptLineItem] = []
        for idx, item in enumerate(_as_list(raw.get("items"), field_name="items")):
            if not isinstance(item, dict):
                raise SchemaError(f"items[{idx}] must be an object")
            items.append(
                ReceiptLineItem(
                    description=_as_opt_str(item.get("description")),
                    quantity=_as_opt_number(item.get("quantity"), field_name="quantity"),
                    unit_price_cents=_as_opt_int(
                        item.get("unit_price_cents"), field_name="unit_price_cents"
                    ),
                    gross_cents=_as_opt_int(item.get("gross_cents"), field_name="gross_cents"),
                    vat_rate_pct=_as_opt_number(
                        item.get("vat_rate_pct"), field_name="vat_rate_pct"
                    ),
                    vat_code=_as_opt_str(item.get("vat_code")),
                )
            )
        return KassenbonDoc(
            merchant_name=_as_opt_str(raw.get("merchant_name")),
            merchant_address=_as_opt_str(raw.get("merchant_address")),
            tax_id=_as_opt_str(raw.get("tax_id")),
            date=_as_opt_str(raw.get("date")),
            time=_as_opt_str(raw.get("time")),
            receipt_number=_as_opt_str(raw.get("receipt_number")),
            tse_serial=_as_opt_str(raw.get("tse_serial")),
            items=items,
            vat_breakdown=_parse_vat_breakdown(raw.get("vat_breakdown")),
            total_gross_cents=_as_opt_int(
                raw.get("total_gross_cents"), field_name="total_gross_cents"
            ),
            payment_method=_as_opt_str(raw.get("payment_method")),
            is_bewirtungsbeleg=_as_bool(raw.get("is_bewirtungsbeleg"), default=False),
            tip_cents=_as_opt_int(raw.get("tip_cents"), field_name="tip_cents"),
            total_with_tip_cents=_as_opt_int(
                raw.get("total_with_tip_cents"), field_name="total_with_tip_cents"
            ),
            bewirtung_anlass=_as_opt_str(raw.get("bewirtung_anlass")),
            bewirtung_teilnehmer=_as_opt_str(raw.get("bewirtung_teilnehmer")),
            currency=normalize_currency(raw.get("currency")),
        )

    if normalized_type == "lohnabrechnung":
        earnings: list[PayrollEarningItem] = []
        for idx, item in enumerate(_as_list(raw.get("earnings"), field_name="earnings")):
            if not isinstance(item, dict):
                raise SchemaError(f"earnings[{idx}] must be an object")
            earnings.append(
                PayrollEarningItem(
                    code=_as_opt_str(item.get("code")),
                    label=_as_opt_str(item.get("label")),
                    amount_cents=_as_opt_int(item.get("amount_cents"), field_name="amount_cents"),
                )
            )
        return LohnabrechnungDoc(
            employer_name=_as_opt_str(raw.get("employer_name")),
            employer_address=_as_opt_str(raw.get("employer_address")),
            employee_name=_as_opt_str(raw.get("employee_name")),
            personal_number=_as_opt_str(raw.get("personal_number")),
            payroll_month=_as_opt_str(raw.get("payroll_month")),
            tax_class=_as_opt_str(raw.get("tax_class")),
            tax_id=_as_opt_str(raw.get("tax_id")),
            sv_number=_as_opt_str(raw.get("sv_number")),
            health_insurer=_as_opt_str(raw.get("health_insurer")),
            employee_iban=_as_opt_iban(raw.get("employee_iban")),
            earnings=earnings,
            total_gross_cents=_as_opt_int(
                raw.get("total_gross_cents"), field_name="total_gross_cents"
            ),
            lohnsteuer_cents=_as_opt_int(
                raw.get("lohnsteuer_cents"), field_name="lohnsteuer_cents"
            ),
            soli_cents=_as_opt_int(raw.get("soli_cents"), field_name="soli_cents"),
            kirchensteuer_cents=_as_opt_int(
                raw.get("kirchensteuer_cents"), field_name="kirchensteuer_cents"
            ),
            total_taxes_cents=_as_opt_int(
                raw.get("total_taxes_cents"), field_name="total_taxes_cents"
            ),
            kv_cents=_as_opt_int(raw.get("kv_cents"), field_name="kv_cents"),
            rv_cents=_as_opt_int(raw.get("rv_cents"), field_name="rv_cents"),
            av_cents=_as_opt_int(raw.get("av_cents"), field_name="av_cents"),
            pv_cents=_as_opt_int(raw.get("pv_cents"), field_name="pv_cents"),
            total_social_cents=_as_opt_int(
                raw.get("total_social_cents"), field_name="total_social_cents"
            ),
            net_payout_cents=_as_opt_int(
                raw.get("net_payout_cents"), field_name="net_payout_cents"
            ),
            currency=normalize_currency(raw.get("currency")),
        )

    return OtherDoc(
        document_category=_as_opt_str(raw.get("document_category")),
        title=_as_opt_str(raw.get("title")),
        issuer_name=_as_opt_str(raw.get("issuer_name")),
        date=_as_opt_str(raw.get("date")),
        summary=_as_opt_str(raw.get("summary")),
    )


def parse_model_output(raw_text: str) -> AccountingDoc:
    """Parse raw model text directly into a validated AccountingDoc."""
    return parse_accounting_doc(extract_json_object(raw_text))


# ---------------------------------------------------------------------------
# Multi-page document merger
# ---------------------------------------------------------------------------


def _first_present(values: list[Any]) -> Any:
    for val in values:
        if val is not None and val != "":
            return val
    return None


def _last_present(values: list[Any]) -> Any:
    for val in reversed(values):
        if val is not None and val != "":
            return val
    return None


def merge_page_documents(pages: list[AccountingDoc]) -> AccountingDoc:
    """Merge per-page OCR extractions from a multi-page PDF into one AccountingDoc."""
    if not pages:
        raise SchemaError("Cannot merge an empty list of page extractions")
    if len(pages) == 1:
        return pages[0]

    accounting_pages = [p for p in pages if not isinstance(p, OtherDoc)]
    if not accounting_pages:
        first = pages[0]
        assert isinstance(first, OtherDoc)
        summaries = [p.summary for p in pages if isinstance(p, OtherDoc) and p.summary]
        return OtherDoc(
            document_category=_first_present(
                [p.document_category for p in pages if isinstance(p, OtherDoc)]
            ),
            title=_first_present([p.title for p in pages if isinstance(p, OtherDoc)]),
            issuer_name=_first_present([p.issuer_name for p in pages if isinstance(p, OtherDoc)]),
            date=_first_present([p.date for p in pages if isinstance(p, OtherDoc)]),
            summary="\n".join(summaries) if summaries else None,
        )

    primary = accounting_pages[0]

    if isinstance(primary, RechnungDoc):
        matching = [p for p in accounting_pages if isinstance(p, RechnungDoc)]
        line_items: list[InvoiceLineItem] = []
        for p in matching:
            line_items.extend(p.line_items)
        vat_breakdown = next((p.vat_breakdown for p in reversed(matching) if p.vat_breakdown), [])
        return RechnungDoc(
            invoice_number=_first_present([p.invoice_number for p in matching]),
            issue_date=_first_present([p.issue_date for p in matching]),
            service_period=_first_present([p.service_period for p in matching]),
            vendor_name=_first_present([p.vendor_name for p in matching]),
            vendor_address=_first_present([p.vendor_address for p in matching]),
            vendor_ust_id=_first_present([p.vendor_ust_id for p in matching]),
            vendor_steuernummer=_first_present([p.vendor_steuernummer for p in matching]),
            vendor_iban=_first_present([p.vendor_iban for p in matching]),
            vendor_bic=_first_present([p.vendor_bic for p in matching]),
            customer_name=_first_present([p.customer_name for p in matching]),
            customer_address=_first_present([p.customer_address for p in matching]),
            reverse_charge=any(p.reverse_charge for p in matching),
            skonto_note=_last_present([p.skonto_note for p in matching]),
            line_items=line_items,
            vat_breakdown=vat_breakdown,
            total_net_cents=_last_present([p.total_net_cents for p in matching]),
            total_vat_cents=_last_present([p.total_vat_cents for p in matching]),
            total_gross_cents=_last_present([p.total_gross_cents for p in matching]),
            currency=_first_present([p.currency for p in matching]) or "EUR",
        )

    if isinstance(primary, KontoauszugDoc):
        matching = [p for p in accounting_pages if isinstance(p, KontoauszugDoc)]
        transactions: list[BankTransaction] = []
        for p in matching:
            transactions.extend(p.transactions)
        return KontoauszugDoc(
            bank_name=_first_present([p.bank_name for p in matching]),
            account_holder=_first_present([p.account_holder for p in matching]),
            iban=_first_present([p.iban for p in matching]),
            bic=_first_present([p.bic for p in matching]),
            statement_number=_first_present([p.statement_number for p in matching]),
            period_start=_first_present([p.period_start for p in matching]),
            period_end=_last_present([p.period_end for p in matching]),
            opening_balance_cents=_first_present([p.opening_balance_cents for p in matching]),
            closing_balance_cents=_last_present([p.closing_balance_cents for p in matching]),
            transactions=transactions,
            currency=_first_present([p.currency for p in matching]) or "EUR",
        )

    if isinstance(primary, KassenbonDoc):
        matching = [p for p in accounting_pages if isinstance(p, KassenbonDoc)]
        items: list[ReceiptLineItem] = []
        for p in matching:
            items.extend(p.items)
        vat_breakdown = next((p.vat_breakdown for p in reversed(matching) if p.vat_breakdown), [])
        return KassenbonDoc(
            merchant_name=_first_present([p.merchant_name for p in matching]),
            merchant_address=_first_present([p.merchant_address for p in matching]),
            tax_id=_first_present([p.tax_id for p in matching]),
            date=_first_present([p.date for p in matching]),
            time=_first_present([p.time for p in matching]),
            receipt_number=_first_present([p.receipt_number for p in matching]),
            tse_serial=_first_present([p.tse_serial for p in matching]),
            items=items,
            vat_breakdown=vat_breakdown,
            total_gross_cents=_last_present([p.total_gross_cents for p in matching]),
            payment_method=_first_present([p.payment_method for p in matching]),
            is_bewirtungsbeleg=any(p.is_bewirtungsbeleg for p in matching),
            tip_cents=_last_present([p.tip_cents for p in matching]),
            total_with_tip_cents=_last_present([p.total_with_tip_cents for p in matching]),
            bewirtung_anlass=_first_present([p.bewirtung_anlass for p in matching]),
            bewirtung_teilnehmer=_first_present([p.bewirtung_teilnehmer for p in matching]),
            currency=_first_present([p.currency for p in matching]) or "EUR",
        )

    # LohnabrechnungDoc
    matching = [p for p in accounting_pages if isinstance(p, LohnabrechnungDoc)]
    earnings: list[PayrollEarningItem] = []
    for p in matching:
        earnings.extend(p.earnings)
    return LohnabrechnungDoc(
        employer_name=_first_present([p.employer_name for p in matching]),
        employer_address=_first_present([p.employer_address for p in matching]),
        employee_name=_first_present([p.employee_name for p in matching]),
        personal_number=_first_present([p.personal_number for p in matching]),
        payroll_month=_first_present([p.payroll_month for p in matching]),
        tax_class=_first_present([p.tax_class for p in matching]),
        tax_id=_first_present([p.tax_id for p in matching]),
        sv_number=_first_present([p.sv_number for p in matching]),
        health_insurer=_first_present([p.health_insurer for p in matching]),
        employee_iban=_first_present([p.employee_iban for p in matching]),
        earnings=earnings,
        total_gross_cents=_last_present([p.total_gross_cents for p in matching]),
        lohnsteuer_cents=_last_present([p.lohnsteuer_cents for p in matching]),
        soli_cents=_last_present([p.soli_cents for p in matching]),
        kirchensteuer_cents=_last_present([p.kirchensteuer_cents for p in matching]),
        total_taxes_cents=_last_present([p.total_taxes_cents for p in matching]),
        kv_cents=_last_present([p.kv_cents for p in matching]),
        rv_cents=_last_present([p.rv_cents for p in matching]),
        av_cents=_last_present([p.av_cents for p in matching]),
        pv_cents=_last_present([p.pv_cents for p in matching]),
        total_social_cents=_last_present([p.total_social_cents for p in matching]),
        net_payout_cents=_last_present([p.net_payout_cents for p in matching]),
        currency=_first_present([p.currency for p in matching]) or "EUR",
    )
