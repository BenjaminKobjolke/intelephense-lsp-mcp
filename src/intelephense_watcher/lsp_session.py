"""Initialization and inbound message routing for one LSP session."""

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from intelephense_watcher.config.constants import (
    JSONRPC_METHOD_NOT_FOUND,
    JSONRPC_PROTOCOL_VERSION,
)
from intelephense_watcher.utils.uri import path_to_uri


@dataclass(frozen=True)
class IncludePathSettings:
    """Validated, normalized Intelephense dependency directories."""

    paths: tuple[str, ...]

    @classmethod
    def from_paths(cls, paths: list[str] | None) -> "IncludePathSettings":
        if paths is None:
            return cls(())
        if not isinstance(paths, list):
            raise TypeError("include_paths must be a list of absolute directory paths")
        normalized: list[str] = []
        for entry in paths:
            if not isinstance(entry, str) or not entry:
                raise TypeError(f"include_paths entry {entry!r} must be a non-empty string")
            path = Path(entry)
            if not path.is_absolute():
                raise ValueError(f"include_paths entry {entry!r} must be absolute")
            if not path.is_dir():
                raise ValueError(f"include_paths entry {entry!r} must be an existing directory")
            resolved = str(path.resolve())
            if resolved not in normalized:
                normalized.append(resolved)
        return cls(tuple(normalized))


class LspSession:
    """Build initialization parameters and route server initiated messages."""

    def __init__(
        self,
        workspace_path: str,
        send: Callable[[dict[str, Any]], None],
        include_paths: IncludePathSettings | list[str] | None = None,
    ) -> None:
        self.workspace_path = workspace_path
        self._send = send
        self.settings = (
            include_paths
            if isinstance(include_paths, IncludePathSettings)
            else IncludePathSettings.from_paths(include_paths)
        )
        self.include_paths = list(self.settings.paths)
        self.indexing_condition = threading.Condition()
        self.active_tokens: set[str] = set()
        self.legacy_active_count = 0
        self.completed_cycles = 0
        self.indexing_error: str | None = None

    def initialization_params(self) -> dict[str, Any]:
        workspace_uri = path_to_uri(self.workspace_path)
        return {
            "processId": os.getpid(),
            "rootUri": workspace_uri,
            "rootPath": self.workspace_path,
            **(
                {"initializationOptions": {"clearCache": True}}
                if self.include_paths
                else {}
            ),
            "capabilities": {
                "textDocument": {
                    "publishDiagnostics": {"relatedInformation": True},
                    "synchronization": {
                        "didSave": True,
                        "willSave": False,
                        "willSaveWaitUntil": False,
                    },
                },
                "workspace": {
                    "workspaceFolders": True,
                    "didChangeWatchedFiles": {"dynamicRegistration": False},
                    **({"configuration": True} if self.include_paths else {}),
                },
                **({"window": {"workDoneProgress": True}} if self.include_paths else {}),
            },
            "workspaceFolders": [
                {"uri": workspace_uri, "name": os.path.basename(self.workspace_path)}
            ],
        }

    def handle_server_request(self, message: dict[str, Any]) -> None:
        if "method" not in message or "id" not in message:
            return
        if message["method"] == "window/workDoneProgress/create":
            result: Any = None
        elif message["method"] == "workspace/configuration":
            result = [
                self.configuration_for(item.get("section"))
                for item in message.get("params", {}).get("items", [])
            ]
        else:
            self._send(
                {
                    "jsonrpc": JSONRPC_PROTOCOL_VERSION,
                    "id": message["id"],
                    "error": {
                        "code": JSONRPC_METHOD_NOT_FOUND,
                        "message": f"Method not found: {message['method']}",
                    },
                }
            )
            return
        self._send({"jsonrpc": JSONRPC_PROTOCOL_VERSION, "id": message["id"], "result": result})

    def configuration_for(self, section: str | None) -> Any:
        paths = list(self.include_paths)
        settings = {"environment": {"includePaths": paths}}
        sections = {
            "intelephense": settings,
            "intelephense.environment": settings["environment"],
            "intelephense.environment.includePaths": paths,
        }
        if section is None:
            return None
        return sections.get(section)

    def handle_notification(self, message: dict[str, Any]) -> None:
        method, params = message.get("method"), message.get("params", {})
        with self.indexing_condition:
            if method == "indexingStarted":
                self.legacy_active_count += 1
            elif method == "indexingEnded" and self.legacy_active_count:
                self.legacy_active_count -= 1
                if self.legacy_active_count == 0:
                    self.completed_cycles += 1
                    self.indexing_condition.notify_all()
            elif method == "$/progress":
                token = params.get("token")
                value = params.get("value", {})
                if value.get("kind") == "begin":
                    if isinstance(token, str):
                        self.active_tokens.add(token)
                elif (
                    value.get("kind") == "end"
                    and isinstance(token, str)
                    and token in self.active_tokens
                ):
                    self.active_tokens.remove(token)
                    if not self.active_tokens:
                        self.completed_cycles += 1
                        self.indexing_condition.notify_all()

    def set_indexing_error(self, message: str) -> None:
        """Fail readiness and wake callers waiting for dependency indexing."""
        with self.indexing_condition:
            self.indexing_error = self.indexing_error or message
            self.indexing_condition.notify_all()

    def wait_for_indexing(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        with self.indexing_condition:
            while (
                self.completed_cycles == 0 or self.active_tokens or self.legacy_active_count
            ) and not self.indexing_error:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        "Timed out waiting for Intelephense dependency indexing to finish"
                    )
                self.indexing_condition.wait(remaining)
            if self.indexing_error:
                raise RuntimeError(self.indexing_error)
