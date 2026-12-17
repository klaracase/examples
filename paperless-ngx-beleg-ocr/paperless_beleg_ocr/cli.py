"""CLI and Paperless-ngx post-consume entrypoint."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from .config import Config, parse_locale
from .ocr_client import BelegOcrClient, HttpTransport, OcrClientError
from .paperless_client import PaperlessApiError, PaperlessClient
from .pipeline import ProcessOutcome, process_document
from .renderer import RenderError


def resolve_post_consume_file(environ: Mapping[str, str]) -> Path | None:
    """Pick the best available local document path passed by Paperless-ngx."""
    for env_key in ("DOCUMENT_SOURCE_PATH", "DOCUMENT_ARCHIVE_PATH", "DOCUMENT_WORKING_PATH"):
        raw = (environ.get(env_key) or "").strip()
        if raw:
            candidate = Path(raw)
            if candidate.is_file():
                return candidate
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paperless-beleg-ocr",
        description="Local, offline Paperless-ngx accounting enrichment via klaracase/beleg-ocr-0.8b.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--post-consume",
        action="store_true",
        help="Run as Paperless-ngx PAPERLESS_POST_CONSUME_SCRIPT (reads DOCUMENT_ID from env).",
    )
    mode.add_argument(
        "--doc-id",
        type=int,
        action="append",
        help="Process one or more specific Paperless document IDs.",
    )
    mode.add_argument(
        "--backfill",
        action="store_true",
        help="Process existing Paperless documents fetched via the REST API.",
    )

    parser.add_argument(
        "--file",
        type=Path,
        default=None,
        help="Optional local PDF/image path when processing a single --doc-id.",
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="Filter documents in --backfill mode by Paperless tag name (e.g. inbox).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of documents to inspect in --backfill mode.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        help="Print planned Paperless PATCH and note payloads as JSON without writing changes.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=None,
        help="Overwrite existing title, correspondent, document type, created date, and custom fields.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=None,
        help="Re-process documents even if already tagged with beleg-ocr:done.",
    )
    parser.add_argument(
        "--locale",
        choices=("de", "en"),
        default=None,
        help="Locale for Paperless document types, custom field names, and notes (default: de).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Maximum PDF pages to OCR per document (default: 5).",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=None,
        help="PDF rendering DPI (default: 180).",
    )
    parser.add_argument(
        "--ocr-url",
        default=None,
        help="Local llama-server OpenAI-compatible URL (default: BELEG_OCR_URL).",
    )
    parser.add_argument(
        "--paperless-url",
        default=None,
        help="Paperless-ngx base URL (default: PAPERLESS_URL).",
    )
    parser.add_argument(
        "--paperless-token",
        default=None,
        help="Paperless-ngx API token (default: PAPERLESS_TOKEN).",
    )
    parser.add_argument(
        "--no-create-entities",
        action="store_true",
        default=False,
        help="Do not auto-create missing tags, correspondents, document types, or custom fields.",
    )
    parser.add_argument(
        "--no-note",
        action="store_true",
        default=False,
        help="Skip posting the structured summary note to Paperless.",
    )
    parser.add_argument(
        "--doc-class-tags",
        action="store_true",
        default=None,
        help="Also attach a document-class tag such as beleg-ocr:rechnung.",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=False,
        help="Emit structured JSON output to stdout.",
    )
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        default=False,
        help="Exit non-zero on OCR/API errors even in --post-consume mode.",
    )
    return parser


def _apply_cli_overrides(base: Config, args: argparse.Namespace) -> Config:
    updates: dict[str, object] = {}
    if args.dry_run is not None:
        updates["dry_run"] = True
    if args.overwrite is not None:
        updates["overwrite"] = True
    if args.force is not None:
        updates["force"] = True
    if args.locale is not None:
        updates["locale"] = parse_locale(args.locale)
    if args.max_pages is not None:
        updates["max_pages"] = max(1, args.max_pages)
    if args.dpi is not None:
        updates["dpi"] = max(72, args.dpi)
    if args.ocr_url is not None:
        updates["beleg_ocr_url"] = args.ocr_url.strip()
    if args.paperless_url is not None:
        updates["paperless_url"] = args.paperless_url.strip()
    if args.paperless_token is not None:
        updates["paperless_token"] = args.paperless_token.strip()
    if args.no_create_entities:
        updates["create_entities"] = False
    if args.no_note:
        updates["add_note"] = False
    if args.doc_class_tags is not None:
        updates["doc_class_tags"] = True
    return replace(base, **updates)  # type: ignore[arg-type]


def _print_outcome(outcome: ProcessOutcome, *, json_output: bool) -> None:
    if json_output or outcome.action == "dry_run":
        print(json.dumps(outcome.to_dict(), indent=2, ensure_ascii=False))
        return

    if outcome.action == "skipped":
        print(f"[beleg-ocr] doc={outcome.document_id} skipped: {outcome.reason}")
        return

    status = outcome.verification.status if outcome.verification else "unknown"
    print(
        f"[beleg-ocr] doc={outcome.document_id} updated: type={outcome.doc_type} "
        f"status={status} pages={outcome.pages_processed}/{outcome.total_pages}"
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    paperless_transport: HttpTransport | None = None,
    ocr_transport: HttpTransport | None = None,
) -> int:
    """Run the CLI or Paperless-ngx post-consume hook."""
    env = os.environ if environ is None else environ
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    config = _apply_cli_overrides(Config.from_env(env), args)

    if not config.paperless_token:
        msg = "[beleg-ocr] PAPERLESS_TOKEN is not set; skipping Paperless update."
        print(msg, file=sys.stderr)
        return 1 if (not args.post_consume or args.fail_on_error) else 0

    paperless = PaperlessClient(
        config.paperless_url,
        config.paperless_token,
        transport=paperless_transport,
    )
    ocr = BelegOcrClient(
        config.beleg_ocr_url,
        model=config.beleg_ocr_model,
        api_key=config.beleg_ocr_api_key,
        timeout_seconds=config.timeout_seconds,
        max_tokens=config.max_tokens,
        prompt_path=config.prompt_path,
        transport=ocr_transport,
    )

    if args.post_consume:
        raw_doc_id = (env.get("DOCUMENT_ID") or "").strip()
        if not raw_doc_id:
            print("[beleg-ocr] DOCUMENT_ID is not set in environment; skipping.", file=sys.stderr)
            return 1 if args.fail_on_error else 0
        try:
            doc_id = int(raw_doc_id)
        except ValueError:
            print(f"[beleg-ocr] Invalid DOCUMENT_ID={raw_doc_id!r}; skipping.", file=sys.stderr)
            return 1 if args.fail_on_error else 0

        local_file = resolve_post_consume_file(env)
        try:
            outcome = process_document(
                doc_id,
                config=config,
                paperless=paperless,
                ocr=ocr,
                local_file_path=local_file,
            )
            _print_outcome(outcome, json_output=args.json_output)
            return 0
        except (OcrClientError, PaperlessApiError, RenderError) as exc:
            print(f"[beleg-ocr] doc={doc_id} error (non-fatal): {exc}", file=sys.stderr)
            return 1 if args.fail_on_error else 0

    if args.doc_id:
        outcomes: list[ProcessOutcome] = []
        had_error = False
        for doc_id in args.doc_id:
            local_file = args.file if len(args.doc_id) == 1 else None
            try:
                outcome = process_document(
                    doc_id,
                    config=config,
                    paperless=paperless,
                    ocr=ocr,
                    local_file_path=local_file,
                )
                outcomes.append(outcome)
                if not args.json_output:
                    _print_outcome(outcome, json_output=False)
            except (OcrClientError, PaperlessApiError, RenderError) as exc:
                had_error = True
                print(f"[beleg-ocr] doc={doc_id} error: {exc}", file=sys.stderr)
        if args.json_output:
            print(json.dumps([o.to_dict() for o in outcomes], indent=2, ensure_ascii=False))
        return 1 if had_error else 0

    # --backfill mode
    outcomes = []
    had_error = False
    try:
        docs_iter = paperless.iter_documents(tag_name=args.tag, limit=args.limit)
        for doc_summary in docs_iter:
            doc_id = int(doc_summary["id"])
            try:
                outcome = process_document(
                    doc_id,
                    config=config,
                    paperless=paperless,
                    ocr=ocr,
                )
                outcomes.append(outcome)
                if not args.json_output:
                    _print_outcome(outcome, json_output=False)
            except (OcrClientError, PaperlessApiError, RenderError) as exc:
                had_error = True
                print(f"[beleg-ocr] doc={doc_id} error: {exc}", file=sys.stderr)
    except PaperlessApiError as exc:
        print(f"[beleg-ocr] backfill error: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps([o.to_dict() for o in outcomes], indent=2, ensure_ascii=False))
    return 1 if had_error else 0
