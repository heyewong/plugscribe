import { useEffect, useMemo, useRef, useState } from "react"
import {
  AudioLines,
  Bot,
  FolderOpen,
  HardDrive,
  Loader2,
  Plug,
  Plus,
  Play,
  SlidersHorizontal,
  Webhook,
  X,
} from "lucide-react"
import { useQueryClient } from "@tanstack/react-query"
import { useSearchParams } from "react-router-dom"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Separator } from "@/components/ui/separator"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { Switch } from "@/components/ui/switch"
import { ApiError, fetchVoiceprints, postAction } from "@/lib/api"
import { deviceTitle, isRecorderDevice } from "@/lib/devices"
import { useI18n, type Locale } from "@/lib/i18n"
import { useVolumeCandidates } from "@/hooks/use-volume-candidates"
import { cn } from "@/lib/utils"
import type { Snapshot, VolumeCandidate, VoiceprintProfile } from "@/types"

type Pane = "transcription" | "titles" | "files" | "general" | "events" | "mcp"

interface SettingsPageProps {
  snapshot: Snapshot
  onSaved: () => void
}

interface EventHookForm {
  enabled: boolean
  events: string[]
  webhook_url: string
  command: string
  timeout_seconds: number
  allow_remote_webhook: boolean
}

interface McpForm {
  enabled: boolean
  allowed_library_ids: string[]
  api_base_url: string
  max_transcript_chars: number
}

interface FormValues {
  transcription_provider: string
  language: string
  source_dir: string
  sources: string[]
  output_dir: string
  model_path: string
  auto_transcribe: boolean
  scan_interval_seconds: number
  stable_window_seconds: number
  include_timestamps: boolean
  skip_silence: boolean
  silence_skip_threshold_db: number
  include_speakers: boolean
  local_diarization: boolean
  diarization_num_speakers: number
  output_formats: string[]
  login_start: boolean
  title_enabled: boolean
  title_provider: string
  title_model: string
  title_credentials_configured: boolean
  minimax_api_key_file: string
  minimax_api_key: string
  stt_hub_api_key: string
  minimax_api_key_configured: boolean
  minimax_credential_source: string
  stt_hub_api_key_configured: boolean
  minimax_endpoint: string
  minimax_model: string
  minimax_chunk_seconds: number
  minimax_chunking: string
  minimax_overlap_seconds: number
  stt_hub_chunk_seconds: number
  stt_hub_chunking: string
  stt_hub_overlap_seconds: number
  event_hook: EventHookForm
  mcp: McpForm
}

const panes: Array<{ id: Pane; label: string; icon: typeof AudioLines }> = [
  { id: "transcription", label: "转录", icon: AudioLines },
  { id: "titles", label: "AI 标题", icon: Bot },
  { id: "files", label: "文件与设备", icon: HardDrive },
  { id: "general", label: "启动与诊断", icon: SlidersHorizontal },
  { id: "events", label: "事件钩子", icon: Webhook },
  { id: "mcp", label: "MCP Server", icon: Plug },
]

const paneIds = new Set<Pane>(panes.map((pane) => pane.id))

function paneFromSearch(value: string | null): Pane | null {
  return value && paneIds.has(value as Pane) ? value as Pane : null
}

function settingsFrom(snapshot: Snapshot): FormValues {
  const value = snapshot.settings || {}
  const string = (key: string, fallback = "") => typeof value[key] === "string" ? value[key] as string : fallback
  const number = (key: string, fallback: number) => typeof value[key] === "number" ? value[key] as number : fallback
  const boolean = (key: string, fallback: boolean) => typeof value[key] === "boolean" ? value[key] as boolean : fallback
  const formats = Array.isArray(value.output_formats) ? value.output_formats.filter((item): item is string => typeof item === "string") : ["markdown", "txt", "srt"]
  const sources = Array.isArray(value.sources) ? value.sources.filter((item): item is string => typeof item === "string") : []
  const sourceDir = string("source_dir", snapshot.device.source_dir || "")
  const supportsLocal = snapshot.runtime?.platform?.supports_local_transcription !== false
  const provider = string("transcription_provider", snapshot.model.provider || (supportsLocal ? "local" : "minimax"))
  const endpointProfile = string("minimax_endpoint_profile", "minimax")
  const selectedProvider = provider === "minimax" && endpointProfile === "stt-hub" ? "stt-hub" : provider
  const hookValue = (value.event_hook && typeof value.event_hook === "object" ? value.event_hook : {}) as Record<string, unknown>
  const hookEvents = Array.isArray(hookValue.events)
    ? hookValue.events.filter((item): item is string => typeof item === "string")
    : ["transcription.completed"]
  const hookCommand = Array.isArray(hookValue.command)
    ? hookValue.command.filter((item): item is string => typeof item === "string")
    : []
  const mcpValue = (value.mcp && typeof value.mcp === "object" ? value.mcp : {}) as Record<string, unknown>
  const allowedLibraryIds = Array.isArray(mcpValue.allowed_library_ids)
    ? mcpValue.allowed_library_ids.filter((item): item is string => typeof item === "string")
    : []
  return {
    transcription_provider: !supportsLocal && selectedProvider === "local" ? "minimax" : selectedProvider,
    language: string("language", "zh"),
    source_dir: sourceDir,
    sources: sources.length ? sources : sourceDir ? [sourceDir] : [],
    output_dir: string("output_dir", snapshot.output_dir || ""),
    model_path: string("model_path"),
    auto_transcribe: boolean("auto_transcribe", true),
    scan_interval_seconds: number("scan_interval_seconds", 10),
    stable_window_seconds: number("stable_window_seconds", 5),
    include_timestamps: boolean("include_timestamps", true),
    skip_silence: boolean("skip_silence", true),
    silence_skip_threshold_db: number("silence_skip_threshold_db", -35),
    include_speakers: boolean("include_speakers", true),
    local_diarization: boolean("local_diarization", true),
    diarization_num_speakers: number("diarization_num_speakers", 0),
    output_formats: formats,
    login_start: boolean("login_start", false),
    title_enabled: boolean("title_enabled", false),
    title_provider: string("title_provider", "deepseek"),
    title_model: string("title_model", "deepseek-flash"),
    title_credentials_configured: boolean("title_credentials_configured", false),
    minimax_api_key_file: "",
    minimax_api_key: "",
    stt_hub_api_key: "",
    minimax_api_key_configured: boolean("minimax_api_key_configured", false),
    minimax_credential_source: string("minimax_credential_source", "none"),
    stt_hub_api_key_configured: boolean("stt_hub_api_key_configured", false),
    minimax_endpoint: string("minimax_endpoint", "https://api.minimaxi.com/v1/speech_to_text"),
    minimax_model: string("minimax_model", "asr-1.0"),
    minimax_chunk_seconds: number("minimax_chunk_seconds", 240),
    minimax_chunking: string("minimax_chunking", "silence"),
    minimax_overlap_seconds: number("minimax_overlap_seconds", 8),
    stt_hub_chunk_seconds: number("stt_hub_chunk_seconds", 120),
    stt_hub_chunking: string("stt_hub_chunking", "silence"),
    stt_hub_overlap_seconds: number("stt_hub_overlap_seconds", 2),
    event_hook: {
      enabled: typeof hookValue.enabled === "boolean" ? hookValue.enabled : false,
      events: hookEvents.length ? hookEvents : ["transcription.completed"],
      webhook_url: typeof hookValue.webhook_url === "string" ? hookValue.webhook_url : "",
      command: hookCommand.join("\n"),
      timeout_seconds: typeof hookValue.timeout_seconds === "number" ? hookValue.timeout_seconds : 5,
      allow_remote_webhook: typeof hookValue.allow_remote_webhook === "boolean" ? hookValue.allow_remote_webhook : false,
    },
    mcp: {
      enabled: typeof mcpValue.enabled === "boolean" ? mcpValue.enabled : false,
      allowed_library_ids: allowedLibraryIds,
      api_base_url: typeof mcpValue.api_base_url === "string" ? mcpValue.api_base_url : "http://127.0.0.1:8765",
      max_transcript_chars: typeof mcpValue.max_transcript_chars === "number" ? mcpValue.max_transcript_chars : 20000,
    },
  }
}

