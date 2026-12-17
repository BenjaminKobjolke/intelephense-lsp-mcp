"""JSON-RPC stream framing for the Intelephense client."""

import json
import threading
from typing import Any, BinaryIO


class LspTransport:
    """Read and write complete LSP messages over binary streams."""

    def __init__(self, reader: BinaryIO, writer: BinaryIO) -> None:
        self.reader = reader
        self.writer = writer
        self._write_lock = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        with self._write_lock:
            self.writer.write(frame)
            self.writer.flush()

    def read(self) -> dict[str, Any] | None:
        headers: dict[str, str] = {}
        while True:
            line = self.reader.readline()
            if not line:
                return None
            if line in (b"\r\n", b"\n"):
                break
            if b":" in line:
                key, value = line.decode("ascii").split(":", 1)
                headers[key.strip().lower()] = value.strip()
        try:
            length = int(headers["content-length"])
        except (KeyError, ValueError):
            return None
        chunks = bytearray()
        while len(chunks) < length:
            part = self.reader.read(length - len(chunks))
            if not part:
                return None
            chunks.extend(part)
        try:
            message = json.loads(chunks.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return message if isinstance(message, dict) else None
