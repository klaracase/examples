"""Environment and CLI configuration for paperless-beleg-ocr."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Locale = Literal["de", "en"]


def parse_bool(raw: str | None, *, default: bool) -> bool:
    """Parse common truthy/falsy environment strings."""
    if raw is None or not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "y", "on"}:
        return True
    if lowered in {"0", "false", "no", "n", "off"}:
        return False
    return default


def parse_int(raw: str | None, *, default: int, minimum: int = 1) -> int:
    """Parse a positive integer environment variable with safe fallback."""
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(value, minimum)


def parse_float(raw: str | None, *, default: float, minimum: float = 1.0) -> float:
    """Parse a positive float environment variable with safe fallback."""
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return max(value, minimum)


def parse_tag_filter(raw: str | None) -> tuple[str, ...]:
    """Parse comma-separated tag names into a normalized tuple."""
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def parse_locale(raw: str | None) -> Locale:
    """Normalize locale setting to 'de' or 'en'."""
    if raw and raw.strip().lower().startswith("en"):
        return "en"
    return "de"


@dataclass(frozen=True)
class Config:
    """Runtime settings for the Paperless-ngx hook and backfill CLI."""

    beleg_ocr_url: str = "http://127.0.0.1:8080/v1"
    beleg_ocr_model: str = "beleg-ocr-0.8b"
    beleg_ocr_api_key: str = "local"
    paperless_url: str = "http://127.0.0.1:8000"
    paperless_token: str = ""
    dry_run: bool = False
    overwrite: bool = False
    force: bool = False
    create_entities: bool = True
    locale: Locale = "de"
    tag_filter: tuple[str, ...] = ()
    doc_class_tags: bool = False
    add_note: bool = True
    max_pages: int = 5
    dpi: int = 180
    max_image_edge: int = 1600
    timeout_seconds: float = 180.0
    max_tokens: int = 2048
    prompt_path: Path | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Config:
        """Build a Config from environment variables."""
        env = os.environ if environ is None else environ
        prompt_raw = (env.get("BELEG_OCR_PROMPT_PATH") or "").strip()
        paperless_url = (
            env.get("BELEG_OCR_PAPERLESS_URL")
            or env.get("PAPERLESS_URL")
            or "http://127.0.0.1:8000"
        ).strip()
        return cls(
            beleg_ocr_url=(env.get("BELEG_OCR_URL") or "http://127.0.0.1:8080/v1").strip(),
            beleg_ocr_model=(env.get("BELEG_OCR_MODEL") or "beleg-ocr-0.8b").strip(),
            beleg_ocr_api_key=(env.get("BELEG_OCR_API_KEY") or "local").strip(),
            paperless_url=paperless_url,
            paperless_token=(env.get("PAPERLESS_TOKEN") or "").strip(),
            dry_run=parse_bool(env.get("BELEG_OCR_DRY_RUN"), default=False),
            overwrite=parse_bool(env.get("BELEG_OCR_OVERWRITE"), default=False),
            force=parse_bool(env.get("BELEG_OCR_FORCE"), default=False),
            create_entities=parse_bool(env.get("BELEG_OCR_CREATE_ENTITIES"), default=True),
            locale=parse_locale(env.get("BELEG_OCR_LOCALE")),
            tag_filter=parse_tag_filter(env.get("BELEG_OCR_TAG_FILTER")),
            doc_class_tags=parse_bool(env.get("BELEG_OCR_DOC_CLASS_TAGS"), default=False),
            add_note=parse_bool(env.get("BELEG_OCR_ADD_NOTE"), default=True),
            max_pages=parse_int(env.get("BELEG_OCR_MAX_PAGES"), default=5, minimum=1),
            dpi=parse_int(env.get("BELEG_OCR_DPI"), default=180, minimum=72),
            max_image_edge=parse_int(
                env.get("BELEG_OCR_MAX_IMAGE_EDGE"), default=1600, minimum=512
            ),
            timeout_seconds=parse_float(
                env.get("BELEG_OCR_TIMEOUT_SECONDS"), default=180.0, minimum=5.0
            ),
            max_tokens=parse_int(env.get("BELEG_OCR_MAX_TOKENS"), default=2048, minimum=256),
            prompt_path=Path(prompt_raw) if prompt_raw else None,
        )
