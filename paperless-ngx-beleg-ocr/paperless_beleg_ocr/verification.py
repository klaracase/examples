"""Lightweight deterministic accounting sanity checks for extracted documents.

Verifies cent-level arithmetic consistency and ISO 13616 Mod-97 IBAN checksums
directly on the extracted JSON. Commercial ERP/DMS pipelines that need ZUGFeRD /
XRechnung XML parsing and multi-pass verification can use klaracase Beleg OCR OEM SDK.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .schema import (
    AccountingDoc,
    KassenbonDoc,
    KontoauszugDoc,
    LohnabrechnungDoc,
    OtherDoc,
    RechnungDoc,
    validate_iban,
)

VerificationStatus = Literal["verified", "check", "other"]


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of deterministic arithmetic and IBAN sanity checks."""

    status: VerificationStatus
    issues: list[str] = field(default_factory=list)
    checks_passed: list[str] = field(default_factory=list)

    @property
    def status_tag(self) -> str | None:
        if self.status == "verified":
            return "beleg-ocr:verified"
        if self.status == "check":
            return "beleg-ocr:check"
        return None


def verify_document(
    doc: AccountingDoc,
    *,
    truncated_pages: bool = False,
    pages_processed: int = 1,
    total_pages: int = 1,
) -> VerificationResult:
    """Run deterministic arithmetic and IBAN checks on an extracted AccountingDoc."""
    if isinstance(doc, OtherDoc):
        return VerificationResult(
            status="other", issues=[], checks_passed=["non_accounting_abstain"]
        )

    issues: list[str] = []
    passed: list[str] = []

    if truncated_pages:
        issues.append(
            f"Only processed {pages_processed} of {total_pages} pages (increase BELEG_OCR_MAX_PAGES)."
        )

    if isinstance(doc, RechnungDoc):
        _verify_rechnung(doc, issues, passed)
    elif isinstance(doc, KontoauszugDoc):
        _verify_kontoauszug(doc, issues, passed)
    elif isinstance(doc, KassenbonDoc):
        _verify_kassenbon(doc, issues, passed)
    elif isinstance(doc, LohnabrechnungDoc):
        _verify_lohnabrechnung(doc, issues, passed)

    status: VerificationStatus = "verified" if not issues else "check"
    return VerificationResult(status=status, issues=issues, checks_passed=passed)


