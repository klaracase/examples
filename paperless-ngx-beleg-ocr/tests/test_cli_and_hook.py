"""Tests for post-consume env hook, backfill CLI, shell wrapper, and Docker Compose YAML."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from paperless_beleg_ocr.cli import main

from .fixtures import (
    SAMPLE_RECHNUNG,
    MockLlamaTransport,
    MockPaperlessTransport,
    make_png_bytes,
)

PROJECT_DIR = Path(__file__).resolve().parent.parent


def _doc(doc_id: int, tags: list[int] | None = None) -> dict[str, object]:
    return {
        "id": doc_id,
        "title": "",
        "correspondent": None,
        "document_type": None,
        "created": "",
        "tags": list(tags or []),
        "custom_fields": [],
    }


def test_post_consume_reads_env_and_local_source_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local_img = tmp_path / "consumed_invoice.png"
    local_img.write_bytes(make_png_bytes())

    pl_transport = MockPaperlessTransport(documents={42: _doc(42)})
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])

    exit_code = main(
        ["--post-consume"],
        environ={
            "PAPERLESS_TOKEN": "tok",
            "PAPERLESS_URL": "https://paperless.example.invalid",
            "BELEG_OCR_PAPERLESS_URL": "http://127.0.0.1:8000",
            "BELEG_OCR_URL": "http://beleg-ocr:8080/v1",
            "DOCUMENT_ID": "42",
            "DOCUMENT_SOURCE_PATH": str(local_img),
        },
        paperless_transport=pl_transport,
        ocr_transport=ocr_transport,
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "doc=42 updated: type=rechnung status=verified" in captured.out
    # Local file was read directly; download endpoint was NOT needed
    assert not any("/download/" in r.url for r in pl_transport.requests)


def test_post_consume_gracefully_survives_unreachable_llama_server(
    capsys: pytest.CaptureFixture[str],
) -> None:
    pl_transport = MockPaperlessTransport(documents={42: _doc(42)})
    ocr_transport = MockLlamaTransport(connection_error="Connection refused")

    exit_code = main(
        ["--post-consume"],
        environ={"PAPERLESS_TOKEN": "tok", "DOCUMENT_ID": "42"},
        paperless_transport=pl_transport,
        ocr_transport=ocr_transport,
    )
    assert exit_code == 0
    assert "non-fatal" in capsys.readouterr().err

    strict_code = main(
        ["--post-consume", "--fail-on-error"],
        environ={"PAPERLESS_TOKEN": "tok", "DOCUMENT_ID": "42"},
        paperless_transport=pl_transport,
        ocr_transport=ocr_transport,
    )
    assert strict_code == 1


def test_cli_doc_id_dry_run_emits_crisp_json_without_writes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    pl_transport = MockPaperlessTransport(documents={5: _doc(5)})
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])

    exit_code = main(
        ["--doc-id", "5", "--dry-run"],
        environ={"PAPERLESS_TOKEN": "tok"},
        paperless_transport=pl_transport,
        ocr_transport=ocr_transport,
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["document_id"] == 5
    assert payload["action"] == "dry_run"
    assert payload["verification"]["status"] == "verified"
    assert payload["planned_entities"]["custom_fields"]["Bruttobetrag"] == "EUR3079.63"
    assert not any(r.method in {"POST", "PATCH"} for r in pl_transport.requests)


def test_cli_backfill_filters_by_tag_and_skips_done(capsys: pytest.CaptureFixture[str]) -> None:
    pl_transport = MockPaperlessTransport(
        documents={
            1: _doc(1, tags=[10]),
            2: _doc(2, tags=[10, 20]),
            3: _doc(3, tags=[]),
        },
        tags=[
            {"id": 10, "name": "inbox"},
            {"id": 20, "name": "beleg-ocr:done"},
        ],
        page_size=1,
    )
    ocr_transport = MockLlamaTransport(responses=[json.dumps(SAMPLE_RECHNUNG)])

    exit_code = main(
        ["--backfill", "--tag", "inbox", "--json"],
        environ={"PAPERLESS_TOKEN": "tok"},
        paperless_transport=pl_transport,
        ocr_transport=ocr_transport,
    )
    assert exit_code == 0
    results = json.loads(capsys.readouterr().out)
    assert [r["document_id"] for r in results] == [1, 2]
    assert results[0]["action"] == "updated"
    assert results[1]["action"] == "skipped"
    assert len(ocr_transport.requests) == 1


def test_post_consume_shell_wrapper_exits_zero_without_breaking_paperless() -> None:
    script = PROJECT_DIR / "post_consume.sh"
    assert script.is_file()

    # Missing DOCUMENT_ID -> clean skip, exit 0
    proc_missing = subprocess.run(
        ["bash", str(script)],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_missing.returncode == 0
    assert "DOCUMENT_ID" in proc_missing.stderr

    # Positional $1 fallback without PAPERLESS_TOKEN -> clean skip, exit 0
    proc_no_tok = subprocess.run(
        ["bash", str(script), "42"],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_no_tok.returncode == 0
    assert "PAPERLESS_TOKEN" in proc_no_tok.stderr


def test_docker_compose_override_yaml_is_valid_and_private_by_default() -> None:
    compose_path = PROJECT_DIR / "docker-compose.override.yml"
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))

    assert "services" in data
    assert "beleg-ocr" in data["services"]
    assert "webserver" in data["services"]
    assert "beleg_ocr_cache" in data["volumes"]

    ocr_svc = data["services"]["beleg-ocr"]
    assert ocr_svc["image"] == "ghcr.io/ggml-org/llama.cpp:server"
    assert "ports" not in ocr_svc  # internal Docker network only by default
    assert ocr_svc["environment"]["LLAMA_CACHE"] == "/root/.cache/llama.cpp"
    assert "healthcheck" in ocr_svc
    cmd_str = " ".join(str(x) for x in ocr_svc["command"])
    assert "--hf-repo" in cmd_str
    assert "klaracase/beleg-ocr-0.8b:Q4_K_M" in cmd_str

    web_svc = data["services"]["webserver"]
    assert (
        web_svc["environment"]["PAPERLESS_POST_CONSUME_SCRIPT"]
        == "/usr/src/paperless/scripts/beleg-ocr/post_consume.sh"
    )
