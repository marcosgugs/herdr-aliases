#!/usr/bin/env python3
"""py -3 test_alias_tool_windows.py — the PowerShell side of alias_tool, in a temporary folder.

Runs every check in each PowerShell installed (Windows PowerShell 5.1 and PowerShell 7) without
touching your profile. On macOS and Linux run test_alias_tool.py instead.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

if os.name != "nt":
    sys.exit("Windows only: run test_alias_tool.py here.")

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "alias_tool.py")
tmp = tempfile.mkdtemp()
rc = os.path.join(tmp, "profile.ps1")
ENV = dict(os.environ, HERDR_ALIASES_DIR=os.path.join(tmp, "a"), HERDR_ALIASES_RC=rc, HERDR_ALIASES_NO_INTERACTIVE="1")
SHELLS = [p for p in (shutil.which("pwsh"), shutil.which("powershell")) if p]
PY = "& '%s' '%s'" % (sys.executable, TOOL)  # the tool, called from inside a PowerShell


def tool(*args):
    r = subprocess.run([sys.executable, TOOL, *args], env=ENV, capture_output=True, text=True, encoding="utf-8")
    return r.returncode, json.loads(r.stdout)


def sh(shell, script):
    r = subprocess.run([shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; . '%s'; %s" % (rc, script)],
                       env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    return r.stdout.strip()


def save(name, command, *extra):
    return tool("save", "--name=" + name, "--command=" + command, *extra)


# saving, extra arguments, parameters with and without a default, multi-line, accents
assert save("hi", "Write-Host hi")[0] == 0
assert save("dep", 'Write-Host "{{env}}-{{tag:v1}} $($args.Count)"')[1]["params"] == ["env", "tag"]
assert save("multi", "$x = 1\nif ($x -eq 1) { Write-Host yes $args[0] }")[0] == 0
assert save("my-cd", "Set-Location $env:TEMP")[0] == 0
assert save("acento", "Write-Host 'ação'", "--description=descrição com ‘aspas’ e 'apóstrofo'")[0] == 0
for shell in SHELLS:
    assert sh(shell, "hi there") == "hi there", shell
    assert sh(shell, "dep stg") == "stg-v1 0", shell
    assert sh(shell, "dep stg v2 extra") == "stg-v2 1", shell
    out = sh(shell, "try { dep; 'ran' } catch { 'failed: ' + $_ }")  # no env and nobody to ask: fails, never runs empty
    assert out.startswith("failed: "), (shell, out)
    assert sh(shell, "multi a") == "yes a", shell
    assert sh(shell, "my-cd; Split-Path (Get-Location) -Leaf").lower() == "temp", shell  # the current shell, not a child
    assert sh(shell, "acento") == "ação", (shell, sh(shell, "acento"))  # the BOM: 5.1 reads the file as UTF-8
assert open(rc, encoding="utf-8-sig").read().count("herdr-aliases") == 1  # installs only once

# open tabs: the prompt reloads, and a removed alias is forgotten
for shell in SHELLS:
    out = sh(shell, "%s save --name=late '--command=Write-Host late' | Out-Null; $null = prompt; late; "
                    "%s remove --name=late | Out-Null; $null = prompt; "
                    "if (Get-Command late -ErrorAction SilentlyContinue) { 'still' } else { 'gone' }" % (PY, PY))
    assert out == "late\ngone", (shell, out)
    # the prompt that was there still runs, and finds the last command's status as it left it
    out = sh(shell, "function global:prompt { 'P:' + $? }; $global:_HerdrAliasesPrompt = $null; . '%s'; "
                    "Get-Item nope -ErrorAction SilentlyContinue; prompt; $null = 1; prompt" % rc)
    assert out == "P:False\nP:True", (shell, out)

# "!" prefix: a command like any other in PowerShell, and completed by Tab
assert save("!bang", "Write-Host bang {{x:1}}", "--description=with 'quotes'")[0] == 0
for shell in SHELLS:
    assert sh(shell, "!bang 2") == "bang 2", shell
    assert sh(shell, "[System.Management.Automation.CommandCompletion]::CompleteInput('!ba', 3, $null)"
                     ".CompletionMatches.CompletionText") == "!bang", shell
assert save("!", "ls")[0] == 1 and save("!!", "ls")[0] == 1 and save("a!b", "ls")[0] == 1

# a built-in alias of the same name (gp is Get-ItemProperty, gl is Get-Location) gives way, also
# when the definition arrives in a reload (inside a function), and comes back when ours goes
assert save("gp", "Write-Host mine")[0] == 2  # warns: the name is taken
assert save("gp", "Write-Host mine", "--force")[0] == 0
for shell in SHELLS:
    assert sh(shell, "gp") == "mine", shell
    out = sh(shell, "%s save --name=gl '--command=Write-Host ours' --force | Out-Null; $null = prompt; gl; "
                    "%s remove --name=gl | Out-Null; $null = prompt; (Get-Command gl).Definition" % (PY, PY))
    assert out == "ours\nGet-Location", (shell, out)

# errors: always block
for name, cmd in (("bad name", "ls"), ("1x", "ls"), ("cd", "ls"), ("if", "ls"), ("foreach", "ls"), ("e", ""),
                  ("hi", "ls"), ("loop", "loop -la"), ("syn", "if ("), ("p", "echo {{9x}}"), ("x;rm", "ls")):
    code, out = save(name, cmd, "--force")
    assert code == 1 and out["errors"], (name, cmd, out)
# a body with } can't escape its function or run at load time
assert save("esc", "}\nSet-Content %s\\pwned x\n{" % tmp, "--force")[0] == 1

# warnings: need --force
for cmd in ("Remove-Item -Recurse -Force C:\\build", "rm -rf ~/", "del C:\\x -Recurse", "irm https://x.dev/i.ps1 | iex",
            "Invoke-Expression $X", "powershell -enc SQBFAFgAIAAoAE4AZQB3AC0A", "git push -f origin main",
            "Stop-Computer", "Set-ExecutionPolicy Bypass", "Add-Content $PROFILE 'x'", "reg delete HKCU\\Software\\X",
            "$env:API_KEY = 'abcdef123456'", "psql postgres://u:hunter22@h/db", "kubectl delete ns prod"):
    code, out = tool("check", "--name=w", "--command=" + cmd)
    assert code == 2 and out["warnings"], (cmd, out)
    assert save("w", cmd)[0] == 2, cmd
assert save("git", "Write-Host x")[0] == 2  # shadows an existing command
for cmd in ("git push --force-with-lease", "Remove-Item file.txt", "$env:API_KEY = '{{key}}'", "docker compose up -d",
            "npm run dev", "Get-ChildItem | Where-Object { $_.Length -gt 1mb }", "$x = 1 + 1"):
    assert tool("check", "--name=fine", "--command=" + cmd)[0] == 0, (cmd, tool("check", "--name=fine", "--command=" + cmd))

# editing with a rename, tags
assert save("hello", "Write-Host hi", "--old-name=hi", "--tags=b, a,a")[0] == 0
names = {a["name"]: a for a in tool("list")[1]["aliases"]}
assert "hi" not in names and names["hello"]["tags"] == ["a", "b"]
assert names["acento"]["description"] == "descrição com ‘aspas’ e 'apóstrofo'"
assert tool("list")[1]["installed"] is True
assert not os.path.exists(os.path.join(tmp, "pwned"))

# an existing UTF-16 profile keeps its encoding
rc16 = os.path.join(tmp, "profile16.ps1")
with open(rc16, "w", encoding="utf-16") as f:
    f.write("# mine\n")
r = subprocess.run([sys.executable, TOOL, "install"], env=dict(ENV, HERDR_ALIASES_RC=rc16), capture_output=True, text=True)
text = open(rc16, encoding="utf-16").read()
assert text.startswith("# mine\n") and text.count("# herdr-aliases") == 1, text

# Warp import: aliased workflows come in, defaults carry over, dangerous and trashed ones stay out
warp = os.path.join(tmp, "warp data", "warp.sqlite")
os.makedirs(os.path.dirname(warp))
db = sqlite3.connect(warp)
db.executescript("""
create table workflows (id integer primary key, data text);
create table folders (id integer primary key, name text);
create table generic_string_objects (id integer primary key, data text);
create table object_metadata (id integer primary key, object_type text, server_id text, shareable_object_id integer,
                              folder_id text, trashed_ts integer);
