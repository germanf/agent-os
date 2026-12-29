# Configuración en Windows (con OpenCode v2)

`install.sh` y `dashboard/start.sh` apuntan a Linux/macOS (bash, `.venv/bin/activate`,
`nohup`, nginx/systemd). En Windows ejecutá los pasos equivalentes en PowerShell.

## Prerrequisitos

- Python 3.11+ (`python --version`)
- Node.js 18+ con npm (`node --version`, `npm --version`)
- Git + GitHub CLI (opcional, para PRs)
- CLI de OpenCode v2 en PATH: `npm install -g @opencode/cli`

## 1. Backend y frontend

```powershell
Set-Location C:\ruta\a\agent-os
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

## 2. Credenciales y servidor OpenCode v2

Las variables `$env:` valen solo en la sesión actual de PowerShell (no se carga `.env` automáticamente).

```powershell
$env:DASH_USER = "admin"
$env:DASH_PASS = "una-contrasena-larga"
$env:CHAT_BACKEND = "opencode"
$env:OPENCODE_PASSWORD = "password-del-servidor-opencode"
$env:OPCODE_WORKDIR = (Get-Location).Path   # directorio de las sesiones de OpenCode v2
```

En una **segunda terminal**, levantá el servidor v2 en el puerto que espera el dashboard:

```powershell
$env:OPENCODE_PASSWORD = "password-del-servidor-opencode"  # la misma
opencode serve --port 8899 --hostname 127.0.0.1
```

Verificación: `curl -u "opencode:$env:OPENCODE_PASSWORD" http://127.0.0.1:8899/api/info`

## 3. Iniciar el dashboard

```powershell
uvicorn dashboard.main:app --host 127.0.0.1 --port 8765
```

Abrí `http://localhost:8765` y logueate con `DASH_USER`/`DASH_PASS`.

Endpoints de verificación:
- `http://127.0.0.1:8765/api/health` (sin auth)
- `GET /api/backends` → `opencode` debe figurar `available: true`
- `POST /api/chats` con `{"tool_backend": "opencode"}` y luego `POST /api/chat/send`

> `sandbox/` con Docker es opcional y requiere Docker Desktop.
> `git config core.hooksPath .githooks` habilita el pre-push hook (necesita Git Bash en PATH).
