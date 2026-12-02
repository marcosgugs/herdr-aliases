# Aliases for Herdr

A [Herdr](https://herdr.dev) mod that manages named shell commands, like Warp Drive's workflow aliases. Give a command or a script a name in a dialog, and that name works in every terminal tab, including the ones already open.

![Aliases](preview.png)

- **Parameters.** `{{env}}` is required and is asked for in the terminal when missing; `{{tag:latest}}` has a default. Call it as `!deploy stg v2`.
- **`!` prefix.** A name may start with `!` (`!gpl`), so it never clashes with a real command. Typing `!` at an empty prompt lists your aliases, the list narrows as you type, and Tab completes. zsh only.
- **Safety check.** Saving blocks invalid names, syntax errors and self-calling aliases, and asks for a second click on dangerous commands (`rm -rf ~`, `curl | sh`, `sudo`, force pushes, plain-text secrets) or names that shadow something in your shell.
- **Warp import.** One button brings in your Warp Drive workflows that have an alias.
- **Agent skill.** An optional skill lets Claude Code create aliases through the same check.

## Requirements

- Herdr, `python3` (3.9+), zsh or bash.
- The `!` prefix and its completion need zsh. Plain names work in both.

## What it touches

Read this before installing: the mod runs programs and changes your shell setup.

- It runs `python3 mods/aliases/alias_tool.py`, which starts your shell to check names and syntax.
- On the first save it appends one line, marked `# herdr-aliases`, to `~/.zshrc` (and to `~/.bashrc` if you have one).
- Your aliases live in `~/.config/herdr-aliases/`. `aliases.json` is the source of truth and the one file to keep in your dotfiles; the rest is generated.
- In zsh it wraps Enter and Tab, only for lines that start with `!`.
- "Import from Warp" reads Warp's local database. On macOS the system asks before Herdr may read another app's data.
- No network access.

## Install

Ask your agent inside Herdr to add `github.com/marcosgugs/herdr-aliases`, or do it by hand:

```sh
git clone https://github.com/marcosgugs/herdr-aliases
cp -R herdr-aliases/mods/aliases ~/.config/herdr-app/mods/
herdr-app check ~/.config/herdr-app/mods/aliases
```

Open it from the command palette: **Terminal aliases…**. New shells pick the aliases up by themselves; in tabs that were already open, run `source ~/.zshrc` once.

For the Claude Code skill:

```sh
cp -R herdr-aliases/skill/herdr-alias ~/.claude/skills/
```

## Command line

The dialog and the skill both call the same script, and you can too:

```sh
T=~/.config/herdr-app/mods/aliases/alias_tool.py
python3 $T list
python3 $T save --name='!gpl' --command='git pull --rebase {{remote:origin}}' --tags=git
python3 $T remove --name='!gpl'
python3 $T import-warp
```

It prints JSON and exits 0 (ok), 1 (errors) or 2 (warnings; add `--force` to save anyway).

## Limits

- A `!name` alias only works as the first word of a line. `echo hi && !gpl` is still zsh history expansion.
- In history, a `!name` call shows as `\!name`.
- `{{param}}` does not expand inside single quotes.
- The safety check matches known patterns. It is a seatbelt, not a sandbox: read what you save.
- Another zsh plugin that wraps Enter may conflict with the `!` handling.
- The Warp importer reads an undocumented database and may break when Warp changes it.

## Uninstall

Delete `~/.config/herdr-app/mods/aliases` and `~/.config/herdr-aliases`, and remove the `# herdr-aliases` line from your rc file.

## Tests

```sh
python3 mods/aliases/test_alias_tool.py
```

MIT licensed.
