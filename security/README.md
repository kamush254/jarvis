# Allowed-path guard

`security.allowed_paths` provides a filesystem path guard for Jarvis tools.
Callers can use it to allow paths only under configured approved folders, block
protected locations, and obtain the resolved path to use for an operation. It
does not intercept filesystem calls automatically; file-handling code must
explicitly use this guard.

## Safety behavior

- Paths must be absolute. Paths containing `..`, control characters, or invalid
  Windows path syntax are refused.
- Symlinks and junctions are resolved before checking containment. A path is
  allowed only when it resolves to an approved folder or one of its descendants.
- Protected locations are refused even when they are inside an approved folder.
  These include Jarvis's own folder and the user's `.ssh` folder. On Windows,
  system and application-data locations are also protected.
- Additional protected locations can be configured with the `protected_folders`
  setting.
- An approved folder must exist, be a directory, and not be a whole drive.
  Invalid or unavailable entries in `approved_folders` are ignored.
- With no valid approved folders, paths are refused. A new file or subfolder
  does not need to exist yet, provided its path resolves inside an approved
  folder.

## Use from Python

Call `check()` immediately before a file operation, and use the returned
`resolved_path`, not the original input:

```python
from security.allowed_paths import check

allowed, resolved_path, reason = check(requested_path)
if not allowed:
    raise PermissionError(reason)

with open(resolved_path, encoding="utf-8") as file:
    contents = file.read()
```

Public functions:

- `check(path, roots=None, protected=None, allow_root=True)` returns
  `(allowed, resolved_path, reason)`. With default arguments, approved and
  protected folders are read from settings. Set `allow_root=False` when an
  operation must not target an approved folder itself, such as deleting or
  renaming that folder.
- `is_allowed(path, **kwargs)` returns only the boolean decision from `check()`.
- `approved_roots()` returns valid approved folders with paths resolved.
- `add_folder(path)` approves an existing eligible directory and returns
  `(success, message)`.
- `remove_folder(path)` removes a folder from the approved list and returns
  `(success, message)`.

The `roots` and `protected` parameters on `check()` and the `protected`
parameter on `add_folder()` allow callers to supply explicit policy lists.
Normal application use should rely on the configured policy.

**Important:** a path check is not an atomic filesystem operation. Use the
returned resolved path for the subsequent operation, and consider
platform-specific safe-open techniques if another process could change
symlinks or directories between the check and the operation.

## Permissions and audit log

Tool risk levels are `low`, `medium`, and `high`. The `permissions` settings
control whether actions are allowed, denied, or require confirmation. Medium
risk actions accept `y` or `yes`; high risk actions always require the full
word `yes`, even when configured as `allow`.

The executor writes each attempt to `data/audit.jsonl` by default, including
the request, arguments, decision, and result. Treat this local log as potentially
sensitive. If logging fails, risky actions are refused; low-risk actions may
still run but report that they were not logged.

## Settings

The guard uses the existing Jarvis settings:

- `approved_folders`: directories the tools may access below.
- `protected_folders`: optional extra locations tools must not access.

These settings are stored through `config.settings`; use the command-line
interface below to change the approved-folder list.

## Command line

Run commands from the repository root:

```powershell
# Show every recorded tool attempt
python -m security.audit_log --show

# Run the self-test
python -m security.allowed_paths

# Show approved and protected folders
python -m security.allowed_paths --list

# Approve or stop approving a folder
python -m security.allowed_paths --add "C:\Users\YourName\Documents\Jarvis"
python -m security.allowed_paths --remove "C:\Users\YourName\Documents\Jarvis"

# Check a path without performing a file operation
python -m security.allowed_paths --check "C:\Users\YourName\Documents\Jarvis\notes.txt"
```

The self-test uses temporary files and restores the settings functions it
temporarily replaces. Platform-dependent checks may print `SKIP`; the final
summary counts the checks that ran.
