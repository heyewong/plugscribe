import { mockSnapshot } from "@/mock-data"
import { storedLocale, translate } from "@/lib/i18n"
import type { Recording, Snapshot, UpdateState, VolumeCandidate, VoiceprintProfile } from "@/types"

export function isActiveRecording(recording: Recording): boolean {
  return recording.status === "running" || ["waiting", "waiting_stable", "importing", "imported", "transcribing", "exporting"].includes(recording.stage)
}

const useDemo = import.meta.env.DEV && new URLSearchParams(window.location.search).has("demo")

export class ApiError extends Error {
  readonly payload: Record<string, unknown>

  constructor(message: string, payload: Record<string, unknown>) {
    super(message)
    this.name = "ApiError"
    this.payload = payload
  }
}

async function parseResponse<T>(response: Response): Promise<T> {
  let payload: unknown
  try {
    payload = await response.json()
  } catch {
    throw new Error(translate(storedLocale(), "本地服务返回了无法读取的结果"))
  }
  if (!response.ok || (payload && typeof payload === "object" && (payload as { accepted?: boolean }).accepted === false)) {
    const body = payload && typeof payload === "object" ? payload as Record<string, unknown> : {}
    const error = body as { error?: string; message?: string }
    throw new ApiError(error.error || error.message || translate(storedLocale(), "操作失败"), body)
  }
  return payload as T
}

export async function fetchSnapshot(): Promise<Snapshot> {
  if (useDemo) return structuredClone(mockSnapshot)
  const [library, runtime, settings] = await Promise.all([
    parseResponse<{ items: Array<Record<string, unknown>>; total: number }>(await fetch("/api/recordings?limit=200", { cache: "no-store" })),
    parseResponse<Record<string, unknown>>(await fetch("/api/runtime", { cache: "no-store" })),
    parseResponse<Record<string, unknown>>(await fetch("/api/settings", { cache: "no-store" })),
  ])
  const tasks = library.items.map(normalizeRecording)
  const runtimeState = runtime as {
    release_version?: string
    configured?: boolean
    library_id?: string | null
    mcp_client?: Snapshot["mcp_client"]
    worker?: { status?: string }
    devices?: Array<Record<string, unknown>>
    batch?: Record<string, unknown> | null
    scan?: { last_at?: string | null; last_message?: string | null }
    output_dir?: string
    transcription?: Snapshot["model"]
    platform?: Snapshot["runtime"] extends { platform?: infer T } ? T : never
    update?: UpdateState
  }
  const devices = (runtimeState.devices || []).map((device) => ({
    ...device,
    id: String(device.id || ""),
    connected: Boolean(device.connected),
    status: device.connected ? "已连接" : "未连接",
    display_name: typeof device.display_name === "string" ? device.display_name : null,
    model: typeof device.model === "string" ? device.model : null,
    volume: typeof device.volume_name === "string" ? device.volume_name : null,
    batch: device.batch && typeof device.batch === "object" ? device.batch as Snapshot["batch"] : null,
  }))
  const fallbackDevice = devices.find((device) => device.connected) || devices[0] || { id: "primary", connected: false, status: "未连接" }
  const active = tasks.filter(isActiveRecording).length
  const failed = tasks.filter((item) => item.status === "failed" || item.stage === "failed").length
  const completed = tasks.filter((item) => ["completed", "no_speech"].includes(item.stage)).length
  return {
    configured: runtimeState.configured !== false,
    library_id: runtimeState.library_id || null,
    mcp_client: runtimeState.mcp_client,
    device: fallbackDevice,
    devices,
    model: runtimeState.transcription || { provider: String(settings.transcription_provider || "local"), label: "转录服务", available: true },
    output_dir: runtimeState.output_dir,
    runtime: { release_version: runtimeState.release_version, dashboard_healthy: true, worker_status: runtimeState.worker?.status || "unknown", platform: runtimeState.platform, update: runtimeState.update },
    scan: runtimeState.scan,
    batch: runtimeState.batch || null,
    current_task: tasks.find((item) => item.status === "running") || null,
    settings,
    summary: { files: Number(runtimeState.batch?.files_seen || 0), tasks: library.total, active, failed, completed },
    tasks,
  }
}

