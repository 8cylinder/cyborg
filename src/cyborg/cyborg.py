#!/usr/bin/env bin-python.bash
"""Backup automation logic wrapping BorgBackup."""

import configparser
import datetime
import os
import shutil
import socket
import subprocess
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from typing import Any, NoReturn, Optional

import click
from platformdirs import user_config_dir

from .notifications import (
    PUSHOVER_SECTION,
    ErrorContext,
    format_command,
    send_error_notification,
    send_test_notification,
)


class CyborgError(Exception):
    """Fatal error that has already been reported to the user."""


def log(msg: str, msg_type: str = "info") -> None:
    """Print a timestamped, colored log message."""
    dt = datetime.datetime.now()
    timestamp = dt.strftime("%y-%m-%d %X")
    timestamp = click.style(timestamp, fg="blue")
    msg_types = {
        "info": ["INFO", "green"],
        "warn": ["WARN", "red"],
        "error": [" ERR", "red"],
        "cmd": [" CMD", "yellow"],
    }
    status = msg_types[msg_type][0]
    color = msg_types[msg_type][1]
    status = click.style(status, fg=color, bold=True)
    msg = click.style(msg, fg=color)
    out = f"{timestamp} {status}: {msg}"
    click.secho(out)


def log_error(msg: str) -> None:
    """Print an error log message."""
    log(msg, msg_type="error")


def log_cmd(msg: str | list[str]) -> None:
    """Print a command log message."""
    if isinstance(msg, list):
        msg = " ".join(msg)
    log(msg, msg_type="cmd")


def warn(msg: str) -> None:
    """Print a warning log message."""
    log(msg, msg_type="warn")


def error(msg: str, context: ErrorContext | None = None) -> NoReturn:
    """Report a fatal error, leave an alert file, and raise."""
    log_error(msg)
    now = datetime.datetime.now().isoformat()
    alert_filename = f"CYBORG-ERROR--{now}--{'!' * 50}"
    alert_file = Path(Path.home(), alert_filename)
    error_line = next(
        (line for line in reversed(msg.splitlines()) if line.strip()), ""
    )
    alert_file.touch()
    alert_file.write_text(error_line)
    effective_config = (
        context.config_file
        if context is not None and context.config_file is not None
        else config_path()
    )
    active_context = replace(
        context or ErrorContext(),
        config_file=effective_config,
        alert_file=alert_file,
    )
    for warning in send_error_notification(
        msg, active_context, effective_config
    ):
        click.secho(warning, fg="yellow", err=True)
    raise CyborgError(msg)


