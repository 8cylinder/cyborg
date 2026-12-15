"""Tests for Pushover error notifications and diagnostics."""

import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from types import TracebackType
from typing import Self

import pytest
from click.testing import CliRunner

from cyborg import notifications
from cyborg import cyborg as mod
from cyborg.cli import main
from cyborg.cyborg import Borg, CyborgError, error, validate_config
from cyborg.notifications import (
    MAX_MESSAGE,
    MAX_TITLE,
    PUSHOVER_SECTION,
    PUSHOVER_URL,
    ErrorContext,
    NotificationError,
    build_test_title,
    build_title,
    format_command,
    format_error_report,
    format_test_report,
    load_pushover_credentials,
    send_test_notification,
)


class _FakeResponse:
    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        return False

    def read(self) -> bytes:
        return b'{"status": 1}'


def _completed(
    cmd: list[str],
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)


def _write_config(isolated_home: Path, body: str) -> Path:
    config_dir = isolated_home.parent / "xdg_config" / "cyborg"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.ini").write_text(body)
    (config_dir / "exclude").write_text("*.tmp\n")
    return config_dir


def _install_fake_pushover(
    monkeypatch: pytest.MonkeyPatch,
) -> list[urllib.request.Request]:
    requests: list[urllib.request.Request] = []

    def fake_urlopen(
        request: urllib.request.Request, timeout: float = 0
    ) -> _FakeResponse:
        assert timeout > 0
        requests.append(request)
        return _FakeResponse()

    monkeypatch.setattr(notifications.urllib.request, "urlopen", fake_urlopen)
    return requests


def _payload(request: urllib.request.Request) -> dict[str, list[str]]:
    raw = request.data
    assert isinstance(raw, bytes)
    return urllib.parse.parse_qs(raw.decode("utf-8"))


def test_format_command_redacts_passphrase() -> None:
    command = format_command(
        ["BORG_PASSPHRASE=secret", "borg", "", "create", "repo"]
    )
    assert command == "BORG_PASSPHRASE=<redacted> borg create repo"


