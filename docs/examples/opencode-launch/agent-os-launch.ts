// Copy to %USERPROFILE%\.config\opencode\plugins\agent-os-launch.ts
// OpenCode v2 auto-discovers plugins in that directory and runs setup() on start.
import { Plugin } from "@opencode/plugin"
import { spawn } from "node:child_process"
import { readFileSync } from "node:fs"
import { connect } from "node:net"
import { homedir } from "node:os"
import { join } from "node:path"

interface LaunchService {
  name: string
  host: string
  port: number
  command: string
  args?: string[]
  cwd?: string
  prependPath?: string
  env?: Record<string, string>
  readyUrl?: string
  readyAuth?: string
  readyTimeoutMs?: number
}

interface LaunchConfig {
  enabled?: boolean
  services?: LaunchService[]
}

const globalState = globalThis as typeof globalThis & { __agentOsLaunch?: Promise<string[]> }

function launchConfigPath(): string {
  return join(process.env.USERPROFILE || homedir(), ".config", "opencode", "agent-os.launch.json")
}

function portListening(host: string, port: number, timeoutMs = 400): Promise<boolean> {
  return new Promise(resolve => {
    const socket = connect({ host, port })
    const done = (value: boolean) => {
      socket.destroy()
      resolve(value)
    }
    socket.setTimeout(timeoutMs)
    socket.once("connect", () => done(true))
    socket.once("timeout", () => done(false))
    socket.once("error", () => done(false))
  })
}

async function isReady(service: LaunchService): Promise<boolean> {
  if (!(await portListening(service.host, service.port))) return false
  if (!service.readyUrl) return true
  try {
    const headers: Record<string, string> = {}
    if (service.readyAuth) {
      headers.Authorization = `Basic ${Buffer.from(service.readyAuth).toString("base64")}`
    }
    const response = await fetch(service.readyUrl, {
      headers,
      signal: AbortSignal.timeout(1000),
    })
    return response.ok
  } catch {
    return false
  }
}

async function waitUntilReady(service: LaunchService, timeoutMs: number): Promise<boolean> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await isReady(service)) return true
    await new Promise(resolve => setTimeout(resolve, 250))
  }
  return isReady(service)
}

function serviceEnv(service: LaunchService): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = { ...process.env, ...(service.env ?? {}) }
  if (service.prependPath) {
    const pathKey = "Path" in env ? "Path" : "PATH"
    env[pathKey] = `${service.prependPath};${env[pathKey] ?? ""}`
  }
  return env
}

function startService(service: LaunchService): void {
  const child = spawn(service.command, service.args ?? [], {
    cwd: service.cwd,
    env: serviceEnv(service),
    detached: true,
    stdio: "ignore",
    windowsHide: true,
  })
  child.on("error", err => console.error(`[agent-os.launch] ${service.name} failed: ${err.message}`))
  child.unref()
}

async function ensureServices(): Promise<string[]> {
  const config = JSON.parse(readFileSync(launchConfigPath(), "utf8")) as LaunchConfig
  if (config.enabled === false) return ["disabled"]

  const results: string[] = []
  for (const service of config.services ?? []) {
    if (await isReady(service)) {
      results.push(`${service.name}: already running`)
      continue
    }
    startService(service)
    const ready = await waitUntilReady(service, service.readyTimeoutMs ?? 20000)
    results.push(`${service.name}: ${ready ? "started" : "start failed (not ready)"}`)
  }
  return results
}

export default Plugin.define({
  id: "agent-os.launch",
  async setup() {
    if (!globalState.__agentOsLaunch) {
      globalState.__agentOsLaunch = ensureServices().catch(err => {
        globalState.__agentOsLaunch = undefined
        throw err
      })
    }
    try {
      const summary = await globalState.__agentOsLaunch
      console.log(`[agent-os.launch] ${summary.join(" | ")}`)
    } catch (err) {
      console.error(`[agent-os.launch] ${String(err)}`)
    }
  },
})
