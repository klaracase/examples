"""Official extraction prompt for klaracase/beleg-ocr-0.8b.

The text below matches `klaracase/beleg-ocr-0.8b/prompt.txt` byte-for-byte
(verified against `OFFICIAL_PROMPT_SHA256`).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

OFFICIAL_PROMPT_SHA256 = "a9ccb8d24861e1b4f1c9bf39fca6795f880a37e5388880910079958bda6efdaa"

# Uses \u2014 escape so runtime bytes match the official prompt.txt verbatim.
OFFICIAL_PROMPT_TEXT = (
    "Extract this accounting document into ONE strict JSON object (valid JSON only, no markdown fences, "
    "exact integer minor currency units/cents for every `*_cents` field e.g. 520.00 -> 52000 and 10 EUR -> 1000, "
    "signed negative for debits/Soll/`-` on bank statements, exact 3-letter `currency` matching the document "
    "e.g. EUR/USD/GBP/CHF, IBAN uppercase without spaces, dates normalized to `DD.MM.YYYY`). "
    "RULES: (1) Restaurant/gastronomy bills, hospitality receipts, and Bewirtungsbelege (food/drinks, Tisch, "
    "Bedienung, Trinkgeld/Tip, or \u00a7 4 Abs. 5 EStG / Bewirtungsangaben \u2014 EVEN IF titled 'Rechnung' or "
    'taped as two strips onto A4) MUST use `doc_type: "kassenbon"` with `is_bewirtungsbeleg: true`, '
    "`tip_cents` (null if no tip shown), `total_with_tip_cents`, and `date` set to the MEAL/RECEIPT date "
    "(NEVER the later form signature date). (2) Non-receipt/non-invoice documents (Bilanz, Jahresabschluss, BWA, "
    "tax notices/Bescheide, IHK notices, hotel booking confirmations, letters, reminders/Mahnungen, contracts) "
    'MUST use `doc_type: "other"` and NEVER invent invoice totals. (3) Corporate credit-card monthly statements '
    "('Kreditkartenabrechnung', 'Alter Saldo', 'Neuer Saldo') MUST use `doc_type: \"kontoauszug\"`, NEVER "
    "`rechnung`. (4) SaaS receipts, Gutschriften, marketplace invoices, and \u00a7 19 UStG / reverse-charge "
    'invoices MUST use `doc_type: "rechnung"` (NEVER `kassenbon`); when VAT/Tax is 0.00, reverse charge, or '
    "\u00a7 19 UStG Kleinunternehmer, set `total_vat_cents: 0`, `total_net_cents == total_gross_cents`, and "
    "`vat_breakdown` with `rate_pct: 0, vat_cents: 0`.\n"
    "Use ONLY the schema matching `doc_type`:\n"
    '- rechnung: {"doc_type":"rechnung","invoice_number","issue_date","service_period","vendor_name",'
    '"vendor_address","vendor_ust_id","vendor_steuernummer","vendor_iban","vendor_bic","customer_name",'
    '"customer_address","reverse_charge","skonto_note","line_items":[{"position","description","quantity",'
    '"unit","unit_price_cents","vat_rate_pct","net_cents"}],"vat_breakdown":[{"rate_pct","net_cents",'
    '"vat_cents","gross_cents"}],"total_net_cents","total_vat_cents","total_gross_cents","currency"}\n'
    '- kontoauszug: {"doc_type":"kontoauszug","bank_name","account_holder","iban","bic","statement_number",'
    '"period_start","period_end","opening_balance_cents","closing_balance_cents","transactions":[{'
    '"booking_date","value_date","counterparty","purpose_lines":[...],"amount_cents"}],"currency"}\n'
    '- kassenbon: {"doc_type":"kassenbon","merchant_name","merchant_address","tax_id","date","time",'
    '"receipt_number","tse_serial","items":[{"description","quantity","unit_price_cents","gross_cents",'
    '"vat_rate_pct","vat_code"}],"vat_breakdown":[{"rate_pct","net_cents","vat_cents","gross_cents"}],'
    '"total_gross_cents","payment_method","is_bewirtungsbeleg","tip_cents","total_with_tip_cents",'
    '"bewirtung_anlass","bewirtung_teilnehmer","currency"}\n'
    '- lohnabrechnung: {"doc_type":"lohnabrechnung","employer_name","employer_address","employee_name",'
    '"personal_number","payroll_month","tax_class","tax_id","sv_number","health_insurer","employee_iban",'
    '"earnings":[{"code","label","amount_cents"}],"total_gross_cents","lohnsteuer_cents","soli_cents",'
    '"kirchensteuer_cents","total_taxes_cents","kv_cents","rv_cents","av_cents","pv_cents",'
    '"total_social_cents","net_payout_cents","currency"}\n'
    '- other: {"doc_type":"other","document_category","title","issuer_name","date","summary"}\n'
)


def prompt_sha256(text: str = OFFICIAL_PROMPT_TEXT) -> str:
    """Return the SHA-256 hex digest of a UTF-8 prompt string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_prompt(prompt_path: Path | None = None) -> str:
    """Load the official JSON extraction prompt, or an explicit file override."""
    if prompt_path is not None:
        return prompt_path.read_text(encoding="utf-8").strip()
    return OFFICIAL_PROMPT_TEXT.strip()
