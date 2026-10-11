import { AlertCircle, Check, CircleDashed, Clock3, LoaderCircle, Sparkles } from "lucide-react"
import { cn } from "@/lib/utils"
import type { Recording } from "@/types"

export function StatusPill({ recording, compact = false }: { recording: Recording; compact?: boolean }) {
  const failed = recording.status === "failed" || recording.stage === "failed"
  const active = ["importing", "transcribing", "exporting"].includes(recording.stage)
  const waiting = ["waiting", "waiting_stable", "imported", "discovered"].includes(recording.stage)
  const titleGenerating = recording.stage === "completed" && recording.title_status === "generating"
  const titlePending = recording.stage === "completed" && !titleGenerating && (!recording.title_source || recording.title_source === "fallback")
  const titleFailed = recording.stage === "completed" && recording.title_status === "failed"
  const Icon = failed ? AlertCircle : active ? LoaderCircle : waiting ? Clock3 : titleGenerating ? LoaderCircle : titlePending || titleFailed ? Sparkles : recording.stage === "completed" ? Check : CircleDashed

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap text-xs",
        failed ? "text-destructive" : active || titleGenerating ? "text-primary" : titleFailed ? "text-amber-700 dark:text-amber-400" : "text-muted-foreground",
        compact && "gap-1",
      )}
    >
      <Icon className={cn("size-3.5", (active || titleGenerating) && "animate-spin", titlePending && "text-primary")} />
      {!compact && <span>{titleGenerating ? "标题生成中" : titleFailed ? "标题生成失败" : titlePending ? "标题未生成" : recording.stage_label}</span>}
    </span>
  )
}
