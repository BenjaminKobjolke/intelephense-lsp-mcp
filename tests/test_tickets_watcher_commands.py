import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"


def test_tests_command_does_not_wait_and_propagates_pytest_status() -> None:
    script = (TOOLS_DIR / "tests.bat").read_text(encoding="utf-8").lower()

    assert not re.search(r"(^|\s)pause(\s|$)", script, re.MULTILINE)
    assert re.search(r"set\s+\"(?:test_)?exit_code=%errorlevel%\"", script)
    assert re.search(r"exit\s+/b\s+%(?:test_)?exit_code%", script)


def test_graphify_command_checks_each_command_and_exits_explicitly() -> None:
    script = (TOOLS_DIR / "graphify_update.bat").read_text(encoding="utf-8").lower()

    assert not re.search(r"(^|\s)pause(\s|$)", script, re.MULTILINE)
    assert script.count("if errorlevel 1") >= 3
    assert re.search(r"endlocal\s*&\s*exit\s+/b\s+0", script)
    assert re.search(r"endlocal\s*&\s*exit\s+/b\s+%exit_code%", script)


@pytest.mark.skipif(sys.platform != "win32", reason="batch files need cmd.exe")
@pytest.mark.parametrize("directed", [True, False])
def test_graphify_command_checks_directed_without_saved_interpreter(
    tmp_path: Path, directed: bool
) -> None:
    system32 = Path(os.environ["SYSTEMROOT"]) / "System32"
    bin_dir = tmp_path / "bin"
    for folder in ("bin", "tools", "graphify-out"):
        (tmp_path / folder).mkdir()
    # attrib only prints and exits 0 for these arguments, so it stands in for graphify.
    shutil.copy(system32 / "attrib.exe", bin_dir / "graphify.exe")
    shutil.copy(TOOLS_DIR / "graphify_update.bat", tmp_path / "tools")
    (tmp_path / "graphify-out" / "graph.json").write_text(
        json.dumps({"directed": directed, "nodes": []}), encoding="utf-8"
    )
    path = os.pathsep.join([str(bin_dir), str(Path(sys.executable).parent), str(system32)])

    result = subprocess.run(
        [str(system32 / "cmd.exe"), "/c", str(tmp_path / "tools" / "graphify_update.bat")],
        env={**os.environ, "PATH": path},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert f"directed: {directed}" in result.stdout
    assert (result.returncode == 0) is directed