function editableSettings({ title_credentials_configured: _titleConfigured, minimax_api_key_configured: _minimaxConfigured, minimax_credential_source: _minimaxSource, stt_hub_api_key_configured: _hubConfigured, ...editable }: FormValues) {
  void _titleConfigured; void _minimaxConfigured; void _minimaxSource; void _hubConfigured
  return editable
}

interface PreflightItem {
  key: string
  label: string
  message: string
  next_step: string
}

function preflightErrors(error: unknown): PreflightItem[] {
  if (!(error instanceof ApiError)) return []
  const preflight = error.payload.preflight
  if (!preflight || typeof preflight !== "object") return []
  const items = (preflight as { items?: unknown }).items
  if (!Array.isArray(items)) return []
  return items.flatMap((item): PreflightItem[] => {
    if (!item || typeof item !== "object") return []
    const value = item as Record<string, unknown>
    if (value.status !== "error" || typeof value.message !== "string") return []
    return [{
      key: typeof value.key === "string" ? value.key : "",
      label: typeof value.label === "string" ? value.label : "设置",
      message: value.message,
      next_step: typeof value.next_step === "string" ? value.next_step : "",
    }]
  })
}

function paneForPreflight(item: PreflightItem): Pane {
  if (["source", "output", "app_data", "path_boundary"].includes(item.key)) return "files"
  if (item.key === "config" && item.message.includes("event_hook")) return "events"
  if (item.key === "config" && item.message.includes("mcp")) return "mcp"
  return item.key === "config" ? "files" : "transcription"
}

