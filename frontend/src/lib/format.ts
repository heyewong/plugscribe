import type { Recording } from "@/types"

export function recordingTitle(recording: Recording) {
  return recording.topic_title?.trim() || recording.filename.replace(/\.[^.]+$/, "")
}

export function recordingDate(recording: Recording) {
  return recording.source_mtime || recording.completed_at || recording.imported_at || recording.discovered_at || ""
}

export function formatTime(value?: string | null) {
  if (!value) return "—"
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return value
  return new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false }).format(date)
}

export function formatFullDate(value?: string | null) {
  if (!value) return "日期未知"
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return value
  return new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }).format(date)
}

export function groupLabel(value?: string | null) {
  if (!value) return "更早"
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return "更早"
  const now = new Date()
  const current = new Date(now.getFullYear(), now.getMonth(), now.getDate()).valueOf()
  const target = new Date(date.getFullYear(), date.getMonth(), date.getDate()).valueOf()
  const days = Math.round((current - target) / 86_400_000)
  if (days === 0) return "今天"
  if (days === 1) return "昨天"
  if (days < 7 && days > 1) return `${days} 天前`
  return new Intl.DateTimeFormat("zh-CN", { month: "long", day: "numeric" }).format(date)
}

export function formatDuration(seconds?: number | null) {
  if (seconds == null || !Number.isFinite(seconds)) return "时长未知"
  const minutes = Math.max(1, Math.round(seconds / 60))
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest ? `${hours} 小时 ${rest} 分钟` : `${hours} 小时`
}

export function formatSize(bytes?: number | null) {
  if (bytes == null || !Number.isFinite(bytes)) return "—"
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
