# Aliases

A dialog that manages named shell commands. The person gives a command or a script a name, saves, and that name runs it in every terminal tab, including the ones already open. Names may start with `!`, with a live list and Tab completion in zsh. Saving goes through a safety check. The shell is zsh or bash on macOS and Linux, and PowerShell on Windows.

![Aliases](preview.png)

## What you see

A dialog, 880×620, on the theme's `popover` color.

- **Header**, 46px, with a bottom border: "Aliases" (15px, semibold), a dim subtitle "Named commands, in every terminal tab", a plain button "Import from Warp", and a dim "Esc" that closes the dialog.
- **Left column**, 290px, with a right border: a search field and a "+ New" button, then a scrolling list. Each row shows the alias name (monospace, 12.5px, semibold), its tags as small pills on `raised`, and below, dim and truncated, the description or the first line of the command. The selected row sits on `selected`; hover is `hover`. With no aliases: "No aliases yet. Fill in the form and save."
- **Right column**, the form: Name (monospace), "Command or script" (a 9-row monospace textarea), a dim hint line, then Description and Tags (220px) side by side. Below them come messages, then a footer with "Delete" (only when editing, in the `blocked` color) on the left and the primary button on the right.
- **Hint line**: with no parameters it explains `{{name}}` and `{{name:default}}`; once the command has parameters it shows the call, e.g. `Usage: !deploy <env> [tag=latest]`.
- **Messages**: errors in bordered boxes in `blocked`, warnings in `ansi3`, and a plain muted status line.

Fields are 32px high, 7px radius, `input` border, `background` fill. Buttons are 30px high; the primary one uses `solid` / `solid_foreground`.

## How it behaves

- Opening focuses Name. Clicking a row loads it into the form and focuses the command. "+ New" clears the form.
- Search filters by name, command, description and tags as you type.
- The primary button reads "Create alias" for a new one and "Save" when editing. Clicking it shows "Checking…" (about 2 seconds: a real shell is asked whether the name exists).
- Errors block the save. Warnings alone turn the button into "Save anyway"; a second click saves. Editing any field clears the messages and that state.
- After a save: "“name” saved. It works in every terminal from its next prompt."
- Delete asks once more ("Confirm delete") before removing.
- "Import from Warp" imports the Warp Drive workflows that have an alias, then reports what came in and lists each skipped one with its reason as a warning.
- Enter in the Name field saves. Esc closes.

In the terminal (not drawn by the mod, but part of the build):

- Each alias is a shell function. A one-line command without parameters gets extra arguments appended, like a plain alias.
- `{{name}}` parameters are positional in order of first appearance. A missing one with a default takes it; without a default it is asked for (`name: `), and an empty answer fails with status 1.
- In zsh, typing `!` at an empty prompt lists the aliases with descriptions below the prompt, the list narrows on each key, Tab completes to the common prefix or the full name plus a space, and Enter on `!name` runs the alias.
- Open shells reload the aliases at their next prompt.
- In PowerShell, `!name` is a command like any other: Enter runs it and Tab completes it, with no live list. A required parameter left empty stops the line with an error (`!deploy: missing env`).

## Built from

- `mods/aliases/mod.json`: `"place": "none"`, a dialog overlay 880×620, and one palette entry, "Terminal aliases…", running `mod.open {name: "aliases"}`.
- `mods/aliases/main.js`: one `View`. Uses `InputState`/`Input`, `TextareaState`/`Textarea`, `v_flex`/`h_flex` from `gpui-base`; `exec`, `appHome`, `theme`, `settings`, `props`, `closeOverlay`, `checking`, `window` from `herdr`. It keeps no data of its own: every action is `exec("python3", [appHome() + "/mods/aliases/alias_tool.py", ...])`, and the JSON it prints is the state. On Windows (`window()?.platform`) the Python is the first of `py -3`, `python`, `python3` that prints `True` for `sys.version_info >= (3, 9)`, asked once per dialog.
- `mods/aliases/alias_tool.py`: Python 3.9+, standard library only. Subcommands `list`, `check`, `save`, `remove`, `install`, `import-warp`. Always prints JSON, in UTF-8; exits 0, 1 (errors) or 2 (warnings, needs `--force`). `os.name == "nt"` picks the PowerShell side.
- Files it writes, in `~/.config/herdr-aliases/` (mode 700, files 600, written atomically):
  - `aliases.json`: the source of truth, `{version, aliases: [{name, command, description, tags}]}`.
  - `fn/<name>.sh`: one alias's body, with the parameter preamble.
  - `aliases.sh`: one function per alias, `function NAME { . fn/NAME.sh "$@"; }`, plus arrays of names and descriptions.
  - `init.sh`: loads `aliases.sh` and re-sources it from a `precmd` hook (`PROMPT_COMMAND` in bash) when its mtime changes.
  - `init.zsh`: the zle widgets for `!`.