export function SettingsPage({ snapshot, onSaved }: SettingsPageProps) {
  const { t, locale, setLocale } = useI18n()
  const [searchParams] = useSearchParams()
  const requestedPane = paneFromSearch(searchParams.get("pane"))
  const focusVolume = searchParams.get("volume")
  const initial = useMemo(() => settingsFrom(snapshot), [snapshot])
  const [pane, setPane] = useState<Pane>(requestedPane || "transcription")
  const [form, setForm] = useState(initial)
  const [apiKey, setApiKey] = useState("")
  const [saving, setSaving] = useState(false)
  const [checking, setChecking] = useState(false)
  const [minimaxChecking, setMinimaxChecking] = useState(false)
  const [installingModel, setInstallingModel] = useState(false)
  const previousInitial = useRef<FormValues | null>(null)
  const allowSnapshotReset = useRef(false)
  const dirty = JSON.stringify(editableSettings(form)) !== JSON.stringify(editableSettings(initial)) || Boolean(apiKey)
  const supportsLocal = snapshot.runtime?.platform?.supports_local_transcription !== false

  useEffect(() => {
    if (requestedPane) setPane(requestedPane)
  }, [requestedPane])

  useEffect(() => {
    const changed = previousInitial.current !== null && JSON.stringify(previousInitial.current) !== JSON.stringify(initial)
    // Background refetches must not overwrite an in-progress edit. A reset is
    // allowed only on first load, when there are no edits, or after a save.
    if (previousInitial.current === null || !dirty || (allowSnapshotReset.current && changed)) {
      setForm(initial)
      allowSnapshotReset.current = false
    }
    previousInitial.current = initial
  }, [initial, dirty])

  const set = <K extends keyof FormValues>(key: K, value: FormValues[K]) => setForm((current) => ({ ...current, [key]: value }))

  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (!dirty) return
      event.preventDefault()
    }
    window.addEventListener("beforeunload", beforeUnload)
    return () => window.removeEventListener("beforeunload", beforeUnload)
  }, [dirty])

  const choosePath = async (kind: "source_dir" | "output_dir" | "model_path" | "minimax_api_key_file") => {
    try {
      const result = await postAction<{ path?: string }>("/api/settings/choose", { kind })
      if (result.path) set(kind, result.path)
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("无法选择路径"))
    }
  }

  const addSource = async () => {
    try {
      const result = await postAction<{ path?: string }>("/api/settings/choose", { kind: "source_dir" })
      if (!result.path || form.sources.includes(result.path)) return
      setForm((current) => ({ ...current, source_dir: current.source_dir || result.path || "", sources: [...current.sources, result.path as string] }))
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("无法选择路径"))
    }
  }

  const removeSource = (path: string) => setForm((current) => {
    const sources = current.sources.filter((item) => item !== path)
    return { ...current, sources, source_dir: sources[0] || "" }
  })

  const save = async () => {
    if (form.transcription_provider === "minimax" && !form.minimax_api_key_configured && !form.minimax_api_key) {
      setPane("transcription")
      toast.error(t("请先填写 MiniMax API Key"))
      return
    }
    if (form.transcription_provider === "stt-hub" && !form.stt_hub_api_key_configured && !form.stt_hub_api_key) {
      setPane("transcription")
      toast.error(t("请先填写 STT Hub Token"))
      return
    }
    if (form.title_enabled && !form.title_credentials_configured && !apiKey) {
      setPane("titles")
      toast.error(t("请先填写 DeepSeek API Key"))
      return
    }
    if (form.event_hook.enabled && !form.event_hook.webhook_url.trim() && !form.event_hook.command.trim()) {
      setPane("events")
      toast.error(t("事件钩子已启用，请至少填写一个 Webhook URL 或命令"))
      return
    }
    setSaving(true)
    try {
      const settings: Record<string, unknown> = { ...form }
      settings.event_hook = {
        ...form.event_hook,
        events: form.event_hook.events.length ? form.event_hook.events : ["transcription.completed"],
        command: form.event_hook.command.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
      }
      delete settings.login_start
      delete settings.title_credentials_configured
      delete settings.minimax_api_key_configured
      delete settings.minimax_credential_source
      delete settings.stt_hub_api_key_configured
      delete settings.minimax_api_key
      delete settings.stt_hub_api_key
      const service = form.transcription_provider
      settings.transcription_provider = service === "local" ? "local" : "minimax"
      settings.minimax_endpoint_profile = service === "stt-hub" ? "stt-hub" : "minimax"
      if (!form.minimax_api_key_file) delete settings.minimax_api_key_file
      delete settings.stt_hub_api_key_file
      if (form.transcription_provider === "minimax" && form.minimax_api_key) {
        await postAction("/api/settings/minimax-credentials", { api_key: form.minimax_api_key })
        set("minimax_api_key", "")
      }
      if (form.transcription_provider === "stt-hub" && form.stt_hub_api_key) {
        await postAction("/api/settings/stt-hub-credentials", { api_key: form.stt_hub_api_key })
        set("stt_hub_api_key", "")
      }
      await postAction("/api/settings/save", settings)
      if (form.login_start !== initial.login_start) await postAction("/api/settings/login-start", { enabled: form.login_start })
      if (apiKey || form.title_enabled !== initial.title_enabled || form.title_model !== initial.title_model) {
        await postAction("/api/settings/title-provider", {
          enabled: form.title_enabled,
          provider: form.title_provider,
          model: form.title_model,
          ...(apiKey ? { api_key: apiKey } : {}),
        })
      }
      setApiKey("")
      toast.success(t("设置已保存"))
      allowSnapshotReset.current = true
      onSaved()
    } catch (error) {
      const failures = preflightErrors(error)
      if (failures.length) {
        setPane(paneForPreflight(failures[0]))
        toast.error(t("设置未保存"), {
          description: (
            <ul className="mt-1 list-disc space-y-1 pl-4 text-left">
              {failures.map((item, index) => (
                <li key={`${item.key}-${index}`}>
                  {t(item.label)}：{item.message}
                  {item.next_step && <span className="text-muted-foreground">（{item.next_step}）</span>}
                </li>
              ))}
            </ul>
          ),
          duration: 10000,
        })
      } else {
        toast.error(error instanceof Error ? t(error.message) : t("保存失败"))
      }
    } finally {
      setSaving(false)
    }
  }

  const checkTitleProvider = async () => {
    setChecking(true)
    try {
      const result = await postAction<{ available?: boolean; message?: string }>("/api/settings/title-provider/check", apiKey ? { api_key: apiKey } : {})
      if (result.available === false) throw new Error(result.message || t("连接不可用"))
      toast.success(t("DeepSeek 验证成功"))
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("检查失败"))
    } finally {
      setChecking(false)
    }
  }

  const checkMiniMax = async () => {
    setMinimaxChecking(true)
    try {
      const result = await postAction<{ available?: boolean; reachable?: boolean; message?: string }>("/api/settings/minimax-credentials/check", form.minimax_api_key ? { api_key: form.minimax_api_key } : {})
      if (result.reachable && result.available === false) {
        toast.error(t("未能完成验证，请稍后重试"))
        return
      }
      if (result.available === false) throw new Error(result.message || t("连接不可用"))
      toast.success(t("MiniMax 验证成功，可以转录"))
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("验证失败"))
    } finally {
      setMinimaxChecking(false)
    }
  }

  const changeMiniMaxKey = (value: string) => {
    set("minimax_api_key", value)
  }

  const clearMiniMaxKey = async () => {
    try {
      await postAction("/api/settings/minimax-credentials", { action: "clear" })
      setForm((current) => ({ ...current, minimax_api_key: "", minimax_api_key_configured: false, minimax_credential_source: "none" }))
      toast.success(t("MiniMax API Key 已清除"))
      onSaved()
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("清除失败"))
    }
  }

  const clearSttHubKey = async () => {
    try {
      await postAction("/api/settings/stt-hub-credentials", { action: "clear" })
      setForm((current) => ({ ...current, stt_hub_api_key: "", stt_hub_api_key_configured: false }))
      toast.success(t("STT Hub Token 已清除"))
      onSaved()
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("清除失败"))
    }
  }

  const installLocalModel = async () => {
    setInstallingModel(true)
    try {
      await postAction("/api/local-runtime/install", {})
      toast.success(t("本机 Whisper 模型已安装"))
      onSaved()
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("模型安装失败，可重试"))
    } finally {
      setInstallingModel(false)
    }
  }

  const changeUiLanguage = async (next: Locale) => {
    if (next === locale) return
    const previous = locale
    setLocale(next)
    try {
      const result = await postAction<{ accepted?: boolean }>("/api/settings/ui-language", { ui_language: next })
      if (result.accepted === false) throw new Error(t("保存失败"))
      onSaved()
    } catch (error) {
      setLocale(previous)
      toast.error(error instanceof Error ? t(error.message) : t("保存失败"))
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden bg-background">
      <header className="flex h-14 shrink-0 items-center border-b px-5">
        <SidebarTrigger className="mr-2 md:hidden" />
        <h1 className="text-[17px] font-semibold tracking-[-0.025em]">{t("设置")}</h1>
        <div className="ml-auto flex items-center gap-3">
          {dirty && <span className="text-xs text-muted-foreground">{t("未保存")}</span>}
          <Button size="sm" disabled={!dirty || saving} onClick={save}>
            {saving && <Loader2 className="animate-spin" />}
            {t("保存")}
          </Button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <nav className="hidden w-48 shrink-0 border-r px-3 py-4 md:block">
          {panes.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => setPane(id)}
              className={cn("mb-1 flex h-9 w-full items-center gap-2.5 rounded-md px-3 text-left text-sm transition-colors", pane === id ? "bg-accent font-medium text-accent-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground")}
            >
              <Icon className="size-4" />{t(label)}
            </button>
          ))}
        </nav>

        <div className="min-w-0 flex-1 overflow-y-auto">
          <div className="border-b px-4 py-2 md:hidden">
            <select className="h-9 w-full rounded-md border bg-background px-3 text-sm" value={pane} onChange={(event) => setPane(event.target.value as Pane)}>
              {panes.map((item) => <option key={item.id} value={item.id}>{t(item.label)}</option>)}
            </select>
          </div>
          <main className="mx-auto w-full max-w-[680px] px-5 py-8 lg:py-10">
            {pane === "transcription" && <TranscriptionPane form={form} set={set} choose={choosePath} supportsLocal={supportsLocal} onClearMiniMax={clearMiniMaxKey} onClearSttHub={clearSttHubKey} onCheckMiniMax={checkMiniMax} onChangeMiniMaxKey={changeMiniMaxKey} minimaxChecking={minimaxChecking} onInstallModel={installLocalModel} installingModel={installingModel} />}
            {pane === "titles" && <TitlesPane form={form} set={set} apiKey={apiKey} setApiKey={setApiKey} checking={checking} onCheck={checkTitleProvider} />}
            {pane === "files" && <FilesPane form={form} set={set} choose={choosePath} addSource={addSource} removeSource={removeSource} devices={snapshot.devices || [snapshot.device]} focusRoot={focusVolume} onSaved={onSaved} />}
            {pane === "general" && <GeneralPane form={form} set={set} snapshot={snapshot} locale={locale} onLocaleChange={changeUiLanguage} />}
            {pane === "events" && <EventHookPane form={form} set={set} />}
            {pane === "mcp" && <McpPane form={form} set={set} snapshot={snapshot} />}
          </main>
        </div>
      </div>
    </div>
  )
}

