# 🤖 Cyborg

A Python wrapper around [BorgBackup](https://borgbackup.readthedocs.io) that
automates backups via a simple CLI. Multiple backup profiles live in one
configuration file.

[Repository](https://github.com/8cylinder/cyborg) ·
[Issues](https://github.com/8cylinder/cyborg/issues)

## Requirements

- Python >= 3.11
- [BorgBackup](https://borgbackup.readthedocs.io/en/stable/installation.html)
- [uv](https://docs.astral.sh/uv/) for installation and development
- bash >= 4.4 for bash completions
- bash-completion >= 2.18 for automatic completion loading
- [gitleaks](https://github.com/gitleaks/gitleaks#installing) >= 8.19 to commit
- Linux or macOS

## Installation

Cyborg is installed from source:

```bash
git clone https://github.com/8cylinder/cyborg.git
cd cyborg
make sync
make install
```

`make install` installs the `cyborg` command, generates and installs bash
completions, and builds and installs the man page. `uv tool install .` alone
installs the command but not the man page.

## Quick start

```console
$ cyborg config copy
$ # Edit ~/.config/cyborg/config.ini to add your backup profiles.
$ cyborg extras nas
$ cyborg run nas --dry-run
$ cyborg run nas
```

`cyborg extras nas` prints copy-pasteable `borg init` and restore commands for
the `nas` profile.

## Command reference

```text
cyborg [OPTIONS] COMMAND [ARGS]...
```

Run `cyborg --help` (or `cyborg -h`), `cyborg COMMAND --help` (or `-h`), or
`man cyborg` for the full reference.

| Command | Description |
|---------|-------------|
| `cyborg run NAME [--dry-run]` | Run backup for profile `NAME`, then prune old archives |
| `cyborg prune NAME [--dry-run]` | Prune old archives for profile `NAME` only |
| `cyborg status NAME` | List archives in the repository and show useful commands |
| `cyborg extras NAME` | Print copy-pasteable `borg` commands for profile `NAME` |
| `cyborg config` | Show config search paths and validate the active config |
| `cyborg config copy` | Install the bundled default config template |

`-d` is the short form of `--dry-run` on `run` and `prune`.

Root options must come before the subcommand:

| Option | Description |
|--------|-------------|
| `-h`, `--help` | Show help and exit |
| `--version` | Show the version and exit |
| `--config` | Print the effective `config.ini` path and exit |
| `--completions` | Write a static bash completion script and exit |

## Configuration

The configuration is an INI file named `config.ini`. Cyborg checks these
directories in order and uses the first one that exists:

1. Platform config directory (`~/.config/cyborg` on Linux, via
   `platformdirs`).
2. Legacy directory `~/.cyborg`.
3. Bundled `default_config` inside the installed package.

Print the effective file path with:

```console
$ cyborg --config
/home/user/.config/cyborg/config.ini
```

Each `[section]` is a named profile:

```ini
[nas]
destination: /mnt/nas/backups/myhost
source: /home/user, /etc
exclude: exclude

[offsite]
destination: user@host.repo.borgbase.com:repo
source: /home/user, /etc
exclude: exclude-cloud
passphrase: your-passphrase-here
```

| Key | Required | Description |
|-----|----------|-------------|
| `destination` | yes | Local path or SSH URL of the Borg repository |
| `source` | yes | Comma-separated list of paths to back up |
| `exclude` | yes | Exclude file; relative paths resolve from the config directory |
| `passphrase` | no | Borg repository passphrase |

### Pushover notifications

Optional fatal-error notifications can be sent to
[Pushover](https://pushover.net/). Add a special `[pushover]` section to
`config.ini` (it is not a backup profile):

```ini
[pushover]
token = your-application-api-token
user = your-user-key
```

Create a Pushover application at https://pushover.net/apps to get the API
`token`, and use your user key or a delivery group key for `user`. If either
value is missing, notifications are disabled with a warning.

On a fatal error, cyborg still writes the `CYBORG-ERROR--...` file in `$HOME`
and also sends a detailed Pushover message containing the error, active config
path, profile, destination, source and exclude paths, failing command/return
code/stderr, alert file path, host, user, working directory, arguments, time,
and cyborg version. Passphrases and Pushover credentials are never included in
the diagnostic message or logs. A Pushover/network failure only prints a
warning to stderr and does not change the normal error file or exit code `1`.

Test your Pushover configuration without running a backup:

```bash
cyborg status nas --test-notification
```

The default config directory contains example exclude files (`exclude`,
`exclude-cloud`, `exclude-nas`). Patterns follow
[Borg's exclude syntax](https://borgbackup.readthedocs.io/en/stable/usage/help.html).

Archives are named `{hostname}__{YYYY-MM-DD}__{HH-MM}`. Each `run` prunes with
the retention policy: all archives within 2 days, 14 daily, 4 weekly, 6
monthly, and 1 yearly.

### Automation with cron

Use the `cyborg <command> <profile>` order:

```cron
# Run backup every two hours
0  8,10,12,14,16,18  *  *  *  cyborg run nas >> ~/.config/cyborg/nas.log

# Run remote offsite backup once a day
30 8  *  *  *  cyborg run offsite >> ~/.config/cyborg/offsite.log
```

### Error handling

On fatal errors, cyborg logs the error, creates a file in `~` named
`CYBORG-ERROR--{timestamp}--{!!!...}` so cron jobs leave a visible indicator,
and exits with status 1. If `[pushover]` is configured, it also sends a detailed
Pushover notification as described above.

## Bash completions

Generate the static completion script for the entire command tree:

```console
$ cyborg --completions
/home/user/.local/share/bash-completion/completions/cyborg.bash
To use it in this shell:
  source /home/user/.local/share/bash-completion/completions/cyborg.bash
```

The path is written to stdout; instructions and warnings go to stderr. The
destination is chosen from the first non-empty entry of
`BASH_COMPLETION_USER_DIR`, then `XDG_DATA_HOME`, then `~/.local/share`, with
`bash-completion/completions/cyborg.bash` appended. Rerun `cyborg --completions`
after changing commands or options; the file is generated output and is
overwritten.

Completions require bash >= 4.4. Automatic loading in interactive shells
requires bash-completion >= 2.18. On macOS, `/bin/bash` is version 3.2; install
a newer bash (for example `brew install bash`). zsh is not supported.

## Man page

```console
$ man cyborg
```

`make install` runs `make man` and installs the generated page to
`$XDG_DATA_HOME/man/man1/cyborg.1` (or `~/.local/share/man/man1/cyborg.1`).
Build it alone with `make man`. If `man cyborg` is not found, ensure that
directory is on `MANPATH`.

## Documentation

HTML documentation is not published for this project. The man page is
generated from `docs/cli.md` with Sphinx and `sphinx-click`.

## Development

```bash
make sync        # Install or update dependencies
make hooks       # Install the git secret-scanning hook (once per clone)
make fmt         # Format code
make lint        # Lint and apply safe fixes
make type        # Type-check with ty
make test        # Run tests with coverage
make check       # Run format/lint/type/test/man checks without fixing files
make build       # Build wheel and sdist into dist/
```

`make hooks` sets `core.hooksPath` to `.githooks`, so it must be run once per
clone. `git commit --no-verify` bypasses the local hook; CI runs
`make secrets` as the enforceable gate. `make secrets` scans repository history
with `gitleaks` and needs it installed.

Run a single test, for example:

```bash
uv run pytest tests/test_completions.py -k destination
```

## License

Cyborg is licensed under GPL-2.0-only. See [LICENSE](LICENSE).

Copyright (C) 2026 Sheldon McGrandle

## Contributing and issues

Contributions and bug reports are welcome at
https://github.com/8cylinder/cyborg. Please open an issue at
https://github.com/8cylinder/cyborg/issues before submitting a larger change.