- One line appended to `~/.zshrc` / `~/.bashrc`, marked `# herdr-aliases`.
- On Windows, in the same folder and written with a UTF-8 BOM:
  - `fn/<name>.ps1`: the body. Each parameter is `$_p_name`, read from `$args` by position; what is left stays in `$args`.
  - `aliases.ps1`: removes the functions of the last load, then one `function:global:NAME` per alias, `{ . 'fn\NAME.ps1' @args }`, plus arrays of names and descriptions.
  - `init.ps1`: loads `aliases.ps1` and wraps the `prompt` function once, to load it again when its `LastWriteTimeUtc` changes.
  - `profiles.json`: the profiles the last install found, so that `list` starts no PowerShell.
  - One line, marked `# herdr-aliases`, appended to `$PROFILE.CurrentUserAllHosts` of each PowerShell found (`pwsh`, `powershell`), in the encoding the file already has.
- Checks on save: name pattern `^!?[A-Za-z_][A-Za-z0-9_-]*$`; reserved words; duplicates; what the name already is in an interactive shell (`zsh -ic 'whence -w'`); empty command; malformed `{{…}}`; the alias calling itself; a list of dangerous patterns; secret patterns; and `$SHELL -n` on the generated body.
- The same checks on Windows: PowerShell's keywords are reserved too; the name is looked up with `Get-Command`, with the profile loaded; the dangerous list gains PowerShell's own (`Remove-Item -Recurse`, `irm … | iex`, `Invoke-Expression`, `-EncodedCommand`, `Set-ExecutionPolicy`, writes to `$PROFILE`, `reg delete`); the body goes through `[System.Management.Automation.Language.Parser]::ParseFile`; and an execution policy of `Restricted` or `AllSigned` is a warning.
- Programs it runs: `python3`, the person's shell, `stat`. On Windows: `py` or `python`, and `pwsh` and `powershell`. Warp import reads Warp's `warp.sqlite` read-only.
- `mods/aliases/test_alias_tool.py`: the tests, run in a temporary folder. `mods/aliases/test_alias_tool_windows.py`: the same on Windows, in each PowerShell installed.
- `skill/herdr-alias/SKILL.md`: an optional Claude Code skill that drives the same script.

## Watch out

- **Bodies live in their own files.** Putting the command text inside `name() { … }` lets a stray `}` end the function, so the rest would run in every shell at load time. Sourcing `fn/<name>.sh` from the function contains it, keeps `cd`, `export` and `return` working in the current shell, and limits a syntax error to that alias.
- **`!name` is history expansion in zsh.** The function is literally named `!name`; an `accept-line` wrapper escapes the buffer (`\!name`) only when the first word is one of the aliases, so `!!` and `!$` keep working. It calls `.accept-line` directly: chain it if another plugin wraps Enter.
- **bash cannot call `!name`.** Those definitions are guarded by `$ZSH_VERSION`.
- **The live list uses the `line-pre-redraw` hook** and `zle -M`, not a wrapped `self-insert`, so it does not fight autosuggestion or highlighting plugins. Remember the last shown prefix to avoid redrawing forever.
- **Tab falls through** to whatever was bound to `^I` before; capture it once and never capture your own widget.
- **zsh files must stay out of `init.sh`**: bash reads that file too.
- **Pass values as `--key=value`.** A command starting with `-` would otherwise be read as an option.
- **"Save anyway" must come from a save that returned warnings**, not from any warning on screen: import results are shown as warnings too.
- `exec` defaults to a 30-second timeout; the import needs longer (each alias costs an interactive shell lookup).
- `init()` runs during `herdr-app check`: return before the first `exec` when `checking()`.
- Parameters become unquoted `${var}`; they do not expand inside single quotes.
- The danger list is pattern matching. It warns; it does not sandbox.
- Warp's database schema is undocumented: workflows are JSON rows in `workflows`, aliases are in a `generic_string_objects` row with `storage_key` `WorkflowAliases`, folders and trash state are in `object_metadata`. On Windows the file is `AppData/Local/warp/Warp/data/warp.sqlite`; open it through `pathlib.Path(...).as_uri()`, since a drive letter breaks a hand-built `file:` URI.