type SetValue = <K extends keyof FormValues>(key: K, value: FormValues[K]) => void

function PaneTitle({ title, description }: { title: string; description?: string }) {
  return <div className="mb-8"><h2 className="text-xl font-semibold tracking-[-0.025em]">{title}</h2>{description && <p className="mt-1.5 text-sm text-muted-foreground">{description}</p>}</div>
}

function SettingRow({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return <div className="flex min-h-16 items-center gap-5 py-4"><div className="min-w-0 flex-1"><div className="text-sm font-medium">{label}</div>{hint && <div className="mt-1 text-xs leading-5 text-muted-foreground">{hint}</div>}</div><div className="shrink-0">{children}</div></div>
}

function PathField({ value, onChange, onChoose, file = false }: { value: string; onChange: (value: string) => void; onChoose: () => void; file?: boolean }) {
  const { t } = useI18n()
  return <div className="flex gap-2"><Input value={value} readOnly onChange={(event) => onChange(event.target.value)} className="min-w-0 flex-1 font-mono text-xs" /><Button variant="outline" size="icon" onClick={onChoose} aria-label={file ? t("选择文件") : t("选择目录")}><FolderOpen /></Button></div>
}

function TranscriptionPane({ form, set, choose, supportsLocal, onClearMiniMax, onClearSttHub, onCheckMiniMax, onChangeMiniMaxKey, minimaxChecking, onInstallModel, installingModel }: { form: FormValues; set: SetValue; choose: (kind: "source_dir" | "output_dir" | "model_path" | "minimax_api_key_file") => void; supportsLocal: boolean; onClearMiniMax: () => void; onClearSttHub: () => void; onCheckMiniMax: () => void; onChangeMiniMaxKey: (value: string) => void; minimaxChecking: boolean; onInstallModel: () => void; installingModel: boolean }) {
  const { t } = useI18n()
  const remote = form.transcription_provider !== "local"
  const hub = form.transcription_provider === "stt-hub"
  const budgeted = form.transcription_provider === "minimax"
  const providerLabel = hub ? "STT Hub" : form.transcription_provider === "minimax" ? "MiniMax" : t("本机 Whisper")
  return <>
    <PaneTitle title={t("转录")} />
    <section className={cn("mb-6 rounded-xl border px-5 py-4", budgeted ? "border-amber-500/30 bg-amber-500/5" : "bg-card")}>
      <div className="text-sm font-medium">{t("当前转录服务：{provider}", { provider: providerLabel })}</div>
      <p className="mt-1 text-xs leading-5 text-muted-foreground">
        {hub
          ? t("STT Hub 由你自建，转录不消耗第三方 API 预算。")
          : remote
          ? t("使用远程服务转录会消耗 API 预算。暂停自动转录不会停止导入，但不会自动调用远程接口。")
          : t("音频在本机处理，不消耗 API 预算。")}
      </p>
    </section>
    <section className="rounded-xl border bg-card px-5">
      <SettingRow label={t("转录服务")}>
        <select className="h-9 w-48 rounded-md border bg-background px-3 text-sm" value={form.transcription_provider} onChange={(event) => {
          const provider = event.target.value
          set("transcription_provider", provider)
          if (provider === "stt-hub" && form.minimax_endpoint === "https://api.minimaxi.com/v1/speech_to_text") set("minimax_endpoint", "http://localhost:8188/v1/speech_to_text")
          if (provider === "minimax" && form.minimax_endpoint === "http://localhost:8188/v1/speech_to_text") set("minimax_endpoint", "https://api.minimaxi.com/v1/speech_to_text")
        }}>
          {supportsLocal && <option value="local">{t("本机 Whisper")}</option>}<option value="minimax">MiniMax</option><option value="stt-hub">STT Hub</option>
        </select>
      </SettingRow>
      <Separator />
      <SettingRow label={t("转录语言")} hint={t("选择送给转录引擎的语言；界面语言在“启动与诊断”中单独设置。")}>
        <select className="h-9 w-48 rounded-md border bg-background px-3 text-sm" value={form.language} onChange={(event) => set("language", event.target.value)}>
          {!["zh", "en"].includes(form.language) && <option value={form.language}>{form.language}</option>}
          <option value="zh">{t("中文")}</option>
          <option value="en">English</option>
        </select>
      </SettingRow>
      {supportsLocal && form.transcription_provider === "local" && <><Separator /><div className="py-4"><div className="mb-2 text-sm font-medium">{t("模型")}</div><PathField file value={form.model_path} onChange={(value) => set("model_path", value)} onChoose={() => choose("model_path")} /><div className="mt-2 flex items-center justify-between gap-3 text-xs text-muted-foreground"><span>{t("首次下载约 142 MiB，来源和校验固定；需要网络和约 284 MiB 可用空间。")}</span><Button variant="outline" size="sm" disabled={installingModel} onClick={onInstallModel}>{installingModel && <Loader2 className="animate-spin" />}{t("安装模型")}</Button></div></div></>}
      {form.transcription_provider === "minimax" && <><Separator /><MiniMaxCredential configured={form.minimax_api_key_configured} apiKey={form.minimax_api_key} onChange={onChangeMiniMaxKey} onClear={onClearMiniMax} onCheck={onCheckMiniMax} checking={minimaxChecking} /></>}
      {hub && <><Separator /><SecretCredential label="STT Hub Token" configured={form.stt_hub_api_key_configured} value={form.stt_hub_api_key} onChange={(value) => set("stt_hub_api_key", value)} onClear={onClearSttHub} /><Separator /><div className="py-4"><div className="mb-2 text-sm font-medium">{t("服务地址")}</div><Input value={form.minimax_endpoint} onChange={(event) => set("minimax_endpoint", event.target.value)} /></div></>}
      {remote && <><Separator /><SettingRow label={t("模型")}><Input className="w-52" value={form.minimax_model} onChange={(event) => set("minimax_model", event.target.value)} /></SettingRow></>}
    </section>
    <section className="mt-6 rounded-xl border bg-card px-5">
      <SettingRow label={t("跳过长静默")}><Switch checked={form.skip_silence} onCheckedChange={(value) => set("skip_silence", value)} /></SettingRow>
      <p className="pb-4 text-xs text-muted-foreground">{t("所有转录服务共用。默认跳过连续 5 秒以上的低音量静默，保留语音边缘和原始时间戳。轻声录音可调低阈值或关闭跳过。")}</p>
      {form.skip_silence && <SettingRow label={t("静默音量阈值")}><div className="flex items-center gap-2"><Input type="number" min={-80} max={-30} className="w-24" value={form.silence_skip_threshold_db} onChange={(event) => set("silence_skip_threshold_db", Number(event.target.value))} /><span className="text-xs text-muted-foreground">dB</span></div></SettingRow>}
      <Separator />
      <SettingRow label={t("时间戳")}><Switch checked={form.include_timestamps} onCheckedChange={(value) => set("include_timestamps", value)} /></SettingRow>
      <Separator />
      <SettingRow label={t("说话人")}><Switch checked={form.include_speakers} onCheckedChange={(value) => set("include_speakers", value)} /></SettingRow>
    </section>
    {supportsLocal && <DiarizationSettings form={form} set={set} />}
    {remote && <details className="mt-6 rounded-xl border bg-card px-5">
      <summary className="cursor-pointer select-none py-4 text-sm font-medium">{t("长录音")}</summary>
      <Separator />
      <SettingRow label={t("切片方式")}><select className="h-9 w-40 rounded-md border bg-background px-3 text-sm" value={hub ? form.stt_hub_chunking : form.minimax_chunking} onChange={(event) => set(hub ? "stt_hub_chunking" : "minimax_chunking", event.target.value)}><option value="silence">{t("在静默处切片")}</option><option value="fixed">{t("固定时长")}</option></select></SettingRow>
      <Separator />
      <SettingRow label={t("单段时长")}><NumberWithUnit value={hub ? form.stt_hub_chunk_seconds : form.minimax_chunk_seconds} unit={t("秒")} onChange={(value) => set(hub ? "stt_hub_chunk_seconds" : "minimax_chunk_seconds", value)} /></SettingRow>
      <Separator />
      <SettingRow label={t("上下文重叠")}><NumberWithUnit value={hub ? form.stt_hub_overlap_seconds : form.minimax_overlap_seconds} unit={t("秒")} onChange={(value) => set(hub ? "stt_hub_overlap_seconds" : "minimax_overlap_seconds", value)} /></SettingRow>
    </details>}
  </>
}

function DiarizationSettings({ form, set }: { form: FormValues; set: SetValue }) {
  const { t } = useI18n()
  const [installing, setInstalling] = useState(false)
  const [ready, setReady] = useState(false)
  const [profiles, setProfiles] = useState<VoiceprintProfile[]>([])
  const [removing, setRemoving] = useState<VoiceprintProfile | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    fetch("/api/diarization").then((response) => response.json()).then((value) => setReady(Boolean(value.models_ready))).catch(() => {})
    fetchVoiceprints().then((value) => setProfiles(value.profiles)).catch(() => {})
  }, [])
  const remove = async () => {
    if (!removing) return
    setBusy(true)
    try {
      await postAction("/api/voiceprints/remove", { profile_id: removing.id })
      setProfiles((current) => current.filter((profile) => profile.id !== removing.id))
      setRemoving(null)
      toast.success(t("已删除声纹档案"))
    } catch (error) { toast.error(error instanceof Error ? t(error.message) : t("删除失败")) }
    finally { setBusy(false) }
  }
  const install = async () => {
    setInstalling(true)
    try {
      await postAction("/api/diarization/install", {})
      setReady(true)
      toast.success(t("说话人模型已安装并校验"))
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("安装失败，请重试"))
    } finally { setInstalling(false) }
  }
  return <><section className="mt-6 rounded-xl border bg-card px-5">
    <SettingRow label={t("本机说话人分离")} hint={t("对整段录音统一识别声音，并尝试匹配你保存的声纹档案。")}><Switch checked={form.local_diarization} onCheckedChange={(value) => set("local_diarization", value)} /></SettingRow>
    {form.local_diarization && <>
      <Separator />
      <SettingRow label={t("声纹模型")} hint={ready ? t("已安装，音频在本机处理。历史转录需重新转录后才会更新。") : t("首次下载约 32 MiB，需要网络和约 96 MiB 空间。未安装时仍使用转录服务的未验证标签。")}><Button variant="outline" size="sm" disabled={installing} onClick={install}>{installing && <Loader2 className="animate-spin" />}{ready ? t("重新安装") : t("安装模型")}</Button></SettingRow>
      <Separator />
      <SettingRow label={t("说话人数")} hint={t("0 表示自动估计。只有确定实际人数时才指定；人数正确仍不保证每句归属正确。")}><Input type="number" min={0} max={20} className="w-24" value={form.diarization_num_speakers} onChange={(event) => set("diarization_num_speakers", Number(event.target.value))} /></SettingRow>
    </>}
    <Separator />
    <div className="space-y-3 py-4"><div className="text-sm font-medium">{t("已记住的说话人")}</div><p className="text-xs text-muted-foreground">{t("在录音详情勾选“以后自动识别此人”，即可保存声纹。")}</p>{profiles.map((profile) => <div key={profile.id} className="flex items-center justify-between gap-3 text-sm"><span>{profile.name}<span className="ml-2 text-xs text-muted-foreground">{t("{count} 条录音建档", { count: profile.recordings })}</span></span><Button size="sm" variant="ghost" onClick={() => setRemoving(profile)}>{t("删除")}</Button></div>)}{!profiles.length && <p className="text-xs text-muted-foreground">{t("尚未保存声纹档案")}</p>}</div>
  </section><Dialog open={Boolean(removing)} onOpenChange={(open) => { if (!open && !busy) setRemoving(null) }}><DialogContent><DialogHeader><DialogTitle>{t("删除“{name}”的声纹档案？", { name: removing?.name || "" })}</DialogTitle><DialogDescription>{t("删除后，新录音不会再凭这个档案自动认人。已有稿件中的名字保持不变。")}</DialogDescription></DialogHeader><DialogFooter><Button variant="outline" disabled={busy} onClick={() => setRemoving(null)}>{t("取消")}</Button><Button disabled={busy} onClick={remove}>{busy && <Loader2 className="animate-spin" />}{t("删除档案")}</Button></DialogFooter></DialogContent></Dialog></>
}

