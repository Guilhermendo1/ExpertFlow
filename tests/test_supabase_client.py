#!/usr/bin/env python3
"""Testes para supabase_client — HTTP helpers, retry, batch insert."""
import json
import pytest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError, URLError
from io import BytesIO


# ============================================================
# _request (com retry e timeout)
# ============================================================

class TestRequest:
    @patch("database.supabase_client.urllib.request.urlopen")
    def test_get_sucesso(self, mock_urlopen):
        from database.supabase_client import _request
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'[{"id": 1}]'
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = _request("processos?select=id", method="GET")
        assert result == [{"id": 1}]
        mock_urlopen.assert_called_once()

    @patch("database.supabase_client.urllib.request.urlopen")
    def test_retorno_vazio(self, mock_urlopen):
        from database.supabase_client import _request
        mock_resp = MagicMock()
        mock_resp.read.return_value = b""
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = _request("processos?select=id")
        assert result == []

    @patch("database.supabase_client.urllib.request.urlopen")
    def test_http_4xx_nao_retenta(self, mock_urlopen):
        from database.supabase_client import _request
        error = HTTPError(
            url="http://test", code=400, msg="Bad Request",
            hdrs={}, fp=BytesIO(b'{"error": "bad"}')
        )
        mock_urlopen.side_effect = error

        with pytest.raises(HTTPError):
            _request("processos", method="POST", data={"x": 1})
        assert mock_urlopen.call_count == 1  # Não retentou

    @patch("database.supabase_client.urllib.request.urlopen")
    def test_http_5xx_retenta(self, mock_urlopen):
        from database.supabase_client import _request, HTTP_MAX_RETRIES
        error = HTTPError(
            url="http://test", code=500, msg="Internal Server Error",
            hdrs={}, fp=BytesIO(b'{"error": "server"}')
        )
        mock_urlopen.side_effect = error

        with pytest.raises(HTTPError):
            _request("processos")
        assert mock_urlopen.call_count == HTTP_MAX_RETRIES

    @patch("database.supabase_client.urllib.request.urlopen")
    def test_timeout_retenta(self, mock_urlopen):
        from database.supabase_client import _request, HTTP_MAX_RETRIES
        mock_urlopen.side_effect = TimeoutError("timed out")

        with pytest.raises(TimeoutError):
            _request("processos")
        assert mock_urlopen.call_count == HTTP_MAX_RETRIES

    @patch("database.supabase_client.urllib.request.urlopen")
    def test_url_error_retenta(self, mock_urlopen):
        from database.supabase_client import _request, HTTP_MAX_RETRIES
        mock_urlopen.side_effect = URLError("DNS failed")

        with pytest.raises(URLError):
            _request("processos")
        assert mock_urlopen.call_count == HTTP_MAX_RETRIES

    @patch("database.supabase_client.urllib.request.urlopen")
    def test_retry_sucesso_na_segunda(self, mock_urlopen):
        from database.supabase_client import _request
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'[{"ok": true}]'
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        mock_urlopen.side_effect = [
            URLError("DNS failed"),
            mock_resp,
        ]

        result = _request("processos")
        assert result == [{"ok": True}]
        assert mock_urlopen.call_count == 2


# ============================================================
# _insert_batch
# ============================================================

class TestInsertBatch:
    @patch("database.supabase_client._post")
    def test_batch_vazio(self, mock_post):
        from database.supabase_client import _insert_batch
        result = _insert_batch("processos", [])
        assert result == []
        mock_post.assert_not_called()

    @patch("database.supabase_client._post")
    def test_batch_unico(self, mock_post):
        from database.supabase_client import _insert_batch
        records = [{"id": 1}, {"id": 2}]
        mock_post.return_value = records
        result = _insert_batch("processos", records, batch_size=200)
        assert result == records
        mock_post.assert_called_once()

    @patch("database.supabase_client._post")
    def test_batch_multiplo(self, mock_post):
        from database.supabase_client import _insert_batch
        records = [{"id": i} for i in range(5)]
        mock_post.side_effect = [
            records[:2],
            records[2:4],
            records[4:],
        ]
        result = _insert_batch("processos", records, batch_size=2)
        assert len(result) == 5
        assert mock_post.call_count == 3
