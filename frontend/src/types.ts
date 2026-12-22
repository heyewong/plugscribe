export type TaskStage =
  | "discovered"
  | "waiting"
  | "waiting_stable"
  | "importing"
  | "imported"
  | "transcribing"
  | "exporting"
  | "completed"
  | "no_speech"
  | "failed"

export interface TranscriptPreview {
  text: string
  text_chars?: number
  segments?: number
  transcript_segments?: Array<{ start: number; end: number; text: string; speaker?: string | null }>
  speaker_names?: Record<string, string>
  processing?: {
    engine?: string
    provider?: string
    model?: string
    n_speakers?: number | null
    diarization_engine?: string
    diarization_warnings?: string[]
    voiceprint_labels?: string[]
    speaker_name_source?: string
  }
}

export interface VoiceprintProfile {
  id: string
  name: string
  recordings: number
}

export interface Recording {
  id: string
  ref?: string | null
  recording_key?: string | null
  permalink?: string | null
  content_hash?: string | null
  filename: string
  topic_title?: string | null
  title_source?: "llm" | "manual" | "fallback" | null
  title_status?: "pending" | "generating" | "succeeded" | "failed" | "disabled" | null
  title_error?: string | null
  source_path?: string | null
  source_size?: number | null
  source_mtime?: string | null
  discovered_at?: string | null
  imported_at?: string | null
  started_at?: string | null
  completed_at?: string | null
  duration_seconds?: number | null
  stage: TaskStage
  stage_label: string
  status: string
  failed_stage?: string | null
  last_error?: string | null
  retry_count?: number
  output_dir?: string | null
  markdown_path?: string | null
  txt_path?: string | null
  srt_path?: string | null
  preview?: TranscriptPreview
  device_id?: string | null
  device_name?: string | null
  sources?: Array<{ device_id?: string | null; device_name?: string | null; source_path?: string | null; imported_at?: string | null }>
}

export interface DeviceState {
  id?: string
  connected: boolean
  status: string
  model?: string | null
  manufacturer?: string | null
  display_name?: string | null
  removable?: boolean | null
  volume?: string | null
  source_dir?: string | null
  sources?: DeviceSource[]
  all_supported_recordings_secured?: boolean
  safe_to_disconnect?: boolean
  batch?: BatchState | null
}

export interface DeviceSource {
  id?: string
  display_name?: string | null
  root_path?: string | null
}

export interface VolumeCandidate {
  root: string
  label?: string
  identity?: string | null
  removable?: boolean
  authorized?: boolean
  configured?: boolean
  needs_confirmation?: boolean
}

export interface BatchState {
  id?: string
  source_available?: boolean
  files_seen?: number
  new_recordings?: number
  duplicates?: number
  waiting_stable?: number
  import_failed?: number
  waiting?: number
  copying?: number
  failed?: number
  reason?: string
  safe_eject?: boolean
  all_supported_recordings_secured?: boolean
}

export interface UpdateDownloadState {
  state: "idle" | "downloading" | "ready" | "launching" | "restarting" | "launched" | "failed"
  received?: number
  total?: number
  version?: string | null
  feed?: string | null
  error?: string | null
  path?: string | null
}

export interface Announcement {
  id: string
  level: "info" | "warning" | "critical"
  title: string
  body: string
  url?: string | null
}

export interface UpdateState {
  state: "unknown" | "up_to_date" | "available" | "unavailable" | "unsupported"
  current?: string
  channel?: "stable" | "beta" | "alpha" | "dev"
  feed?: "stable" | "beta" | "alpha" | "dev"
  latest?: string
  filename?: string
  download_url?: string
  sha256?: string
  size?: number
  published_at?: string
  checked_at?: string
  message?: string
  signature?: "verified" | "absent" | "invalid"
  announcement?: Announcement | null
  dismissed_announcement?: string | null
  download?: UpdateDownloadState
}

export interface McpClientConfig {
  mcpServers: Record<string, {
    command: string
    args: string[]
    env?: Record<string, string>
  }>
}

export interface Snapshot {
  configured: boolean
  generated_at?: string
  library_id?: string | null
  device: DeviceState
  devices?: DeviceState[]
  model: {
    provider: string
    label: string
    available: boolean
    supports_speakers?: boolean
  }
  output_dir?: string
  runtime?: {
    release_version?: string
    dashboard_healthy?: boolean
    worker_status?: string
    update?: UpdateState
    platform?: {
      name?: string
      windows?: boolean
      macos?: boolean
      supports_local_transcription?: boolean
      provider_ids?: string[]
      default_provider?: string
    }
  }
  scan?: { last_at?: string | null; last_message?: string | null }
  batch?: BatchState | null
  current_task?: Recording | null
  settings?: Record<string, unknown>
  mcp_client?: McpClientConfig
  summary: { files: number; tasks: number; active: number; failed: number; completed: number }
  files?: Array<Record<string, unknown>>
  tasks: Recording[]
}

declare global {
  interface Window {
    __PLUGSCRIBE_AUTH__?: string
  }
}