export async function fetchRecording(id: string): Promise<Recording> {
  if (useDemo) {
    const recording = mockSnapshot.tasks.find((item) => item.id === id)
    if (!recording) throw new Error("找不到录音")
    return structuredClone(recording)
  }
  const value = await parseResponse<Record<string, unknown>>(await fetch(`/api/recordings/${encodeURIComponent(id)}`, { cache: "no-store" }))
  return normalizeRecording(value)
}

const stageLabels: Record<string, string> = {
  discovered: "已发现", waiting: "等待处理", waiting_stable: "等待稳定", importing: "正在导入",
  imported: "等待转录", transcribing: "正在转录", exporting: "正在导出", completed: "已完成",
  no_speech: "无有效语音", failed: "需重试",
}

function normalizeRecording(value: Record<string, unknown>): Recording {
  const artifacts = value.artifacts && typeof value.artifacts === "object" ? value.artifacts as Record<string, unknown> : {}
  const sources = Array.isArray(value.sources) ? value.sources.map((source) => {
    const item = source as Record<string, unknown>
    return {
      device_id: typeof item.device_id === "string" ? item.device_id : null,
      device_name: typeof item.device_name === "string" ? item.device_name : typeof item.source_name === "string" ? item.source_name : null,
      source_path: typeof item.source_path === "string" ? item.source_path : null,
      imported_at: typeof item.imported_at === "string" ? item.imported_at : null,
    }
  }) : []
  const stage = String(value.stage || "discovered") as Recording["stage"]
  const previewValue = value.preview && typeof value.preview === "object" ? value.preview as Recording["preview"] : undefined
  const previewText = typeof value.transcript_preview === "string" ? value.transcript_preview : previewValue?.text
  return {
    ...(value as unknown as Recording),
    id: String(value.id),
    filename: String(value.original_filename || value.filename || "录音"),
    topic_title: typeof value.topic_title === "string" ? value.topic_title : null,
    source_mtime: typeof value.recorded_at === "string" ? value.recorded_at : typeof value.source_mtime === "string" ? value.source_mtime : null,
    stage,
    stage_label: stageLabels[stage] || stage,
    status: String(value.status || "waiting"),
    markdown_path: typeof artifacts.markdown === "string" ? artifacts.markdown : typeof value.markdown_path === "string" ? value.markdown_path : null,
    txt_path: typeof artifacts.txt === "string" ? artifacts.txt : typeof value.txt_path === "string" ? value.txt_path : null,
    srt_path: typeof artifacts.srt === "string" ? artifacts.srt : typeof value.srt_path === "string" ? value.srt_path : null,
    output_dir: typeof value.output_dir === "string" ? value.output_dir : null,
    preview: previewText === undefined ? previewValue : { ...previewValue, text: previewText },
    device_id: typeof value.device_id === "string" ? value.device_id : null,
    device_name: typeof value.device_name === "string" ? value.device_name : null,
    sources,
  }
}

export async function postAction<T = { accepted: boolean; message?: string }>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  return requestAction<T>("POST", path, body)
}

export async function patchAction<T = { accepted: boolean; message?: string }>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  return requestAction<T>("PATCH", path, body)
}

async function requestAction<T>(method: "POST" | "PATCH", path: string, body: Record<string, unknown>): Promise<T> {
  if (useDemo) return { accepted: true, message: translate(storedLocale(), "演示操作已完成") } as T
  return parseResponse<T>(
    await fetch(path, {
      method,
      headers: {
        "Content-Type": "application/json",
        "X-PlugScribe-Token": window.__PLUGSCRIBE_AUTH__ || "",
      },
      body: JSON.stringify(body),
    }),
  )
}

export const isDemoMode = useDemo

export async function fetchVoiceprints(): Promise<{ supported: boolean; profiles: VoiceprintProfile[] }> {
  if (useDemo) return { supported: true, profiles: [] }
  return parseResponse(await fetch("/api/voiceprints", { cache: "no-store" }))
}

export async function fetchVolumeCandidates(): Promise<{ items: VolumeCandidate[]; pending: VolumeCandidate[] }> {
  if (useDemo) return { items: [], pending: [] }
  const value = await parseResponse<{ items?: unknown; pending?: unknown }>(
    await fetch("/api/volumes/candidates", { cache: "no-store" }),
  )
  return {
    items: Array.isArray(value.items) ? value.items as VolumeCandidate[] : [],
    pending: Array.isArray(value.pending) ? value.pending as VolumeCandidate[] : [],
  }
}