def test_borg_error_sends_detailed_pushover(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = _write_config(
        isolated_home,
        f"[{PUSHOVER_SECTION}]\n"
        "token = app-token-value\n"
        "user = user-key-value\n"
        "\n[nas]\n"
        "destination: repo\n"
        "source: /src\n"
        "exclude: exclude\n"
        "passphrase: secret-passphrase\n",
    )
    requests = _install_fake_pushover(monkeypatch)

    def fake_run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["pidof", "-sx"]:
            return _completed(cmd, 1)
        if cmd[0] == "/home/sm/bin/backup-apps-list":
            return _completed(cmd, 1)
        if "create" in cmd:
            return _completed(cmd, 2, "", "fatal borg create")
        return _completed(cmd, 0)

    monkeypatch.setattr(mod, "run_prog", fake_run)
    borg = Borg(dry_run=False, backup_name="nas")
    with pytest.raises(CyborgError):
        borg.run()

    assert len(requests) == 1
    request = requests[0]
    assert request.full_url == PUSHOVER_URL
    assert request.get_method() == "POST"
    fields = _payload(request)
    assert fields["token"] == ["app-token-value"]
    assert fields["user"] == ["user-key-value"]
    assert fields["title"] == ["cyborg error: nas"]
    message = fields["message"][0]
    assert "Error: fatal borg create" in message
    assert "Profile: nas" in message
    assert f"Config: {config_dir / 'config.ini'}" in message
    assert "Destination: repo" in message
    assert "Source: /src" in message
    assert f"Exclude: {config_dir / 'exclude'}" in message
    assert "Dry run: no" in message
    assert "Command: BORG_PASSPHRASE=<redacted> borg create" in message
    assert "Return code: 2" in message
    assert "Stderr: fatal borg create" in message
    assert "Alert file: " in message
    assert "CYBORG-ERROR--" in message
    assert "Host: " in message
    assert "User: " in message
    assert "CWD: " in message
    assert "Args: " in message
    assert "Time: " in message
    assert "Cyborg version: " in message
    assert "secret-passphrase" not in message
    assert "app-token-value" not in message
    assert "user-key-value" not in message

    alerts = list(isolated_home.glob("CYBORG-ERROR--*"))
    assert len(alerts) == 1
    assert alerts[0].read_text() == "fatal borg create"


def test_missing_pushover_section_sends_nothing(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_home, "[nas]\n")
    requests = _install_fake_pushover(monkeypatch)
    with pytest.raises(CyborgError):
        error("boom")
    assert requests == []
    assert list(isolated_home.glob("CYBORG-ERROR--*"))
    assert "Pushover" not in capsys.readouterr().err


def test_incomplete_pushover_section_warns_and_skips(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_dir = _write_config(
        isolated_home, f"[{PUSHOVER_SECTION}]\ntoken = only-token\n"
    )
    credentials, warning = load_pushover_credentials(config_dir / "config.ini")
    assert credentials is None
    assert warning is not None
    assert "requires both token and user" in warning

    requests = _install_fake_pushover(monkeypatch)
    with pytest.raises(CyborgError):
        error("boom")
    assert requests == []
    assert "requires both token and user" in capsys.readouterr().err
    assert list(isolated_home.glob("CYBORG-ERROR--*"))


def test_network_failure_warns_but_still_writes_alert(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(
        isolated_home,
        f"[{PUSHOVER_SECTION}]\ntoken = tok\nuser = usr\n",
    )

    def failing_urlopen(
        request: urllib.request.Request, timeout: float = 0
    ) -> _FakeResponse:
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(
        notifications.urllib.request, "urlopen", failing_urlopen
    )
    with pytest.raises(CyborgError):
        error("boom")
    captured = capsys.readouterr()
    assert "failed to send Pushover notification" in captured.err
    alerts = list(isolated_home.glob("CYBORG-ERROR--*"))
    assert len(alerts) == 1
    assert alerts[0].read_text() == "boom"


def test_invalid_ini_pushover_warns_without_crashing(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_dir = _write_config(isolated_home, "[broken\n")
    credentials, warning = load_pushover_credentials(config_dir / "config.ini")
    assert credentials is None
    assert warning is not None
    assert "unable to read Pushover settings" in warning

    requests = _install_fake_pushover(monkeypatch)
    with pytest.raises(CyborgError):
        error("boom")
    assert requests == []
    assert "unable to read Pushover settings" in capsys.readouterr().err


def test_long_report_and_title_are_truncated() -> None:
    context = ErrorContext(
        profile="p" * 400,
        destination="repo",
        stderr="s" * 5000,
        command="borg create " + "c" * 3000,
    )
    report = format_error_report(
        "e" * 2000, context, config_file=Path("/tmp/config.ini")
    )
    assert len(report) <= MAX_MESSAGE
    assert report.startswith("Error: ")
    assert "[truncated]" in report
    title = build_title(context)
    assert len(title) <= MAX_TITLE
    assert "[truncated]" in title


def test_report_redacts_all_secrets() -> None:
    context = ErrorContext(
        profile="nas",
        secrets=("secret-passphrase",),
    )
    report = format_error_report(
        "failed secret-passphrase BORG_PASSPHRASE=other-secret",
        context,
        config_file=Path("/tmp/config.ini"),
        secrets=("app-token", "user-key"),
    )
    assert "secret-passphrase" not in report
    assert "other-secret" not in report
    assert "app-token" not in report
    assert "user-key" not in report
    assert "BORG_PASSPHRASE=<redacted>" in report
    assert "<redacted>" in report


def test_validate_config_skips_pushover_section(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    existing = tmp_path / "dest"
    existing.mkdir()
    source = tmp_path / "src"
    source.mkdir()
    (config_dir / "exclude").write_text("x")
    (config_dir / "config.ini").write_text(
        f"[{PUSHOVER_SECTION}]\n"
        "token = hidden-token\n"
        "user = hidden-user\n"
        "\n[nas]\n"
        f"destination: {existing}\n"
        f"source: {source}\n"
        "exclude: exclude\n"
    )
    validate_config(str(config_dir))
    output = capsys.readouterr().out
    assert f"[{PUSHOVER_SECTION}]" in output
    assert "configured" in output
    assert "hidden-token" not in output
    assert "hidden-user" not in output
    assert output.count("destination") == 1

    (config_dir / "config.ini").write_text(
        f"[{PUSHOVER_SECTION}]\ntoken = only\n"
    )
    validate_config(str(config_dir))
    output = capsys.readouterr().out
    assert "incomplete" in output
    assert "token and user required" in output


def test_send_test_notification_direct(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = _write_config(
        isolated_home,
        f"[{PUSHOVER_SECTION}]\ntoken = app-token\nuser = user-key\n",
    )
    requests = _install_fake_pushover(monkeypatch)
    context = ErrorContext(
        profile="nas",
        destination="repo",
        source=("/src",),
        dry_run=False,
    )
    send_test_notification(context, config_dir / "config.ini")
    assert len(requests) == 1
    fields = _payload(requests[0])
    assert fields["token"] == ["app-token"]
    assert fields["user"] == ["user-key"]
    assert fields["title"] == ["cyborg test notification: nas"]
    message = fields["message"][0]
    assert message.startswith("Test notification from cyborg.")
    assert "Profile: nas" in message
    assert f"Config: {config_dir / 'config.ini'}" in message
    assert "Destination: repo" in message
    assert "Source: /src" in message
    assert "Dry run: no" in message
    assert "Host: " in message
    assert "Args: " in message
    assert "Cyborg version: " in message


def test_test_notification_errors(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = isolated_home.parent / "xdg_config" / "cyborg"
    config_dir.mkdir(parents=True)
    config_file = config_dir / "config.ini"
    config_file.write_text("[nas]\n")

    requests = _install_fake_pushover(monkeypatch)
    with pytest.raises(NotificationError) as excinfo:
        send_test_notification(ErrorContext(profile="nas"), config_file)
    assert "not configured" in str(excinfo.value)
    assert requests == []

    config_file.write_text(f"[{PUSHOVER_SECTION}]\ntoken = only\n")
    with pytest.raises(NotificationError) as excinfo:
        send_test_notification(ErrorContext(profile="nas"), config_file)
    assert "requires both token and user" in str(excinfo.value)
    assert requests == []

    config_file.write_text(f"[{PUSHOVER_SECTION}]\ntoken = tok\nuser = usr\n")

    def failing_urlopen(
        request: urllib.request.Request, timeout: float = 0
    ) -> _FakeResponse:
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(
        notifications.urllib.request, "urlopen", failing_urlopen
    )
    with pytest.raises(NotificationError) as excinfo:
        send_test_notification(ErrorContext(profile="nas"), config_file)
    assert "failed to send Pushover test notification" in str(excinfo.value)


def test_status_test_notification_cli(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = _write_config(
        isolated_home,
        f"[{PUSHOVER_SECTION}]\n"
        "token = app-token\n"
        "user = user-key\n"
        "\n[nas]\n"
        "destination: repo\n"
        "source: /src\n"
        "exclude: exclude\n",
    )
    requests = _install_fake_pushover(monkeypatch)
    commands: list[list[str]] = []

    def fake_run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        return _completed(cmd, 1)

    monkeypatch.setattr(mod, "run_prog", fake_run)
    result = CliRunner().invoke(main, ["status", "nas", "--test-notification"])
    assert result.exit_code == 0, result.output
    assert "Test Pushover notification sent." in result.stdout
    assert len(requests) == 1
    fields = _payload(requests[0])
    assert fields["title"] == ["cyborg test notification: nas"]
    assert "Profile: nas" in fields["message"][0]
    assert f"Config: {config_dir / 'config.ini'}" in fields["message"][0]
    assert commands == [["pidof", "-sx", "borg"]]


def test_status_test_notification_cli_failure(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        isolated_home,
        "[nas]\ndestination: repo\nsource: /src\nexclude: exclude\n",
    )

    def fake_run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return _completed(cmd, 1)

    monkeypatch.setattr(mod, "run_prog", fake_run)
    result = CliRunner().invoke(main, ["status", "nas", "--test-notification"])
    assert result.exit_code == 1
    assert "not configured" in result.output
    assert not list(isolated_home.glob("CYBORG-ERROR--*"))


def test_test_report_and_title_truncate() -> None:
    context = ErrorContext(
        profile="p" * 400, destination="repo", stderr="s" * 5000
    )
    report = format_test_report(context, Path("/tmp/config.ini"))
    assert len(report) <= MAX_MESSAGE
    assert "Test notification from cyborg." in report
    assert len(build_test_title(context)) <= MAX_TITLE
