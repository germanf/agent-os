# Windows Setup (with OpenCode v2)

`install.sh` and `dashboard/start.sh` target Linux/macOS (bash, `.venv/bin/activate`,
`nohup`, nginx/systemd). On Windows run the equivalent steps in PowerShell.

## Prerequisites

- Python 3.11+ (`python --version`)
- Node.js 18+ with npm (`node --version`, `npm --version`)
- Git + GitHub CLI (optional, for PRs)
- OpenCode v2 CLI on PATH: `npm install -g @opencode/cli`

## 1. Backend and frontend

```powershell
Set-Location C:\path\to\agent-os
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r dashboard/requirements.txt
pip install ruff

npm install -g pnpm
Set-Location dashboard\frontend
pnpm install --frozen-lockfile
pnpm build
Set-Location ..\..
```

## 2. Credentials and OpenCode v2 server

`$env:` variables apply to the current PowerShell session only (no `.env` auto-loading).

```powershell
$env:DASH_USER = "admin"
$env:DASH_PASS = "choose-a-long-password"
$env:CHAT_BACKEND = "opencode"
$env:OPENCODE_PASSWORD = "choose-an-opencode-server-password"
$env:OPCODE_WORKDIR = (Get-Location).Path   # directory for OpenCode v2 sessions
```

In a **second terminal**, start the OpenCode v2 server on the port expected by the dashboard:

```powershell
$env:OPENCODE_PASSWORD = $env:OPENCODE_PASSWORD  # same password
opencode serve --port 8899 --hostname 127.0.0.1
```

Verify: `curl -u "opencode:$env:OPENCODE_PASSWORD" http://127.0.0.1:8899/api/info`

## 3. Start the dashboard

```powershell
uvicorn dashboard.main:app --host 127.0.0.1 --port 8765
```

Open `http://localhost:8765` and log in with `DASH_USER`/`DASH_PASS`.

Verification endpoints:
- `http://127.0.0.1:8765/api/health` (no auth)
- `GET /api/backends` → `opencode` should be `available: true`
- `POST /api/chats` with `{"tool_backend": "opencode"}` then `POST /api/chat/send`

> Docker-based `sandbox/` is optional and requires Docker Desktop. `git config core.hooksPath .githooks` enables the pre-push hook (needs Git Bash on PATH).
