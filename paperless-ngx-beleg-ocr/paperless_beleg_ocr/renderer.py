"""Render PDF pages and normalize image files for klaracase/beleg-ocr-0.8b.

Rendering strategy:
  - PDFs: uses `pypdfium2` when installed, otherwise falls back to `pdftoppm`
    (`poppler-utils`, which ships pre-installed in the official Paperless-ngx image).
  - Images (PNG, JPEG, TIFF, WebP, BMP): normalizes EXIF orientation, converts
    to RGB, and caps the longest edge via Pillow when available (also pre-installed
    in Paperless-ngx), or passes through PNG/JPEG bytes directly.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

_IMAGE_MIME_BY_SUFFIX: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".bmp": "image/bmp",
}


class RenderError(RuntimeError):
    """Raised when a document cannot be rendered into page images."""


@dataclass(frozen=True)
class RenderedPage:
    """Single rendered page image ready for base64 upload to llama-server."""

    page_number: int
    mime_type: str
    image_bytes: bytes


@dataclass(frozen=True)
class RenderResult:
    """Rendered pages plus multi-page truncation metadata."""

    pages: list[RenderedPage]
    total_pages: int
    truncated: bool


def _is_pdf(data: bytes, filename: str | None) -> bool:
    if data[:5] == b"%PDF-":
        return True
    return bool(filename and Path(filename).suffix.lower() == ".pdf")


def _detect_image_mime(data: bytes, filename: str | None) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    if filename:
        return _IMAGE_MIME_BY_SUFFIX.get(Path(filename).suffix.lower())
    return None


def _normalize_image_bytes(
    data: bytes,
    *,
    max_edge: int,
    fallback_mime: str | None = None,
) -> tuple[bytes, str]:
    """Convert image bytes to orientation-corrected PNG capped at `max_edge`."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        if fallback_mime in ("image/png", "image/jpeg"):
            return data, fallback_mime
        raise RenderError(
            "Pillow is required to convert this image format (install `pillow`)."
        ) from None

    with Image.open(io.BytesIO(data)) as img:
        normalized = ImageOps.exif_transpose(img)
        if normalized.mode not in ("RGB", "L") or normalized.mode == "L":
            normalized = normalized.convert("RGB")
        width, height = normalized.size
        longest = max(width, height)
        if longest > max_edge:
            scale = max_edge / float(longest)
            new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
            normalized = normalized.resize(new_size, Image.Resampling.LANCZOS)
        out = io.BytesIO()
        normalized.save(out, format="PNG", optimize=True)
        return out.getvalue(), "image/png"


def _render_image_document(
    data: bytes,
    *,
    mime_hint: str | None,
    max_pages: int,
    max_edge: int,
) -> RenderResult:
    try:
        from PIL import Image, ImageOps, ImageSequence
    except ImportError:
        if mime_hint in ("image/png", "image/jpeg"):
            return RenderResult(
                pages=[RenderedPage(page_number=1, mime_type=mime_hint, image_bytes=data)],
                total_pages=1,
                truncated=False,
            )
        raise RenderError(
            "Pillow is required to process non-PNG/JPEG images (install `pillow`)."
        ) from None

    pages: list[RenderedPage] = []
    with Image.open(io.BytesIO(data)) as img:
        total_frames = int(getattr(img, "n_frames", 1))
        limit = min(total_frames, max_pages)
        for idx, frame in enumerate(ImageSequence.Iterator(img), start=1):
            if idx > limit:
                break
            normalized = ImageOps.exif_transpose(frame.copy()).convert("RGB")
            width, height = normalized.size
            longest = max(width, height)
            if longest > max_edge:
                scale = max_edge / float(longest)
                new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
                normalized = normalized.resize(new_size, Image.Resampling.LANCZOS)
            out = io.BytesIO()
            normalized.save(out, format="PNG", optimize=True)
            pages.append(
                RenderedPage(page_number=idx, mime_type="image/png", image_bytes=out.getvalue())
            )

    if not pages:
        raise RenderError("Image file contained zero readable frames")

    return RenderResult(
        pages=pages,
        total_pages=total_frames,
        truncated=total_frames > max_pages,
    )


