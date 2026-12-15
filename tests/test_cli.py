"""CLI-level tests using Click's CliRunner."""

import re
import tomllib
from pathlib import Path

import click
import pytest
from click.testing import CliRunner, Result

from cyborg import cli
from cyborg.cyborg import CyborgError
from cyborg.cli import config_callback, main

ANSI_ESCAPE = re.compile(r"\x1b\[")


def _invoke(args: list[str]) -> Result:
    return CliRunner().invoke(main, args)


@pytest.mark.parametrize(
    ("args", "header"),
    [
        (["-h"], "Usage: cyborg"),
        (["--help"], "Usage: cyborg"),
        (["run", "-h"], "Usage: cyborg run"),
        (["run", "--help"], "Usage: cyborg run"),
        (["prune", "-h"], "Usage: cyborg prune"),
        (["prune", "--help"], "Usage: cyborg prune"),
        (["status", "-h"], "Usage: cyborg status"),
        (["status", "--help"], "Usage: cyborg status"),
        (["extras", "-h"], "Usage: cyborg extras"),
        (["extras", "--help"], "Usage: cyborg extras"),
        (["config", "-h"], "Usage: cyborg config"),
        (["config", "--help"], "Usage: cyborg config"),
        (["config", "copy", "-h"], "Usage: cyborg config copy"),
        (["config", "copy", "--help"], "Usage: cyborg config copy"),
    ],
)
def test_help_options(args: list[str], header: str) -> None:
    result = _invoke(args)
    assert result.exit_code == 0
    assert header in result.stdout
    assert not ANSI_ESCAPE.search(result.stdout)


def test_root_no_args_shows_help() -> None:
    result = _invoke([])
    assert result.exit_code == 2
    assert "Usage: cyborg" in result.output


def test_version_matches_pyproject() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with pyproject.open("rb") as handle:
        version = tomllib.load(handle)["project"]["version"]
    result = _invoke(["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == f"cyborg, version {version}"
    assert not ANSI_ESCAPE.search(result.stdout)


def test_config_prints_only_absolute_path(isolated_home: Path) -> None:
    xdg_config = Path(isolated_home.parent / "xdg_config" / "cyborg")
    xdg_config.mkdir(parents=True)
    config_file = xdg_config / "config.ini"
    config_file.write_text("[nas]\n")
    result = _invoke(["--config"])
    assert result.exit_code == 0
    assert result.stdout == f"{config_file.resolve()}\n"
    assert result.stderr == ""
    assert not ANSI_ESCAPE.search(result.stdout)


def test_config_does_not_create_files(isolated_home: Path) -> None:
    xdg_config = isolated_home.parent / "xdg_config"
    assert not xdg_config.exists()
    result = _invoke(["--config"])
    assert result.exit_code == 0
    assert Path(result.stdout.strip()).is_absolute()
    assert not xdg_config.exists()


def test_config_callback_resilient_and_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    param = click.Option(["--x"])
    ctx = click.Context(main, resilient_parsing=True)
    config_callback(ctx, param, False)
    config_callback(ctx, param, True)
    ctx.resilient_parsing = False
    monkeypatch.setattr(cli, "config_path", lambda: Path("/tmp/example"))
    with pytest.raises(click.exceptions.Exit):
        config_callback(ctx, param, True)


class _FakeBorg:
    calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        _FakeBorg.calls.append(("init", (), kwargs))

    def run(self) -> None:
        _FakeBorg.calls.append(("run", (), {}))

    def prune(self) -> None:
        _FakeBorg.calls.append(("prune", (), {}))

    def status(self) -> None:
        _FakeBorg.calls.append(("status", (), {}))

    def extras(self) -> None:
        _FakeBorg.calls.append(("extras", (), {}))


@pytest.mark.parametrize(
    ("args", "method", "dry_run"),
    [
        (["run", "nas"], "run", False),
        (["run", "nas", "--dry-run"], "run", True),
        (["prune", "nas"], "prune", False),
        (["prune", "nas", "-d"], "prune", True),
        (["status", "nas"], "status", None),
        (["extras", "nas"], "extras", None),
    ],
)
def test_commands_call_borg(
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    method: str,
    dry_run: bool | None,
) -> None:
    _FakeBorg.calls = []
    monkeypatch.setattr(cli, "Borg", _FakeBorg)
    result = _invoke(args)
    assert result.exit_code == 0
    assert _FakeBorg.calls[-1][0] == method
    kwargs = _FakeBorg.calls[0][2]
    assert kwargs["backup_name"] == "nas"
    if dry_run is not None:
        assert kwargs["dry_run"] is dry_run
    else:
        assert "dry_run" not in kwargs


def test_command_turns_cyborg_error_into_exit_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingBorg(_FakeBorg):
        def run(self) -> None:
            raise CyborgError("boom")

    monkeypatch.setattr(cli, "Borg", FailingBorg)
    result = _invoke(["run", "nas"])
    assert result.exit_code == 1


def test_config_command_and_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []
    monkeypatch.setattr(cli, "show_config_info", lambda: called.append("show"))
    monkeypatch.setattr(
        cli, "copy_default_config", lambda: called.append("copy")
    )
    assert _invoke(["config"]).exit_code == 0
    assert _invoke(["config", "copy"]).exit_code == 0
    assert called == ["show", "copy"]