def run_prog(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run an external command and return its captured output."""
    cmd = [i for i in cmd if i]  # remove empty fields
    # Convert command list into a string since prune requires a shell
    # to work.  But `shell=True` requires a string for the command.
    cmd_str = " ".join(cmd)
    log_cmd(cmd_str)
    result = subprocess.run(
        cmd_str,
        capture_output=True,
        shell=True,
        text=True,
    )
    result.stdout = result.stdout.strip()
    result.stderr = result.stderr.strip()
    return result


def columnize(data: str) -> str | bool:
    """Arrange lines of text into terminal-width columns."""
    import math
    from itertools import zip_longest

    rows = [i for i in data.split("\n") if i]
    if not rows:
        return False

    spaces_between_columns = 2
    spaces = " " * spaces_between_columns
    max_word_len = max([len(i) for i in rows])
    display_width, _ = shutil.get_terminal_size()
    columns = int(display_width / (max_word_len + spaces_between_columns))
    if columns < 1:
        columns = 1

    backups = len(rows)
    chunk_len = math.ceil(backups / columns)
    chunks = []
    for i in range(columns):
        start = i * chunk_len
        end = (i + 1) * chunk_len
        chunks.append(rows[start:end])

    columnized = ""
    for row in zip_longest(*chunks, fillvalue=""):
        columnized += spaces.join([i.ljust(max_word_len) for i in row]) + "\n"
    return columnized.strip()


def _resolve_config_dir() -> str:
    """Return the active config directory without logging side effects."""
    app_name = "cyborg"
    platform_dir = user_config_dir(app_name)
    if os.path.exists(platform_dir):
        return platform_dir

    # Legacy check
    legacy_dir = os.path.expanduser("~/.cyborg")
    if os.path.exists(legacy_dir):
        return legacy_dir

    # Project root check
    # Assumes structure: project_root/src/cyborg/cyborg.py
    project_config_dir = Path(__file__).resolve().parent / "default_config"
    if project_config_dir.exists():
        return str(project_config_dir)

    return platform_dir


def get_config_dir() -> str:
    """Return the active config directory, logging the choice."""
    config_dir = _resolve_config_dir()
    log(f"Using configuration directory: {config_dir}")
    return config_dir


def config_path() -> Path:
    """Return the absolute path to the active config.ini file."""
    return Path(_resolve_config_dir()).expanduser().resolve() / "config.ini"


def _config_dirs() -> list[tuple[str, str]]:
    """Return list of (label, path) for all candidate config directories."""
    platform_dir = user_config_dir("cyborg")
    legacy_dir = os.path.expanduser("~/.cyborg")
    project_dir = str(Path(__file__).resolve().parent / "default_config")
    return [
        ("Platform (~/.config/cyborg)", platform_dir),
        ("Legacy (~/.cyborg)", legacy_dir),
        ("Project (src/cyborg/default_config)", project_dir),
    ]


def validate_config(config_dir: str) -> None:
    """Validate config.ini and print profile field status."""
    config_file = os.path.join(config_dir, "config.ini")
    print()
    click.secho("Config validation:", bold=True)

    if not os.path.exists(config_file):
        click.secho(f"  config.ini  [{click.style('not found', fg='red')}]")
        return

    click.secho(f"  config.ini  [{click.style('found', fg='green')}]")

    config = configparser.ConfigParser(inline_comment_prefixes=("#",))
    try:
        config.read(config_file)
    except configparser.ParsingError as e:
        click.secho(f"  Parse error: {e}", fg="red")
        return

    if config.has_section(PUSHOVER_SECTION):
        print()
        click.secho(f"  [{PUSHOVER_SECTION}]", bold=True)
        pushover = config[PUSHOVER_SECTION]
        token = pushover.get("token", "").strip().strip("\"'")
        user = pushover.get("user", "").strip().strip("\"'")
        if token and user:
            click.secho(
                f"    notifications  [{click.style('configured', fg='green')}]"
            )
        else:
            click.secho(
                "    notifications"
                f"  [{click.style('incomplete', fg='yellow')}]"
                " (token and user required)"
            )

    profiles = [s for s in config.sections() if s != PUSHOVER_SECTION]
    if not profiles:
        click.secho("  No profiles found in config.ini", fg="yellow")
        return

    for profile in profiles:
        print()
        click.secho(f"  [{profile}]", bold=True)
        section = config[profile]

        # destination
        destination = section.get("destination", "").strip().strip("\"'")
        if not destination:
            click.secho(
                f"    destination  [{click.style('missing', fg='red')}]"
            )
        elif destination.startswith("ssh://") or "@" in destination:
            click.secho(
                f"    destination  {destination}"
                f"  [{click.style('remote', fg='blue')}]"
            )
        elif os.path.exists(os.path.expanduser(destination)):
            click.secho(
                f"    destination  {destination}"
                f"  [{click.style('exists', fg='green')}]"
            )
        else:
            click.secho(
                f"    destination  {destination}"
                f"  [{click.style('not found', fg='red')}]"
            )

        # source
        source_raw = section.get("source", "").strip()
        if not source_raw:
            click.secho(f"    source  [{click.style('missing', fg='red')}]")
        else:
            for src in [s.strip() for s in source_raw.split(",")]:
                expanded = os.path.expanduser(src)
                if os.path.exists(expanded):
                    click.secho(
                        f"    source  {src}"
                        f"  [{click.style('exists', fg='green')}]"
                    )
                else:
                    click.secho(
                        f"    source  {src}"
                        f"  [{click.style('not found', fg='red')}]"
                    )

        # exclude
        exclude = section.get("exclude", "").strip()
        if not exclude:
            click.secho(f"    exclude  [{click.style('missing', fg='red')}]")
        else:
            exclude_expanded = os.path.expanduser(exclude)
            if not os.path.isabs(exclude_expanded):
                exclude_expanded = os.path.join(config_dir, exclude_expanded)
            if os.path.exists(exclude_expanded):
                click.secho(
                    f"    exclude  {exclude}"
                    f"  [{click.style('exists', fg='green')}]"
                )
            else:
                click.secho(
                    f"    exclude  {exclude}"
                    f"  [{click.style('not found', fg='red')}]"
                )


def show_config_info() -> None:
    """Print config search paths and validate the active config."""
    bundled = files("cyborg") / "default_config"
    click.secho("Bundled default config:", bold=True)
    click.secho(f"  {bundled}\n")

    click.secho("Candidate config directories (checked in order):", bold=True)
    active: Optional[str] = None
    for label, path in _config_dirs():
        exists = os.path.exists(path)
        marker = (
            click.style("exists", fg="green")
            if exists
            else click.style("not found", fg="red")
        )
        click.secho(f"  {label}")
        click.secho(f"    {path}  [{marker}]")
        if exists and active is None:
            active = path

    print()
    if active:
        click.secho(f"Active config: {active}", fg="green", bold=True)
        validate_config(active)
    else:
        click.secho(
            "No config directory found. Run `cyborg config copy` to install"
            " the default config.",
            fg="yellow",
        )


def copy_default_config() -> None:
    """Copy the bundled default config to the platform config directory."""
    platform_dir = user_config_dir("cyborg")
    legacy_dir = os.path.expanduser("~/.cyborg")
    for path in (platform_dir, legacy_dir):
        if os.path.exists(path):
            click.secho(f"Config directory already exists: {path}", fg="yellow")
            click.secho(
                "Remove it first if you want to reinstall the default config."
            )
            return

    dest = Path(user_config_dir("cyborg"))
    dest.mkdir(parents=True, exist_ok=True)

    bundled = files("cyborg").joinpath("default_config")
    for item in bundled.iterdir():
        dest_file = dest / item.name
        dest_file.write_bytes(item.read_bytes())
        click.secho(f"  Copied: {dest_file}")

    click.secho(f"\nDefault config installed to: {dest}", fg="green", bold=True)
    click.secho("Edit config.ini to set your backup destinations.")


class Borg:
    """A backup profile loaded from config.ini."""

    backup_name: str
    settings_dir: str
    settings_file: str
    installed_apps: str
    timestamp_file: str
    dry_run: str
    destination: str
    passphrase: str
    exclude_list: str
    source: list[str]
    now: datetime.datetime

    def __init__(
        self, dry_run: bool = True, backup_name: str = "default"
    ) -> None:
        """Check for a running Borg process and load the profile."""
        self.backup_name = backup_name
        self.settings_dir = ""
        self.settings_file = ""
        self.installed_apps = ""
        self.timestamp_file = ""
        self.destination = ""
        self.passphrase = ""
        self.exclude_list = ""
        self.source = []
        self.dry_run = "--dry-run" if dry_run else ""

        log(f"Using backup named: {backup_name}", msg_type="info")

        result = run_prog(["pidof", "-sx", "borg"])
        if not result.returncode:
            error(
                "Borg already running, wait for it to finish.",
                context=self._error_context(),
            )

        self.settings_dir = get_config_dir()
        self.settings_file = os.path.join(self.settings_dir, "config.ini")
        self.installed_apps = os.path.join(
            self.settings_dir, "installed-apps.txt"
        )
        self.timestamp_file = os.path.join(self.settings_dir, "LAST-RUN")

        # load settings file
        self.load_settings(backup_name)

        self.check_file(self.exclude_list)

        self.now = datetime.datetime.now()

    def _error_context(
        self,
        *,
        command: str = "",
        return_code: int | None = None,
        stderr: str = "",
    ) -> ErrorContext:
        """Build diagnostic context for a fatal error."""
        config_file = (
            Path(self.settings_file) if self.settings_file else config_path()
        )
        secrets: tuple[str, ...] = ()
        prefix = "BORG_PASSPHRASE="
        if self.passphrase.startswith(prefix):
            phrase = self.passphrase[len(prefix) :]
            if phrase:
                secrets = (phrase,)
        return ErrorContext(
            profile=self.backup_name,
            config_file=config_file,
            destination=self.destination,
            source=tuple(self.source),
            exclude=self.exclude_list,
            dry_run=bool(self.dry_run),
            command=command,
            return_code=return_code,
            stderr=stderr,
            secrets=secrets,
        )

    def send_test_notification(self) -> None:
        """Send a Pushover test notification for this profile."""
        send_test_notification(self._error_context(), Path(self.settings_file))

    def check_file(self, filename: str) -> None:
        """Raise if a local exclude file does not exist."""
        if filename.startswith("ssh://"):
            return

        if not os.path.exists(filename):
            error(
                f"file does not exist: {filename}.",
                context=self._error_context(),
            )

    def load_settings(self, backup_name: str) -> None:
        """Load profile fields from config.ini."""
        config = configparser.ConfigParser(inline_comment_prefixes=("#",))
        try:
            config.read(self.settings_file)
        except configparser.ParsingError as e:
            error(
                " ".join(str(e).split()),
                context=self._error_context(),
            )

        try:
            settings = config[backup_name]
        except KeyError:
            error(
                f"{self.settings_file} does not exist or does not contain a"
                f' "[{backup_name}]" section.',
                context=self._error_context(),
            )
        try:
            destination = settings["destination"].strip("\"'")
        except KeyError as e:
            error(
                f"Key not set in {self.settings_file}: {e}",
                context=self._error_context(),
            )

        self.destination = os.path.expanduser(destination)

        try:
            phrase = settings["passphrase"]
        except KeyError:
            phrase = ""
        self.passphrase = f"BORG_PASSPHRASE={phrase}" if phrase else ""

        try:
            exclude = settings["exclude"]
            exclude = os.path.expanduser(exclude)
            if not os.path.isabs(exclude):
                exclude = os.path.join(self.settings_dir, exclude)
            self.exclude_list = exclude
        except KeyError as e:
            error(
                f"Key not set in {self.settings_file}: {e}",
                context=self._error_context(),
            )

        try:
            self.source = [s.strip() for s in settings["source"].split(",")]
        except KeyError as e:
            error(
                f"Key not set in {self.settings_file}: {e}",
                context=self._error_context(),
            )

    def status(self) -> None:
        """List archives in the repository and print useful commands."""
        # show a list of all backup sets
        cmd = [self.passphrase, "borg", "list", "--short", self.destination]
        result = run_prog(cmd)
        output = result.stdout
        backup_list = columnize(output)
        last_backup = "BACKUP-NAME"
        if backup_list:
            print(backup_list)
            last_backup = output.split("\n")[-1].split()[0]
        else:
            print()
            click.secho(" NO BACKUPS FOUND ", bg="red", fg="white")

        print()
        commands = [
            ["# show more info:", "green"],
            [f"{self.passphrase} borg list {self.destination}", "yellow"],
            ["# list all files in last backup:", "green"],
            [
                f"{self.passphrase} borg list"
                f" {self.destination}::{last_backup}",
                "yellow",
            ],
            ["# show details about backup repo:", "green"],
            [
                f"{self.passphrase} borg info -v {self.destination}",
                "yellow",
            ],
            [
                "# show details about backup repo and the last backup:",
                "green",
            ],
            [
                f"{self.passphrase} borg info -v"
                f" {self.destination}::{last_backup}",
                "yellow",
            ],
        ]
        [click.secho(i[0].lstrip(), fg=i[1]) for i in commands]

    def save_last_run(self) -> None:
        """Write the timestamp of the last successful run."""
        timestamp = self.now.isoformat() + "\n"
        with open(self.timestamp_file, "w") as f:
            f.write(timestamp)

    def run(self) -> None:
        """Run a Borg backup and prune old archives."""
        # generate list of installed applications
        installed_generator = "/home/sm/bin/backup-apps-list"
        result = run_prog([installed_generator])
        if result.returncode:
            warn(f"Installed list generator not found: {installed_generator}")
        else:
            with open(self.installed_apps, "w") as f:
                f.write(result.stdout)
                log(f"Wrote {self.installed_apps}")

        # backup
        timestamp = self.now.strftime("%Y-%m-%d__%H-%M")
        archive_name = (
            f"{self.destination}::{socket.gethostname()}__{timestamp}"
        )
        log(f"Starting backup to {archive_name}")

        cmd = [
            self.passphrase,
            "borg",
            "create",
            self.dry_run,
            "-v",
            f"--exclude-from={self.exclude_list}",
            "--one-file-system",
            "--compression=zlib,6",
            "--exclude-caches",
            archive_name,
            *self.source,
        ]
        result = run_prog(cmd)
        if result.returncode == 1:
            warn(result.stderr)
        elif result.returncode > 1:
            error(
                result.stderr,
                context=self._error_context(
                    command=format_command(cmd),
                    return_code=result.returncode,
                    stderr=result.stderr,
                ),
            )
        log("Borg backup successful")
        self.prune()
        self.save_last_run()

    def prune(self) -> None:
        """Prune old archives according to the retention policy."""
        cmd = [
            self.passphrase,
            "borg",
            "prune",
            self.dry_run,
            "--debug",
            self.destination,
            f'--prefix="{socket.gethostname()}__"',
            "--keep-within=2d",
            "--keep-daily=14",
            "--keep-weekly=4",
            "--keep-monthly=6",
            "--keep-yearly=1",
        ]
        result = run_prog(cmd)
        if result.returncode == 1:
            warn(result.stderr)
        elif result.returncode > 1:
            error(
                result.stderr,
                context=self._error_context(
                    command=format_command(cmd),
                    return_code=result.returncode,
                    stderr=result.stderr,
                ),
            )
        log("Borg prune successful")

    def extras(self) -> None:
        """Print out extra commands for copy and paste."""
        hostname = socket.gethostname()
        archive = f"{self.destination}::ARCHIVE_NAME"
        sections: list[dict[str, Any]] = [
            {
                "title": "Listing & info",
                "commands": [
                    (
                        "List all archives in this repo",
                        f"{self.passphrase} borg list {self.destination}",
                    ),
                    (
                        "List all files in a specific archive",
                        f"{self.passphrase} borg list {archive}",
                    ),
                    (
                        "List files matching a pattern in an archive",
                        f"{self.passphrase} borg list {archive}"
                        ' --pattern="sh:home/*/Documents"',
                    ),
                    (
                        "Show repo stats (size, number of archives)",
                        f"{self.passphrase} borg info {self.destination}",
                    ),
                    (
                        "Show detailed info about a specific archive",
                        f"{self.passphrase} borg info {archive}",
                    ),
                ],
            },
            {
                "title": "Restore",
                "commands": [
                    (
                        "Dry-run restore to see what would be extracted",
                        f"{self.passphrase} borg extract --dry-run --list"
                        f" {archive}",
                    ),
                    (
                        "Extract entire archive (run from target dir)",
                        f"{self.passphrase} borg extract {archive}",
                    ),
                    (
                        "Extract a specific path from an archive",
                        f"{self.passphrase} borg extract"
                        f" {archive} home/sm/Documents",
                    ),
                    (
                        "Mount repo as filesystem for browsing/restoring",
                        f"{self.passphrase} borg mount"
                        f" {self.destination} /mnt/borg",
                    ),
                    (
                        "Mount a single archive",
                        f"{self.passphrase} borg mount {archive} /mnt/borg",
                    ),
                    ("Unmount when done", "borg umount /mnt/borg"),
                ],
            },
            {
                "title": "Pruning",
                "commands": [
                    (
                        "Dry-run prune to see what would be deleted",
                        f"{self.passphrase} borg prune --dry-run -v --list"
                        f' {self.destination} --glob-archives="{hostname}__*"'
                        " --keep-within=2d --keep-daily=14 --keep-weekly=4"
                        " --keep-monthly=6 --keep-yearly=1",
                    ),
                    (
                        "Prune old archives (mirrors cyborg prune)",
                        f"{self.passphrase} borg prune -v --list"
                        f' {self.destination} --glob-archives="{hostname}__*"'
                        " --keep-within=2d --keep-daily=14 --keep-weekly=4"
                        " --keep-monthly=6 --keep-yearly=1",
                    ),
                    (
                        "Compact repo after pruning (frees disk space)",
                        f"{self.passphrase} borg compact {self.destination}",
                    ),
                ],
            },
            {
                "title": "Maintenance & troubleshooting",
                "commands": [
                    (
                        "Verify repo integrity (slow, thorough)",
                        f"{self.passphrase} borg check {self.destination}",
                    ),
                    (
                        "Check a specific archive only",
                        f"{self.passphrase} borg check"
                        f" --archives-only {archive}",
                    ),
                    (
                        "Break stale lock (if borg crashed mid-run)",
                        f"{self.passphrase} borg break-lock {self.destination}",
                    ),
                    (
                        "Delete a specific archive",
                        f"{self.passphrase} borg delete {archive}",
                    ),
                    (
                        "Rename an archive",
                        f"{self.passphrase} borg rename {archive} NEW_NAME",
                    ),
                ],
            },
            {
                "title": "Initialisation",
                "commands": [
                    (
                        "Init new repo with no encryption",
                        f"{self.passphrase} borg init --encryption=none"
                        f" {self.destination}",
                    ),
                    (
                        "Init new repo with repokey encryption",
                        f'BORG_PASSPHRASE="secret" borg init'
                        f" --encryption=repokey {self.destination}",
                    ),
                    (
                        "Export repokey for safekeeping",
                        f"{self.passphrase} borg key export"
                        f" {self.destination} /path/to/key.bak",
                    ),
                ],
            },
        ]

        lines = []
        for section in sections:
            lines.append(
                click.style("# ", fg="green")
                + click.style(
                    section["title"], fg="green", bold=True, underline=True
                )
            )
            # lines.append(click.style(f'# {"-" * len(section["title"])}', fg='green'))
            for description, cmd in section["commands"]:
                lines.append(click.style(f"# {description}:", fg="green"))
                lines.append(click.style(cmd.strip(), fg="yellow"))
            lines.append("")
        click.echo_via_pager("\n".join(lines), color=True)
