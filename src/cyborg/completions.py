"""Generate and install static bash completions for cyborg."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from importlib.metadata import version as package_version
from pathlib import Path

import click

_Kind = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class _OptionSpec:
    """Completion metadata for one option on a command."""

    names: tuple[str, ...]
    takes_value: bool
    kinds: tuple[_Kind, ...]


@dataclass(frozen=True)
class _ArgumentSpec:
    """Completion metadata for one positional argument."""

    nargs: int
    kinds: tuple[_Kind, ...]


@dataclass(frozen=True)
class _CommandInfo:
    """Completion metadata for one command in the tree."""

    cmd_id: int
    command: click.Command
    options: tuple[_OptionSpec, ...]
    arguments: tuple[_ArgumentSpec, ...]
    children: tuple[tuple[str, int], ...]


def _kind_for_type(param_type: click.ParamType) -> _Kind:
    """Map a Click parameter type to a bash completion kind."""
    if isinstance(param_type, click.Choice):
        return ("choice", tuple(str(choice) for choice in param_type.choices))
    if isinstance(param_type, click.Path):
        if not param_type.file_okay:
            return ("dirs", ())
        return ("files", ())
    if isinstance(param_type, click.File):
        return ("files", ())
    return ("none", ())


def _value_kinds(param: click.Parameter) -> tuple[_Kind, ...]:
    """Return one completion kind for each value the parameter consumes."""
    param_type = param.type
    if isinstance(param_type, click.Tuple):
        return tuple(_kind_for_type(t) for t in param_type.types)
    nargs = param.nargs if param.nargs > 0 else 1
    return tuple(_kind_for_type(param_type) for _ in range(nargs))


def _param_hidden(param: click.Parameter) -> bool:
    """Return whether a Click parameter is hidden."""
    return bool(getattr(param, "hidden", False))


def _make_context(
    command: click.Command,
    info_name: str,
    parent: click.Context | None = None,
) -> click.Context:
    """Create a context that honors the command's context settings."""
    settings = dict(command.context_settings)
    return click.Context(
        command, info_name=info_name, parent=parent, **settings
    )


def _command_details(
    command: click.Command, ctx: click.Context
) -> tuple[tuple[_OptionSpec, ...], tuple[_ArgumentSpec, ...]]:
    """Extract completion metadata from a Click command."""
    options: list[_OptionSpec] = []
    arguments: list[_ArgumentSpec] = []
    for param in command.get_params(ctx):
        if isinstance(param, click.Option):
            if _param_hidden(param):
                continue
            names = tuple([*param.opts, *param.secondary_opts])
            is_flag = bool(param.is_flag)
            is_count = bool(getattr(param, "count", False))
            takes_value = not is_flag and not is_count and param.nargs > 0
            options.append(
                _OptionSpec(
                    names=names,
                    takes_value=takes_value,
                    kinds=_value_kinds(param) if takes_value else (),
                )
            )
        elif isinstance(param, click.Argument):
            if _param_hidden(param):
                continue
            arguments.append(
                _ArgumentSpec(nargs=param.nargs, kinds=_value_kinds(param))
            )
    return tuple(options), tuple(arguments)


def _collect_commands(
    command: click.Command, prog_name: str
) -> dict[int, _CommandInfo]:
    """Walk the command tree and assign numeric IDs to every command."""
    infos: dict[int, _CommandInfo] = {}
    next_id = 1

    def walk(
        cmd: click.Command,
        cmd_id: int,
        info_name: str,
        parent: click.Context | None,
    ) -> None:
        nonlocal next_id
        ctx = _make_context(cmd, info_name, parent)
        options, arguments = _command_details(cmd, ctx)
        children: list[tuple[str, int]] = []
        if isinstance(cmd, click.Group):
            for child_name, child in cmd.commands.items():
                if bool(getattr(child, "hidden", False)):
                    continue
                child_id = next_id
                next_id += 1
                children.append((child_name, child_id))
                walk(child, child_id, child_name, ctx)
        infos[cmd_id] = _CommandInfo(
            cmd_id=cmd_id,
            command=cmd,
            options=options,
            arguments=arguments,
            children=tuple(children),
        )

    walk(command, 0, prog_name, None)
    return infos


def _sanitize_name(name: str) -> str:
    """Turn an app name into a bash-safe function name component."""
    sanitized = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return sanitized or "app"


