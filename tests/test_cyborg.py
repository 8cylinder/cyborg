"""Tests for backup automation logic in cyborg.py."""

import datetime
import os
import subprocess
from pathlib import Path

import click
import pytest
from platformdirs import user_config_dir

from cyborg import cyborg as mod
from cyborg.cyborg import (
    Borg,
    CyborgError,
    _config_dirs,
    _resolve_config_dir,
    columnize,
    config_path,
    copy_default_config,
    error,
    get_config_dir,
    log,
    log_cmd,
    log_error,
    run_prog,
    show_config_info,
    validate_config,
    warn,
)


def _completed(
    cmd: list[str],
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)


def _make_borg(
    *,
    settings_dir: str = "/tmp/cyborg-test",
    destination: str = "repo",
    passphrase: str = "",
    dry_run: str = "",
) -> Borg:
    borg = Borg.__new__(Borg)
    borg.backup_name = "nas"
    borg.settings_dir = settings_dir
    borg.settings_file = os.path.join(settings_dir, "config.ini")
    borg.installed_apps = os.path.join(settings_dir, "installed-apps.txt")
    borg.timestamp_file = os.path.join(settings_dir, "LAST-RUN")
    borg.dry_run = dry_run
    borg.destination = destination
    borg.passphrase = passphrase
    borg.exclude_list = os.path.join(settings_dir, "exclude")
    borg.source = ["/src"]
    borg.now = datetime.datetime(2026, 12, 15, 10, 30, 0)
    return borg


def _write_config(
    isolated_home: Path, body: str, *, create_exclude: bool = True
) -> Path:
    config_dir = isolated_home.parent / "xdg_config" / "cyborg"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.ini").write_text(body)
    if create_exclude:
        (config_dir / "exclude").write_text("*.tmp\n")
    return config_dir


def test_logging_helpers(capsys: pytest.CaptureFixture[str]) -> None:
    log("hello")
    log_error("bad")
    warn("careful")
    log_cmd(["echo", "hi"])
    log_cmd("single")
    captured = capsys.readouterr()
    assert "hello" in captured.out
    assert "bad" in captured.out
    assert "careful" in captured.out
    assert "echo hi" in captured.out
    assert "single" in captured.out


