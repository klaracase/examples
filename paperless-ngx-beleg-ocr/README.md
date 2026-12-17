# Paperless-ngx local accounting OCR with klaracase/beleg-ocr-0.8b

> **Dedicated repository and zero-clone GHCR container:** This integration now lives in its own public MIT repository at **[`github.com/klaracase/paperless-beleg-ocr`](https://github.com/klaracase/paperless-beleg-ocr)** with multi-arch GHCR container releases (**`ghcr.io/klaracase/paperless-beleg-ocr`** for `linux/amd64` and `linux/arm64`), a zero-clone `docker-compose.override.yml`, a 2-minute sandbox (`docker-compose.demo.yml`), an interactive `setup.sh`, and release tarballs with SHA-256 checksums. The files in this folder remain here so existing bookmarks continue to work; head to [`klaracase/paperless-beleg-ocr`](https://github.com/klaracase/paperless-beleg-ocr) for new installs and updates.

A drop-in, 100% offline **Paperless-ngx** integration powered by [`klaracase/beleg-ocr-0.8b`](https://huggingface.co/klaracase/beleg-ocr-0.8b) (Apache-2.0, `711 MiB` total weights, CPU-only, ~1.5 GB RAM). It runs as a native `PAPERLESS_POST_CONSUME_SCRIPT` hook on every newly consumed PDF or photo, and also includes a backfill CLI for existing Paperless archives.

Every German invoice (*Eingangsrechnung*), bank statement (*Kontoauszug* with `S`/`H` debit-credit markers), hospitality receipt (*Kassenbon* / *Bewirtungsbeleg* with handwritten tip), and DATEV payroll slip (*Lohnabrechnung*) is extracted locally into strict accounting JSON, verified for arithmetic and ISO 13616 Mod-97 IBAN consistency, and written cleanly to native Paperless-ngx metadata, custom fields, tags, and structured notes. Non-booking documents (`doc_type: "other"`) abstain cleanly without inventing totals.

**Deutsch:** Diese Integration bindet das lokal laufende Open-Weights-Modell [`klaracase/beleg-ocr-0.8b`](https://huggingface.co/klaracase/beleg-ocr-0.8b) (`711 MiB`, Apache-2.0, keine GPU, keine Cloud-API) direkt in Paperless-ngx ein. Über `PAPERLESS_POST_CONSUME_SCRIPT` oder die Backfill-CLI werden Rechnungen, Kontoauszüge (`S`/`H`), Kassenbons/Bewirtungsbelege und Lohnabrechnungen vollständig offline ausgelesen, rechnerisch sowie per IBAN-Mod-97 geprüft und nicht-destruktiv in native Paperless-Felder, benutzerdefinierte Felder, Tags und strukturierte Notizen geschrieben.

Try the model directly in your browser first (zero install, WebAssembly): [demo.klaracase.de/ocr](https://demo.klaracase.de/ocr).

## Architecture

```text
                       (100% local Docker / host network, zero cloud uploads)

  New PDF / Scan
        |
        v
+----------------------------------+       POST /v1/chat/completions       +---------------------------------+
| Paperless-ngx (webserver)        | ------------------------------------> | llama-server (beleg-ocr)        |
|  - runs built-in OCR & archive   |                                       |  - klaracase/beleg-ocr-0.8b     |
|  - triggers post_consume.sh      | <------------------------------------ |  - Q4_K_M + mmproj (711 MiB)    |
|  - renders pages (pdftoppm/PIL)  |        strict accounting JSON         |  - CPU-only, internal net only  |
+----------------------------------+                                       +---------------------------------+
        |
        | 1. Validate schema & merge multi-page PDFs
        | 2. Deterministic checks: net + VAT == gross, S/H balance, IBAN Mod-97
        | 3. PATCH /api/documents/{id}/ + POST /api/documents/{id}/notes/
        v
  Native Paperless fields (date, correspondent, document type, monetary/string custom fields, tags, note)
```

Key design choices:

- **Zero pip installs inside Paperless-ngx Docker:** `paperless_beleg_ocr` uses only the Python 3.10+ standard library at runtime and uses the `pdftoppm` (`poppler-utils`) and `Pillow` packages that already ship inside the official `ghcr.io/paperless-ngx/paperless-ngx` image. Mount the folder read-only and restart Paperless.
- **Non-destructive and idempotent:** Existing titles, correspondents, document types, created dates, user tags, and user custom fields are never overwritten unless `--overwrite` (`BELEG_OCR_OVERWRITE=true`) is enabled. Documents already tagged `beleg-ocr:done` are skipped unless `--force` is passed.
- **Full-text search stays intact:** Extracted summaries and raw JSON are appended via `POST /api/documents/{id}/notes/`, leaving Paperless's existing full-text OCR content untouched.
- **Never blocks consumption:** If `beleg-ocr` is still downloading weights on first boot or temporarily offline, `post_consume.sh` logs a clear warning to Paperless task logs and exits `0` so document ingestion never fails.

## 5-Minute Docker Compose Quickstart

Prerequisites: an existing Paperless-ngx Docker Compose stack (with the standard `webserver` service) and a Paperless API token (`Profile -> My Profile -> Auth Token` in the Paperless web UI).

1. Copy this folder (`paperless-ngx-beleg-ocr/`) next to your Paperless-ngx `docker-compose.yml`, and copy `.env.example` to `.env`:

```bash
cp paperless-ngx-beleg-ocr/.env.example .env
```

2. Edit `.env` and set your `PAPERLESS_TOKEN`:

```dotenv
PAPERLESS_TOKEN=your-paperless-api-token
```

3. Start the stack with the drop-in override:

```bash
docker compose -f docker-compose.yml -f paperless-ngx-beleg-ocr/docker-compose.override.yml up -d
```

On first start, `beleg-ocr` downloads `klaracase/beleg-ocr-0.8b:Q4_K_M` (`711 MiB` total including `mmproj`) once into the persistent `beleg_ocr_cache` Docker volume. Subsequent restarts load from disk in a few seconds with zero internet access required.

4. Watch `beleg-ocr` become healthy, then drop a German invoice or receipt into your Paperless `consume/` folder:

```bash
docker compose -f docker-compose.yml -f paperless-ngx-beleg-ocr/docker-compose.override.yml logs -f beleg-ocr webserver
```

5. Optional: run a dry-run backfill against existing documents inside the `webserver` container before enabling writes:

```bash
docker compose exec webserver env PYTHONPATH=/usr/src/paperless/scripts/beleg-ocr \
  python3 -m paperless_beleg_ocr --backfill --tag inbox --limit 5 --dry-run
```

## Bare-Metal Quickstart (Linux / macOS)

You can also run `llama-server` and the CLI outside Docker (for example on a Mac with Homebrew or a Linux server with native `llama.cpp`).

1. Start `llama-server` locally (downloads both `Q4_K_M` weights and `mmproj` automatically):

```bash
brew install llama.cpp  # macOS; or use prebuilt binaries from ggml-org/llama.cpp releases
llama-server -hf klaracase/beleg-ocr-0.8b:Q4_K_M --host 127.0.0.1 --port 8080 --ctx-size 8192 --reasoning-budget 0 --parallel 1
```

2. Install this package (add `[pdf]` for `pypdfium2` + `Pillow` if `pdftoppm` is not installed):

```bash
cd examples/paperless-ngx-beleg-ocr
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[pdf]"
```

3. Preview a single document or backfill a tag with `--dry-run`:

```bash
export PAPERLESS_URL="http://127.0.0.1:8000"
export PAPERLESS_TOKEN="your-paperless-api-token"
export BELEG_OCR_URL="http://127.0.0.1:8080/v1"

# Dry-run one document (prints exact planned Paperless PATCH and note payloads as JSON)
paperless-beleg-ocr --doc-id 42 --dry-run

# Apply to one document
paperless-beleg-ocr --doc-id 42

# Backfill all unprocessed documents carrying tag "inbox"
paperless-beleg-ocr --backfill --tag inbox

# Re-process and overwrite Paperless's filename-derived title/date on document 42
paperless-beleg-ocr --doc-id 42 --force --overwrite
```

For bare-metal Paperless-ngx installations, point `PAPERLESS_POST_CONSUME_SCRIPT` in `paperless.conf` directly to `/path/to/paperless-ngx-beleg-ocr/post_consume.sh`.

## Paperless-ngx Fields Populated

All extracted fields match the official [`klaracase/beleg-ocr-0.8b` JSON schema](https://huggingface.co/klaracase/beleg-ocr-0.8b/blob/main/schema.py) 1:1.

### Native Metadata & Tags

| Paperless Field | Source by Document Class | Overwrite Behavior |
| :--- | :--- | :--- |
| **Created Date** (`created`) | `rechnung.issue_date`, `kontoauszug.period_end` (fallback `period_start`), `kassenbon.date`, `lohnabrechnung.payroll_month` (`YYYY-MM-01`), `other.date` | Only written when empty, unless `--overwrite` |
| **Correspondent** | `vendor_name` / `bank_name` / `merchant_name` / `employer_name` / `issuer_name` (case-insensitive match, auto-created if enabled) | Only written when empty, unless `--overwrite` |
| **Document Type** | `de`: `Rechnung`, `Kontoauszug`, `Kassenbon`, `Lohnabrechnung` (`en`: `Invoice`, `Bank Statement`, `Receipt`, `Payslip`). Untouched for `other`. | Only written when empty, unless `--overwrite` |
| **Title** | `<Correspondent> - <Type> - <Number>` (for example `Nordlicht Software GmbH - Rechnung - RE-2026-0142`) | Only written when empty, unless `--overwrite` |
| **Tags** | `beleg-ocr:done` plus `beleg-ocr:verified` or `beleg-ocr:check` (optional `beleg-ocr:<doc_type>` when `BELEG_OCR_DOC_CLASS_TAGS=true`) | Union with existing tags (never removes user tags) |
| **Note** (`POST /api/documents/{id}/notes/`) | Human-readable summary table (totals, VAT breakdown, IBAN, or bank `S`/`H` transactions) plus fenced raw JSON block | Appended cleanly; full-text index untouched |

### Native Paperless Custom Fields

Custom fields are matched case-insensitively and auto-created when `BELEG_OCR_CREATE_ENTITIES=true`:

| Custom Field (`de`) | Custom Field (`en`) | Paperless Type | Example Value | Populated On |
| :--- | :--- | :--- | :--- | :--- |
| `Bruttobetrag` | `Gross Amount` | `monetary` (`EUR`) | `EUR3079.63` | `rechnung`, `kassenbon` (with tip if Bewirtungsbeleg), `lohnabrechnung` (gross) |
| `Nettobetrag` | `Net Amount` | `monetary` (`EUR`) | `EUR2609.00` | `rechnung`, `kassenbon` (VAT net sum), `lohnabrechnung` (net payout) |
| `MwSt-Betrag` | `VAT Amount` | `monetary` (`EUR`) | `EUR470.63` | `rechnung`, `kassenbon` (VAT sum) |
| `Rechnungsnummer` | `Invoice Number` | `string` | `RE-2026-0142` | `rechnung`, `kassenbon` (`receipt_number`) |
| `IBAN` | `IBAN` | `string` | `DE89370400440532013000` | `rechnung`, `kontoauszug`, `lohnabrechnung` |
| `USt-IdNr.` | `VAT ID` | `string` | `DE123456789` | `rechnung` (`vendor_ust_id` / `vendor_steuernummer`), `kassenbon` (`tax_id`) |
| `Beleg-OCR Status` | `Beleg-OCR Status` | `string` | `verified` / `check` / `other` | All processed documents |

## Deterministic Accounting Verification

Before writing tags, `paperless_beleg_ocr` runs lightweight deterministic checks directly on the extracted cent values:

- **Invoices (`rechnung`):** `total_net_cents + total_vat_cents == total_gross_cents`, VAT breakdown row arithmetic and totals, line-item net totals, reverse-charge `total_vat_cents == 0`, and ISO 13616 Mod-97 `vendor_iban` checksum.
- **Bank statements (`kontoauszug`):** `opening_balance_cents + sum(signed S/H transactions) == closing_balance_cents` and ISO 13616 Mod-97 `iban` checksum.
- **Receipts & Bewirtungsbelege (`kassenbon`):** VAT breakdown gross sum, item sum, and `total_gross_cents + tip_cents == total_with_tip_cents` when tip is shown.
- **Payroll slips (`lohnabrechnung`):** earnings sum, tax sum, social security sum, `total_gross_cents - total_taxes_cents - total_social_cents == net_payout_cents`, and Mod-97 `employee_iban`.
- **Multi-page truncation guard:** If a PDF exceeds `BELEG_OCR_MAX_PAGES`, the document is flagged `beleg-ocr:check` so you know only the first N pages were processed.

Documents that pass every check receive `beleg-ocr:verified`; any discrepancy sets `beleg-ocr:check` and lists the exact mismatch inside the Paperless note.

> These are lightweight open sanity checks on image OCR output. For commercial ERP, DMS, and pre-accounting pipelines that require native ZUGFeRD / XRechnung EN 16931 XML parsing, born-digital PDF text grounding, and multi-pass verification without running an HTTP server, see **`klaracase Beleg OCR OEM SDK`**: [klaracase.de/en/modelle/beleg-ocr](https://klaracase.de/en/modelle/beleg-ocr).

## Environment Variable Reference

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PAPERLESS_TOKEN` | *(required)* | Paperless-ngx REST API auth token. |
| `PAPERLESS_URL` | `http://127.0.0.1:8000` | Paperless-ngx base URL (`http://127.0.0.1:8000` inside `webserver` container). |
| `BELEG_OCR_URL` | `http://127.0.0.1:8080/v1` | OpenAI-compatible `llama-server` URL (`http://beleg-ocr:8080/v1` in Docker Compose). |
| `BELEG_OCR_HF_REPO` | `klaracase/beleg-ocr-0.8b:Q4_K_M` | Hugging Face GGUF repo + quant for Docker sidecar (`Q4_K_M` = 711 MiB; `Q8_0` = 977 MiB). |
| `BELEG_OCR_THREADS` | `4` | CPU threads passed to `llama-server --threads`. Tune to physical CPU cores. |
| `BELEG_OCR_CTX_SIZE` | `8192` | Context size passed to `llama-server --ctx-size` (covers image tokens + dense bank tables). |
| `BELEG_OCR_MODEL` | `beleg-ocr-0.8b` | Model name sent in `/v1/chat/completions` requests. |
| `BELEG_OCR_DRY_RUN` | `false` | If `true`, prints planned Paperless JSON updates without modifying Paperless. |
| `BELEG_OCR_OVERWRITE` | `false` | If `true`, replaces existing title, correspondent, document type, created date, and custom fields. |
| `BELEG_OCR_FORCE` | `false` | If `true`, re-processes documents already tagged `beleg-ocr:done`. |
| `BELEG_OCR_CREATE_ENTITIES` | `true` | Auto-create missing tags, correspondents, document types, and custom fields. |
| `BELEG_OCR_LOCALE` | `de` | Locale for document types, custom field names, and notes (`de` or `en`). |
| `BELEG_OCR_TAG_FILTER` | *(empty)* | Comma-separated tags; when set, only documents carrying at least one listed tag are processed. |
| `BELEG_OCR_DOC_CLASS_TAGS` | `false` | If `true`, also adds `beleg-ocr:rechnung`, `beleg-ocr:kontoauszug`, etc. |
| `BELEG_OCR_ADD_NOTE` | `true` | Post the human-readable summary table + raw JSON block as a Paperless note. |
| `BELEG_OCR_MAX_PAGES` | `5` | Maximum PDF/TIFF pages rendered and sent to `beleg-ocr-0.8b` per document. |
| `BELEG_OCR_DPI` | `180` | PDF rendering DPI (`150` to `200` is the accuracy/speed sweet spot). |
| `BELEG_OCR_MAX_IMAGE_EDGE` | `1600` | Caps the longest image edge in pixels before encoding to keep CPU latency fast. |
| `BELEG_OCR_TIMEOUT_SECONDS` | `180` | HTTP timeout per page sent to `llama-server`. |
| `BELEG_OCR_PROMPT_PATH` | *(bundled)* | Optional path to a custom `prompt.txt` override (defaults to the official prompt). |

## Privacy & Cost

- **100% local and offline:** After the one-time `711 MiB` model download from Hugging Face into `beleg_ocr_cache`, zero document bytes, metadata, or requests ever leave your machine.
- **No public ports by default:** In `docker-compose.override.yml`, `beleg-ocr` listens only on the internal Docker Compose network.
- **0.00 EUR / page and 0 credits:** No klaracase account or klaracase API token is required.

## What Was Tested

- **Tested automatically (`pytest`):** Full unit and mocked integration test suite covering official `prompt.txt` SHA-256 parity, all 4 German accounting classes (`rechnung`, `kontoauszug`, `kassenbon` / *Bewirtungsbeleg*, `lohnabrechnung`) plus `other`, multi-page PDF rendering via `pdftoppm` and merging, deterministic arithmetic & IBAN Mod-97 checks, Paperless REST API pagination, custom field creation (`monetary` `EUR` + `string`), idempotency, overwrite protection, `--dry-run`, `--post-consume`, `--backfill`, `post_consume.sh` exit-code safety, and `docker-compose.override.yml` validation.
- **Target versions:** Built against Paperless-ngx 2.x REST API conventions (`created`, `custom_fields`, `POST /api/documents/{id}/notes/`, `PAPERLESS_POST_CONSUME_SCRIPT`) and `ghcr.io/ggml-org/llama.cpp:server` (`--hf-repo`, `/health`, `/v1/chat/completions`). Always run `--doc-id <id> --dry-run` on one real document in your instance before backfilling your archive.

Run the test suite locally:

```bash
cd examples/paperless-ngx-beleg-ocr
pip install -e ".[dev]"
pytest -v
```

## Troubleshooting

| Symptom | Cause and Fix |
| :--- | :--- |
| `llama-server returned 503` in Paperless logs | First startup is still downloading the `711 MiB` weights from Hugging Face into `beleg_ocr_cache`. Check `docker compose logs -f beleg-ocr` until `/health` returns `200`, then run `--backfill` for any skipped documents. |
| `PAPERLESS_TOKEN is not set` | Generate a token in Paperless (`Profile -> My Profile -> Auth Token`), put it in `.env`, and recreate `webserver` (`docker compose up -d`). |
| `Permission denied` on `post_consume.sh` | Run `chmod +x paperless-ngx-beleg-ocr/post_consume.sh` on the host so the container user can execute it. |
| Paperless did not replace title or date | By default `BELEG_OCR_OVERWRITE=false` preserves Paperless's filename-derived title and date. Set `BELEG_OCR_OVERWRITE=true` (or pass `--overwrite`) if you want extracted invoice dates and titles to replace defaults. |
| Document tagged `beleg-ocr:check` | Open the Paperless note on that document: the exact arithmetic discrepancy, invalid IBAN Mod-97 checksum, or page-limit truncation reason is listed under verification notes. |
| Slow CPU inference on a NAS or small VPS | Set `BELEG_OCR_THREADS` to your physical CPU core count (avoid hyperthread oversubscription), keep `BELEG_OCR_MAX_IMAGE_EDGE=1400` or `1600`, and keep `Q4_K_M` instead of `Q8_0`. |

## Links

- **Model weights & benchmarks:** [huggingface.co/klaracase/beleg-ocr-0.8b](https://huggingface.co/klaracase/beleg-ocr-0.8b)
- **Browser WebAssembly demo (zero install):** [demo.klaracase.de/ocr](https://demo.klaracase.de/ocr)
- **Commercial OEM SDK (ZUGFeRD/XRechnung, C-ABI/Rust/WASM):** [klaracase.de/en/modelle/beleg-ocr](https://klaracase.de/en/modelle/beleg-ocr)

## License

MIT. See [LICENSE](../LICENSE). The `klaracase/beleg-ocr-0.8b` model weights and prompt specification are licensed under Apache-2.0.
