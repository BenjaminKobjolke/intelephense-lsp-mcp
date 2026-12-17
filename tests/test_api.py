from pathlib import Path
from unittest.mock import patch

import pytest

from intelephense_watcher.api import get_diagnostics
from intelephense_watcher.utils import path_to_uri


class RecordingClient:
    def __init__(self, root: str, *_args, **_kwargs) -> None:
        self.root = root
        self.diagnostics_lock = __import__("threading").Lock()
        self.diagnostics: dict[str, list[dict]] = {}
        self.opened: list[str] = []
        self.stopped = False
        self.events: list[str] = []

    def start(self) -> bool:
        return True

    def initialize(self) -> bool:
        return True

    def wait_for_indexing(self) -> None:
        self.events.append("ready")

    def open_document(self, path: str) -> None:
        self.events.append("open")
        self.opened.append(path)

    def stop(self) -> None:
        self.stopped = True


def test_include_paths_and_diagnostics_are_limited_to_open_project_files(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    target = project / "main.php"
    target.write_text("<?php", encoding="utf-8")
    external = tmp_path / "dependency.php"
    external.write_text("<?php", encoding="utf-8")
    instances: list[RecordingClient] = []

    def create(*args, **kwargs):
        client = RecordingClient(*args, **kwargs)
        client.diagnostics = {
            path_to_uri(str(target)): [
                {"range": {"start": {}}, "severity": 1, "message": "inside"}
            ],
            path_to_uri(str(external)): [
                {"range": {"start": {}}, "severity": 1, "message": "outside"}
            ],
        }
        instances.append(client)
        return client

    with patch("intelephense_watcher.api.LspClient", side_effect=create):
        result = get_diagnostics(str(project), include_paths=[str(tmp_path)])

    assert [item.file_path for item in result] == ["main.php"]
    assert instances[0].opened == [str(target)]
    assert instances[0].events == ["ready", "open"]
    assert instances[0].stopped


@pytest.mark.parametrize(
    ("args", "kwargs", "expected_sleep"),
    [
        ((), {}, 3.0),
        ((), {"include_paths": None}, 3.0),
        ((), {"include_paths": []}, 3.0),
        (("error", True, None, 1.5), {}, 1.5),
    ],
    ids=["omitted", "none", "empty", "five-positional"],
)
def test_calls_without_include_paths_keep_default_behavior(
    tmp_path: Path, args: tuple, kwargs: dict, expected_sleep: float
) -> None:
    target = tmp_path / "main.php"
    target.write_text("<?php", encoding="utf-8")
    client = RecordingClient(str(tmp_path))
    client.diagnostics = {
        path_to_uri(str(target)): [
            {"range": {"start": {}}, "severity": 1, "message": "inside"}
        ]
    }

    with (
        patch("intelephense_watcher.api.LspClient", return_value=client) as create,
        patch("intelephense_watcher.api.time.sleep") as sleep,
    ):
        result = get_diagnostics(str(tmp_path), *args, **kwargs)

    assert create.call_args.kwargs["include_paths"].paths == ()
    assert client.events == ["open"]  # no wait for dependency indexing
    sleep.assert_called_once_with(expected_sleep)
    assert [(item.file_path, item.message) for item in result] == [
        ("main.php", "inside")
    ]
    assert client.stopped


@pytest.mark.parametrize("paths", [["relative"], [""], [7]])
def test_invalid_include_paths_fail_before_client_start(
    tmp_path: Path, paths: list
) -> None:
    with patch("intelephense_watcher.api.LspClient") as client:
        with pytest.raises((TypeError, ValueError)):
            get_diagnostics(str(tmp_path), include_paths=paths)
    client.assert_not_called()


def test_indexing_failure_stops_client_and_propagates(tmp_path: Path) -> None:
    (tmp_path / "main.php").write_text("<?php", encoding="utf-8")
    client = RecordingClient(str(tmp_path))

    def fail() -> None:
        raise TimeoutError("indexing timeout")

    client.wait_for_indexing = fail
    with patch("intelephense_watcher.api.LspClient", return_value=client):
        with pytest.raises(TimeoutError, match="indexing timeout"):
            get_diagnostics(str(tmp_path), include_paths=[str(tmp_path)])
    assert client.opened == []
    assert client.stopped
