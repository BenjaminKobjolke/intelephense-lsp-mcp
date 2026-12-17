"""Real Intelephense coverage for dependency include paths."""

from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from intelephense_watcher.api import get_diagnostics
from intelephense_watcher.lsp_client import LspClient
from intelephense_watcher.lsp_session import LspSession

UNDEFINED_INHERITED_MEMBERS = (
    "Undefined method 'inherited'",
    "Undefined property '$value'",
)


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    suffix = uuid4().hex
    content = tmp_path / "content"
    source = tmp_path / "src"
    vendor = tmp_path / "vendor"
    content.mkdir()
    source.mkdir()
    vendor.mkdir()
    base_ns = f"IncludeFixture{suffix}"
    (source / "Base.php").write_text(
        f"<?php namespace {base_ns}; class Base {{ public string $value = 'ok'; "
        "public function inherited(): string { return $this->value; } }",
        encoding="utf-8",
    )
    (vendor / "Helper.php").write_text(
        f"<?php namespace {base_ns}\\Vendor; class Helper {{ public function run(): void {{}} }}",
        encoding="utf-8",
    )
    (vendor / "Broken.php").write_text(
        f"<?php namespace {base_ns}\\Vendor; class Broken {{ public {base_ns}\\Missing $bad; }}",
        encoding="utf-8",
    )
    (content / "Use.php").write_text(
        f"<?php namespace {base_ns}\\Content; class UseBase extends \\{base_ns}\\Base "
        f"{{ public function check(): void {{ $this->inherited(); $this->value; "
        f"(new \\{base_ns}\\Vendor\\Helper())->run(); new \\{base_ns}\\Unknown(); }} }}",
        encoding="utf-8",
    )
    return content, source, vendor, content / "Use.php"


@pytest.fixture
def require_intelephense() -> None:
    import shutil

    if shutil.which("intelephense") is None:
        pytest.skip(
            "real-server integration requires the Intelephense executable on PATH"
        )


def _run(
    content: Path,
    source: Path,
    vendor: Path,
    include_paths: list[str] | None,
    storage_path: Path | None = None,
    indexing_events: list[str] | None = None,
) -> tuple[list, list[str]]:
    opened: list[str] = []
    original = LspClient.open_document

    def record(client: LspClient, file_path: str) -> None:
        opened.append(str(Path(file_path).resolve()))
        original(client, file_path)

    original_params = LspSession.initialization_params

    def initialization_params(session: LspSession) -> dict:
        params = original_params(session)
        if storage_path is not None:
            params["initializationOptions"] = {
                **params.get("initializationOptions", {}),
                "storagePath": str(storage_path),
            }
        return params

    original_notification = LspSession.handle_notification

    def handle_notification(session: LspSession, message: dict) -> None:
        method = message.get("method")
        params = message.get("params", {})
        value = params.get("value", {}) if isinstance(params, dict) else {}
        if indexing_events is not None and (
            method in {"indexingStarted", "indexingEnded"}
            or (method == "$/progress" and value.get("kind") in {"begin", "end"})
        ):
            indexing_events.append(f"{method}:{value.get('kind', '')}")
        original_notification(session, message)

    with (
        patch.object(LspClient, "open_document", record),
        patch.object(LspSession, "initialization_params", initialization_params),
        patch.object(LspSession, "handle_notification", handle_notification),
    ):
        diagnostics = get_diagnostics(
            str(content), min_severity="hint", timeout=6.0, include_paths=include_paths
        )
    return diagnostics, opened


def _messages(diagnostics: list) -> str:
    return "\n".join(d.message for d in diagnostics)


def _normalized(diagnostics: list) -> list[tuple[str, int, int, str, str]]:
    return sorted(
        (d.file_path, d.line, d.column, d.severity, d.message) for d in diagnostics
    )


@pytest.mark.integration
def test_real_server_repeated_calls_rebuild_cached_workspace(
    project: tuple[Path, Path, Path, Path],
    require_intelephense: None,
    tmp_path: Path,
) -> None:
    content, source, vendor, _ = project
    storage = tmp_path / "intelephense-storage"
    includes = [str(source), str(vendor)]
    first_events: list[str] = []
    second_events: list[str] = []

    first, first_opened = _run(
        content, source, vendor, includes, storage, first_events
    )
    assert any(path.is_file() for path in storage.rglob("*"))
    second, second_opened = _run(
        content, source, vendor, includes, storage, second_events
    )

    assert first_events and second_events
    assert _normalized(second) == _normalized(first)
    assert first_opened == second_opened == [str((content / "Use.php").resolve())]
    messages = _messages(second)
    assert "Unknown" in messages or "unknown" in messages
    for undefined_member in UNDEFINED_INHERITED_MEMBERS:
        assert undefined_member not in messages
    assert all(
        (content / diagnostic.file_path).resolve().is_relative_to(content.resolve())
        for diagnostic in second
    )


@pytest.mark.integration
def test_real_server_rebuild_drops_stale_dependency_symbols(
    project: tuple[Path, Path, Path, Path],
    require_intelephense: None,
    tmp_path: Path,
) -> None:
    content, source, vendor, opened_file = project
    storage = tmp_path / "intelephense-storage"
    includes = [str(source), str(vendor)]
    _run(content, source, vendor, includes, storage)

    base = source / "Base.php"
    original = base.read_text(encoding="utf-8")
    base.write_text(
        original.replace("inherited()", "newlyAdded()"), encoding="utf-8"
    )
    use_file = content / "Use.php"
    use_file.write_text(
        use_file.read_text(encoding="utf-8").replace(
            "$this->inherited();", "$this->newlyAdded(); $this->inherited();"
        ),
        encoding="utf-8",
    )

    diagnostics, opened = _run(content, source, vendor, includes, storage)
    messages = _messages(diagnostics)
    assert "Undefined method 'inherited'" in messages
    assert "Unknown" in messages or "unknown" in messages
    assert opened == [str(opened_file.resolve())]
    assert all(
        (content / diagnostic.file_path).resolve().is_relative_to(content.resolve())
        for diagnostic in diagnostics
    )


@pytest.mark.integration
def test_real_server_resolves_included_symbols_and_limits_diagnostics(
    project: tuple[Path, Path, Path, Path], require_intelephense: None
) -> None:
    content, source, vendor, opened_file = project
    diagnostics, opened = _run(content, source, vendor, [str(source), str(vendor)])
    messages = _messages(diagnostics)
    assert "Unknown" in messages or "unknown" in messages
    assert "Base" not in messages
    assert "Helper" not in messages
    for undefined_member in UNDEFINED_INHERITED_MEMBERS:
        assert undefined_member not in messages
    assert all(
        (content / diagnostic.file_path).resolve().is_relative_to(content.resolve())
        for diagnostic in diagnostics
    )
    assert opened == [str(opened_file.resolve())]


@pytest.mark.integration
@pytest.mark.parametrize("includes", [None, []])
def test_real_server_without_includes_does_not_resolve_external_base(
    project: tuple[Path, Path, Path, Path],
    require_intelephense: None,
    includes: list[str] | None,
) -> None:
    content, source, vendor, _ = project
    diagnostics, opened = _run(content, source, vendor, includes)
    messages = _messages(diagnostics)
    assert "Base" in messages or "intelephense" in messages
    # Proves the server words these findings as the positive case expects them to be absent.
    for undefined_member in UNDEFINED_INHERITED_MEMBERS:
        assert undefined_member in messages
    assert all(
        (content / diagnostic.file_path).resolve().is_relative_to(content.resolve())
        for diagnostic in diagnostics
    )
    assert all(Path(path).is_relative_to(content) for path in opened)