def _bash_call(kind: _Kind, prefix: str) -> str:
    """Return the bash statement that completes one value of a kind."""
    kind_name, values = kind
    if kind_name == "choice":
        quoted = " ".join(shlex.quote(value) for value in values)
        if quoted:
            return f'{prefix}_comp_words "$cur" {quoted}'
        return ":"
    if kind_name == "files":
        return f'{prefix}_comp_files "$cur"'
    if kind_name == "dirs":
        return f'{prefix}_comp_dirs "$cur"'
    return ":"


def _emit_case_body(
    kinds: tuple[_Kind, ...], prefix: str, indent: str
) -> list[str]:
    """Emit one case arm per value position for a parameter."""
    lines: list[str] = []
    for pos, kind in enumerate(kinds):
        lines.append(f"{indent}{pos}) {_bash_call(kind, prefix)} ;;")
    return lines


def _emit_script(
    infos: dict[int, _CommandInfo],
    prog_name: str,
    version: str,
) -> str:
    """Build the complete bash completion script."""
    safe = _sanitize_name(prog_name)
    prefix = f"_{safe}"
    root_func = f"{prefix}_complete"
    lines: list[str] = [
        f"# Bash completion for {prog_name} (version {version})",
        f"# Generated by `{prog_name} --completions`. Do not edit;",
        "# this file is overwritten when completions are regenerated.",
        "",
        f"{prefix}_comp_words() {{",
        '    local cur="$1"',
        "    shift",
        "    COMPREPLY=()",
        "    local choice",
        '    for choice in "$@"; do',
        '        if [[ "$choice" == "$cur"* ]]; then',
        '            COMPREPLY+=("$choice")',
        "        fi",
        "    done",
        "}",
        "",
        f"{prefix}_comp_fallback() {{",
        '    local cur="$1"',
        '    local flag="$2"',
        "    local line",
        "    COMPREPLY=()",
        "    while IFS= read -r line; do",
        '        COMPREPLY+=("$line")',
        '    done < <(compgen "$flag" -- "$cur")',
        "}",
        "",
        f"{prefix}_comp_files() {{",
        '    local cur="$1"',
        "    if declare -F _filedir >/dev/null 2>&1; then",
        "        _filedir",
        "    else",
        f'        {prefix}_comp_fallback "$cur" -f',
        "    fi",
        "}",
        "",
        f"{prefix}_comp_dirs() {{",
        '    local cur="$1"',
        "    if declare -F _filedir >/dev/null 2>&1; then",
        "        _filedir -d",
        "    else",
        f'        {prefix}_comp_fallback "$cur" -d',
        "    fi",
        "}",
        "",
    ]

    ordered = [infos[key] for key in sorted(infos)]

    for info in ordered:
        cmd_id = info.cmd_id
        optval_func = f"{prefix}_cmd_{cmd_id}_optval"
        arg_func = f"{prefix}_cmd_{cmd_id}_arg"
        value_options = [opt for opt in info.options if opt.takes_value]

        if value_options:
            lines.extend(
                [
                    f"{optval_func}() {{",
                    '    local opt="$1"',
                    '    local pos="$2"',
                    '    local cur="$3"',
                    "    COMPREPLY=()",
                    '    case "$opt" in',
                ]
            )
            for opt_spec in value_options:
                pattern = "|".join(shlex.quote(name) for name in opt_spec.names)
                lines.append(f"        {pattern})")
                lines.append('            case "$pos" in')
                lines.extend(
                    _emit_case_body(opt_spec.kinds, prefix, "                ")
                )
                lines.append("            esac")
                lines.append("            ;;")
            lines.extend(["    esac", "}", ""])

        if info.arguments:
            lines.extend(
                [
                    f"{arg_func}() {{",
                    '    local pos="$1"',
                    '    local cur="$2"',
                    "    COMPREPLY=()",
                ]
            )
            explicit: dict[int, _Kind] = {}
            vararg: tuple[int, tuple[_Kind, ...]] | None = None
            cursor = 0
            for arg in info.arguments:
                if arg.nargs == -1:
                    vararg = (cursor, arg.kinds)
                    break
                count = arg.nargs if arg.nargs > 0 else 1
                kinds = arg.kinds
                for offset in range(count):
                    kind = kinds[offset] if offset < len(kinds) else kinds[-1]
                    explicit[cursor] = kind
                    cursor += 1
            if vararg is not None:
                start_pos, kinds = vararg
                lines.append(f"    if (( pos >= {start_pos} )); then")
                if len(kinds) == 1:
                    lines.append(f"        {_bash_call(kinds[0], prefix)}")
                else:
                    lines.append(
                        f"        local rel=$(( (pos - {start_pos})"
                        f" % {len(kinds)} ))"
                    )
                    lines.append('        case "$rel" in')
                    lines.extend(_emit_case_body(kinds, prefix, "            "))
                    lines.append("        esac")
                lines.extend(["        return 0", "    fi"])
            if explicit:
                lines.append('    case "$pos" in')
                for pos in sorted(explicit):
                    lines.append(
                        f"        {pos}) {_bash_call(explicit[pos], prefix)} ;;"
                    )
                lines.append("    esac")
            lines.extend(["}", ""])

        func_name = root_func if cmd_id == 0 else f"{prefix}_cmd_{cmd_id}"
        lines.append(f"{func_name}() {{")
        if cmd_id == 0:
            lines.append("    local start=1")
        else:
            lines.append('    local start="$1"')
        lines.extend(
            [
                '    local cur="${COMP_WORDS[COMP_CWORD]}"',
                "    local word i",
                "    local no_opts=0",
                "    local pos=0",
                '    local pending_opt=""',
                "    local pending_pos=0",
                "    local pending_left=0",
                "",
                "    for (( i=start; i<COMP_CWORD; i++ )); do",
                '        word="${COMP_WORDS[i]}"',
                "        if (( pending_left > 0 )); then",
                "            pending_left=$((pending_left - 1))",
                "            pending_pos=$((pending_pos + 1))",
                "            if (( pending_left == 0 )); then",
                '                pending_opt=""',
                "                pending_pos=0",
                "            fi",
                "            continue",
                "        fi",
                "        if (( no_opts == 0 )); then",
                '            if [[ "$word" == "--" ]]; then',
                "                no_opts=1",
                "                continue",
                "            fi",
                '            if [[ "$word" == -* && "$word" != "-" ]]; then',
            ]
        )
        if value_options:
            lines.append('                case "$word" in')
            for opt_spec in value_options:
                pattern = "|".join(shlex.quote(name) for name in opt_spec.names)
                nargs = len(opt_spec.kinds) or 1
                lines.append(f"                    {pattern})")
                lines.append('                        pending_opt="$word"')
                lines.append("                        pending_pos=0")
                lines.append(f"                        pending_left={nargs}")
                lines.append("                        ;;")
            lines.append("                esac")
        lines.extend(
            [
                "                continue",
                "            fi",
                "        fi",
            ]
        )
        if info.children:
            lines.append("        if (( no_opts == 0 )); then")
            lines.append('            case "$word" in')
            for child_name, child_id in info.children:
                pattern = shlex.quote(child_name)
                lines.append(f"                {pattern})")
                lines.append(
                    f"                    {prefix}_cmd_{child_id} $((i + 1))"
                )
                lines.append("                    return 0")
                lines.append("                    ;;")
            lines.append("            esac")
            lines.append("        fi")
        lines.extend(
            [
                "        pos=$((pos + 1))",
                "    done",
                "",
                "    if (( pending_left > 0 )); then",
            ]
        )
        if value_options:
            lines.append(
                f'        {optval_func} "$pending_opt" "$pending_pos" "$cur"'
            )
        lines.extend(["        return 0", "    fi", ""])

        if value_options:
            lines.extend(
                [
                    "    if (( no_opts == 0 )) &&"
                    ' [[ "$cur" == -* && "$cur" == *=* ]]; then',
                    '        local eqopt="${cur%%=*}"',
                    '        local eqval="${cur#*=}"',
                    '        cur="$eqval"',
                    f'        {optval_func} "$eqopt" "0" "$cur"',
                    "        local -a prefixed=()",
                    "        local item",
                    '        for item in "${COMPREPLY[@]}"; do',
                    '            prefixed+=("${eqopt}=${item}")',
                    "        done",
                    '        COMPREPLY=("${prefixed[@]}")',
                    "        compopt -o nospace 2>/dev/null || true",
                    "        return 0",
                    "    fi",
                    "",
                ]
            )

        option_names: list[str] = []
        for opt_spec in info.options:
            for name in opt_spec.names:
                if name not in option_names:
                    option_names.append(name)
        if option_names:
            lines.append(
                '    if (( no_opts == 0 )) && [[ "$cur" == -* ]]; then'
            )
            quoted_names = " ".join(shlex.quote(name) for name in option_names)
            lines.append(f'        {prefix}_comp_words "$cur" {quoted_names}')
            lines.extend(["        return 0", "    fi", ""])

        if info.children:
            lines.append("    if (( no_opts == 0 )); then")
            child_names = " ".join(
                shlex.quote(name) for name, _child_id in info.children
            )
            lines.append(f'        {prefix}_comp_words "$cur" {child_names}')
            lines.extend(["        return 0", "    fi", ""])

        if info.arguments:
            lines.append(f'    {arg_func} "$pos" "$cur"')
        else:
            lines.append("    COMPREPLY=()")
        lines.extend(["}", ""])

    lines.extend(
        [
            "complete -o nosort -o bashdefault -o default"
            f" -F {root_func} {shlex.quote(prog_name)}",
            "",
        ]
    )
    return "\n".join(lines)