On Windows:

- **`python3` is usually the Microsoft Store's stub.** It starts, prints an invitation to install Python and exits 9009, so "it ran" proves nothing: ask each candidate for its version.
- **`!name` needs nothing in PowerShell.** It parses as a command name, and command completion finds it. Don't port the zsh widgets.
- **An alias wins over a function, and Windows PowerShell 5.1 can't remove a built-in one from inside a function**, which is where a reload runs: all its aliases are `AllScope`, and `Remove-Item alias:gp -Force` there removes a copy. Point the alias at a second function instead (`Set-Alias -Scope Global -Force -Option AllScope`), remember what it pointed to, and put it back when the alias is deleted.
- **`Remove-Item function:global:NAME` does nothing, silently.** The plain `function:NAME` removes the global function from any scope. Never let the name be empty: `function:` is every function.
- **`.ps1` files need a BOM.** Without one, 5.1 reads them in the system's code page and accents break.
- **Curly quotes end a single-quoted string in PowerShell.** Double `‘ ’ ‚ ‛` as well as `'` when quoting a description or a default.
- **Extra arguments (`@args`) are appended only where the line ends in a command.** After an expression, an assignment or a block they are a syntax error.
- **Start PowerShell with `CREATE_NO_WINDOW`.** The script runs without a console under Herdr, and each child would open a window.
- **Print JSON as UTF-8** (`sys.stdout.reconfigure`) and open every file with an explicit encoding: Python on Windows defaults to the code page.
- **The prompt wrapper must hand `$?` and `$LASTEXITCODE` on** to the prompt it wraps, or a theme's error mark is always green: read both first, and write an ignored error before calling it when `$?` was false.
- **Ask each PowerShell for its profile path.** `Documents` may be redirected, and 5.1 and 7 use different folders.
- `HERDR_ALIASES_RC` lists files separated by `os.pathsep`: a Windows path has a `:` in it.

## Done when

- `herdr-app check mods/aliases` passes and `python3 mods/aliases/test_alias_tool.py` prints `ok` (on Windows, `py -3 mods\aliases\test_alias_tool_windows.py` prints `ok` and the names of the PowerShells it ran in).
- The palette shows "Terminal aliases…" and it opens the dialog.
- Saving `!hi` with `echo hi {{who:world}}` and then typing `!hi` and `!hi you` in a tab that was already open prints `hi world` and `hi you`.
- Typing `!` at an empty zsh prompt lists the aliases; `!h` + Tab completes to `!hi `.
- `!!` still recalls the previous command.
- Saving `rm -rf ~/` shows a warning and "Save anyway"; saving `if then` shows a syntax error and cannot be forced.
- Deleting an alias makes it unknown in open tabs at their next prompt.
- On Windows, in both `powershell` and `pwsh`: saving `!hi` with `Write-Host hi {{who:world}}` and typing `!hi` and `!hi you` in a tab that was already open prints `hi world` and `hi you`; `!h` + Tab completes to `!hi`; saving `gl` with `Write-Host ours` (after "Save anyway") makes `gl` print `ours`, and deleting it brings `Get-Location` back; saving `Remove-Item -Recurse -Force C:\build` shows a warning, and `if (` a syntax error that cannot be forced.
