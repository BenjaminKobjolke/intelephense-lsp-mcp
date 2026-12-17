"""LSP client for communicating with Intelephense."""

import os
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional

from intelephense_watcher.config.constants import COLORS, CONSTANTS
from intelephense_watcher.lsp_session import IncludePathSettings, LspSession
from intelephense_watcher.lsp_transport import LspTransport
from intelephense_watcher.utils.uri import normalize_uri, path_to_uri, uri_to_path

__all__ = ["LspClient", "path_to_uri", "uri_to_path", "normalize_uri"]


class LspClient:
    """LSP client for communicating with Intelephense."""

    def __init__(
        self,
        workspace_path: str,
        request_timeout: float = 30.0,
        *,
        include_paths: IncludePathSettings | None = None,
    ):
        self.workspace_path = os.path.abspath(workspace_path)
        self.request_timeout = request_timeout
        self.process: Optional[subprocess.Popen[bytes]] = None
        self.request_id = 0
        self.pending_requests: dict[int | str, threading.Event] = {}
        self.responses: dict[int | str, Any] = {}
        self.response_errors: dict[int | str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.reader_thread: Optional[threading.Thread] = None
        self.running = False
        self.diagnostics: dict[str, list[dict[str, Any]]] = {}
        self.diagnostics_lock = threading.Lock()
        self.on_diagnostics_updated: Optional[Callable[[], None]] = None
        self.server_capabilities: dict[str, Any] = {}
        self._opened_uris: set[str] = set()
        self.transport: Optional[LspTransport] = None
        self.session = LspSession(self.workspace_path, self._send_message, include_paths)

    def start(self) -> bool:
        try:
            self.process = subprocess.Popen(
                list(CONSTANTS.LSP_COMMAND),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                shell=os.name == "nt",
            )
            if self.process.stdout is None or self.process.stdin is None:
                raise RuntimeError("Intelephense process streams were not created")
            self.running = True
            self.transport = LspTransport(self.process.stdout, self.process.stdin)
            self.reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
            self.reader_thread.start()
            return True
        except FileNotFoundError:
            print(
                f"{COLORS.RED}Error: intelephense not found.{COLORS.RESET}",
                file=sys.stderr,
            )
            print("Please install it with: npm install -g intelephense", file=sys.stderr)
            return False

    def stop(self) -> None:
        self.running = False
        self.session.set_indexing_error("Intelephense stopped before dependency indexing completed")
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)

    def _send_message(self, message: dict[str, Any]) -> None:
        if self.transport is not None:
            try:
                self.transport.send(message)
            except (BrokenPipeError, OSError):
                self.running = False
                self.session.set_indexing_error(
                    "Intelephense connection closed during dependency indexing"
                )

    def send_request(self, method: str, params: dict[str, Any]) -> Optional[Any]:
        with self.lock:
            self.request_id += 1
            req_id = self.request_id
            event = threading.Event()
            self.pending_requests[req_id] = event
        self._send_message({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        if event.wait(timeout=self.request_timeout):
            with self.lock:
                self.response_errors.pop(req_id, None)
                return self.responses.pop(req_id, None)
        with self.lock:
            self.pending_requests.pop(req_id, None)
        return None

    def send_notification(self, method: str, params: dict[str, Any]) -> None:
        self._send_message({"jsonrpc": "2.0", "method": method, "params": params})

    def _read_message(self) -> Optional[dict[str, Any]]:
        try:
            return self.transport.read() if self.transport else None
        except (ValueError, OSError):
            return None

    def _reader_loop(self) -> None:
        while self.running:
            message = self._read_message()
            if message is None:
                self.running = False
                self.session.set_indexing_error(
                    "Intelephense exited before dependency indexing completed"
                )
                return
            if "id" in message and ("result" in message or "error" in message):
                req_id = message["id"]
                with self.lock:
                    if req_id in self.pending_requests:
                        if "error" in message:
                            self.response_errors[req_id] = message["error"]
                            self.responses[req_id] = None
                            error_message = message["error"].get("message", "unknown error")
                            self.session.set_indexing_error(
                                f"Intelephense request failed: {error_message}"
                            )
                        else:
                            self.responses[req_id] = message.get("result")
                        self.pending_requests.pop(req_id).set()
            elif "method" in message and "id" in message:
                self.session.handle_server_request(message)
            elif "method" in message:
                self._handle_notification(message)

    def _handle_notification(self, message: dict[str, Any]) -> None:
        self.session.handle_notification(message)
        if message.get("method") == "textDocument/publishDiagnostics":
            params = message.get("params", {})
            uri, diagnostics = params.get("uri", ""), params.get("diagnostics", [])
            with self.diagnostics_lock:
                if diagnostics:
                    self.diagnostics[uri] = diagnostics
                else:
                    self.diagnostics.pop(uri, None)
            if self.on_diagnostics_updated:
                self.on_diagnostics_updated()

    def initialize(self) -> bool:
        result = self.send_request("initialize", self.session.initialization_params())
        if not isinstance(result, dict):
            return False
        caps = result.get("capabilities", {})
        self.server_capabilities = caps if isinstance(caps, dict) else {}
        self.send_notification("initialized", {})
        if self.session.include_paths:
            self.send_notification(
                "workspace/didChangeConfiguration",
                {
                    "settings": {
                        "intelephense": {
                            "environment": {"includePaths": self.session.include_paths}
                        }
                    }
                },
            )
        return True

    def wait_for_indexing(self) -> None:
        if self.session.include_paths:
            try:
                self.session.wait_for_indexing(self.request_timeout)
            except (RuntimeError, TimeoutError):
                self.stop()
                raise

    def open_document(self, file_path: str) -> None:
        try:
            with open(file_path, encoding="utf-8", errors="replace") as stream:
                content = stream.read()
        except OSError:
            return
        uri = path_to_uri(file_path)
        self.send_notification(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": uri,
                    "languageId": "php",
                    "version": 1,
                    "text": content,
                }
            },
        )
        self._opened_uris.add(uri)

    def change_document(self, file_path: str) -> None:
        try:
            with open(file_path, encoding="utf-8", errors="replace") as stream:
                content = stream.read()
        except OSError:
            return
        self.send_notification(
            "textDocument/didChange",
            {
                "textDocument": {
                    "uri": path_to_uri(file_path),
                    "version": int(time.time()),
                },
                "contentChanges": [{"text": content}],
            },
        )

    def close_document(self, file_path: str) -> None:
        uri = path_to_uri(file_path)
        self.send_notification("textDocument/didClose", {"textDocument": {"uri": uri}})
        self._opened_uris.discard(uri)
        with self.diagnostics_lock:
            self.diagnostics.pop(uri, None)

    def ensure_document_open(self, file_path: str) -> None:
        uri = path_to_uri(file_path)
        (self.change_document if uri in self._opened_uris else self.open_document)(file_path)

    def notify_files_changed(self, changes: list[dict[str, Any]]) -> None:
        if changes:
            self.send_notification("workspace/didChangeWatchedFiles", {"changes": changes})

    def find_references(
        self,
        file_path: str,
        line: int,
        character: int,
        include_declaration: bool = True,
    ) -> Optional[list[dict[str, Any]]]:
        return self.send_request(
            "textDocument/references",
            {
                "textDocument": {"uri": path_to_uri(file_path)},
                "position": {"line": line, "character": character},
                "context": {"includeDeclaration": include_declaration},
            },
        )

    def go_to_definition(
        self, file_path: str, line: int, character: int
    ) -> Optional[list[dict[str, Any]]]:
        return self.send_request(
            "textDocument/definition",
            {
                "textDocument": {"uri": path_to_uri(file_path)},
                "position": {"line": line, "character": character},
            },
        )

    def get_hover(self, file_path: str, line: int, character: int) -> Optional[dict[str, Any]]:
        return self.send_request(
            "textDocument/hover",
            {
                "textDocument": {"uri": path_to_uri(file_path)},
                "position": {"line": line, "character": character},
            },
        )

    def get_document_symbols(self, file_path: str) -> Optional[list[dict[str, Any]]]:
        return self.send_request(
            "textDocument/documentSymbol",
            {"textDocument": {"uri": path_to_uri(file_path)}},
        )

    def search_symbols(self, query: str) -> Optional[list[dict[str, Any]]]:
        return self.send_request("workspace/symbol", {"query": query})