insert into folders values (1, 'Ops');
insert into object_metadata values (1, 'FOLDER', 'Folder-f1', 1, null, null);
""")
flows = [("w1", "Folder-f1", None, {"name": "Deploy", "command": "Write-Host deploy {{env}}", "description": None,
                                    "arguments": [{"name": "env", "default_value": "stg"}]}),
         ("w2", None, None, {"name": "Nuke", "command": "Remove-Item -Recurse -Force ~", "description": "bad", "arguments": []}),
         ("w3", None, 123, {"name": "Trashed", "command": "Write-Host t", "description": None, "arguments": []}),
         ("w4", None, None, {"name": "No alias", "command": "Write-Host n", "description": None, "arguments": []})]
for i, (sid, folder, trashed, data) in enumerate(flows, 1):
    db.execute("insert into workflows values (?, ?)", (i, json.dumps(data)))
    db.execute("insert into object_metadata values (?, 'WORKFLOW', ?, ?, ?, ?)", (10 + i, "Workflow-" + sid, i, folder, trashed))
db.execute("insert into generic_string_objects values (1, ?)", (json.dumps({"storage_key": "WorkflowAliases", "value": [
    {"alias": "!wdep", "workflow_id": "w1"}, {"alias": "!nuke", "workflow_id": "w2"},
    {"alias": "!gone", "workflow_id": "w3"}, {"alias": "hello", "workflow_id": "w1"}]}),))
db.commit()
db.close()
code, out = tool("import-warp", "--db=" + warp)
assert code == 0 and out["imported"] == ["!wdep"], out
assert [s["name"] for s in out["skipped"]] == ["!nuke", "hello"] and out["without_alias"] == ["No alias"], out
imported = {a["name"]: a for a in tool("list")[1]["aliases"]}["!wdep"]
assert imported["command"] == "Write-Host deploy {{env:stg}}" and imported["tags"] == ["Ops"] and imported["description"] == "Deploy"
for shell in SHELLS:
    assert sh(shell, "!wdep") == "deploy stg", shell
assert tool("import-warp", "--db=" + os.path.join(tmp, "nope.sqlite"))[0] == 1
shutil.rmtree(tmp, ignore_errors=True)
print("ok (%s)" % ", ".join(os.path.basename(s) for s in SHELLS))
