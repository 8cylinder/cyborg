"""Detailed fatal-error reports and Pushover notifications."""

from __future__ import annotations

import configparser
import datetime
import getpass
import os
import re
import socket
import sys
import urllib.parse
import urllib.request
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path

PUSHOVER_SECTION = "pushover"
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
PUSHOVER_TIMEOUT = 10.0
MAX_TITLE = 250
MAX_MESSAGE = 1024

_PASSPHRASE_RE = re.compile(r"BORG_PASSPHRASE=\S+")


@dataclass(frozen=True)
class PushoverCredentials:
    """Pushover application token and user/group key."""

    token: str
    user: str


@dataclass(frozen=True)
class ErrorContext:
    """Diagnostic context included in fatal error notifications."""

    profile: str = ""
    config_file: Path | None = None
    destination: str = ""
    source: tuple[str, ...] = ()
    exclude: str = ""
    dry_run: bool | None = None
    command: str = ""
    return_code: int | None = None
    stderr: str = ""
    alert_file: Path | None = None
    secrets: tuple[str, ...] = ()


class NotificationError(Exception):
    """A test notification could not be delivered."""


def format_command(parts: Sequence[str]) -> str:
    """Join a command for diagnostics with passphrase arguments redacted."""
    safe_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        if part.startswith("BORG_PASSPHRASE="):
            safe_parts.append("BORG_PASSPHRASE=<redacted>")
        else:
            safe_parts.append(part)
    return " ".join(safe_parts)


def _truncate(text: str, limit: int) -> str:
    """Truncate text to a maximum length with a visible marker."""
    if len(text) <= limit:
        return text
    suffix = "\n...[truncated]"
    if limit <= len(suffix):
        return text[:limit]
    return text[: limit - len(suffix)] + suffix


def _redact(text: str, secrets: Iterable[str]) -> str:
    """Remove passphrase patterns and known secret values from text."""
    redacted = _PASSPHRASE_RE.sub("BORG_PASSPHRASE=<redacted>", text)
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "<redacted>")
    return redacted


def _current_user() -> str:
    """Return the current username when available."""
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return "unknown"


def _current_cwd() -> str:
    """Return the current working directory when available."""
    try:
        return os.getcwd()
    except OSError:
        return ""


def _cyborg_version() -> str:
    """Return the installed cyborg version for diagnostics."""
    try:
        return package_version("cyborg")
    except PackageNotFoundError:
        return "unknown"


def build_title(context: ErrorContext, secrets: Iterable[str] = ()) -> str:
    """Build a Pushover-compatible notification title."""
    profile = _redact(context.profile, secrets).strip()
    title = f"cyborg error: {profile}" if profile else "cyborg error"
    return _truncate(title, MAX_TITLE)


def format_error_report(
    message: str,
    context: ErrorContext,
    *,
    config_file: Path | None = None,
    secrets: Iterable[str] = (),
) -> str:
    """Build a detailed, redacted Pushover message within API limits."""
    all_secrets = tuple(
        secret for secret in (*secrets, *context.secrets) if secret
    )

    def clean(value: str) -> str:
        return _redact(value, all_secrets)

    error_text = clean(message.strip()) or "(no error message)"
    lines = [f"Error: {_truncate(error_text, 500)}"]
    if context.profile:
        lines.append(f"Profile: {clean(context.profile)}")
    effective_config = context.config_file or config_file
    if effective_config is not None:
        lines.append(f"Config: {clean(str(effective_config))}")
    if context.destination:
        lines.append(f"Destination: {clean(context.destination)}")
    if context.source:
        lines.append("Source: " + clean(", ".join(context.source)))
    if context.exclude:
        lines.append(f"Exclude: {clean(context.exclude)}")
    if context.dry_run is not None:
        dry_run = "yes" if context.dry_run else "no"
        lines.append(f"Dry run: {dry_run}")
    if context.command:
        lines.append(f"Command: {clean(context.command)}")
    if context.return_code is not None:
        lines.append(f"Return code: {context.return_code}")
    if context.stderr:
        stderr = clean(context.stderr.strip())
        if stderr:
            lines.append(f"Stderr: {_truncate(stderr, 300)}")
    if context.alert_file is not None:
        lines.append(f"Alert file: {clean(str(context.alert_file))}")
    lines.append(f"Host: {socket.gethostname()}")
    lines.append(f"User: {_current_user()}")
    cwd = _current_cwd()
    if cwd:
        lines.append(f"CWD: {clean(cwd)}")
    lines.append("Args: " + clean(" ".join(sys.argv)))
    lines.append(
        "Time: " + datetime.datetime.now().isoformat(timespec="seconds")
    )
    lines.append(f"Cyborg version: {_cyborg_version()}")
    return _truncate("\n".join(lines), MAX_MESSAGE)