function MiniMaxCredential({ configured, apiKey, onChange, onClear, onCheck, checking }: { configured: boolean; apiKey: string; onChange: (value: string) => void; onClear: () => void; onCheck: () => void; checking: boolean }) {
  const { t } = useI18n()
  return <div className="py-4">
    <div className="text-sm font-medium">MiniMax API Key</div>
    <div className="mt-3 flex gap-2">
      <Input className="min-w-0 flex-1" type="password" autoComplete="new-password" value={apiKey} onChange={(event) => onChange(event.target.value)} placeholder={configured ? t("已保存，输入新 Key 可更换") : t("粘贴 API Key")} />
      <Button variant="outline" size="sm" disabled={(!configured && !apiKey) || checking} onClick={onCheck} title={t("使用合成测试音频验证，可能产生少量 MiniMax 用量")}>{checking && <Loader2 className="animate-spin" />}{t("验证")}</Button>
      {configured && <Button variant="ghost" size="sm" onClick={onClear}>{t("清除")}</Button>}
    </div>
  </div>
}

function SecretCredential({ label, configured, value, onChange, onClear }: { label: string; configured: boolean; value: string; onChange: (value: string) => void; onClear: () => void }) {
  const { t } = useI18n()
  return <div className="py-4"><div className="text-sm font-medium">{label}</div><div className="mt-3 flex gap-2"><Input className="min-w-0 flex-1" type="password" autoComplete="new-password" value={value} onChange={(event) => onChange(event.target.value)} placeholder={configured ? t("已保存，输入新 Token 可更换") : t("粘贴 Token")} />{configured && <Button variant="ghost" size="sm" onClick={onClear}>{t("清除")}</Button>}</div></div>
}