def _verify_rechnung(doc: RechnungDoc, issues: list[str], passed: list[str]) -> None:
    if doc.vendor_iban:
        if validate_iban(doc.vendor_iban):
            passed.append("iban_mod97")
        else:
            issues.append(f"Invalid vendor IBAN Mod-97 checksum: {doc.vendor_iban}")

    if doc.total_gross_cents is None:
        issues.append("Missing total_gross_cents on invoice")
    elif doc.total_net_cents is not None and doc.total_vat_cents is not None:
        if doc.total_net_cents + doc.total_vat_cents == doc.total_gross_cents:
            passed.append("net_plus_vat_equals_gross")
        else:
            issues.append(
                f"Invoice totals mismatch: net ({doc.total_net_cents}) + vat ({doc.total_vat_cents}) "
                f"!= gross ({doc.total_gross_cents})"
            )
    else:
        issues.append("Incomplete invoice totals (missing total_net_cents or total_vat_cents)")

    if doc.reverse_charge and doc.total_vat_cents not in (None, 0):
        issues.append(
            f"Reverse-charge invoice has non-zero total_vat_cents ({doc.total_vat_cents})"
        )

    if doc.vat_breakdown:
        vat_net_sum = 0
        vat_tax_sum = 0
        rows_complete = True
        for idx, row in enumerate(doc.vat_breakdown, start=1):
            if row.net_cents is None or row.vat_cents is None or row.gross_cents is None:
                rows_complete = False
                issues.append(f"Incomplete VAT breakdown row {idx}")
                continue
            if row.net_cents + row.vat_cents != row.gross_cents:
                issues.append(
                    f"VAT breakdown row {idx} ({row.rate_pct}%): "
                    f"{row.net_cents} + {row.vat_cents} != {row.gross_cents}"
                )
            if row.rate_pct is not None:
                expected_vat = round(row.net_cents * float(row.rate_pct) / 100.0)
                if abs(row.vat_cents - expected_vat) > 1:
                    issues.append(
                        f"VAT breakdown row {idx} ({row.rate_pct}%): "
                        f"vat {row.vat_cents} != expected {expected_vat}"
                    )
            vat_net_sum += row.net_cents
            vat_tax_sum += row.vat_cents

        if rows_complete and doc.total_net_cents is not None and doc.total_vat_cents is not None:
            if vat_net_sum != doc.total_net_cents:
                issues.append(
                    f"VAT breakdown net sum ({vat_net_sum}) != total_net_cents ({doc.total_net_cents})"
                )
            if vat_tax_sum != doc.total_vat_cents:
                issues.append(
                    f"VAT breakdown tax sum ({vat_tax_sum}) != total_vat_cents ({doc.total_vat_cents})"
                )
            if vat_net_sum == doc.total_net_cents and vat_tax_sum == doc.total_vat_cents:
                passed.append("vat_breakdown_reconciled")

    if doc.line_items and all(item.net_cents is not None for item in doc.line_items):
        for idx, item in enumerate(doc.line_items, start=1):
            if (
                item.quantity is not None
                and item.unit_price_cents is not None
                and item.net_cents is not None
            ):
                expected_line_net = round(float(item.quantity) * item.unit_price_cents)
                if abs(item.net_cents - expected_line_net) > 1:
                    issues.append(
                        f"Line item {item.position or idx} net mismatch: "
                        f"{item.net_cents} != {expected_line_net}"
                    )
        line_sum = sum(item.net_cents for item in doc.line_items if item.net_cents is not None)
        if doc.total_net_cents is not None:
            if line_sum == doc.total_net_cents:
                passed.append("line_items_sum")
            else:
                issues.append(
                    f"Line items net sum ({line_sum}) != total_net_cents ({doc.total_net_cents})"
                )


def _verify_kontoauszug(doc: KontoauszugDoc, issues: list[str], passed: list[str]) -> None:
    if doc.iban:
        if validate_iban(doc.iban):
            passed.append("iban_mod97")
        else:
            issues.append(f"Invalid account IBAN Mod-97 checksum: {doc.iban}")

    if doc.opening_balance_cents is None or doc.closing_balance_cents is None:
        issues.append("Missing opening_balance_cents or closing_balance_cents on bank statement")
        return

    if not doc.transactions:
        if doc.opening_balance_cents == doc.closing_balance_cents:
            passed.append("balance_reconciled")
        else:
            issues.append(
                f"Opening ({doc.opening_balance_cents}) != closing ({doc.closing_balance_cents}) "
                "with no transactions extracted"
            )
        return

    if any(tx.amount_cents is None for tx in doc.transactions):
        issues.append("One or more bank statement transactions are missing amount_cents")
        return

    txn_sum = sum(tx.amount_cents for tx in doc.transactions if tx.amount_cents is not None)
    expected_closing = doc.opening_balance_cents + txn_sum
    if expected_closing == doc.closing_balance_cents:
        passed.append("balance_reconciled")
    else:
        issues.append(
            f"Bank balance mismatch: opening ({doc.opening_balance_cents}) + "
            f"transactions ({txn_sum}) = {expected_closing} != closing ({doc.closing_balance_cents})"
        )