def format_test_report(
    context: ErrorContext,
    config_file: Path,
    *,
    secrets: Iterable[str] = (),
) -> str:
    """Build a detailed test-notification message within API limits."""
    all_secrets = tuple(
        secret for secret in (*secrets, *context.secrets) if secret
    )

    def clean(value: str) -> str:
        return _redact(value, all_secrets)

    lines = ["Test notification from cyborg."]
    if context.profile:
        lines.append(f"Profile: {clean(context.profile)}")
    lines.append(f"Config: {clean(str(config_file))}")
    if context.destination:
        lines.append(f"Destination: {clean(context.destination)}")
    if context.source:
        lines.append("Source: " + clean(", ".join(context.source)))
    if context.exclude:
        lines.append(f"Exclude: {clean(context.exclude)}")
    if context.dry_run is not None:
        dry_run = "yes" if context.dry_run else "no"
        lines.append(f"Dry run: {dry_run}")
    lines.append(f"Host: {socket.gethostname()}")
    lines.append(f"User: {_current_user()}")
    cwd = _current_cwd()
    if cwd:
        lines.append(f"CWD: {clean(cwd)}")
    lines.append("Args: " + clean(" ".join(sys.argv)))
    lines.append(
        "Time: " + datetime.datetime.now().isoformat(timespec="seconds")
    )
    lines.append(f"Cyborg version: {_cyborg_version()}")
    return _truncate("\n".join(lines), MAX_MESSAGE)


def build_test_title(
    context: ErrorContext | None = None, secrets: Iterable[str] = ()
) -> str:
    """Build a Pushover-compatible title for a test notification."""
    profile = (
        _redact(context.profile, secrets).strip() if context is not None else ""
    )
    title = (
        f"cyborg test notification: {profile}"
        if profile
        else "cyborg test notification"
    )
    return _truncate(title, MAX_TITLE)


def load_pushover_credentials(
    config_file: Path,
) -> tuple[PushoverCredentials | None, str | None]:
    """Load optional [pushover] credentials from config.ini."""
    if not config_file.exists():
        return (None, None)
    parser = configparser.ConfigParser(inline_comment_prefixes=("#",))
    try:
        parser.read(config_file)
    except configparser.ParsingError as exc:
        detail = " ".join(str(exc).split())
        return (
            None,
            "warning: unable to read Pushover settings from"
            f" {config_file}: {detail}",
        )
    if not parser.has_section(PUSHOVER_SECTION):
        return (None, None)
    section = parser[PUSHOVER_SECTION]
    token = section.get("token", "").strip().strip("\"'")
    user = section.get("user", "").strip().strip("\"'")
    if not token or not user:
        return (
            None,
            "warning: Pushover notifications disabled:"
            f" [{PUSHOVER_SECTION}] in {config_file} requires both token"
            " and user.",
        )
    return (PushoverCredentials(token=token, user=user), None)


def send_pushover(
    *,
    token: str,
    user: str,
    title: str,
    message: str,
    timeout: float = PUSHOVER_TIMEOUT,
) -> None:
    """Send one Pushover message using the HTTP API."""
    payload = urllib.parse.urlencode(
        {
            "token": token,
            "user": user,
            "title": title,
            "message": message,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        PUSHOVER_URL,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def send_error_notification(
    message: str,
    context: ErrorContext,
    config_file: Path,
) -> list[str]:
    """Send a Pushover error notification, returning warning messages."""
    credentials, warning = load_pushover_credentials(config_file)
    warnings = [warning] if warning else []
    if credentials is None:
        return warnings

    all_secrets = (
        *context.secrets,
        credentials.token,
        credentials.user,
    )
    report = format_error_report(
        message,
        context,
        config_file=config_file,
        secrets=all_secrets,
    )
    title = build_title(context, all_secrets)
    try:
        send_pushover(
            token=credentials.token,
            user=credentials.user,
            title=title,
            message=report,
        )
    except Exception as exc:  # Notification failures must never mask errors.
        detail = _redact(str(exc), all_secrets)
        warnings.append(
            f"warning: failed to send Pushover notification: {detail}"
        )
    return warnings


def send_test_notification(
    context: ErrorContext,
    config_file: Path,
) -> None:
    """Send a Pushover test notification, raising NotificationError on failure."""
    credentials, warning = load_pushover_credentials(config_file)
    if warning is not None:
        detail = warning.removeprefix("warning: ")
        raise NotificationError(detail)
    if credentials is None:
        raise NotificationError(
            "Pushover notifications are not configured in"
            f" {config_file}; add a [{PUSHOVER_SECTION}] section with"
            " token and user."
        )
    all_secrets = (
        *context.secrets,
        credentials.token,
        credentials.user,
    )
    report = format_test_report(
        context,
        config_file,
        secrets=all_secrets,
    )
    title = build_test_title(context, all_secrets)
    try:
        send_pushover(
            token=credentials.token,
            user=credentials.user,
            title=title,
            message=report,
        )
    except Exception as exc:
        detail = _redact(str(exc), all_secrets)
        raise NotificationError(
            f"failed to send Pushover test notification: {detail}"
        ) from exc
