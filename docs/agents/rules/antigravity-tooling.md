# Antigravity Tool Usage

- Never poll with `manage_task(status)` loops; use `WaitMsBeforeAsync: 10000` plus `NotificationTimeoutSeconds` and wait for the completion wakeup. Check a daemon (`IsDaemon: true`) at most once after startup.
- Batch `edit_file` calls across different files in one turn, but never issue parallel `edit_file` calls to the same path (avoids Windows `user-mapped section open` lock retries).
- Pass multiline Python through single-quoted here-strings (`@' ... '@ | .\.venv\Scripts\python.exe -`) to avoid `>` / `&&` parse errors in PowerShell 5.1.
- Map large files with one `Select-String` pass, then read 200–600 line ranges in parallel; avoid 60–80 line peephole loops.
