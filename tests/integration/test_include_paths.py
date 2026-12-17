"""Real Intelephense coverage for dependency include paths."""

from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from intelephense_watcher.api import get_diagnostics
from intelephense_watcher.lsp_client import LspClient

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
    content: Path, source: Path, vendor: Path, include_paths: list[str] | None
) -> tuple[list, list[str]]:
    opened: list[str] = []
    original = LspClient.open_document

    def record(client: LspClient, file_path: str) -> None:
        opened.append(str(Path(file_path).resolve()))
        original(client, file_path)

    with patch.object(LspClient, "open_document", record):
        diagnostics = get_diagnostics(
            str(content), min_severity="hint", timeout=6.0, include_paths=include_paths
        )
    return diagnostics, opened


def _messages(diagnostics: list) -> str:
    return "\n".join(d.message for d in diagnostics)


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