def test_error_writes_alert_and_raises(
    isolated_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(CyborgError):
        error("first line\nlast message")
    alerts = list(isolated_home.glob("CYBORG-ERROR--*"))
    assert len(alerts) == 1
    assert alerts[0].read_text() == "last message"
    assert "last message" in capsys.readouterr().out


def test_run_prog_runs_shell_and_strips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def fake_run(
        cmd: str, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return _completed([cmd], 0, " out \n", " err \n")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    result = run_prog(["echo", "hi", ""])
    assert seen == ["echo hi"]
    assert result.stdout == "out"
    assert result.stderr == "err"


def test_columnize_empty_and_narrow_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert columnize("") is False
    assert "a" in str(columnize("a\nbb\nccc"))
    monkeypatch.setattr(
        mod.shutil, "get_terminal_size", lambda fallback=(80, 24): (5, 24)
    )
    assert "longword" in str(columnize("longword\nx"))


def test_config_resolution_branches(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_dir = isolated_home.parent / "xdg_config" / "cyborg"
    config_dir.mkdir(parents=True)
    assert _resolve_config_dir() == str(config_dir)
    assert get_config_dir() == str(config_dir)
    assert "Using configuration directory" in capsys.readouterr().out
    assert config_path() == (config_dir / "config.ini").resolve()
    assert len(_config_dirs()) == 3

    config_dir.rmdir()
    legacy = isolated_home / ".cyborg"
    legacy.mkdir()
    assert _resolve_config_dir() == str(legacy)
    legacy.rmdir()

    project = Path(mod.__file__).resolve().parent / "default_config"
    assert _resolve_config_dir() == str(project)

    original_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: False)
    assert _resolve_config_dir() == user_config_dir("cyborg")
    monkeypatch.setattr(Path, "exists", original_exists)


def test_validate_config_variants(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    validate_config(str(tmp_path))
    assert "not found" in capsys.readouterr().out

    parse_dir = tmp_path / "parse"
    parse_dir.mkdir()
    (parse_dir / "config.ini").write_text("[broken\n")
    validate_config(str(parse_dir))
    assert "Parse error" in capsys.readouterr().out

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    (empty_dir / "config.ini").write_text("")
    validate_config(str(empty_dir))
    assert "No profiles" in capsys.readouterr().out

    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    existing_dir = tmp_path / "existing_dir"
    existing_dir.mkdir()
    existing_file = tmp_path / "existing_file"
    existing_file.write_text("x")
    (valid_dir / "exclude").write_text("x")
    (valid_dir / "config.ini").write_text(
        f"[good]\n"
        f"destination: {existing_dir}\n"
        f"source: {existing_file}, /definitely/missing/source\n"
        "exclude: exclude\n"
        "[remote]\n"
        "destination: ssh://host/repo\n"
        "source: /definitely/missing/source\n"
        "exclude: /definitely/missing/exclude\n"
        "[missing]\n"
        "destination:\n"
        "source:\n"
        "exclude:\n"
        "[notfound]\n"
        "destination: /definitely/missing/dest\n"
        "source: /definitely/missing/source\n"
        "exclude: /definitely/missing/exclude\n"
    )
    validate_config(str(valid_dir))
    output = capsys.readouterr().out
    assert "exists" in output
    assert "remote" in output
    assert "not found" in output
    assert "missing" in output


def test_show_config_info_active_and_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_dir = tmp_path / "active"
    config_dir.mkdir()
    (config_dir / "config.ini").write_text("")
    seen: list[str] = []
    monkeypatch.setattr(
        mod, "_config_dirs", lambda: [("Active", str(config_dir))]
    )
    monkeypatch.setattr(mod, "validate_config", lambda path: seen.append(path))
    show_config_info()
    assert seen == [str(config_dir)]
    assert "Active config:" in capsys.readouterr().out

    monkeypatch.setattr(
        mod,
        "_config_dirs",
        lambda: [("Missing", str(tmp_path / "nope"))],
    )
    show_config_info()
    assert "No config directory found" in capsys.readouterr().out


def test_copy_default_config_success_and_existing(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    copy_default_config()
    dest = Path(user_config_dir("cyborg"))
    assert (dest / "config.ini").exists()
    assert "Default config installed" in capsys.readouterr().out

    copy_default_config()
    assert "already exists" in capsys.readouterr().out

    monkeypatch.setenv(
        "XDG_CONFIG_HOME", str(isolated_home.parent / "other_config")
    )
    legacy = isolated_home / ".cyborg"
    legacy.mkdir()
    copy_default_config()
    output = capsys.readouterr().out
    assert "already exists" in output
    assert str(legacy) in output


def test_borg_init_success_and_passphrase(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = _write_config(
        isolated_home,
        "[nas]\n"
        "destination: ~/repo\n"
        "source: /etc, /var\n"
        "exclude: exclude\n"
        "passphrase: secret\n",
    )

    def fake_run_prog(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return _completed(cmd, 1)

    monkeypatch.setattr(mod, "run_prog", fake_run_prog)
    borg = Borg(dry_run=True, backup_name="nas")
    assert borg.settings_dir == str(config_dir)
    assert borg.dry_run == "--dry-run"
    assert borg.destination == os.path.expanduser("~/repo")
    assert borg.passphrase == "BORG_PASSPHRASE=secret"
    assert borg.exclude_list == str(config_dir / "exclude")
    assert borg.source == ["/etc", "/var"]

    borg = Borg(dry_run=False, backup_name="nas")
    assert borg.dry_run == ""


def test_borg_init_errors(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(isolated_home, "[nas]\nexclude: exclude\n")

    def idle(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return _completed(cmd, 1)

    monkeypatch.setattr(mod, "run_prog", idle)
    with pytest.raises(CyborgError):
        Borg(backup_name="nas")

    def running(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return _completed(cmd, 0)

    monkeypatch.setattr(mod, "run_prog", running)
    with pytest.raises(CyborgError):
        Borg(backup_name="nas")

    monkeypatch.setattr(mod, "run_prog", idle)
    with pytest.raises(CyborgError):
        Borg(backup_name="unknown")

    _write_config(isolated_home, "[broken\n")
    with pytest.raises(CyborgError):
        Borg(backup_name="nas")

    for body in [
        "[nas]\nsource: /src\nexclude: exclude\n",
        "[nas]\ndestination: repo\nsource: /src\n",
        "[nas]\ndestination: repo\nexclude: exclude\n",
    ]:
        _write_config(isolated_home, body)
        with pytest.raises(CyborgError):
            Borg(backup_name="nas")


def test_check_file_and_exclude_variants(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    borg = _make_borg()
    borg.check_file("ssh://host/repo")
    good = tmp_path / "exclude"
    good.write_text("x")
    borg.check_file(str(good))
    with pytest.raises(CyborgError):
        borg.check_file(str(tmp_path / "missing"))

    _write_config(
        isolated_home,
        f"[nas]\ndestination: repo\nsource: /src\nexclude: {good}\n",
    )
    monkeypatch.setattr(mod, "run_prog", lambda cmd: _completed(cmd, 1))
    borg = Borg(backup_name="nas")
    assert borg.exclude_list == str(good)

    _write_config(
        isolated_home,
        "[nas]\ndestination: repo\nsource: /src\nexclude: missing\n",
    )
    with pytest.raises(CyborgError):
        Borg(backup_name="nas")


def test_borg_status_with_and_without_archives(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    borg = _make_borg(destination="repo")
    monkeypatch.setattr(
        mod,
        "run_prog",
        lambda cmd: _completed(cmd, 0, "archive1\narchive2"),
    )
    borg.status()
    output = capsys.readouterr().out
    assert "archive1" in output
    assert "borg list repo::archive2" in output

    monkeypatch.setattr(mod, "run_prog", lambda cmd: _completed(cmd, 0, ""))
    borg.status()
    assert "NO BACKUPS FOUND" in capsys.readouterr().out


def test_save_last_run(tmp_path: Path) -> None:
    borg = _make_borg(settings_dir=str(tmp_path))
    borg.save_last_run()
    assert (
        borg.timestamp_file
        and Path(borg.timestamp_file).read_text() == "2026-12-15T10:30:00\n"
    )


def test_borg_run_success_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    borg = _make_borg(settings_dir=str(tmp_path))
    calls: list[list[str]] = []

    def fake_run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[0] == "/home/sm/bin/backup-apps-list":
            return _completed(cmd, 0, "apps\n")
        if "create" in cmd:
            return _completed(cmd, 1, "", "warning only")
        return _completed(cmd, 0)

    monkeypatch.setattr(mod, "run_prog", fake_run)
    borg.run()
    assert (tmp_path / "installed-apps.txt").read_text() == "apps\n"
    assert (tmp_path / "LAST-RUN").exists()
    assert "Borg backup successful" in capsys.readouterr().out

    borg2 = _make_borg(settings_dir=str(tmp_path))
    calls.clear()

    def fake_run_generator_missing(
        cmd: list[str],
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[0] == "/home/sm/bin/backup-apps-list":
            return _completed(cmd, 1)
        if "create" in cmd:
            return _completed(cmd, 0)
        if "prune" in cmd:
            return _completed(cmd, 1, "", "prune warning")
        return _completed(cmd, 0)

    monkeypatch.setattr(mod, "run_prog", fake_run_generator_missing)
    borg2.run()
    output = capsys.readouterr().out
    assert "not found" in output
    assert "prune warning" in output


def test_borg_run_failure_and_prune_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    borg = _make_borg(settings_dir=str(tmp_path))

    def failing_create(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "/home/sm/bin/backup-apps-list":
            return _completed(cmd, 1)
        if "create" in cmd:
            return _completed(cmd, 2, "", "fatal create")
        return _completed(cmd, 0)

    monkeypatch.setattr(mod, "run_prog", failing_create)
    with pytest.raises(CyborgError):
        borg.run()

    borg_prune = _make_borg(settings_dir=str(tmp_path))
    monkeypatch.setattr(
        mod,
        "run_prog",
        lambda cmd: _completed(cmd, 2, "", "fatal prune"),
    )
    with pytest.raises(CyborgError):
        borg_prune.prune()

    monkeypatch.setattr(
        mod,
        "run_prog",
        lambda cmd: _completed(cmd, 0),
    )
    borg_prune.prune()


def test_borg_extras(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    borg = _make_borg(destination="repo", passphrase="BORG_PASSPHRASE=x")
    captured: list[str] = []

    def fake_pager(text: str, color: bool | None = None) -> None:
        captured.append(text)

    monkeypatch.setattr(click, "echo_via_pager", fake_pager)
    borg.extras()
    assert captured
    text = captured[0]
    assert "Listing & info" in text
    assert "Restore" in text
    assert "Pruning" in text
    assert "Maintenance & troubleshooting" in text
    assert "Initialisation" in text
    assert "borg umount /mnt/borg" in text
