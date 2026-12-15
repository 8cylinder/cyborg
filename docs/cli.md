# Command reference

## SYNOPSIS

`cyborg [OPTIONS] COMMAND [ARGS]...`

## DESCRIPTION

Cyborg is a Python CLI wrapper around BorgBackup. It runs backups and prunes
using profiles defined in `config.ini`.

## OPTIONS

Root options must appear before the subcommand:

- `-h`, `--help` — show help and exit.
- `--version` — show the version and exit.
- `--config` — print the effective `config.ini` path and exit.
- `--completions` — write a static bash completion script and exit.

Run options take `-d`, `--dry-run` to simulate without changing the
repository. Command help supports both `-h` and `--help`.

## COMMANDS

The full command and option reference is generated from the Click command
tree:

```{eval-rst}
.. click:: cyborg.cli:main
   :prog: cyborg
   :nested: full
```

## FILES

- `~/.config/cyborg/config.ini` — default per-user configuration file.
- `~/.cyborg/config.ini` — legacy configuration directory, used if present.
- `src/cyborg/default_config/` — bundled fallback configuration directory.
- `~/.local/share/bash-completion/completions/cyborg.bash` — generated
  bash completion script (or under `BASH_COMPLETION_USER_DIR` or
  `XDG_DATA_HOME` when set).
- `~/.local/share/man/man1/cyborg.1` — man page installed by `make install`
  (or under `XDG_DATA_HOME` when set).

## ENVIRONMENT

- `BASH_COMPLETION_USER_DIR` — first non-empty colon-separated entry sets the
  base directory for generated bash completions.
- `XDG_DATA_HOME` — fallback base directory for completions and the man page.
- `XDG_CONFIG_HOME` — governs the platform config directory via
  `platformdirs`.
- `HOME` — locates legacy config, fallback data directories, and error alert
  files.
- `BORG_PASSPHRASE` — set on Borg commands when a profile has a passphrase.

Bash completions require bash >= 4.4; auto-loading requires
bash-completion >= 2.18. On macOS, `/bin/bash` is 3.2; install a newer bash
(for example with `brew install bash`). zsh is not supported.

## SEE ALSO

- BorgBackup documentation: https://borgbackup.readthedocs.io
- Cyborg repository: https://github.com/8cylinder/cyborg