function NumberWithUnit({ value, unit, onChange }: { value: number; unit: string; onChange: (value: number) => void }) {
  return <div className="flex items-center gap-2"><Input type="number" min={0} className="w-24" value={value} onChange={(event) => onChange(Number(event.target.value))} /><span className="text-xs text-muted-foreground">{unit}</span></div>
}

function TitlesPane({ form, set, apiKey, setApiKey, checking, onCheck }: { form: FormValues; set: SetValue; apiKey: string; setApiKey: (value: string) => void; checking: boolean; onCheck: () => void }) {
  const { t } = useI18n()
  const [confirmEnable, setConfirmEnable] = useState(false)
  return <>
    <PaneTitle title={t("AI 标题")} description={t("转录完成后生成简短主题；失败不影响录音与转录。")} />
    <section className="rounded-xl border bg-card px-5">
      <SettingRow label={t("生成主题标题")}><Switch checked={form.title_enabled} onCheckedChange={(value) => value ? setConfirmEnable(true) : set("title_enabled", false)} /></SettingRow>
      {form.title_enabled && <>
        <Separator />
        <SettingRow label={t("服务")}><span className="text-sm">DeepSeek</span></SettingRow>
        <Separator />
        <SettingRow label={t("模型")}><Input className="w-52" value={form.title_model} onChange={(event) => set("title_model", event.target.value)} /></SettingRow>
        <Separator />
        <div className="py-4">
          <div className="text-sm font-medium">DeepSeek API Key</div>
          <div className="mt-3 flex gap-2"><Input type="password" autoComplete="new-password" value={apiKey} onChange={(event) => setApiKey(event.target.value)} placeholder={form.title_credentials_configured ? t("已保存，输入新 Key 可更换") : t("粘贴 API Key")} /><Button variant="outline" disabled={checking || (!apiKey && !form.title_credentials_configured)} onClick={onCheck}>{checking ? <Loader2 className="animate-spin" /> : <Play />}{t("验证")}</Button></div>
        </div>
      </>}
    </section>
    <Dialog open={confirmEnable} onOpenChange={setConfirmEnable}>
      <DialogContent>
        <DialogHeader><DialogTitle>{t("启用 AI 标题？")}</DialogTitle><DialogDescription>{t("PlugScribe 会将转录文字发送给 DeepSeek 生成主题标题。录音文件不会发送，标题失败也不会影响转录。")}</DialogDescription></DialogHeader>
        <DialogFooter><Button variant="outline" onClick={() => setConfirmEnable(false)}>{t("取消")}</Button><Button onClick={() => { set("title_enabled", true); setConfirmEnable(false) }}>{t("启用")}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </>
}

function FilesPane({ form, set, choose, addSource, removeSource, devices, focusRoot, onSaved }: { form: FormValues; set: SetValue; choose: (kind: "source_dir" | "output_dir" | "model_path") => void; addSource: () => void; removeSource: (path: string) => void; devices: Snapshot["device"][]; focusRoot: string | null; onSaved: () => void }) {
  const { t } = useI18n()
  const queryClient = useQueryClient()
  const { data } = useVolumeCandidates()
  const candidates = useMemo(() => data?.items || [], [data])
  const pendingVolumes = useMemo(() => data?.pending || [], [data])
  const [authorizing, setAuthorizing] = useState<string | null>(null)
  const [highlighted, setHighlighted] = useState<string | null>(null)
  const rowRefs = useRef(new Map<string, HTMLDivElement>())
  const focusedRoot = useRef<string | null>(null)
  const removableVolumes = [...pendingVolumes, ...candidates]

  useEffect(() => {
    if (!focusRoot || focusedRoot.current === focusRoot) return
    const row = rowRefs.current.get(focusRoot.toLocaleLowerCase())
    if (!row) return
    focusedRoot.current = focusRoot
    row.scrollIntoView({ block: "center", behavior: "smooth" })
    setHighlighted(focusRoot)
  }, [focusRoot, candidates, pendingVolumes])

  useEffect(() => {
    if (!highlighted) return
    const timer = window.setTimeout(() => setHighlighted(null), 3000)
    return () => window.clearTimeout(timer)
  }, [highlighted])

  const authorize = async (volume: VolumeCandidate) => {
    setAuthorizing(volume.root)
    try {
      await postAction("/api/settings/authorize-volume", { root: volume.root })
      if (!volume.configured && !form.sources.includes(volume.root)) {
        const sources = [...form.sources, volume.root]
        set("sources", sources)
        if (!form.source_dir) set("source_dir", volume.root)
      }
      toast.success(t("已允许该设备自动转录"))
      await queryClient.invalidateQueries({ queryKey: ["volume-candidates"] })
      onSaved()
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("授权失败"))
    } finally {
      setAuthorizing(null)
    }
  }

  const recorderDevices = devices.filter(isRecorderDevice)
  const localDevices = devices.filter((device) => !isRecorderDevice(device))
  return <>
    <PaneTitle title={t("文件与设备")} />
    <section className="mb-6 rounded-xl border bg-card px-5">
      <SettingRow label={t("自动转录")} hint={t("关闭后仍会安全导入录音，但不会自动调用转录服务。重新开启后会处理已导入的录音。")}>
        <Switch checked={form.auto_transcribe} onCheckedChange={(value) => set("auto_transcribe", value)} />
      </SettingRow>
    </section>
    <section className="overflow-hidden rounded-xl border bg-card">
      <div className="flex items-start justify-between gap-4 px-5 py-4">
        <div className="min-w-0">
          <div className="text-sm font-medium">{t("录音来源")}</div>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">{t("持续扫描目录及其子目录中的 WAV / MP3 / M4A。文件稳定后自动导入、去重并转录；不会删除或移动来源文件。")}</p>
        </div>
        <Button size="sm" variant="outline" onClick={addSource}><Plus />{t("添加")}</Button>
      </div>
      {form.sources.length > 0 ? form.sources.map((path) => (
        <div key={path} className="flex items-center gap-3 border-t px-5 py-3">
          <FolderOpen className="size-4 shrink-0 text-muted-foreground" />
          <span className="min-w-0 flex-1 truncate font-mono text-xs" title={path}>{path}</span>
          {form.sources.length > 1 && <Button size="icon" variant="ghost" className="size-7" onClick={() => removeSource(path)} aria-label={t("移除来源")}><X className="size-3.5" /></Button>}
        </div>
      )) : <div className="border-t px-5 py-4 text-xs text-muted-foreground">{t("尚未添加来源")}</div>}
    </section>
    {removableVolumes.length > 0 && <>
      <h3 className="mb-2 mt-8 px-1 text-xs font-medium text-muted-foreground">{t("待确认的可移动设备")}</h3>
      <section className="overflow-hidden rounded-xl border border-amber-500/30 bg-amber-500/5">
        <p className="px-5 py-3 text-xs leading-5 text-muted-foreground">
          {t("可移动盘默认不会自动扫描。确认设备身份后，才会加入来源并自动转录。")}
        </p>
        {removableVolumes.map((volume, index) => (
          <div
            key={`${volume.root}-${index}`}
            ref={(node) => {
              const key = volume.root.toLocaleLowerCase()
              if (node) rowRefs.current.set(key, node)
              else rowRefs.current.delete(key)
            }}
            className={cn(
              "flex items-center gap-3 border-t px-5 py-3 transition-colors",
              highlighted === volume.root && "bg-amber-500/15 ring-2 ring-inset ring-amber-500/50",
            )}
          >
            <HardDrive className="size-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-medium">{volume.label || volume.root}</div>
              <div className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground">{volume.root}</div>
            </div>
            <Button size="sm" variant="outline" disabled={authorizing === volume.root} onClick={() => authorize(volume)}>
              {authorizing === volume.root && <Loader2 className="animate-spin" />}
              {volume.configured ? t("确认此设备") : t("允许自动转录")}
            </Button>
          </div>
        ))}
      </section>
    </>}
    <section className="mt-6 rounded-xl border bg-card px-5 py-1">
      <div className="py-4"><div className="mb-2 text-sm font-medium">{t("录音库位置")}</div><PathField value={form.output_dir} onChange={(value) => set("output_dir", value)} onChoose={() => choose("output_dir")} /></div>
    </section>
    {recorderDevices.length > 0 && <>
      <h3 className="mb-2 mt-8 px-1 text-xs font-medium text-muted-foreground">{t("可移动录音设备")}</h3>
      <section className="overflow-hidden rounded-xl border bg-card">
        {recorderDevices.map((device, index) => <KnownDeviceRow key={device.id || index} device={device} divided={index > 0} />)}
      </section>
    </>}
    {localDevices.length > 0 && <>
      <h3 className="mb-2 mt-8 px-1 text-xs font-medium text-muted-foreground">{t("本机目录")}</h3>
      <section className="overflow-hidden rounded-xl border bg-card">
        {localDevices.map((device, index) => <KnownDeviceRow key={device.id || index} device={device} divided={index > 0} />)}
      </section>
    </>}
  </>
}

