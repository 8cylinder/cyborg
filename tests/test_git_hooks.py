"""Tests for the gitleaks pre-commit hook."""

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / ".githooks" / "pre-commit"


def _make_bin_dir(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("head", "cat"):
        target = shutil.which(name)
        assert target is not None
        os.symlink(target, bin_dir / name)
    return bin_dir


def _write_gitleaks_stub(
    bin_dir: Path,
    *,
    version: str = "8.30.1",
    exit_code: int = 0,
) -> tuple[Path, Path]:
    args_file = bin_dir.parent / "gitleaks-args.txt"
    stub = bin_dir / "gitleaks"
    stub.write_text(
        "#!/bin/bash\n"
        'if [ "${1:-}" = "version" ]; then\n'
        f"    echo {version!r}\n"
        "    exit 0\n"
        "fi\n"
        'printf "%s\\n" "$@" > "$STUB_ARGS_FILE"\n'
        f"exit {exit_code}\n"
    )
    stub.chmod(0o755)
    return stub, args_file


def _run_hook(
    bin_dir: Path, args_file: Path
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PATH"] = str(bin_dir)
    env["STUB_ARGS_FILE"] = str(args_file)
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run(
        [bash, str(HOOK)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_hook_parses() -> None:
    result = subprocess.run(
        ["bash", "-n", str(HOOK)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_hook_missing_gitleaks(tmp_path: Path) -> None:
    bin_dir = _make_bin_dir(tmp_path)
    result = _run_hook(bin_dir, tmp_path / "args.txt")
    assert result.returncode == 1
    assert "gitleaks" in result.stderr
    assert "github.com/gitleaks/gitleaks" in result.stderr


def test_hook_old_gitleaks(tmp_path: Path) -> None:
    bin_dir = _make_bin_dir(tmp_path)
    _stub, args_file = _write_gitleaks_stub(bin_dir, version="8.16.0")
    result = _run_hook(bin_dir, args_file)
    assert result.returncode == 1
    assert "8.19" in result.stderr
    assert not args_file.exists()


def test_hook_new_gitleaks_runs_staged_scan(tmp_path: Path) -> None:
    bin_dir = _make_bin_dir(tmp_path)
    _stub, args_file = _write_gitleaks_stub(bin_dir, version="8.30.1")
    result = _run_hook(bin_dir, args_file)
    assert result.returncode == 0, result.stderr
    assert args_file.read_text().splitlines() == [
        "git",
        "--staged",
        "--redact",
        "--no-banner",
        "--verbose",
    ]


def test_hook_propagates_gitleaks_failure(tmp_path: Path) -> None:
    bin_dir = _make_bin_dir(tmp_path)
    _stub, args_file = _write_gitleaks_stub(
        bin_dir, version="8.30.1", exit_code=1
    )
    result = _run_hook(bin_dir, args_file)
    assert result.returncode == 1