def _render_pdf_with_pypdfium2(
    data: bytes,
    *,
    dpi: int,
    max_pages: int,
    max_edge: int,
) -> RenderResult | None:
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None

    pdf = pdfium.PdfDocument(data)
    try:
        total_pages = len(pdf)
        if total_pages == 0:
            raise RenderError("PDF contains zero pages")
        scale = dpi / 72.0
        pages: list[RenderedPage] = []
        for idx in range(min(total_pages, max_pages)):
            page = pdf[idx]
            try:
                bitmap = page.render(scale=scale)
                pil_image = bitmap.to_pil()
                buf = io.BytesIO()
                pil_image.save(buf, format="PNG")
                png_bytes, mime = _normalize_image_bytes(
                    buf.getvalue(), max_edge=max_edge, fallback_mime="image/png"
                )
                pages.append(
                    RenderedPage(page_number=idx + 1, mime_type=mime, image_bytes=png_bytes)
                )
            finally:
                page.close()
        return RenderResult(
            pages=pages,
            total_pages=total_pages,
            truncated=total_pages > max_pages,
        )
    finally:
        pdf.close()


def _pdf_page_count_pdfinfo(pdf_path: Path) -> int | None:
    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        return None
    proc = subprocess.run(
        [pdfinfo, str(pdf_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    match = re.search(r"^Pages:\s+(\d+)\s*$", proc.stdout, flags=re.MULTILINE)
    return int(match.group(1)) if match else None


def _render_pdf_with_pdftoppm(
    data: bytes,
    *,
    dpi: int,
    max_pages: int,
    max_edge: int,
) -> RenderResult:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise RenderError(
            "Neither `pypdfium2` nor `pdftoppm` (poppler-utils) is available to render PDFs."
        )

    with tempfile.TemporaryDirectory(prefix="paperless-beleg-ocr-") as workdir:
        work_path = Path(workdir)
        pdf_path = work_path / "document.pdf"
        pdf_path.write_bytes(data)

        reported_pages = _pdf_page_count_pdfinfo(pdf_path)
        # Render up to max_pages + 1 when pdfinfo is unavailable so truncation is still detected.
        last_page = max_pages if reported_pages is not None else max_pages + 1
        out_prefix = work_path / "page"

        proc = subprocess.run(
            [
                pdftoppm,
                "-png",
                "-r",
                str(dpi),
                "-f",
                "1",
                "-l",
                str(last_page),
                str(pdf_path),
                str(out_prefix),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise RenderError(f"pdftoppm failed (exit {proc.returncode}): {detail}")

        rendered_files = sorted(
            work_path.glob("page-*.png"),
            key=lambda p: int(p.stem.rsplit("-", 1)[-1]),
        )
        if not rendered_files:
            raise RenderError("pdftoppm produced no PNG pages")

        detected_extra = reported_pages is None and len(rendered_files) > max_pages
        selected = rendered_files[:max_pages]
        total_pages = (
            reported_pages
            if reported_pages is not None
            else (len(rendered_files) if detected_extra else len(selected))
        )
        truncated = total_pages > max_pages

        pages: list[RenderedPage] = []
        for idx, img_path in enumerate(selected, start=1):
            raw_png = img_path.read_bytes()
            norm_bytes, mime = _normalize_image_bytes(
                raw_png, max_edge=max_edge, fallback_mime="image/png"
            )
            pages.append(RenderedPage(page_number=idx, mime_type=mime, image_bytes=norm_bytes))

        return RenderResult(pages=pages, total_pages=total_pages, truncated=truncated)


def render_document_bytes(
    data: bytes,
    *,
    filename: str | None = None,
    dpi: int = 180,
    max_pages: int = 5,
    max_image_edge: int = 1600,
) -> RenderResult:
    """Render a PDF or image byte buffer into normalized PNG/JPEG page images."""
    if not data:
        raise RenderError("Document buffer is empty")

    if _is_pdf(data, filename):
        via_pdfium = _render_pdf_with_pypdfium2(
            data, dpi=dpi, max_pages=max_pages, max_edge=max_image_edge
        )
        if via_pdfium is not None:
            return via_pdfium
        return _render_pdf_with_pdftoppm(
            data, dpi=dpi, max_pages=max_pages, max_edge=max_image_edge
        )

    mime = _detect_image_mime(data, filename)
    if mime is None:
        raise RenderError(f"Unsupported document format for {filename or '<buffer>'}")

    return _render_image_document(
        data, mime_hint=mime, max_pages=max_pages, max_edge=max_image_edge
    )


def render_document_file(
    path: Path,
    *,
    dpi: int = 180,
    max_pages: int = 5,
    max_image_edge: int = 1600,
) -> RenderResult:
    """Read a PDF or image file from disk and render it into page images."""
    if not path.is_file():
        raise RenderError(f"Document file not found: {path}")
    return render_document_bytes(
        path.read_bytes(),
        filename=path.name,
        dpi=dpi,
        max_pages=max_pages,
        max_image_edge=max_image_edge,
    )
