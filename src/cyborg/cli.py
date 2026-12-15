"""Command-line interface for cyborg."""

from typing import Any

import click

from .completions import completions_callback
from .cyborg import (
    Borg,
    CyborgError,
    config_path,
    copy_default_config,
    show_config_info,
)
from .notifications import NotificationError


def config_callback(
    ctx: click.Context, _param: click.Parameter, value: bool
) -> None:
    """Print the effective config file path and exit."""
    if not value or ctx.resilient_parsing:
        return
    click.echo(str(config_path()))
    ctx.exit()


def _context_settings(kwargs: dict[str, object]) -> dict[str, Any]:
    """Return Click context settings with shared help option names."""
    raw = kwargs.pop("context_settings", None)
    settings: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
    settings.setdefault("help_option_names", ["-h", "--help"])
    return settings


class AppCommand(click.Command):
    """Click command that supports both -h and --help."""

    def __init__(
        self,
        *args: Any,  # noqa: ANN401
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        settings = _context_settings(kwargs)
        super().__init__(*args, context_settings=settings, **kwargs)


class AppGroup(click.Group):
    """Click group with shared help options and child classes."""

    command_class = AppCommand
    group_class = type

    def __init__(
        self,
        *args: Any,  # noqa: ANN401
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        settings = _context_settings(kwargs)
        super().__init__(*args, context_settings=settings, **kwargs)

    def invoke(self, ctx: click.Context) -> None:
        """Run the group and turn reported errors into exit code 1."""
        try:
            super().invoke(ctx)
        except CyborgError:
            ctx.exit(1)


@click.group(cls=AppGroup, name="cyborg", no_args_is_help=True)
@click.version_option(package_name="cyborg", prog_name="cyborg")
@click.option(
    "--config",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=config_callback,
    help="Print the config file path and exit.",
)
@click.option(
    "--completions",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=completions_callback,
    help="Write bash completions and exit.",
)
def main() -> None:
    """Backup using Borg.

    \b
    https://borgbackup.readthedocs.io
    https://github.com/borgbackup

    Config is loaded from (in order): ~/.config/cyborg/, ~/.cyborg/,
    or the bundled default config.

    \b
    Initial setup:
    Run `cyborg config copy` to install the default config, then edit
    it. Run `cyborg extras NAME` to see the borg init command.

    \b
    INI file sections:
    Each [section] is a named profile with destination, source, and
    exclude fields. Optionally: passphrase.
    """


@main.command()
@click.argument("name")
@click.option(
    "-d",
    "--dry-run",
    is_flag=True,
    default=False,
    help="Simulate the backup without writing to the repository.",
)
def run(name: str, dry_run: bool) -> None:
    """Run the backup and prune for profile NAME."""
    borg = Borg(dry_run=dry_run, backup_name=name)
    borg.run()


@main.command()
@click.argument("name")
@click.option(
    "-d",
    "--dry-run",
    is_flag=True,
    default=False,
    help="Simulate pruning without changing the repository.",
)
def prune(name: str, dry_run: bool) -> None:
    """Prune old archives for profile NAME."""
    borg = Borg(dry_run=dry_run, backup_name=name)
    borg.prune()


@main.command()
@click.argument("name")
@click.option(
    "--test-notification",
    is_flag=True,
    default=False,
    help="Send a test Pushover notification and exit.",
)
def status(name: str, test_notification: bool) -> None:
    """List archives and useful commands for profile NAME."""
    borg = Borg(backup_name=name)
    if test_notification:
        try:
            borg.send_test_notification()
        except NotificationError as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo("Test Pushover notification sent.")
        return
    borg.status()


@main.command()
@click.argument("name")
def extras(name: str) -> None:
    """Output extra commands for profile NAME to copy and paste."""
    borg = Borg(backup_name=name)
    borg.extras()


@main.group(invoke_without_command=True)
@click.pass_context
def config(ctx: click.Context) -> None:
    """Show config info, or copy the default config with 'config copy'."""
    if ctx.invoked_subcommand is None:
        show_config_info()


@config.command("copy")
def config_copy() -> None:
    """Install the default config to ~/.config/cyborg/."""
    copy_default_config()
