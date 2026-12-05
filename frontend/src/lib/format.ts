import type { Recording } from "@/types"
import { translate, type Locale } from "@/lib/i18n"

export function recordingTitle(recording: Recording) {
  return recording.topic_title?.trim() || recording.filename.replace(/\.[^.]+$/, "")
}

export function recordingDate(recording: Recording) {
  return recording.source_mtime || recording.completed_at || recording.imported_at || recording.discovered_at || ""
}

export function formatTime(value?: string | null, locale: Locale = "zh-CN") {
  if (!value) return "—"
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return value
  return new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", hour12: false }).format(date)
}

export function formatFullDate(value?: string | null, locale: Locale = "zh-CN") {
  if (!value) return translate(locale, "日期未知")
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return value
  return new Intl.DateTimeFormat(locale, { year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }).format(date)
}

export function groupLabel(value?: string | null, locale: Locale = "zh-CN") {
  if (!value) return translate(locale, "更早")
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return translate(locale, "更早")
  const now = new Date()
  const current = new Date(now.getFullYear(), now.getMonth(), now.getDate()).valueOf()
  const target = new Date(date.getFullYear(), date.getMonth(), date.getDate()).valueOf()
  const days = Math.round((current - target) / 86_400_000)
  if (days === 0) return translate(locale, "今天")
  if (days === 1) return translate(locale, "昨天")
  if (days < 7 && days > 1) return translate(locale, "{count} 天前", { count: days })
  return new Intl.DateTimeFormat(locale, { month: "long", day: "numeric" }).format(date)
}

export function formatDuration(seconds?: number | null, locale: Locale = "zh-CN") {
  if (seconds == null || !Number.isFinite(seconds)) return translate(locale, "时长未知")
  const minutes = Math.max(1, Math.round(seconds / 60))
  if (minutes < 60) return translate(locale, "{minutes} 分钟", { minutes })
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest ? translate(locale, "{hours} 小时 {minutes} 分钟", { hours, minutes: rest }) : translate(locale, "{hours} 小时", { hours })
}

export function formatSize(bytes?: number | null) {
  if (bytes == null || !Number.isFinite(bytes)) return "—"
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
