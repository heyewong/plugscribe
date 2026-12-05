import { useState } from "react"
import { toast } from "sonner"
import { postAction } from "@/lib/api"
import { TitleAction } from "@/components/title-action"
import { MoreHorizontal, RotateCcw } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { StatusPill } from "@/components/status-pill"
import { cn } from "@/lib/utils"
import { formatDuration, formatTime, recordingDate, recordingTitle } from "@/lib/format"
import { useI18n } from "@/lib/i18n"
import type { Recording } from "@/types"

interface RecordingRowProps {
  recording: Recording
  selected: boolean
  onSelect: () => void
  onRetry: () => void
  onRetranscribe: () => void
  onChanged: () => void
}

export function RecordingRow({ recording, selected, onSelect, onRetry, onRetranscribe, onChanged }: RecordingRowProps) {
  const { t, locale } = useI18n()
  const [requestingTitle, setRequestingTitle] = useState(false)
  const needsTitle = recording.stage === "completed" && !(Boolean(recording.topic_title?.trim()) && ["llm", "manual"].includes(recording.title_source || ""))
  const generateTitle = async () => {
    setRequestingTitle(true)
    try {
      await postAction(`/api/recordings/${encodeURIComponent(recording.id)}/title/generate`, {})
      toast.success(t("已加入标题生成队列"))
      onChanged()
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("无法生成标题"))
    } finally {
      setRequestingTitle(false)
    }
  }
  const failed = recording.status === "failed" || recording.stage === "failed"
  return (
    <div
      role="button"
      tabIndex={0}
      aria-selected={selected}
      onClick={onSelect}
      onKeyDown={(event) => {
        if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault()
          onSelect()
        }
      }}
      className={cn(
        "group grid min-h-[68px] cursor-pointer grid-cols-[minmax(0,1fr)_auto] items-center gap-5 border-b px-4 py-2.5 outline-none transition-colors last:border-b-0 hover:bg-muted/55 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        selected && "bg-accent/65 hover:bg-accent/75",
      )}
    >
      <div className="min-w-0">
        <div className="truncate text-sm font-medium tracking-[-0.01em]">{recordingTitle(recording)}</div>
        <div className="mt-1 flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
          <span className="max-w-[52%] truncate" title={recording.filename}>{recording.filename}</span>
          <span aria-hidden="true">·</span>
          <span>{formatDuration(recording.duration_seconds, locale)}</span>
          {recording.sources && recording.sources.length > 1 && <><span aria-hidden="true">·</span><span>{t("{count} 个来源", { count: recording.sources.length })}</span></>}
        </div>
      </div>
      <div className="flex items-center gap-3 pl-2">
        <div className="hidden min-w-[76px] text-right sm:block">
          <div className="text-xs tabular-nums text-muted-foreground">{formatTime(recordingDate(recording), locale)}</div>
          <div className="mt-1">{needsTitle ? <TitleAction busy={requestingTitle || recording.title_status === "generating"} onClick={generateTitle} /> : <StatusPill recording={recording} />}</div>
        </div>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              aria-label={t("{title}的更多操作", { title: recordingTitle(recording) })}
              className="size-8 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100 data-[state=open]:opacity-100"
              onClick={(event) => event.stopPropagation()}
            >
              <MoreHorizontal className="size-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" onClick={(event) => event.stopPropagation()}>
            {failed && <DropdownMenuItem onSelect={onRetry}><RotateCcw />{t("重试")}</DropdownMenuItem>}
            {failed && <DropdownMenuSeparator />}
            <DropdownMenuItem onSelect={onRetranscribe}>{t("重新转录")}</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  )
}
