#!/usr/bin/env bash
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="${SCRIPT_DIR}${PYTHONPATH:+:${PYTHONPATH}}"

# Paperless-ngx passes DOCUMENT_ID, DOCUMENT_SOURCE_PATH, DOCUMENT_ARCHIVE_PATH,
# and DOCUMENT_WORKING_PATH via environment variables (falling back to $1 for older versions).
if [ -z "${DOCUMENT_ID:-}" ] && [ -n "${1:-}" ]; then
  export DOCUMENT_ID="$1"
fi

if [ -z "${DOCUMENT_ID:-}" ]; then
  echo "[beleg-ocr] Skipping: DOCUMENT_ID is not set." >&2
  exit 0
fi

# Never block or fail Paperless-ngx ingestion on transient OCR or network errors.
if ! python3 -m paperless_beleg_ocr --post-consume; then
  echo "[beleg-ocr] Warning: enrichment exited non-zero for document ${DOCUMENT_ID}; Paperless consumption continues cleanly." >&2
fi

exit 0
