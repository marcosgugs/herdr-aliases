#!/usr/bin/env python3
"""Shell aliases managed by Herdr's "aliases" mod and by the herdr-alias agent skill.

The one place that validates and writes. Source of truth: ~/.config/herdr-aliases/aliases.json.
From it come aliases.sh (one function per alias) and fn/<name>.sh (each alias's body).
On Windows the shell is PowerShell: aliases.ps1, fn/<name>.ps1 and a line in its profile.
Always prints JSON. Exit 0 = ok, 1 = errors, 2 = warnings that need --force.
"""
import argparse
import glob
import json
import os
import pathlib
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile

WIN = os.name == "nt"
EXT = ".ps1" if WIN else ".sh"
HOME = os.path.expanduser("~")
DIR = os.environ.get("HERDR_ALIASES_DIR") or os.path.join(HOME, ".config", "herdr-aliases")
STORE = os.path.join(DIR, "aliases.json")
OUT = os.path.join(DIR, "aliases" + EXT)
INIT = os.path.join(DIR, "init" + EXT)
INIT_ZSH = os.path.join(DIR, "init.zsh")
PROFILES = os.path.join(DIR, "profiles.json")  # Windows: the PowerShell profiles the last install() found
FN = os.path.join(DIR, "fn")
MARK = "# herdr-aliases"

# A leading "!" is optional (zsh only): !gpl never clashes with an existing command.
NAME_RE = re.compile(r"^!?[A-Za-z_][A-Za-z0-9_-]*$")
PARAM_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?::([^}]*))?\}\}")
# Words that break the shell (or your day) when they become a function.
RESERVED = set(
    "if then else elif fi case esac for select while until do done in function time coproc "
    "repeat foreach end nocorrect noglob builtin command exec eval source local export unset "
    "return exit cd test true false".split()
)
if WIN:  # PowerShell's keywords: a function of that name could never be called
    RESERVED |= set(
        "begin break catch class continue data define do dynamicparam else elseif end enum exit filter "
        "finally for foreach from function hidden if in param process return static switch throw trap "
        "try until using var while workflow parallel sequence inlinescript configuration".split()
    )

