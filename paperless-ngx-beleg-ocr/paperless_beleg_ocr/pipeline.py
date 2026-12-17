"""End-to-end document enrichment pipeline mapping OCR JSON into Paperless-ngx."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .config import Config, Locale
from .ocr_client import BelegOcrClient
from .paperless_client import PaperlessClient
from .renderer import RenderResult, render_document_bytes, render_document_file
from .schema import (
    AccountingDoc,
    KassenbonDoc,
    KontoauszugDoc,
    LohnabrechnungDoc,
    OtherDoc,
    RechnungDoc,
    format_amount_de,
    format_amount_en,
    format_iban_grouped,
    format_paperless_monetary,
    normalize_date_to_iso,
    normalize_iban,
)
from .verification import VerificationResult, verify_document

DONE_TAG = "beleg-ocr:done"
VERIFIED_TAG = "beleg-ocr:verified"
CHECK_TAG = "beleg-ocr:check"

DOCUMENT_TYPE_LABELS: dict[Locale, dict[str, str]] = {
    "de": {
        "rechnung": "Rechnung",
        "kontoauszug": "Kontoauszug",
        "kassenbon": "Kassenbon",
        "lohnabrechnung": "Lohnabrechnung",
    },
    "en": {
        "rechnung": "Invoice",
        "kontoauszug": "Bank Statement",
        "kassenbon": "Receipt",
        "lohnabrechnung": "Payslip",
    },
}


@dataclass(frozen=True)
class CustomFieldSpec:
    key: str
    name_de: str
    name_en: str
    data_type: Literal["monetary", "string"]
    default_currency: str | None = None

    def localized_name(self, locale: Locale) -> str:
        return self.name_en if locale == "en" else self.name_de


CUSTOM_FIELD_SPECS: dict[str, CustomFieldSpec] = {
    "gross": CustomFieldSpec("gross", "Bruttobetrag", "Gross Amount", "monetary", "EUR"),
    "net": CustomFieldSpec("net", "Nettobetrag", "Net Amount", "monetary", "EUR"),
    "vat": CustomFieldSpec("vat", "MwSt-Betrag", "VAT Amount", "monetary", "EUR"),
    "invoice_number": CustomFieldSpec(
        "invoice_number", "Rechnungsnummer", "Invoice Number", "string"
    ),
    "iban": CustomFieldSpec("iban", "IBAN", "IBAN", "string"),
    "tax_id": CustomFieldSpec("tax_id", "USt-IdNr.", "VAT ID", "string"),
    "status": CustomFieldSpec("status", "Beleg-OCR Status", "Beleg-OCR Status", "string"),
}


@dataclass(frozen=True)
class MappedMetadata:
    """Normalized Paperless metadata derived from an extracted AccountingDoc."""

    correspondent_name: str | None = None
    document_type_name: str | None = None
    created_iso: str | None = None
    suggested_title: str | None = None
    custom_fields: dict[str, str] = field(default_factory=dict)
    tags_to_add: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ProcessOutcome:
    """Result of processing a single Paperless-ngx document."""

    document_id: int
    action: Literal["updated", "dry_run", "skipped"]
    reason: str | None = None
    doc_type: str | None = None
    verification: VerificationResult | None = None
    patch_payload: dict[str, Any] = field(default_factory=dict)
    planned_entities: dict[str, Any] = field(default_factory=dict)
    note_text: str | None = None
    extracted: dict[str, Any] | None = None
    pages_processed: int = 0
    total_pages: int = 0

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "document_id": self.document_id,
            "action": self.action,
        }
        if self.reason is not None:
            out["reason"] = self.reason
        if self.doc_type is not None:
            out["doc_type"] = self.doc_type
        if self.verification is not None:
            out["verification"] = {
                "status": self.verification.status,
                "checks_passed": self.verification.checks_passed,
                "issues": self.verification.issues,
            }
        if self.pages_processed:
            out["pages_processed"] = self.pages_processed
            out["total_pages"] = self.total_pages
        if self.patch_payload:
            out["patch_payload"] = self.patch_payload
        if self.planned_entities:
            out["planned_entities"] = self.planned_entities
        if self.note_text is not None:
            out["note_payload"] = {"note": self.note_text}
        if self.extracted is not None:
            out["extracted"] = self.extracted
        return out


# ---------------------------------------------------------------------------
# Metadata mapping and note formatting
# ---------------------------------------------------------------------------


def _fmt_money(cents: int | None, currency: str, locale: Locale) -> str:
    if cents is None:
        return "-"
    return (
        format_amount_en(cents, currency) if locale == "en" else format_amount_de(cents, currency)
    )


def _sh_marker(amount_cents: int | None) -> str:
    if amount_cents is None:
        return "-"
    return "S" if amount_cents < 0 else "H"


def map_accounting_metadata(
    doc: AccountingDoc,
    verification: VerificationResult,
    *,
    locale: Locale = "de",
    doc_class_tags: bool = False,
) -> MappedMetadata:
    """Map an extracted AccountingDoc into localized Paperless-ngx metadata."""
    type_labels = DOCUMENT_TYPE_LABELS[locale]
    custom_values: dict[str, str] = {}
    tags = [DONE_TAG]
    if verification.status_tag:
        tags.append(verification.status_tag)
    if doc_class_tags:
        tags.append(f"beleg-ocr:{doc.doc_type}")

    correspondent: str | None = None
    doc_type_label: str | None = None
    created_iso: str | None = None
    title: str | None = None

    if isinstance(doc, RechnungDoc):
        correspondent = doc.vendor_name
        doc_type_label = type_labels["rechnung"]
        created_iso = normalize_date_to_iso(doc.issue_date)
        parts = [p for p in (doc.vendor_name, doc_type_label, doc.invoice_number) if p]
        title = " - ".join(parts) if parts else None
        if doc.total_gross_cents is not None:
            custom_values["gross"] = format_paperless_monetary(doc.total_gross_cents, doc.currency)
        if doc.total_net_cents is not None:
            custom_values["net"] = format_paperless_monetary(doc.total_net_cents, doc.currency)
        if doc.total_vat_cents is not None:
            custom_values["vat"] = format_paperless_monetary(doc.total_vat_cents, doc.currency)
        if doc.invoice_number:
            custom_values["invoice_number"] = doc.invoice_number
        if doc.vendor_iban:
            custom_values["iban"] = normalize_iban(doc.vendor_iban)
        tax_id = doc.vendor_ust_id or doc.vendor_steuernummer
        if tax_id:
            custom_values["tax_id"] = tax_id

    elif isinstance(doc, KontoauszugDoc):
        correspondent = doc.bank_name
        doc_type_label = type_labels["kontoauszug"]
        created_iso = normalize_date_to_iso(doc.period_end) or normalize_date_to_iso(
            doc.period_start
        )
        parts = [p for p in (doc.bank_name, doc_type_label, doc.statement_number) if p]
        title = " - ".join(parts) if parts else None
        if doc.iban:
            custom_values["iban"] = normalize_iban(doc.iban)

    elif isinstance(doc, KassenbonDoc):
        correspondent = doc.merchant_name
        doc_type_label = type_labels["kassenbon"]
        created_iso = normalize_date_to_iso(doc.date)
        kind_label = (
            ("Hospitality Receipt" if locale == "en" else "Bewirtungsbeleg")
            if doc.is_bewirtungsbeleg
            else doc_type_label
        )
        parts = [p for p in (doc.merchant_name, kind_label, doc.receipt_number) if p]
        title = " - ".join(parts) if parts else None
        gross_value = (
            doc.total_with_tip_cents
            if doc.is_bewirtungsbeleg and doc.total_with_tip_cents is not None
            else doc.total_gross_cents
        )
        if gross_value is not None:
            custom_values["gross"] = format_paperless_monetary(gross_value, doc.currency)
        if doc.vat_breakdown:
            if all(row.net_cents is not None for row in doc.vat_breakdown):
                net_sum = sum(
                    row.net_cents for row in doc.vat_breakdown if row.net_cents is not None
                )
                custom_values["net"] = format_paperless_monetary(net_sum, doc.currency)
            if all(row.vat_cents is not None for row in doc.vat_breakdown):
                vat_sum = sum(
                    row.vat_cents for row in doc.vat_breakdown if row.vat_cents is not None
                )
                custom_values["vat"] = format_paperless_monetary(vat_sum, doc.currency)
        if doc.receipt_number:
            custom_values["invoice_number"] = doc.receipt_number
        if doc.tax_id:
            custom_values["tax_id"] = doc.tax_id

    elif isinstance(doc, LohnabrechnungDoc):
        correspondent = doc.employer_name
        doc_type_label = type_labels["lohnabrechnung"]
        created_iso = normalize_date_to_iso(doc.payroll_month)
        parts = [p for p in (doc.employer_name, doc_type_label, doc.payroll_month) if p]
        title = " - ".join(parts) if parts else None
        if doc.total_gross_cents is not None:
            custom_values["gross"] = format_paperless_monetary(doc.total_gross_cents, doc.currency)
        if doc.net_payout_cents is not None:
            custom_values["net"] = format_paperless_monetary(doc.net_payout_cents, doc.currency)
        if doc.employee_iban:
            custom_values["iban"] = normalize_iban(doc.employee_iban)

    elif isinstance(doc, OtherDoc):
        correspondent = doc.issuer_name
        created_iso = normalize_date_to_iso(doc.date)
        title = doc.title

    custom_values["status"] = verification.status
    return MappedMetadata(
        correspondent_name=correspondent,
        document_type_name=doc_type_label,
        created_iso=created_iso,
        suggested_title=title,
        custom_fields=custom_values,
        tags_to_add=tags,
    )


def format_paperless_note(
    doc: AccountingDoc,
    verification: VerificationResult,
    *,
    locale: Locale = "de",
    pages_processed: int = 1,
    total_pages: int = 1,
) -> str:
    """Format a structured, human-readable Paperless note with raw JSON block."""
    is_en = locale == "en"
    status_label = {
        "verified": "verified (arithmetic & IBAN checks passed)"
        if is_en
        else "geprüft (Rechen- & IBAN-Prüfung OK)",
        "check": "needs review (check flagged items below)"
        if is_en
        else "prüfen (Abweichung unten prüfen)",
        "other": "non-accounting document (abstained)"
        if is_en
        else "kein Buchungsbeleg (übersprungen)",
    }[verification.status]

    lines: list[str] = [
        f"klaracase/beleg-ocr-0.8b ({doc.doc_type}) | Status: {status_label}",
        f"Pages: {pages_processed}/{total_pages}"
        if is_en
        else f"Seiten: {pages_processed}/{total_pages}",
        "",
    ]

    if isinstance(doc, RechnungDoc):
        cur = doc.currency
        lines.extend(
            [
                f"| {'Field' if is_en else 'Feld'} | {'Value' if is_en else 'Wert'} |",
                "| --- | --- |",
                f"| {'Vendor' if is_en else 'Lieferant'} | {doc.vendor_name or '-'} |",
                f"| {'Invoice No.' if is_en else 'Rechnungsnr.'} | {doc.invoice_number or '-'} |",
                f"| {'Issue Date' if is_en else 'Rechnungsdatum'} | {doc.issue_date or '-'} |",
                f"| {'Net' if is_en else 'Netto'} | {_fmt_money(doc.total_net_cents, cur, locale)} |",
                f"| {'VAT' if is_en else 'MwSt.'} | {_fmt_money(doc.total_vat_cents, cur, locale)} |",
                f"| {'Gross' if is_en else 'Brutto'} | {_fmt_money(doc.total_gross_cents, cur, locale)} |",
            ]
        )
        if doc.vendor_iban:
            lines.append(f"| IBAN | {format_iban_grouped(doc.vendor_iban)} |")
        if doc.vendor_ust_id:
            lines.append(f"| {'VAT ID' if is_en else 'USt-IdNr.'} | {doc.vendor_ust_id} |")
        if doc.reverse_charge:
            lines.append("| Reverse Charge | true |")
        if doc.vat_breakdown:
            lines.append("")
            lines.append("VAT Breakdown:" if is_en else "MwSt.-Aufschlüsselung:")
            for row in doc.vat_breakdown:
                if is_en:
                    lines.append(
                        f"- {row.rate_pct}%: "
                        f"Net {_fmt_money(row.net_cents, cur, locale)} | "
                        f"VAT {_fmt_money(row.vat_cents, cur, locale)} | "
                        f"Gross {_fmt_money(row.gross_cents, cur, locale)}"
                    )
                else:
                    lines.append(
                        f"- {row.rate_pct}%: "
                        f"Netto {_fmt_money(row.net_cents, cur, locale)} | "
                        f"MwSt. {_fmt_money(row.vat_cents, cur, locale)} | "
                        f"Brutto {_fmt_money(row.gross_cents, cur, locale)}"
                    )

    elif isinstance(doc, KontoauszugDoc):
        cur = doc.currency
        lines.extend(
            [
                f"| {'Field' if is_en else 'Feld'} | {'Value' if is_en else 'Wert'} |",
                "| --- | --- |",
                f"| Bank | {doc.bank_name or '-'} |",
                f"| {'Account Holder' if is_en else 'Kontoinhaber'} | {doc.account_holder or '-'} |",
                f"| IBAN | {format_iban_grouped(doc.iban) if doc.iban else '-'} |",
                f"| {'Statement' if is_en else 'Auszug'} | {doc.statement_number or '-'} |",
                f"| {'Period' if is_en else 'Zeitraum'} | {doc.period_start or '-'} .. {doc.period_end or '-'} |",
                f"| {'Opening Balance' if is_en else 'Alter Saldo'} | {_fmt_money(doc.opening_balance_cents, cur, locale)} |",
                f"| {'Closing Balance' if is_en else 'Neuer Saldo'} | {_fmt_money(doc.closing_balance_cents, cur, locale)} |",
            ]
        )
        if doc.transactions:
            lines.append("")
            lines.append(
                "| Date | Counterparty | Purpose | S/H | Amount |"
                if is_en
                else "| Buchung | Gegenpartei | Verwendungszweck | S/H | Betrag |"
            )
            lines.append("| --- | --- | --- | --- | ---: |")
            for tx in doc.transactions:
                purpose = " ".join(tx.purpose_lines) if tx.purpose_lines else "-"
                sh_marker = _sh_marker(tx.amount_cents)
                lines.append(
                    f"| {tx.booking_date or '-'} | {tx.counterparty or '-'} | {purpose} | "
                    f"{sh_marker} | {_fmt_money(tx.amount_cents, cur, locale)} |"
                )

    elif isinstance(doc, KassenbonDoc):
        cur = doc.currency
        lines.extend(
            [
                f"| {'Field' if is_en else 'Feld'} | {'Value' if is_en else 'Wert'} |",
                "| --- | --- |",
                f"| {'Merchant' if is_en else 'Händler'} | {doc.merchant_name or '-'} |",
                f"| {'Date' if is_en else 'Datum'} | {doc.date or '-'} {doc.time or ''}".rstrip()
                + " |",
                f"| {'Receipt No.' if is_en else 'Beleg-Nr.'} | {doc.receipt_number or '-'} |",
                f"| {'Total Gross' if is_en else 'Summe Brutto'} | {_fmt_money(doc.total_gross_cents, cur, locale)} |",
            ]
        )
        if doc.is_bewirtungsbeleg:
            lines.append(
                f"| {'Tip' if is_en else 'Trinkgeld'} | {_fmt_money(doc.tip_cents, cur, locale)} |"
            )
            lines.append(
                f"| {'Total w/ Tip' if is_en else 'Gesamt inkl. Trinkgeld'} | "
                f"{_fmt_money(doc.total_with_tip_cents, cur, locale)} |"
            )
            if doc.bewirtung_anlass:
                lines.append(f"| {'Occasion' if is_en else 'Anlass'} | {doc.bewirtung_anlass} |")
            if doc.bewirtung_teilnehmer:
                lines.append(
                    f"| {'Attendees' if is_en else 'Teilnehmer'} | {doc.bewirtung_teilnehmer} |"
                )
        if doc.vat_breakdown:
            lines.append("")
            for row in doc.vat_breakdown:
                if is_en:
                    lines.append(
                        f"- {row.rate_pct}%: "
                        f"Net {_fmt_money(row.net_cents, cur, locale)} | "
                        f"VAT {_fmt_money(row.vat_cents, cur, locale)} | "
                        f"Gross {_fmt_money(row.gross_cents, cur, locale)}"
                    )
                else:
                    lines.append(
                        f"- {row.rate_pct}%: "
                        f"Netto {_fmt_money(row.net_cents, cur, locale)} | "
                        f"MwSt. {_fmt_money(row.vat_cents, cur, locale)} | "
                        f"Brutto {_fmt_money(row.gross_cents, cur, locale)}"
                    )

    elif isinstance(doc, LohnabrechnungDoc):
        cur = doc.currency
        lines.extend(
            [
                f"| {'Field' if is_en else 'Feld'} | {'Value' if is_en else 'Wert'} |",
                "| --- | --- |",
                f"| {'Employer' if is_en else 'Arbeitgeber'} | {doc.employer_name or '-'} |",
                f"| {'Employee' if is_en else 'Arbeitnehmer'} | {doc.employee_name or '-'} |",
                f"| {'Payroll Month' if is_en else 'Abrechnungsmonat'} | {doc.payroll_month or '-'} |",
                f"| {'Total Gross' if is_en else 'Gesamt-Brutto'} | {_fmt_money(doc.total_gross_cents, cur, locale)} |",
                f"| {'Taxes' if is_en else 'Steuern'} | {_fmt_money(doc.total_taxes_cents, cur, locale)} |",
                f"| {'Social Security' if is_en else 'SV-Abzüge'} | {_fmt_money(doc.total_social_cents, cur, locale)} |",
                f"| {'Net Payout' if is_en else 'Auszahlung Netto'} | {_fmt_money(doc.net_payout_cents, cur, locale)} |",
            ]
        )
        if doc.employee_iban:
            lines.append(f"| IBAN | {format_iban_grouped(doc.employee_iban)} |")

    elif isinstance(doc, OtherDoc):
        lines.extend(
            [
                f"| {'Field' if is_en else 'Feld'} | {'Value' if is_en else 'Wert'} |",
                "| --- | --- |",
                f"| {'Category' if is_en else 'Kategorie'} | {doc.document_category or '-'} |",
                f"| {'Title' if is_en else 'Titel'} | {doc.title or '-'} |",
                f"| {'Issuer' if is_en else 'Absender'} | {doc.issuer_name or '-'} |",
                f"| {'Date' if is_en else 'Datum'} | {doc.date or '-'} |",
            ]
        )
        if doc.summary:
            lines.extend(["", doc.summary])

    if verification.issues:
        lines.append("")
        lines.append("Verification notes:" if is_en else "Prüfhinweise:")
        for issue in verification.issues:
            lines.append(f"- {issue}")

    lines.extend(
        [
            "",
            (
                "Note: Lightweight open arithmetic and IBAN sanity check only. "
                "For commercial ERP/DMS pipelines with ZUGFeRD/XRechnung XML and multi-pass verification, "
                "see klaracase Beleg OCR OEM SDK."
                if is_en
                else "Hinweis: Einfache lokale Rechen- und IBAN-Prüfung. "
                "Für kommerzielle ERP-/DMS-Pipelines mit ZUGFeRD-/XRechnung-XML und mehrstufiger Prüfung "
                "siehe klaracase Beleg OCR OEM SDK."
            ),
            "",
            "```json",
            json.dumps(doc.to_dict(), indent=2, ensure_ascii=False),
            "```",
        ]
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Document processing orchestration
# ---------------------------------------------------------------------------


def _merge_custom_fields(
    existing_fields: list[dict[str, Any]],
    desired_by_id: dict[int, str],
    *,
    overwrite: bool,
) -> list[dict[str, Any]]:
    """Merge new custom field values with existing Paperless document custom fields."""
    merged: dict[int, Any] = {}
    order: list[int] = []
    for entry in existing_fields:
        if not isinstance(entry, dict) or "field" not in entry:
            continue
        fid = int(entry["field"])
        merged[fid] = entry.get("value")
        if fid not in order:
            order.append(fid)

    for fid, new_val in desired_by_id.items():
        current = merged.get(fid)
        has_existing = current is not None and str(current).strip() != ""
        if overwrite or not has_existing:
            merged[fid] = new_val
            if fid not in order:
                order.append(fid)

    return [{"field": fid, "value": merged[fid]} for fid in order]


def process_document(
    doc_id: int,
    *,
    config: Config,
    paperless: PaperlessClient,
    ocr: BelegOcrClient,
    local_file_path: Path | None = None,
) -> ProcessOutcome:
    """Fetch, OCR, verify, and enrich one Paperless-ngx document."""
    document = paperless.get_document(doc_id)
    existing_tag_ids = [int(tid) for tid in (document.get("tags") or [])]
    existing_tag_names = paperless.tag_names_for_ids(existing_tag_ids)
    existing_tags_lower = {name.casefold() for name in existing_tag_names}

    if not config.force and DONE_TAG.casefold() in existing_tags_lower:
        return ProcessOutcome(
            document_id=doc_id,
            action="skipped",
            reason=f"Already tagged with '{DONE_TAG}' (use --force to re-process).",
        )

    if config.tag_filter:
        allowed = {tag.casefold() for tag in config.tag_filter}
        if not (existing_tags_lower & allowed):
            return ProcessOutcome(
                document_id=doc_id,
                action="skipped",
                reason=f"Document does not match tag filter: {', '.join(config.tag_filter)}.",
            )

    render_result: RenderResult
    if local_file_path is not None and local_file_path.is_file():
        render_result = render_document_file(
            local_file_path,
            dpi=config.dpi,
            max_pages=config.max_pages,
            max_image_edge=config.max_image_edge,
        )
    else:
        raw_bytes, filename = paperless.download_document(doc_id, original=True)
        render_result = render_document_bytes(
            raw_bytes,
            filename=filename,
            dpi=config.dpi,
            max_pages=config.max_pages,
            max_image_edge=config.max_image_edge,
        )

    extracted_doc = ocr.extract_pages(render_result.pages)
    verification = verify_document(
        extracted_doc,
        truncated_pages=render_result.truncated,
        pages_processed=len(render_result.pages),
        total_pages=render_result.total_pages,
    )
    mapped = map_accounting_metadata(
        extracted_doc,
        verification,
        locale=config.locale,
        doc_class_tags=config.doc_class_tags,
    )

    note_text = (
        format_paperless_note(
            extracted_doc,
            verification,
            locale=config.locale,
            pages_processed=len(render_result.pages),
            total_pages=render_result.total_pages,
        )
        if config.add_note
        else None
    )

    patch_payload, planned_entities = _build_patch_payload(
        document=document,
        existing_tag_ids=existing_tag_ids,
        mapped=mapped,
        config=config,
        paperless=paperless,
    )

    if config.dry_run:
        return ProcessOutcome(
            document_id=doc_id,
            action="dry_run",
            doc_type=extracted_doc.doc_type,
            verification=verification,
            patch_payload=patch_payload,
            planned_entities=planned_entities,
            note_text=note_text,
            extracted=extracted_doc.to_dict(),
            pages_processed=len(render_result.pages),
            total_pages=render_result.total_pages,
        )

    if patch_payload:
        paperless.patch_document(doc_id, patch_payload)
    if note_text is not None:
        paperless.add_note(doc_id, note_text)

    return ProcessOutcome(
        document_id=doc_id,
        action="updated",
        doc_type=extracted_doc.doc_type,
        verification=verification,
        patch_payload=patch_payload,
        planned_entities=planned_entities,
        note_text=note_text,
        extracted=extracted_doc.to_dict(),
        pages_processed=len(render_result.pages),
        total_pages=render_result.total_pages,
    )


def _build_patch_payload(
    *,
    document: dict[str, Any],
    existing_tag_ids: list[int],
    mapped: MappedMetadata,
    config: Config,
    paperless: PaperlessClient,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve entities and construct the non-destructive Paperless PATCH payload."""
    can_create = config.create_entities and not config.dry_run
    patch: dict[str, Any] = {}
    planned: dict[str, Any] = {
        "tags": list(mapped.tags_to_add),
        "custom_fields": {},
    }

    # 1. Created date (never overwrite user-set date unless --overwrite)
    has_created = bool((document.get("created") or document.get("created_date") or "").strip())
    if mapped.created_iso and (config.overwrite or not has_created):
        patch["created"] = mapped.created_iso

    # 2. Title (never overwrite existing title unless --overwrite)
    has_title = bool((document.get("title") or "").strip())
    if mapped.suggested_title and (config.overwrite or not has_title):
        patch["title"] = mapped.suggested_title

    # 3. Correspondent (never overwrite existing correspondent unless --overwrite)
    if mapped.correspondent_name and (config.overwrite or document.get("correspondent") is None):
        planned["correspondent"] = mapped.correspondent_name
        corr_id = paperless.ensure_correspondent(mapped.correspondent_name, create=can_create)
        if corr_id is not None:
            patch["correspondent"] = corr_id

    # 4. Document type (never overwrite existing document_type unless --overwrite)
    if mapped.document_type_name and (config.overwrite or document.get("document_type") is None):
        planned["document_type"] = mapped.document_type_name
        dtype_id = paperless.ensure_document_type(mapped.document_type_name, create=can_create)
        if dtype_id is not None:
            patch["document_type"] = dtype_id

    # 5. Tags (union with existing tags; replace stale verified/check status tag on --force)
    status_tags_to_clear = {VERIFIED_TAG.casefold(), CHECK_TAG.casefold()}
    all_tags = paperless.list_tags()
    stale_status_ids = {
        int(t["id"])
        for t in all_tags
        if isinstance(t.get("name"), str) and t["name"].strip().casefold() in status_tags_to_clear
    }
    final_tag_ids = [tid for tid in existing_tag_ids if tid not in stale_status_ids]
    for tag_name in mapped.tags_to_add:
        tid = paperless.ensure_tag(tag_name, create=can_create)
        if tid is not None and tid not in final_tag_ids:
            final_tag_ids.append(tid)
    if final_tag_ids != existing_tag_ids:
        patch["tags"] = final_tag_ids

    # 6. Native Paperless Custom Fields (merge with existing custom_fields)
    desired_cf_by_id: dict[int, str] = {}
    for key, val in mapped.custom_fields.items():
        spec = CUSTOM_FIELD_SPECS[key]
        cf_name = spec.localized_name(config.locale)
        planned["custom_fields"][cf_name] = val
        cf_id = paperless.ensure_custom_field(
            cf_name,
            spec.data_type,
            create=can_create,
            default_currency=spec.default_currency,
        )
        if cf_id is not None:
            desired_cf_by_id[cf_id] = val

    if desired_cf_by_id:
        existing_cf = list(document.get("custom_fields") or [])
        merged_cf = _merge_custom_fields(existing_cf, desired_cf_by_id, overwrite=config.overwrite)
        if merged_cf != existing_cf:
            patch["custom_fields"] = merged_cf

    return patch, planned
