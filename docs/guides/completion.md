# Shell completion

`logforge completion SHELL` prints a completion script to stdout. It writes no
files and edits no rc files — you decide where it goes.

```console
$ logforge completion --help
Usage: logforge completion [OPTIONS] {bash|zsh|fish}
```

Only those three are supported. Anything else is a usage error (exit 2):

```console
$ logforge completion powershell
Error: Invalid value for '{bash|zsh|fish}': 'powershell' is not one of 'bash', 'zsh', 'fish'.
```

## Install

=== "zsh"

    ```bash
    logforge completion zsh > ~/.logforge-complete.zsh
    echo 'source ~/.logforge-complete.zsh' >> ~/.zshrc
    exec zsh
    ```

    The script starts with `#compdef logforge` and ends by calling
    `compdef _logforge_completion logforge`, so it works both as an autoloaded
    `_logforge` file in your `$fpath` and as something you `source`.

=== "bash"

    ```bash
    logforge completion bash > ~/.logforge-complete.bash
    echo 'source ~/.logforge-complete.bash' >> ~/.bashrc
    exec bash
    ```

    Needs **bash 4.4 or newer** and the `bash-completion` package. See the macOS
    note below.

=== "fish"

    ```bash
    logforge completion fish > ~/.config/fish/completions/logforge.fish
    ```

    Fish autoloads anything in that directory; no rc edit and no reload needed.

Regenerate the script after upgrading LogForge. It is a static snapshot of the
command tree at the moment you ran it — a new subcommand will not appear until
you re-run `logforge completion`.

## The macOS bash trap

macOS ships bash 3.2 (2007, licence reasons). The script Click emits needs 4.4,
and it tells you so — on **stderr**, while still printing the script on stdout:

```console
$ logforge completion bash > out.bash
Shell completion is not supported for Bash versions older than 4.4.
$ bash --version | head -1
GNU bash, version 3.2.57(1)-release (arm64-apple-darwin25)
```

Note the exit code is still `0` and `out.bash` is still a complete, non-empty
script. A redirect into `~/.bashrc` will therefore "succeed" and simply never
work. Either use zsh (the macOS default since Catalina) or install a modern bash:

```bash
brew install bash
```

## What actually completes

Verified against this version, using Click's completion protocol directly:

| You type | Completes | |
|---|---|---|
| `logforge <TAB>` | subcommand names, with help text | yes |
| `logforge generate --for<TAB>` | `--format`, `--format-option`, `--format-options`, `--force` | yes |
| `logforge completion <TAB>` | `bash`, `zsh`, `fish` | yes |
| `logforge generate -f <TAB>` | nothing | **no** |
| `logforge generate --config <TAB>` | nothing (not even filenames) | **no** |

Option *names* complete everywhere; option *values* mostly do not. `completion
SHELL` works because it is a `click.Choice`. `--format` validates its value with
a callback instead, which produces a good error message but gives the shell
nothing to offer:

```console
$ logforge generate -f jsonl
Error: Invalid value for '--format' / '-f': Unknown format 'jsonl'. Available: standard, json, apache_common, apache_combined, nginx, syslog, csv, logfmt, gelf, cef, custom.
```

Until value completion is wired up, `logforge list-formats` is the lookup.

## Checking it without restarting your shell

The scripts are thin wrappers around an environment-variable protocol, so you can
test completion without sourcing anything:

```console
$ env COMP_WORDS="logforge gen" COMP_CWORD=1 _LOGFORGE_COMPLETE=bash_complete logforge
plain,generate
```

If that prints candidates but your shell does not, the problem is your rc file or
`bash-completion`, not LogForge.
