"""Tests for LSP session initialization and request routing."""

from pathlib import Path

import pytest

from intelephense_watcher.lsp_session import LspSession


def test_unsupported_server_request_gets_method_not_found_and_preserves_id() -> None:
    sent = []
    session = LspSession("/workspace", sent.append)
    session.handle_server_request(
        {"id": "server-1", "method": "unsupported", "params": {}}
    )
    assert sent == [
        {
            "jsonrpc": "2.0",
            "id": "server-1",
            "error": {"code": -32601, "message": "Method not found: unsupported"},
        }
    ]


def test_include_settings_answer_configuration_sections_in_order(
    tmp_path: Path,
) -> None:
    dependency = tmp_path / "dependency"
    dependency.mkdir()
    sent = []
    session = LspSession("/workspace", sent.append, [str(dependency)])
    session.handle_server_request(
        {
            "id": 8,
            "method": "workspace/configuration",
            "params": {
                "items": [
                    {"section": "intelephense"},
                    {"section": "intelephense.environment"},
                    {"section": "intelephense.environment.includePaths"},
                    {"section": "other"},
                ]
            },
        }
    )
    assert sent[0]["result"] == [
        {"environment": {"includePaths": [str(dependency.resolve())]}},
        {"includePaths": [str(dependency.resolve())]},
        [str(dependency.resolve())],
        None,
    ]


def test_include_paths_validate_and_deduplicate_without_mutation(
    tmp_path: Path,
) -> None:
    dependency = tmp_path / "dependency"
    dependency.mkdir()
    original = [str(dependency), str(dependency)]
    session = LspSession("/workspace", lambda _: None, original)
    assert session.include_paths == [str(dependency.resolve())]
    assert original == [str(dependency), str(dependency)]
    with pytest.raises(ValueError, match="include_paths"):
        LspSession("/workspace", lambda _: None, ["relative"])


@pytest.mark.parametrize("include_paths", [None, []])
def test_initialization_does_not_clear_cache_without_include_paths(
    include_paths: list[str] | None,
) -> None:
    params = LspSession("/workspace", lambda _: None, include_paths).initialization_params()
    assert "initializationOptions" not in params


def test_initialization_clears_cache_for_include_paths(tmp_path: Path) -> None:
    dependency = tmp_path / "dependency"
    dependency.mkdir()
    params = LspSession(
        "/workspace", lambda _: None, [str(dependency)]
    ).initialization_params()
    assert params["initializationOptions"] == {"clearCache": True}


@pytest.mark.parametrize(
    "events",
    [
        [{"method": "indexingStarted"}, {"method": "indexingEnded"}],
        [
            {
                "method": "$/progress",
                "params": {"token": "idx", "value": {"kind": "begin"}},
            },
            {
                "method": "$/progress",
                "params": {"token": "idx", "value": {"kind": "end"}},
            },
        ],
    ],
)
def test_indexing_completion_is_retained_before_wait(
    events: list[dict], tmp_path: Path
) -> None:
    directory = tmp_path / "dep"
    directory.mkdir()
    session = LspSession("/workspace", lambda _: None, [str(directory)])
    for event in events:
        session.handle_notification(event)
    session.wait_for_indexing(0.01)


def test_unrelated_progress_end_does_not_count_as_indexing(tmp_path: Path) -> None:
    directory = tmp_path / "dep"
    directory.mkdir()
    session = LspSession("/workspace", lambda _: None, [str(directory)])
    session.handle_notification(
        {"method": "$/progress", "params": {"token": "other", "value": {"kind": "end"}}}
    )
    with pytest.raises(TimeoutError):
        session.wait_for_indexing(0.001)


def test_overlapping_progress_cycles_wait_for_every_started_token(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "dep"
    directory.mkdir()
    session = LspSession("/workspace", lambda _: None, [str(directory)])
    for token, kind in [("one", "begin"), ("two", "begin"), ("one", "end")]:
        session.handle_notification(
            {
                "method": "$/progress",
                "params": {"token": token, "value": {"kind": kind}},
            }
        )
    with pytest.raises(TimeoutError):
        session.wait_for_indexing(0.001)
    session.handle_notification(
        {"method": "$/progress", "params": {"token": "two", "value": {"kind": "end"}}}
    )
    session.wait_for_indexing(0.01)


def test_overlapping_legacy_cycles_wait_for_every_end(tmp_path: Path) -> None:
    directory = tmp_path / "dep"
    directory.mkdir()
    session = LspSession("/workspace", lambda _: None, [str(directory)])
    session.handle_notification({"method": "indexingStarted"})
    session.handle_notification({"method": "indexingStarted"})
    session.handle_notification({"method": "indexingEnded"})
    with pytest.raises(TimeoutError):
        session.wait_for_indexing(0.001)
    session.handle_notification({"method": "indexingEnded"})
    session.wait_for_indexing(0.01)


def test_shutdown_error_wakes_indexing_waiter(tmp_path: Path) -> None:
    directory = tmp_path / "dep"
    directory.mkdir()
    session = LspSession("/workspace", lambda _: None, [str(directory)])
    session.set_indexing_error("server exited")
    with pytest.raises(RuntimeError, match="server exited"):
        session.wait_for_indexing(0.01)
