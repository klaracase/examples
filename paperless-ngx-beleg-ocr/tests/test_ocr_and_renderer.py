"""Tests for PDF/image rendering and local llama-server HTTP client."""

from __future__ import annotations

import io
import json
import shutil

import pytest
from PIL import Image

from paperless_beleg_ocr.ocr_client import BelegOcrClient, OcrClientError
from paperless_beleg_ocr.prompts import load_prompt
from paperless_beleg_ocr.renderer import (
    RenderedPage,
    RenderError,
    render_document_bytes,
)
from paperless_beleg_ocr.schema import RechnungDoc

from .fixtures import SAMPLE_RECHNUNG, MockLlamaTransport, make_pdf_bytes, make_png_bytes


def test_render_image_resizes_oversized_png() -> None:
    big_png = make_png_bytes(width=2400, height=1200)
    result = render_document_bytes(big_png, filename="scan.png", max_image_edge=1200)
    assert result.total_pages == 1
    assert result.truncated is False
    assert len(result.pages) == 1
    with Image.open(io.BytesIO(result.pages[0].image_bytes)) as out_img:
        assert max(out_img.size) == 1200
        assert out_img.size == (1200, 600)


def test_render_multiframe_tiff_respects_max_pages() -> None:
    frames = [Image.new("RGB", (64, 64), color=(i * 40, 200, 200)) for i in range(3)]
    buf = io.BytesIO()
    frames[0].save(buf, format="TIFF", save_all=True, append_images=frames[1:])

    result = render_document_bytes(buf.getvalue(), filename="scan.tiff", max_pages=2)
    assert result.total_pages == 3
    assert result.truncated is True
    assert len(result.pages) == 2


@pytest.mark.skipif(shutil.which("pdftoppm") is None, reason="pdftoppm not installed")
def test_render_multipage_pdf_with_pdftoppm_truncation() -> None:
    pdf_bytes = make_pdf_bytes(num_pages=3)
    result = render_document_bytes(pdf_bytes, filename="invoice.pdf", dpi=100, max_pages=2)
    assert result.total_pages == 3
    assert result.truncated is True
    assert len(result.pages) == 2
    assert all(p.mime_type == "image/png" for p in result.pages)


def test_render_rejects_empty_or_unknown_format() -> None:
    with pytest.raises(RenderError):
        render_document_bytes(b"", filename="empty.pdf")

    with pytest.raises(RenderError):
        render_document_bytes(b"hello world", filename="notes.txt")


def test_ocr_client_sends_exact_prompt_temperature_zero_and_no_branded_user_agent() -> None:
    transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])
    client = BelegOcrClient(
        "http://beleg-ocr:8080/v1",
        model="beleg-ocr-0.8b",
        transport=transport,
    )
    assert client.health() is True
    assert client.health_url == "http://beleg-ocr:8080/health"
    assert client.completions_url == "http://beleg-ocr:8080/v1/chat/completions"

    page = RenderedPage(page_number=1, mime_type="image/png", image_bytes=make_png_bytes())
    doc = client.extract_page(page)
    assert isinstance(doc, RechnungDoc)
    assert doc.invoice_number == "RE-2026-0142"

    post_req = transport.requests[-1]
    assert post_req.method == "POST"
    for header_name, header_val in post_req.headers.items():
        assert "klaracase" not in header_name.lower()
        assert "klaracase" not in header_val.lower()

    sent = json.loads(post_req.body.decode("utf-8"))
    assert sent["temperature"] == 0.0
    assert sent["model"] == "beleg-ocr-0.8b"
    content_parts = sent["messages"][0]["content"]
    assert content_parts[0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert content_parts[1]["text"] == load_prompt()


def test_ocr_client_handles_503_and_unreachable_server() -> None:
    loading_client = BelegOcrClient(
        "http://127.0.0.1:8080/v1",
        transport=MockLlamaTransport(health_status=503, completions_status=503),
    )
    assert loading_client.health() is False
    page = RenderedPage(page_number=1, mime_type="image/png", image_bytes=make_png_bytes())
    with pytest.raises(OcrClientError, match="503"):
        loading_client.extract_page(page)

    down_client = BelegOcrClient(
        "http://127.0.0.1:8080/v1",
        transport=MockLlamaTransport(connection_error="Connection refused"),
    )
    assert down_client.health() is False
    with pytest.raises(OcrClientError, match="Connection refused"):
        down_client.extract_page(page)