function KnownDeviceRow({ device, divided }: { device: Snapshot["device"]; divided: boolean }) {
  const { t } = useI18n()
  const recorder = isRecorderDevice(device)
  const paths = (device.sources || []).map((source) => source.root_path).filter(Boolean)
  return <div className={cn("flex items-center gap-3 px-5 py-4", divided && "border-t")} title={paths.length ? paths.join("\n") : device.source_dir || undefined}>
    {recorder ? <AudioLines className="size-4 shrink-0 text-muted-foreground" /> : <FolderOpen className="size-4 shrink-0 text-muted-foreground" />}
    <div className="min-w-0 flex-1">
      <div className="truncate text-sm font-medium">{deviceTitle(device) || t(recorder ? "可移动录音设备" : "本机目录")}</div>
      <div className="mt-0.5 truncate text-xs text-muted-foreground">{t(recorder ? "可移动录音设备" : "本机目录")} · {device.connected ? t("已连接") : t("未连接")}</div>
    </div>
    <span className={cn("size-2 shrink-0 rounded-full", device.connected ? "bg-emerald-500" : "bg-muted-foreground/40")} />
  </div>
}

function GeneralPane({ form, set, snapshot, locale, onLocaleChange }: { form: FormValues; set: SetValue; snapshot: Snapshot; locale: Locale; onLocaleChange: (locale: Locale) => void }) {
  const { t } = useI18n()
  return <>
    <PaneTitle title={t("启动与诊断")} />
    <section className="rounded-xl border bg-card px-5">
      <SettingRow label={t("界面语言")} hint={t("选择应用界面语言。转录语言在“转录”页单独设置。")}>
        <select className="h-9 w-48 rounded-md border bg-background px-3 text-sm" value={locale} onChange={(event) => onLocaleChange(event.target.value as Locale)}>
          <option value="zh-CN">{t("简体中文")}</option>
          <option value="en">English</option>
        </select>
      </SettingRow>
      <Separator />
      <SettingRow label={t("登录时启动")}><Switch checked={form.login_start} onCheckedChange={(value) => set("login_start", value)} /></SettingRow>
      <Separator />
      <SettingRow label={t("扫描间隔")}><div className="flex items-center gap-2"><Input type="number" min={1} className="w-20" value={form.scan_interval_seconds} onChange={(event) => set("scan_interval_seconds", Number(event.target.value))} /><span className="text-xs text-muted-foreground">{t("秒")}</span></div></SettingRow>
      <Separator />
      <SettingRow label={t("文件稳定窗口")}><div className="flex items-center gap-2"><Input type="number" min={0} className="w-20" value={form.stable_window_seconds} onChange={(event) => set("stable_window_seconds", Number(event.target.value))} /><span className="text-xs text-muted-foreground">{t("秒")}</span></div></SettingRow>
    </section>
    <section className="mt-6 overflow-hidden rounded-xl border bg-card">
      <Diagnostic label={t("本地服务")} ok={Boolean(snapshot.runtime?.dashboard_healthy)} />
      <Diagnostic label={t("后台处理")} ok={snapshot.runtime?.worker_status === "running"} value={snapshot.runtime?.worker_status ? t(snapshot.runtime.worker_status) : t("未知")} />
      <Diagnostic label={t("转录服务")} ok={snapshot.model.available} value={t(snapshot.model.label)} />
    </section>
  </>
}

