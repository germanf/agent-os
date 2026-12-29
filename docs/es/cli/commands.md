# Referencia de CLI

## CLIs Externos

La plataforma interactúa con varios CLIs externos. No están incluidos — deben instalarse por separado.

### Hermes

La CLI de la plataforma Hermes gestiona tableros kanban, jobs cron, skills y revisiones del curator.

```bash
# Kanban
hermes kanban list
hermes kanban create --queue "Fase 5" --title "Tarea"
hermes kanban complete <id>

# Cron
hermes cron list
hermes cron create --schedule "0 9 * * *" --command "..."

# Curator
hermes curator run

# Skills
hermes skills list
hermes skills install <ruta>
```

### Claude Code

```bash
claude -p "implementar feature X"                         # Una sola ejecución
claude -p "continue" --resume <sesión>                     # Reanudar conversación
claude -p "explica este código" --output-format stream-json # Para uso programático
```

### Headroom

Proxy de compresión de contexto y optimización de tokens:

```bash
headroom                                       # Iniciar proxy
headroom remember "contexto importante"        # Almacenar en memoria
headroom recall                                # Recuperar contexto
headroom learn                                 # Aprender de patrones
headroom status                                # Estado del proxy
```

### OpenCode (v2)

```bash
$env:OPENCODE_PASSWORD = "secreto"
opencode serve --port 8899 --hostname 127.0.0.1  # Iniciar servidor v2 (Basic Auth: opencode:<password>)
opencode run "implementar feature"               # Tarea única (--format json)
```

El backend `opencode` del dashboard usa la API v2 de sesiones/eventos (`/api/session`,
`/api/session/{id}/prompt`, `/api/event`). Configurá `OPENCODE_PASSWORD` con el mismo
valor en `opencode serve` y en `uvicorn`. En Windows, `install.sh` es solo Linux/macOS;
ver `docs/es/development/windows.md`.

## Comandos Internos

### Backend

```bash
uvicorn dashboard.main:app --port 8765 --reload                    # Servidor de desarrollo
python3 -m py_compile dashboard/main.py                             # Verificación sintáctica
ruff check dashboard/                                                # Lint
```

### Frontend

```bash
pnpm run dev         # Servidor de desarrollo (puerto 5173, proxy al backend)
pnpm run build       # Build de producción
pnpm run test        # Ejecutar tests
pnpm run lint        # ESLint
```

### Despliegue

```bash
bash dashboard/start.sh   # Despliegue completo de producción (idempotente)
bash dashboard/restore.sh # Restaurar BD desde backup
bash dashboard/diagnose.sh # Diagnóstico de VM (español)
```