DANGER = [
    (r"\brm\s+(?:\S+\s+)*?-\w*[rRf]\w*\s+(?:\S+\s+)*?[\"']?(?:/|~|\$HOME|\$\{HOME\}|\*|\.\.?)/?\*?[\"']?(?:\s|;|&|\||$)",
     "recursive/forced rm on /, ~, $HOME, . or *: it can delete everything"),
    (r"\brm\s+(?:\S+\s+)*?-\w*[rRf]", "rm with -r/-f deletes without asking"),
    (r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b", "downloads a script and runs it straight in the shell"),
    (r"\b(?:base64\s+(?:-d|-D|--decode)|xxd\s+-r)\b[^\n]*\|\s*(?:ba|z)?sh\b", "runs obfuscated content (base64/hex) in the shell"),
    (r"\bsudo\b", "uses sudo (runs as administrator)"),
    (r"\beval\b", "uses eval (runs text as code)"),
    (r"\bdd\b[^\n]*\bof=/dev/|\bmkfs(?:\.\w+)?\b|\bdiskutil\s+(?:erase|partition|zero)\w*|>\s*/dev/(?:r?disk|sd|nvme)",
     "writes straight to a disk or partition"),
    (r":\(\)\s*\{\s*:\s*\|\s*:", "fork bomb"),
    (r"\bchmod\b[^\n;|&]*\b777\b", "chmod 777 opens permissions to everyone"),
    (r"\bgit\s+push\b[^\n;|&]*(?:--force(?!-with-lease)|\s-f\b)", "git push --force overwrites the remote"),
    (r"\bgit\s+reset\s+--hard\b|\bgit\s+clean\s+-\w*f", "git reset --hard / clean -f discards local work"),
    (r">>?\s*[\"']?(?:~|\$HOME|\$\{HOME\})/\.(?:zshrc|zprofile|zshenv|bashrc|bash_profile|profile|ssh/|aws/|gnupg/)",
     "writes to a shell profile or credentials file"),
    (r"\b(?:kubectl|helm)\s+delete\b|\bterraform\s+destroy\b|\bdocker\s+(?:system|volume|image)\s+prune\b",
     "destructive infrastructure command"),
    (r"(?i)\b(?:drop|truncate)\s+(?:table|database|schema)\b", "destructive SQL (DROP/TRUNCATE)"),
    (r"\b(?:shutdown|reboot|halt)\b|\bkillall\b|\bkill\s+-9\s+-1\b", "shuts the machine down or kills processes in bulk"),
    (r"\b(?:curl|wget|nc|ncat)\b[^\n]*(?:\.ssh/|\.aws/credentials|\.env\b)", "sends a credentials file over the network"),
]
# PowerShell's own ways of doing the same, checked on Windows on top of the list above.
DANGER_PS = [
    (r"(?i)\b(?:Remove-Item|ri|del|erase|rd|rmdir)\b[^\n;|]*\s-(?:Recurse|Force|r|fo|rf)\b",
     "Remove-Item with -Recurse/-Force deletes without asking"),
    (r"(?i)\b(?:iwr|irm|curl|wget|Invoke-WebRequest|Invoke-RestMethod)\b[^\n]*\|\s*(?:iex|Invoke-Expression)\b",
     "downloads a script and runs it straight in the shell"),
    (r"(?i)\b(?:iex|Invoke-Expression)\b", "uses Invoke-Expression (runs text as code)"),
    (r"(?i)\s-(?:EncodedCommand|enc|ec)\s+[A-Za-z0-9+/=]{16,}", "runs an encoded (obfuscated) command"),
    (r"(?i)\b(?:Format-Volume|Clear-Disk|Initialize-Disk|Remove-Partition|diskpart)\b|\bformat\s+[a-z]:",
     "erases a disk or partition"),
    (r"(?i)\b(?:Stop-Computer|Restart-Computer)\b", "shuts the machine down"),
    (r"(?i)\bSet-ExecutionPolicy\b|\bStart-Process\b[^\n;|]*-Verb\s+RunAs\b|\bgsudo\b",
     "runs as administrator or changes what scripts may run"),
    (r"(?i)(?:>>?|\b(?:Add-Content|Set-Content|Out-File)\b)[^\n;|]*(?:\$PROFILE\b|\.ssh[\\/]|\.aws[\\/]|\.gnupg[\\/])",
     "writes to the shell profile or a credentials file"),
    (r"(?i)\breg(?:\.exe)?\s+delete\b|\bRemove-ItemProperty\b[^\n;|]*\bHK(?:LM|CU|CR)\b", "deletes from the registry"),
]
SECRETS = [
    r"AKIA[0-9A-Z]{16}",
    r"gh[pousr]_[A-Za-z0-9]{30,}",
    r"\bsk-[A-Za-z0-9_-]{20,}",
    r"xox[baprs]-[A-Za-z0-9-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"(?i)(?:api[_-]?key|token|secret|passw(?:or)?d)\w*\s*[=:]\s*[\"']?(?!\$|\{\{)[^\s\"'$]{8,}",
    r"(?i)bearer\s+(?!\$|\{\{)[A-Za-z0-9._-]{16,}",
    r"://[^/\s:@]+:(?!\$|\{\{)[^/\s@]{3,}@",
]


def load():
    try:
        with open(STORE, encoding="utf-8") as f:
            return json.load(f).get("aliases", [])
    except FileNotFoundError:
        return []


def encoding_of(path):
    # Windows PowerShell 5.1 reads a script without a BOM in the system's code page.
    return "utf-8-sig" if path.endswith(".ps1") else "utf-8"


def write(path, text):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    with os.fdopen(fd, "w", encoding=encoding_of(path), newline="\n") as f:
        f.write(text)
    os.chmod(tmp, 0o600)  # shells source these: only the owner may write
    os.replace(tmp, path)


def psq(s):
    """A PowerShell single-quoted string. The curly quotes end one too, so they are doubled as well."""
    return "'" + re.sub("(['‘’‚‛])", r"\1\1", s) + "'"


def ps_exes():
    """The PowerShells installed here, the one new tabs open first."""
    return [p for p in (shutil.which("pwsh"), shutil.which("powershell")) if p]


def ps(exe, script, profile=False, timeout=20):
    """Runs a script in PowerShell. Scripts here use single quotes only: no quoting to survive."""
    args = [exe, "-NoLogo", "-NonInteractive"] + ([] if profile else ["-NoProfile"])
    return subprocess.run(args + ["-Command", "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def store(aliases):
    write(STORE, json.dumps({"version": 1, "aliases": aliases}, indent=2, ensure_ascii=False) + "\n")
    regenerate(aliases)


def params_of(cmd):
    """[(name, default | None)] in order of appearance; the first default wins."""
    out = {}
    for m in PARAM_RE.finditer(cmd):
        if out.get(m.group(1)) is None:
            out[m.group(1)] = m.group(2)
    return list(out.items())


PS_NOT_A_COMMAND = set("if for foreach while do switch try function filter return throw param begin process end "
                       "class enum using trap break continue exit".split())


def body_ps(a):
    """The same file for PowerShell: `. file @args`. Parameters are ${_p_name}, what is left stays in $args."""
    name, cmd = a["name"], a["command"].strip("\n")
    params = params_of(cmd)
    lines = ["# %s (generated by herdr-aliases; do not edit)" % name]
    for i, (p, default) in enumerate(params):
        v = "$_p_" + p
        lines.append("%s = if ($args.Count -gt %d) { [string]$args[%d] } else { '' }" % (v, i, i))
        if default is not None:
            lines.append("if (-not %s) { %s = %s }" % (v, v, psq(default)))
        else:
            lines.append("if (-not %s) { %s = Read-Host %s }" % (v, v, psq(p)))
            lines.append("if (-not %s) { throw %s }" % (v, psq("%s: missing %s" % (name, p))))
    if params:
        lines.append("$args = @($args | Select-Object -Skip %d)" % len(params))
        cmd = PARAM_RE.sub(lambda m: "${_p_%s}" % m.group(1), cmd)
    else:
        # Like a plain alias, extra arguments go at the end: only where the line ends in a command
        # that can take them (not an expression, an assignment or a block).
        s = cmd.strip()
        first = re.split(r"\s", s, maxsplit=1)[0].lower() if s else ""
        if ("\n" not in cmd and s and s[0] not in "$([{@\"'0123456789" and s[-1] not in "};|`&,("
                and first not in PS_NOT_A_COMMAND and not re.search(r"(?i)[$@]args\b|\$input\b", cmd)):
            cmd += " @args"
    return "\n".join(lines + [cmd]) + "\n"


def body_of(a):
    """The file the alias's function loads with `. file "$@"`."""
    if WIN:
        return body_ps(a)
    name, cmd = a["name"], a["command"].strip("\n")
    params = params_of(cmd)
    lines = ["# %s (generated by herdr-aliases; do not edit)" % name]
    for i, (p, default) in enumerate(params, 1):
        v = "_p_" + p
        lines.append('local %s="${%d-}"' % (v, i))
        if default is not None:
            lines.append('[ -n "$%s" ] || %s=%s' % (v, v, shlex.quote(default)))
        else:
            lines.append('[ -n "$%s" ] || { printf %s >&2; read -r %s; }' % (v, shlex.quote(p + ": "), v))
            lines.append('[ -n "$%s" ] || { echo %s >&2; return 1; }' % (v, shlex.quote("%s: missing %s" % (name, p))))
    if params:
        n = len(params)
        lines.append("shift $(( $# < %d ? $# : %d ))" % (n, n))
        # shortcut: replaced by an unquoted ${var}; it does not expand inside single quotes.
        cmd = PARAM_RE.sub(lambda m: "${_p_%s}" % m.group(1), cmd)
    elif "\n" not in cmd and not re.search(r"\$[@*1-9]|\$\{[@*1-9]", cmd) and not re.search(r"[;&|\\]\s*$", cmd):
        cmd += ' "$@"'  # like a plain alias: extra arguments go at the end
    return "\n".join(lines + [cmd]) + "\n"


# aliases.ps1, before the aliases. In PowerShell an alias wins over a function, and Windows PowerShell
# can't remove a built-in one (gp, gl, gc, ls…) from inside a function, which is where a reload runs.
# So an alias of the same name is pointed at ours, and put back when ours goes. Remove-Item takes
# no scope in a function: path (it does nothing, silently); the plain path removes the global one.
ALIASES_PS_HEAD = r"""# Generated by herdr-aliases (Herdr's "aliases" mod). Do not edit.
foreach ($_ha_n in @($global:_HerdrAliasesNames | Where-Object { $_ })) {  # never an empty name: "function:" is every function
  Remove-Item -LiteralPath "function:$_ha_n" -ErrorAction SilentlyContinue
  if ($global:_HerdrAliasesOrig -and $global:_HerdrAliasesOrig.ContainsKey($_ha_n)) {
    $_ha_a = Get-Alias -Name $_ha_n -Scope Global -ErrorAction SilentlyContinue
    $_ha_o = if ($_ha_a -and "$($_ha_a.Options)" -match 'AllScope') { 'AllScope' } else { 'None' }
    Set-Alias -Name $_ha_n -Value $global:_HerdrAliasesOrig[$_ha_n] -Scope Global -Force -Option $_ha_o
    Remove-Item -LiteralPath "function:_ha_$_ha_n" -ErrorAction SilentlyContinue
  }
}
$global:_HerdrAliasesOrig = @{}
function global:_HerdrAliasesDefine([string]$n, [scriptblock]$body) {
  Set-Item -LiteralPath "function:global:$n" -Value $body
  $a = Get-Alias -Name $n -Scope Global -ErrorAction SilentlyContinue
  if (-not $a) { return }
  Set-Item -LiteralPath "function:global:_ha_$n" -Value $body
  $global:_HerdrAliasesOrig[$n] = $a.Definition
  $o = if ("$($a.Options)" -match 'AllScope') { 'AllScope' } else { 'None' }
  Set-Alias -Name $n -Value "_ha_$n" -Scope Global -Force -Option $o
}
"""


def regenerate_ps(aliases):
    os.makedirs(FN, exist_ok=True)
    keep = set()
    desc = lambda a: (a.get("description") or a["command"].split("\n")[0])[:60]
    out = [
        ALIASES_PS_HEAD.rstrip("\n"),
        "$global:_HerdrAliasesNames = @(%s)" % ", ".join(psq(a["name"]) for a in aliases),
        "$global:_HerdrAliasesDescs = @(%s)" % ", ".join(psq(desc(a)) for a in aliases),
    ]
    for a in aliases:
        path = os.path.join(FN, a["name"] + ".ps1")
        write(path, body_ps(a))
        keep.add(a["name"] + ".ps1")
        out.append("_HerdrAliasesDefine %s { . %s @args }" % (psq(a["name"]), psq(path)))
    for f in os.listdir(FN):
        if f not in keep:
            os.remove(os.path.join(FN, f))
    out.append("Remove-Item -LiteralPath 'function:_HerdrAliasesDefine' -ErrorAction SilentlyContinue")
    out.append("Remove-Variable -Name _ha_n, _ha_a, _ha_o -ErrorAction SilentlyContinue")
    write(OUT, "\n".join(out) + "\n")


def regenerate(aliases):
    if WIN:
        return regenerate_ps(aliases)
    os.makedirs(FN, mode=0o700, exist_ok=True)
    keep = set()
    desc = lambda a: (a.get("description") or a["command"].split("\n")[0])[:60]
    out = [
        "# Generated by herdr-aliases (Herdr's \"aliases\" mod). Do not edit.",
        'for _ha_n in "${_HERDR_ALIASES_NAMES[@]}"; do unset -f "$_ha_n" 2>/dev/null; done',
        "_HERDR_ALIASES_NAMES=(%s)" % " ".join(shlex.quote(a["name"]) for a in aliases),
        "_HERDR_ALIASES_DESCS=(%s)" % " ".join(shlex.quote(desc(a)) for a in aliases),
        "unset _ha_n",
    ]
    for a in aliases:
        path = os.path.join(FN, a["name"] + ".sh")
        write(path, body_of(a))
        keep.add(a["name"] + ".sh")
        q = shlex.quote(a["name"])
        define = 'unalias %s 2>/dev/null; function %s { . %s "$@"; }' % (q, q, shlex.quote(path))
        # bash has no way to call a function named !name
        out.append('[ -n "$ZSH_VERSION" ] && { %s; }' % define if a["name"].startswith("!") else define)
    for f in os.listdir(FN):
        if f not in keep:
            os.remove(os.path.join(FN, f))
    write(OUT, "\n".join(out) + "\n")


INIT_ZSH_SRC = r"""# herdr-aliases: aliases that start with "!" (zsh would read them as history) and their completion.
_herdr_aliases_show() {  # lists, below the prompt, the aliases that start with $1
  local i; local -a out
  for (( i = 1; i <= $#_HERDR_ALIASES_NAMES; i++ )); do
    [[ $_HERDR_ALIASES_NAMES[i] == ${1}* ]] && out+=("${(r:18:)_HERDR_ALIASES_NAMES[i]} $_HERDR_ALIASES_DESCS[i]")
  done
  (( $#out )) && zle -M "${(F)out}"
}
_herdr_aliases_accept() {  # Enter: "!name ..." of one of our aliases runs its function, not a history search
  local w=${BUFFER%%[[:space:]]*}
  [[ $w == \!?* ]] && (( ${_HERDR_ALIASES_NAMES[(Ie)$w]} )) && BUFFER="\\$BUFFER"
  # shortcut: calls the builtin accept-line; if a plugin wraps Enter, chain to it here.
  zle .accept-line
}
_herdr_aliases_tab() {  # Tab on "!pref": completes from the aliases; anywhere else, the usual Tab
  if [[ $LBUFFER =~ '^![A-Za-z0-9_-]*$' ]]; then
    local n p; local -a m
    for n in $_HERDR_ALIASES_NAMES; do [[ $n == ${LBUFFER}* ]] && m+=($n); done
    if (( $#m == 1 )); then LBUFFER="$m[1] "; return; fi
    if (( $#m > 1 )); then
      p=$m[1]
      for n in $m; do while [[ $n != ${p}* ]]; do p=${p[1,-2]}; done; done
      LBUFFER=$p; return
    fi
  fi
  zle ${_herdr_aliases_tab_orig:-expand-or-complete}
}
_herdr_aliases_live() {  # while the line is just "!pref", the list follows what is typed
  if [[ $BUFFER =~ '^![A-Za-z0-9_-]*$' ]]; then
    [[ $BUFFER == $_herdr_aliases_shown ]] && return
    _herdr_aliases_shown=$BUFFER
    _herdr_aliases_show $BUFFER || zle -M ""
  elif [[ -n $_herdr_aliases_shown ]]; then
    _herdr_aliases_shown=; zle -M ""
  fi
}
: ${_herdr_aliases_tab_orig:=${${(z)"$(bindkey '^I')"}[2]}}
[[ $_herdr_aliases_tab_orig == _herdr_aliases_tab ]] && _herdr_aliases_tab_orig=expand-or-complete
zle -N accept-line _herdr_aliases_accept
zle -N _herdr_aliases_tab; bindkey '^I' _herdr_aliases_tab
autoload -Uz add-zle-hook-widget && add-zle-hook-widget line-pre-redraw _herdr_aliases_live
"""

INIT_SH = r"""# herdr-aliases: loads the aliases and reloads them by itself when the file changes.
_herdr_aliases_load() {
  local f=@OUT@ m
  [ -f "$f" ] || return 0
  m=$(stat -f %m "$f" 2>/dev/null || stat -c %Y "$f" 2>/dev/null)
  [ "$m" = "$_HERDR_ALIASES_MTIME" ] && return 0
  _HERDR_ALIASES_MTIME=$m
  . "$f"
}
_herdr_aliases_load
if [ -n "$ZSH_VERSION" ]; then
  autoload -Uz add-zsh-hook && add-zsh-hook precmd _herdr_aliases_load
  [[ -o interactive && -f @ZSH@ ]] && . @ZSH@
elif [ -n "$BASH_VERSION" ]; then
  case "$PROMPT_COMMAND" in *_herdr_aliases_load*) ;; *) PROMPT_COMMAND="_herdr_aliases_load${PROMPT_COMMAND:+;$PROMPT_COMMAND}" ;; esac
fi
"""


# PowerShell has no hook before the prompt: the prompt function is wrapped once, and handed the
# status of the last command ($? and $LASTEXITCODE) the way it would have found it.
INIT_PS = r"""# herdr-aliases: loads the aliases and reloads them by itself when the file changes.
function global:_HerdrAliasesLoad {
  $f = @OUT@
  $i = Get-Item -LiteralPath $f -ErrorAction SilentlyContinue
  if (-not $i) { return }
  $m = $i.LastWriteTimeUtc.Ticks
  if ($m -eq $global:_HerdrAliasesMtime) { return }
  $global:_HerdrAliasesMtime = $m
  try { . $f } catch { Write-Warning ('herdr-aliases: ' + $_.Exception.Message) }
}
_HerdrAliasesLoad
if ($function:prompt -and -not $global:_HerdrAliasesPrompt) {
  $global:_HerdrAliasesPrompt = $function:prompt
  function global:prompt {
    $ok = $?; $code = $global:LASTEXITCODE
    _HerdrAliasesLoad
    $global:LASTEXITCODE = $code
    if (-not $ok) { Write-Error '' -ErrorAction Ignore }
    & $global:_HerdrAliasesPrompt
  }
}
"""

_ps_profiles = None


def ps_profiles():
    """[(exe, its profile for every host, its execution policy)], one per installed PowerShell."""
    global _ps_profiles
    if _ps_profiles is None:
        _ps_profiles = []
        for exe in ps_exes():
            try:
                r = ps(exe, "'herdr-profile: ' + $PROFILE.CurrentUserAllHosts + '|' + (Get-ExecutionPolicy)")
            except (subprocess.TimeoutExpired, OSError):
                continue
            m = re.search(r"^herdr-profile: (.+)\|(\w+)\s*$", r.stdout, re.M)
            if m:
                _ps_profiles.append((exe, m.group(1).strip(), m.group(2)))
    return _ps_profiles


def rc_files():
    if os.environ.get("HERDR_ALIASES_RC"):
        return os.environ["HERDR_ALIASES_RC"].split(os.pathsep)
    if WIN:
        return [p for _, p, _ in ps_profiles()]
    zshrc = os.path.join(os.environ.get("ZDOTDIR") or HOME, ".zshrc")
    bashrc = os.path.join(HOME, ".bashrc")
    shell = os.path.basename(os.environ.get("SHELL", "zsh"))
    return [p for p, sh in ((zshrc, "zsh"), (bashrc, "bash")) if os.path.exists(p) or shell == sh]


def read_rc(rc):
    """(text, encoding) of an rc file; ("", None) when there is none. A PowerShell profile may be UTF-16."""
    try:
        with open(rc, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return "", None
    enc = "utf-16-le" if raw[:2] == b"\xff\xfe" else "utf-16-be" if raw[:2] == b"\xfe\xff" else "utf-8"
    return raw.decode(enc, errors="replace"), enc


def installed():
    rcs = rc_files()
    if WIN and not os.environ.get("HERDR_ALIASES_RC"):
        try:  # what the last install() found: asking each PowerShell again takes a second
            with open(PROFILES, encoding="utf-8") as f:
                rcs = json.load(f)
        except (OSError, ValueError):
            return False
    for rc in rcs:
        if MARK not in read_rc(rc)[0]:
            return False
    return os.path.exists(INIT)


def install():
    """Writes init.sh / init.zsh (init.ps1 on Windows) and adds one line to each rc file. Idempotent."""
    rcs = rc_files()
    if WIN:
        write(INIT, INIT_PS.replace("@OUT@", psq(OUT)))
        line = "if (Test-Path -LiteralPath %s) { . %s }  %s\n" % (psq(INIT), psq(INIT), MARK)
        write(PROFILES, json.dumps(rcs))
    else:
        write(INIT, INIT_SH.replace("@OUT@", shlex.quote(OUT)).replace("@ZSH@", shlex.quote(INIT_ZSH)))
        write(INIT_ZSH, INIT_ZSH_SRC)
        line = "[ -f %s ] && . %s  %s\n" % (shlex.quote(INIT), shlex.quote(INIT), MARK)
    changed = []
    for rc in rcs:
        text, enc = read_rc(rc)
        if MARK in text:
            continue
        if os.path.dirname(rc):
            os.makedirs(os.path.dirname(rc), exist_ok=True)
        data = (("" if text.endswith("\n") or not text else "\n") + line).encode(enc or "utf-8")
        if enc is None and WIN:
            data = b"\xef\xbb\xbf" + data  # a new profile: with a BOM, Windows PowerShell reads it as UTF-8
        with open(rc, "ab") as f:
            f.write(data)
        changed.append(rc)
    return changed


def shell():
    if WIN:
        return (ps_exes() or ["powershell.exe"])[0]
    sh = os.environ.get("SHELL") or ""
    return sh if os.path.basename(sh) in ("zsh", "bash") and os.path.exists(sh) else shutil.which("zsh") or "/bin/bash"


def lookup_ps(name):
    """lookup() in PowerShell, with the profile so that what it defines is seen."""
    ask = "$c = Get-Command -Name %s -ErrorAction SilentlyContinue | Select-Object -First 1; " \
          "if ($c) { 'herdr-kind: ' + $c.CommandType }" % psq(name)
    for profile in ([False] if os.environ.get("HERDR_ALIASES_NO_INTERACTIVE") else [True, False]):
        try:
            r = ps(shell(), ask, profile=profile)
        except (subprocess.TimeoutExpired, OSError):
            continue
        m = re.search(r"^herdr-kind: (\w+)", r.stdout, re.M)
        if m:
            return {"Alias": "alias", "Function": "function", "Filter": "function", "Cmdlet": "builtin"}.get(m.group(1), "command")
        if r.returncode == 0:
            return None
    return "command" if shutil.which(name) else None


def lookup(name):
    """What `name` already is in the user's shell: alias, function, builtin, command, reserved or None."""
    if WIN:
        return lookup_ps(name)
    sh = shell()
    ask = ("whence -w -- %s" if sh.endswith("zsh") else "type -t -- %s") % shlex.quote(name)
    # -i sees the aliases from .zshrc (oh-my-zsh); without it, only builtins and PATH.
    modes = ["-c"] if os.environ.get("HERDR_ALIASES_NO_INTERACTIVE") else ["-ic", "-c"]
    for mode in modes:
        try:
            r = subprocess.run([sh, mode, ask], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            continue
        for line in reversed(r.stdout.splitlines()):
            kind = line.split(": ")[-1].strip()
            if kind in ("alias", "function", "builtin", "command", "reserved", "hashed", "file", "keyword"):
                return {"hashed": "command", "file": "command", "keyword": "reserved"}.get(kind, kind)
        if r.returncode in (0, 1):
            return None
    return "command" if shutil.which(name) else None


def check(name, command, old_name=None):
    errors, warnings = [], []
    existing = {a["name"] for a in load()}
    if not NAME_RE.match(name or ""):
        errors.append("Invalid name: use letters, digits, _ and -, no spaces, starting with a letter (or ! and a letter).")
    elif name in RESERVED:
        errors.append("“%s” is a reserved word or an essential shell command." % name)
    elif name != old_name and name in existing:
        errors.append("An alias named “%s” already exists." % name)
    elif name not in existing:
        kind = lookup(name)
        if kind == "reserved":
            errors.append("“%s” is a reserved word of the shell." % name)
        elif kind:
            warnings.append("“%s” already exists in your shell (%s) and this alias will replace it." % (name, kind))
    if not (command or "").strip():
        errors.append("The command is empty.")
        return errors, warnings
    if "{{" in PARAM_RE.sub("", command):
        errors.append("Invalid parameter: use {{name}} or {{name:default}}, with letters, digits and _.")
    if not errors and re.search(r"(?:^|[;&|(]|\n)\s*%s(?:\s|;|$)" % re.escape(name), command):
        errors.append("The command calls the alias itself (infinite loop). Use “%s …”." %
                      (name + ".exe" if WIN else "command " + name))
    for rx, msg in DANGER + (DANGER_PS if WIN else []):
        if re.search(rx, command):
            warnings.append("Dangerous: " + msg + ".")
    if any(re.search(rx, command) for rx in SECRETS):
        warnings.append("This looks like it contains a secret (token, password or key). "
                        "It would sit in plain text on disk: prefer an environment variable.")
    if WIN and not os.environ.get("HERDR_ALIASES_RC"):
        for exe, _, policy in ps_profiles():
            if policy in ("Restricted", "AllSigned"):
                warnings.append("%s does not run local scripts (execution policy %s), so aliases can't load there. "
                                "Run once: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned"
                                % (os.path.basename(exe), policy))
    if not errors:
        with tempfile.NamedTemporaryFile("w", suffix=EXT, delete=False, encoding=encoding_of(EXT), newline="\n") as f:
            f.write(body_of({"name": name, "command": command}))
        try:
            if WIN:
                r = ps(shell(), "$e = $null; $t = $null; "
                       "[void][System.Management.Automation.Language.Parser]::ParseFile(%s, [ref]$t, [ref]$e); "
                       "foreach ($x in $e) { 'line ' + $x.Extent.StartLineNumber + ': ' + $x.Message }; "
                       "if ($e) { exit 1 }" % psq(f.name))
                if r.returncode != 0:
                    errors.append("Syntax error: " + (r.stdout.strip() or r.stderr.strip()))
            else:
                r = subprocess.run([shell(), "-n", f.name], capture_output=True, text=True, timeout=10)
                if r.returncode != 0:
                    errors.append("Syntax error: " + r.stderr.replace(f.name + ":", "line ").strip())
        finally:
            os.unlink(f.name)
    return errors, warnings


def save(name, command, description="", tags="", old_name=None, force=False, dry=False):
    errors, warnings = check(name, command, old_name)
    out = {"errors": errors, "warnings": warnings, "params": [p for p, _ in params_of(command)]}
    if errors:
        return 1, out
    if warnings and not force:
        return 2, out
    if not dry:
        aliases = [a for a in load() if a["name"] not in (name, old_name)]
        aliases.append({
            "name": name,
            "command": command.strip("\n"),
            "description": description.strip(),
            "tags": sorted({t.strip() for t in tags.split(",") if t.strip()}),
        })
        install()
        store(sorted(aliases, key=lambda a: a["name"]))
    return 0, out


WARP_DBS = [
    "Library/Group Containers/*.dev.warp/Library/Application Support/dev.warp.Warp-Stable/warp.sqlite",  # macOS
    ".local/state/warp-terminal/warp.sqlite",  # Linux
    "AppData/Local/warp/Warp/data/warp.sqlite",  # Windows
]


def import_warp(db_path, force):
    """Warp Drive workflows that have an alias become aliases here; `{{arg}}` is the same syntax."""
    path = db_path or next((f for p in WARP_DBS for f in glob.glob(os.path.join(HOME, p))), None)
    if not path:
        return 1, {"errors": ["Warp's database was not found or can't be read. On macOS, let this app access "
                              "other apps' data (System Settings > Privacy & Security), or pass --db."]}
    try:
        db = sqlite3.connect(pathlib.Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        folders = dict(db.execute(
            "select m.server_id, f.name from folders f join object_metadata m "
            "on m.shareable_object_id = f.id and m.object_type = 'FOLDER'"))
        workflows = {sid.split("-", 1)[-1]: (json.loads(data), folders.get(fid)) for sid, fid, data in db.execute(
            "select m.server_id, m.folder_id, w.data from workflows w join object_metadata m "
            "on m.shareable_object_id = w.id and m.object_type = 'WORKFLOW' where m.trashed_ts is null")}
        row = db.execute("select data from generic_string_objects where data like '%\"WorkflowAliases\"%'").fetchone()
        warp_aliases = json.loads(row[0])["value"] if row else []
    except (sqlite3.Error, ValueError, KeyError, AttributeError) as e:
        return 1, {"errors": ["Can't read Warp's database (%s): %s" % (path, e)]}
    out = {"imported": [], "skipped": [], "without_alias": []}
    used = set()
    for a in warp_aliases:
        if a.get("workflow_id") not in workflows:
            continue
        w, folder = workflows[a["workflow_id"]]
        used.add(a["workflow_id"])
        cmd = w.get("command") or ""
        for arg in w.get("arguments") or []:
            if arg.get("default_value"):
                cmd = cmd.replace("{{%s}}" % arg["name"], "{{%s:%s}}" % (arg["name"], arg["default_value"]), 1)
        code, r = save(a["alias"], cmd, w.get("description") or w.get("name") or "", folder or "", force=force)
        if code == 0:
            out["imported"].append(a["alias"])
        else:
            out["skipped"].append({"name": a["alias"], "reasons": r["errors"] or r["warnings"]})
    out["without_alias"] = [w.get("name") for k, (w, _) in workflows.items() if k not in used]
    return 0, out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("install")
    for n in ("check", "save"):
        p = sub.add_parser(n)
        p.add_argument("--name", required=True)
        p.add_argument("--command", required=True)
        p.add_argument("--old-name")
        if n == "save":
            p.add_argument("--description", default="")
            p.add_argument("--tags", default="", help="comma separated")
            p.add_argument("--force", action="store_true", help="save despite warnings")
    sub.add_parser("remove").add_argument("--name", required=True)
    p = sub.add_parser("import-warp", help="import Warp Drive workflows that have an alias")
    p.add_argument("--db", help="path to warp.sqlite (default: found by itself)")
    p.add_argument("--force", action="store_true", help="import the ones with warnings too")
    args = ap.parse_args()
    code, out = 0, {}
    sys.stdout.reconfigure(encoding="utf-8")  # the mod reads UTF-8, whatever the system's code page

    if WIN and not ps_exes():
        print(json.dumps({"ok": False, "errors": ["PowerShell was not found on the PATH."], "warnings": []}))
        sys.exit(1)

    if args.cmd == "list":
        out = {"aliases": load(), "installed": installed(), "dir": DIR}
    elif args.cmd == "install":
        out = {"changed": install()}
        regenerate(load())
    elif args.cmd == "remove":
        store([a for a in load() if a["name"] != args.name])
    elif args.cmd == "check":
        code, out = save(args.name, args.command, old_name=args.old_name, dry=True)
    elif args.cmd == "save":
        code, out = save(args.name, args.command, args.description, args.tags, args.old_name, args.force)
    else:
        code, out = import_warp(args.db, args.force)
    out["ok"] = code == 0
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(code)


if __name__ == "__main__":
    main()
