"""Tests for JSON-RPC stream framing."""

import io
import json

from intelephense_watcher.lsp_transport import LspTransport


def test_utf8_content_length_counts_encoded_bytes() -> None:
    output = io.BytesIO()
    LspTransport(io.BytesIO(), output).send({"text": "café"})
    header, body = output.getvalue().split(b"\r\n\r\n", 1)
    assert int(header.split(b": ")[1]) == len(body)
    assert json.loads(body) == {"text": "café"}


def test_reads_frame_and_returns_none_on_eof() -> None:
    body = b'{"jsonrpc":"2.0","id":"x"}'
    stream = io.BytesIO(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    transport = LspTransport(stream, io.BytesIO())
    assert transport.read() == {"jsonrpc": "2.0", "id": "x"}
    assert transport.read() is None