def _verify_kassenbon(doc: KassenbonDoc, issues: list[str], passed: list[str]) -> None:
    if doc.total_gross_cents is None:
        issues.append("Missing total_gross_cents on receipt")
        return

    if doc.vat_breakdown:
        vat_gross_sum = 0
        rows_complete = True
        for idx, row in enumerate(doc.vat_breakdown, start=1):
            if row.net_cents is None or row.vat_cents is None or row.gross_cents is None:
                rows_complete = False
                issues.append(f"Incomplete receipt VAT row {idx}")
                continue
            if row.net_cents + row.vat_cents != row.gross_cents:
                issues.append(
                    f"Receipt VAT row {idx} ({row.rate_pct}%): "
                    f"{row.net_cents} + {row.vat_cents} != {row.gross_cents}"
                )
            vat_gross_sum += row.gross_cents
        if rows_complete:
            if vat_gross_sum == doc.total_gross_cents:
                passed.append("vat_breakdown_reconciled")
            else:
                issues.append(
                    f"Receipt VAT gross sum ({vat_gross_sum}) != total_gross_cents ({doc.total_gross_cents})"
                )

    if doc.items and all(item.gross_cents is not None for item in doc.items):
        item_sum = sum(item.gross_cents for item in doc.items if item.gross_cents is not None)
        if item_sum == doc.total_gross_cents:
            passed.append("receipt_items_sum")
        else:
            issues.append(
                f"Receipt items gross sum ({item_sum}) != total_gross_cents ({doc.total_gross_cents})"
            )

    if doc.is_bewirtungsbeleg and doc.tip_cents is not None:
        expected_with_tip = doc.total_gross_cents + doc.tip_cents
        if doc.total_with_tip_cents == expected_with_tip:
            passed.append("bewirtung_tip_total")
        else:
            issues.append(
                f"Hospitality receipt total_with_tip_cents ({doc.total_with_tip_cents}) "
                f"!= total_gross_cents + tip_cents ({expected_with_tip})"
            )


def _verify_lohnabrechnung(doc: LohnabrechnungDoc, issues: list[str], passed: list[str]) -> None:
    if doc.employee_iban:
        if validate_iban(doc.employee_iban):
            passed.append("iban_mod97")
        else:
            issues.append(f"Invalid employee IBAN Mod-97 checksum: {doc.employee_iban}")

    if doc.earnings and all(e.amount_cents is not None for e in doc.earnings):
        earn_sum = sum(e.amount_cents for e in doc.earnings if e.amount_cents is not None)
        if doc.total_gross_cents is not None:
            if earn_sum == doc.total_gross_cents:
                passed.append("payroll_earnings_sum")
            else:
                issues.append(
                    f"Payroll earnings sum ({earn_sum}) != total_gross_cents ({doc.total_gross_cents})"
                )

    tax_parts = (doc.lohnsteuer_cents, doc.soli_cents, doc.kirchensteuer_cents)
    if all(v is not None for v in tax_parts) and doc.total_taxes_cents is not None:
        tax_sum = sum(v for v in tax_parts if v is not None)
        if tax_sum == doc.total_taxes_cents:
            passed.append("payroll_taxes_sum")
        else:
            issues.append(
                f"Payroll taxes sum ({tax_sum}) != total_taxes_cents ({doc.total_taxes_cents})"
            )

    sv_parts = (doc.kv_cents, doc.rv_cents, doc.av_cents, doc.pv_cents)
    if all(v is not None for v in sv_parts) and doc.total_social_cents is not None:
        sv_sum = sum(v for v in sv_parts if v is not None)
        if sv_sum == doc.total_social_cents:
            passed.append("payroll_social_sum")
        else:
            issues.append(
                f"Payroll social security sum ({sv_sum}) != total_social_cents ({doc.total_social_cents})"
            )

    if (
        doc.total_gross_cents is not None
        and doc.total_taxes_cents is not None
        and doc.total_social_cents is not None
        and doc.net_payout_cents is not None
    ):
        expected_net = doc.total_gross_cents - doc.total_taxes_cents - doc.total_social_cents
        if expected_net == doc.net_payout_cents:
            passed.append("payroll_net_reconciled")
        else:
            issues.append(
                f"Payroll net mismatch: {doc.total_gross_cents} - {doc.total_taxes_cents} - "
                f"{doc.total_social_cents} = {expected_net} != net_payout_cents ({doc.net_payout_cents})"
            )
    else:
        issues.append("Incomplete payroll totals (gross, taxes, social security, or net payout)")