function EventHookPane({ form, set }: { form: FormValues; set: SetValue }) {
  const { t } = useI18n()
  const hook = form.event_hook
  const update = (patch: Partial<EventHookForm>) => set("event_hook", { ...hook, ...patch })
  return <>
    <PaneTitle title={t("事件钩子")} description={t("在录音完成转录和导出后，向显式配置的本地命令或 Webhook 发送只含引用与版本信息的轻量事件。")} />
    <section className="rounded-xl border bg-card px-5">
      <SettingRow label={t("启用事件钩子")} hint={t("仅影响之后完成的录音；投递失败不会改变录音任务状态。")}>
        <Switch checked={hook.enabled} onCheckedChange={(enabled) => update({ enabled })} />
      </SettingRow>
    </section>
    <section className="mt-6 rounded-xl border bg-card px-5">
      <SettingRow label={t("事件")} hint={t("首版只发送 transcription.completed；载荷不含逐字稿或音频。")}>
        <code className="rounded bg-muted px-2 py-1 text-xs">{hook.events.join(", ") || "transcription.completed"}</code>
      </SettingRow>
      <Separator />
      <SettingRow label={t("Webhook URL")} hint={t("留空表示不发送 Webhook。默认只允许回环 HTTP 或 HTTPS。")}>
        <Input className="w-[320px] max-w-full" type="url" value={hook.webhook_url} onChange={(event) => update({ webhook_url: event.target.value })} placeholder="http://127.0.0.1:9000/hook" />
      </SettingRow>
      <Separator />
      <SettingRow label={t("允许远程明文 HTTP")} hint={t("仅在你明确信任远程接收端时开启。")}>
        <Switch checked={hook.allow_remote_webhook} onCheckedChange={(allow_remote_webhook) => update({ allow_remote_webhook })} />
      </SettingRow>
    </section>
    <section className="mt-6 rounded-xl border bg-card px-5 py-4">
      <div className="text-sm font-medium">{t("本地命令")}</div>
      <p className="mt-1 text-xs leading-5 text-muted-foreground">{t("每行一个参数，第一行是可执行文件；不经过 shell，stdin 收到事件 JSON。留空表示不执行命令。")}</p>
      <textarea
        aria-label={t("事件钩子命令参数")}
        className="mt-3 min-h-24 w-full resize-y rounded-md border bg-background p-2.5 font-mono text-xs leading-5 outline-none focus-visible:ring-2 focus-visible:ring-ring"
        value={hook.command}
        onChange={(event) => update({ command: event.target.value })}
        placeholder={"/usr/local/bin/my-hook\n--flag"}
      />
      <Separator className="mt-4" />
      <SettingRow label={t("投递超时")} hint={t("后台投递超时后只记录 warning，不改变录音任务状态。")}>
        <div className="flex items-center gap-2"><Input type="number" min={0.1} step={0.5} className="w-24" value={hook.timeout_seconds} onChange={(event) => update({ timeout_seconds: Number(event.target.value) })} /><span className="text-xs text-muted-foreground">{t("秒")}</span></div>
      </SettingRow>
    </section>
  </>
}

function McpPane({ form, set, snapshot }: { form: FormValues; set: SetValue; snapshot: Snapshot }) {
  const { t } = useI18n()
  const mcp = form.mcp
  const libraryId = snapshot.library_id || ""
  const allowed = Boolean(libraryId) && mcp.allowed_library_ids.includes(libraryId)
  const clientConfig = snapshot.mcp_client ? JSON.stringify(snapshot.mcp_client, null, 2) : ""
  const update = (patch: Partial<McpForm>) => set("mcp", { ...mcp, ...patch })
  const setAllowed = (value: string) => update({
    allowed_library_ids: value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
  })
  const allowCurrent = () => {
    if (!libraryId || allowed) return
    update({ allowed_library_ids: [...new Set([...mcp.allowed_library_ids, libraryId])] })
  }
  const copyConfig = async () => {
    if (!clientConfig) return
    try {
      await navigator.clipboard.writeText(clientConfig)
      toast.success(t("已复制 MCP 客户端配置"))
    } catch {
      toast.error(t("复制失败，请手动选择配置文本"))
    }
  }
  return <>
    <PaneTitle title={t("MCP Server")} description={t("通过本地 stdio 提供只读录音检索工具；不直接读取 SQLite。需要保持 PlugScribe 本地服务运行。")} />
    <section className="rounded-xl border bg-card px-5">
      <SettingRow label={t("启用 MCP Server")} hint={t("关闭时，即使客户端启动本服务，也不会暴露工具。修改后需保存设置。")}>
        <Switch checked={mcp.enabled} onCheckedChange={(enabled) => update({ enabled })} />
      </SettingRow>
      <Separator />
      <div className="py-4">
        <div className="text-sm font-medium">{t("允许的录音库")}</div>
        <p className="mt-1 text-xs leading-5 text-muted-foreground">{t("只有列出的 library_id 才能被查询和读取。每行一个，空列表会拒绝所有录音库。")}</p>
        <textarea
          aria-label={t("允许的录音库 ID")}
          className="mt-3 min-h-20 w-full resize-y rounded-md border bg-background p-2.5 font-mono text-xs leading-5 outline-none focus-visible:ring-2 focus-visible:ring-ring"
          value={mcp.allowed_library_ids.join("\n")}
          onChange={(event) => setAllowed(event.target.value)}
          placeholder="v_XXXXXXXXXX"
        />
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span>{t("当前录音库")}</span>
          <code className="rounded bg-muted px-1.5 py-0.5">{libraryId || t("尚未初始化")}</code>
          <Button type="button" variant="outline" size="sm" disabled={!libraryId || allowed} onClick={allowCurrent}>
            {allowed ? t("当前库已允许") : t("加入当前录音库")}
          </Button>
        </div>
        {mcp.enabled && !mcp.allowed_library_ids.length && <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-muted-foreground">{t("MCP 已启用但尚未允许任何录音库；所有查询都会被拒绝。")}</div>}
      </div>
      <Separator />
      <SettingRow label={t("API 地址")} hint={t("安装版会自动发现运行中的本地服务端口（包含 Windows 随机端口）；这里是回退地址。")}>
        <Input className="w-[320px] max-w-full" value={mcp.api_base_url} onChange={(event) => update({ api_base_url: event.target.value })} placeholder="http://127.0.0.1:8765" />
      </SettingRow>
      <Separator />
      <SettingRow label={t("单次逐字稿上限")} hint={t("get_transcript 超过该字符数会截断，并提示用 start_ms / end_ms 分段读取。")}>
        <Input type="number" min={1} className="w-28" value={mcp.max_transcript_chars} onChange={(event) => update({ max_transcript_chars: Number(event.target.value) })} />
      </SettingRow>
    </section>
    {clientConfig && <section className="mt-6 rounded-xl border bg-card px-5 py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-sm font-medium">{t("MCP 客户端配置")}</div>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">{t("适用于 Claude Desktop / Cursor 的 mcpServers 格式；其他客户端可按其中的 command、args、env 接入。")}</p>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={copyConfig}>{t("复制配置")}</Button>
      </div>
      <pre className="mt-3 overflow-x-auto whitespace-pre-wrap break-all rounded-md bg-muted p-3 font-mono text-xs leading-5">{clientConfig}</pre>
    </section>}
  </>
}

function Diagnostic({ label, ok, value }: { label: string; ok: boolean; value?: string }) {
  const { t } = useI18n()
  return <div className="flex items-center gap-3 border-b px-5 py-3.5 last:border-0"><span className={cn("size-2 rounded-full", ok ? "bg-emerald-500" : "bg-amber-500")} /><span className="flex-1 text-sm">{label}</span><span className="text-xs text-muted-foreground">{value || (ok ? t("正常") : t("不可用"))}</span></div>
}