def generate_bash(group: click.Group, prog_name: str, version: str) -> str:
    """Return the complete bash completion script."""
    infos = _collect_commands(group, prog_name)
    return _emit_script(infos, prog_name, version)


def completion_path(prog_name: str) -> Path:
    """Return the absolute path for the bash completion file."""
    base: Path | None = None
    user_dir = os.environ.get("BASH_COMPLETION_USER_DIR", "")
    if user_dir:
        first = next((part for part in user_dir.split(":") if part), None)
        if first:
            base = Path(first).expanduser()
    if base is None:
        xdg_data = os.environ.get("XDG_DATA_HOME", "")
        if xdg_data:
            base = Path(xdg_data).expanduser()
        else:
            base = Path.home() / ".local" / "share"
    target = base / "bash-completion" / "completions" / f"{prog_name}.bash"
    return target.resolve()


def _bash_version(bash: str) -> tuple[int, int] | None:
    """Ask bash for its BASH_VERSINFO major and minor version."""
    try:
        result = subprocess.run(
            [
                bash,
                "-c",
                'printf "%s.%s" "${BASH_VERSINFO[0]}" "${BASH_VERSINFO[1]}"',
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    parts = result.stdout.strip().split(".")
    if len(parts) < 2:
        return None
    try:
        return (int(parts[0]), int(parts[1]))
    except ValueError:
        return None


def _warn_bash_requirements() -> None:
    """Warn on stderr when bash is missing or older than 4.4."""
    bash = shutil.which("bash")
    if bash is None:
        click.echo(
            "warning: bash was not found; completions require bash >= 4.4.",
            err=True,
        )
        return
    version = _bash_version(bash)
    if version is None:
        click.echo(
            "warning: could not determine the bash version;"
            " completions require bash >= 4.4.",
            err=True,
        )
        return
    if version < (4, 4):
        click.echo(
            f"warning: bash {version[0]}.{version[1]} found;"
            " completions require bash >= 4.4.",
            err=True,
        )


def install_bash_completion(
    group: click.Group, prog_name: str, version: str
) -> Path:
    """Write the script, print its path, and return the path."""
    target = completion_path(prog_name)
    target.parent.mkdir(parents=True, exist_ok=True)
    script = generate_bash(group, prog_name, version)

    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", text=True
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(script)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    click.echo(str(target))
    click.echo(
        f"To use it in this shell:\n  source {shlex.quote(str(target))}",
        err=True,
    )
    click.echo(
        "Completions require bash >= 4.4 and are not supported from zsh."
        " On macOS, /bin/bash is 3.2; install a newer bash, for example"
        " with `brew install bash`.",
        err=True,
    )
    _warn_bash_requirements()
    return target


def completions_callback(
    ctx: click.Context, _param: click.Parameter, value: bool
) -> None:
    """Install completions for the root command and exit."""
    if not value or ctx.resilient_parsing:
        return
    group = ctx.command
    if not isinstance(group, click.Group):
        raise click.ClickException("--completions requires a command group")
    info_name = ctx.info_name or "cyborg"
    install_bash_completion(group, info_name, package_version("cyborg"))
    ctx.exit()
