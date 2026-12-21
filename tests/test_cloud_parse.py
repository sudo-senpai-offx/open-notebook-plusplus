"""Unit tests for cloud_parse.py — cloud file-processing offload.

Tests avoid real HTTP by mocking httpx.AsyncClient. Covers:
- Cloud disabled → immediate local fallback
- Provider ordering (configured first, then others)
- File-size guard: vlm-run skipped for files > 10MB
- Retriable status codes (404/405/429/5xx) advance to next provider
- Empty cloud responses advance to next provider
- Successful extraction returns correct CloudParseResult
- fallback_used=True when all providers fail
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from open_notebook.preprocess.tools.cloud_parse import (
    RETRIABLE_STATUS_CODES,
    VLM_RUN_MAX_FILE_SIZE,
    CloudParseResult,
    CloudParseService,
    cloud_result_to_extract_dict,
)

# ── Fixtures ─────────────────────────────────────────────────────────────────


class _Flags:
    """Minimal ProcessingFlags stand-in for tests."""

    def __init__(self, **kwargs):
        self._data = {
            "cloud_parse_enabled": True,
            "cloud_parse_provider": "vlm-run",
            **kwargs,
        }

    def __getattr__(self, name):
        return self._data.get(name)


@pytest.fixture
def flags_enabled():
    return _Flags(cloud_parse_enabled=True, cloud_parse_provider="vlm-run")


@pytest.fixture
def flags_disabled():
    return _Flags(cloud_parse_enabled=False)


@pytest.fixture
def flags_mineru():
    return _Flags(cloud_parse_enabled=True, cloud_parse_provider="mineru")


@pytest.fixture
def pdf_file(tmp_path):
    """Create a small test PDF file."""
    f = tmp_path / "test.pdf"
    f.write_bytes(b"%PDF-1.4 fake pdf content")
    return str(f)


@pytest.fixture
def large_pdf_file(tmp_path):
    """Create a file larger than 10MB."""
    f = tmp_path / "large.pdf"
    f.write_bytes(b"x" * (VLM_RUN_MAX_FILE_SIZE + 1))
    return str(f)


# ── Mock response helper ─────────────────────────────────────────────────────


def _mock_json_response(status_code=200, json_data=None, text=""):
    """Build a mock httpx.Response with json() and text."""
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.text = text
    resp.json.return_value = json_data or {}
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "error", request=MagicMock(), response=resp
        )
    return resp


# ── CloudParseService.is_cloud_enabled / configured_provider ─────────────────


def test_is_cloud_enabled_false(flags_disabled):
    service = CloudParseService(flags_disabled)
    assert service.is_cloud_enabled() is False


def test_is_cloud_enabled_true(flags_enabled):
    service = CloudParseService(flags_enabled)
    assert service.is_cloud_enabled() is True


def test_configured_provider_defaults_to_vlm_run():
    service = CloudParseService(_Flags(cloud_parse_enabled=True))
    assert service.configured_provider() == "vlm-run"


def test_configured_provider_respects_flag(flags_mineru):
    service = CloudParseService(flags_mineru)
    assert service.configured_provider() == "mineru"


# ── extract_pdf: cloud disabled ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_extract_pdf_cloud_disabled_returns_fallback(flags_disabled, pdf_file):
    service = CloudParseService(flags_disabled)
    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.fallback_used is True
    assert result.text == ""
    assert "cloud_parse_enabled is False" in result.warnings[0]


# ── extract_pdf: provider ordering ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_extract_pdf_tries_configured_provider_first(flags_enabled, pdf_file):
    """Configured provider (vlm-run) is tried before mineru/hardparse."""
    service = CloudParseService(flags_enabled)

    mock_client = AsyncMock()
    mock_resp = _mock_json_response(
        200,
        {
            "choices": [
                {"message": {"content": "Extracted PDF text from the document. " * 4}}
            ]
        },
    )
    mock_client.post = AsyncMock(return_value=mock_resp)
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.provider == "vlm-run"
    assert result.fallback_used is False
    assert "Extracted PDF text" in result.text


@pytest.mark.asyncio
async def test_extract_pdf_advances_to_next_provider_on_failure(
    flags_enabled, pdf_file
):
    """If vlm-run fails with connection error, mineru is tried next."""
    service = CloudParseService(flags_enabled)

    mock_client = AsyncMock()
    mock_client.post = AsyncMock(
        side_effect=[
            httpx.ConnectError("connection refused"),
            _mock_json_response(
                200, {"markdown": "MinerU extracted text from the document. " * 4}
            ),
        ]
    )
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.provider == "mineru"
    assert result.fallback_used is False
    assert "MinerU extracted text" in result.text
    assert mock_client.post.call_count == 2


# ── extract_pdf: file-size guard ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_extract_pdf_skips_vlm_run_for_large_file(flags_enabled, large_pdf_file):
    """vlm-run is skipped when file > 10MB, falls to mineru/hardparse."""
    service = CloudParseService(flags_enabled)
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(
        side_effect=[
            _mock_json_response(
                200,
                {
                    "markdown": "MinerU handles large files and extracts all content. "
                    * 4
                },
            ),
        ]
    )
    service._client = mock_client

    result = await service.extract_pdf(large_pdf_file, 1)
    await service.close()

    assert result.provider == "mineru"
    assert result.fallback_used is False
    assert "MinerU handles large files" in result.text


@pytest.mark.asyncio
async def test_extract_pdf_uses_vlm_run_for_small_file(flags_enabled, pdf_file):
    """vlm-run is used when file <= 10MB."""
    service = CloudParseService(flags_enabled)
    mock_client = AsyncMock()
    mock_resp = _mock_json_response(
        200,
        {
            "choices": [
                {
                    "message": {
                        "content": "vlm-run text extracted from pdf document. " * 4
                    }
                }
            ]
        },
    )
    mock_client.post = AsyncMock(return_value=mock_resp)
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.provider == "vlm-run"
    assert result.fallback_used is False
    assert "vlm-run text" in result.text


# ── extract_pdf: retriable status codes ──────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", sorted(RETRIABLE_STATUS_CODES))
async def test_extract_pdf_retriable_status_advances_provider(
    flags_enabled, pdf_file, status_code
):
    """Retriable HTTP status codes advance to the next provider."""
    service = CloudParseService(flags_enabled)

    mock_client = AsyncMock()
    mock_client.post = AsyncMock(
        side_effect=[
            _mock_json_response(status_code, text="error"),
            _mock_json_response(
                200, {"markdown": "fallback provider succeeded with full content. " * 4}
            ),
        ]
    )
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.provider == "mineru"
    assert result.fallback_used is False
    assert "fallback provider succeeded" in result.text


@pytest.mark.asyncio
async def test_extract_pdf_cascade_all_retriable_status_codes(flags_enabled, pdf_file):
    """When vlm-run, mineru, and hardparse all return retriable status codes,
    all three are tried before falling back to local pipeline."""
    service = CloudParseService(flags_enabled)

    mock_client = AsyncMock()
    mock_client.post = AsyncMock(
        side_effect=[
            _mock_json_response(429, text="rate limited"),
            _mock_json_response(503, text="service unavailable"),
            _mock_json_response(500, text="internal server error"),
        ]
    )
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.fallback_used is True
    assert result.text == ""
    assert mock_client.post.call_count == 3  # all three providers tried


@pytest.mark.asyncio
async def test_extract_pdf_hardparse_succeeds_after_vlm_and_mineru_fail(
    flags_enabled, pdf_file
):
    """hardparse is reached only after vlm-run and mineru both fail."""
    service = CloudParseService(flags_enabled)

    mock_client = AsyncMock()
    mock_client.post = AsyncMock(
        side_effect=[
            _mock_json_response(500, text="vlm run error"),
            _mock_json_response(429, text="rate limited"),
            _mock_json_response(200, {"markdown": "hardparse extracted content. " * 4}),
        ]
    )
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.provider == "hardparse"
    assert result.fallback_used is False
    assert "hardparse extracted content" in result.text
    assert mock_client.post.call_count == 3


# ── extract_pdf: all providers fail ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_extract_pdf_all_providers_fail_returns_fallback(flags_enabled, pdf_file):
    """When all providers fail, fallback_used=True with warning."""
    service = CloudParseService(flags_enabled)
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(side_effect=httpx.ConnectError("refused"))
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.fallback_used is True
    assert result.text == ""
    assert "Cloud parse unavailable" in result.warnings[0]


# ── extract_pdf: empty response advances provider ────────────────────────────


@pytest.mark.asyncio
async def test_extract_pdf_empty_response_advances_provider(flags_enabled, pdf_file):
    """Empty cloud response advances to next provider."""
    service = CloudParseService(flags_enabled)
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(
        side_effect=[
            _mock_json_response(200, {"choices": [{"message": {"content": ""}}]}),
            _mock_json_response(
                200, {"markdown": "mineru text extracted from the document. " * 4}
            ),
        ]
    )
    service._client = mock_client

    result = await service.extract_pdf(pdf_file, 1)
    await service.close()

    assert result.provider == "mineru"
    assert result.fallback_used is False
    assert "mineru text" in result.text


# ── cloud_result_to_extract_dict ─────────────────────────────────────────────


def test_cloud_result_to_extract_dict_shape():
    result = CloudParseResult(
        text="Extracted content",
        pages_processed=5,
        pages_total=5,
        provider="vlm-run",
        fallback_used=False,
        warnings=[],
    )
    state = {}
    cmd_id = "cmd-123"
    errors = []
    warnings = []
    timed_out_pages = []
    content_state = {"file_path": "/tmp/test.pdf", "page_count": 5}

    output = cloud_result_to_extract_dict(
        state,
        cmd_id,
        errors,
        warnings,
        timed_out_pages,
        result,
        "pdf",
        content_state,
    )

    assert output["stage"] == "extract"
    assert output["normalized_text"] == "Extracted content"
    assert output["errors"] == []
    assert output["timed_out_pages"] == []
    extraction = output["extraction"]
    assert extraction.content == "Extracted content"
    assert extraction.extraction_method == "cloud:vlm-run"
    assert extraction.raw_char_count == len("Extracted content")
