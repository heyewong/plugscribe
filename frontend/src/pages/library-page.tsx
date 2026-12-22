import { useEffect, useMemo, useRef, useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { Filter, RefreshCw, Search, X } from "lucide-react"
import { toast } from "sonner"
import { RecordingDetail } from "@/components/recording-detail"
import { RecordingRow } from "@/components/recording-row"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { isActiveRecording, postAction } from "@/lib/api"
import { deviceTitle, isRecorderDevice } from "@/lib/devices"
import { groupLabel, recordingDate, recordingTitle } from "@/lib/format"
import { useI18n } from "@/lib/i18n"
import { parseRecordingHash } from "@/lib/reference"
import type { LibraryFilter } from "@/components/app-sidebar"
import type { Snapshot } from "@/types"

interface LibraryPageProps {
  snapshot: Snapshot
  filter: LibraryFilter
  selectedDevice: string | null
}

export function LibraryPage({ snapshot, filter, selectedDevice }: LibraryPageProps) {
  const { t, locale } = useI18n()
  const [query, setQuery] = useState("")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [anchor, setAnchor] = useState<{ startSeconds?: number; endSeconds?: number } | null>(null)
  const [desktopDetail, setDesktopDetail] = useState(() => window.matchMedia("(min-width: 1280px)").matches)
  const searchRef = useRef<HTMLInputElement>(null)
  const lastHashRef = useRef("")
  const queryClient = useQueryClient()

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === "k" && (event.metaKey || event.ctrlKey)) {
        event.preventDefault()
        searchRef.current?.focus()
      }
      if (event.key === "Escape" && selectedId) setSelectedId(null)
    }
    window.addEventListener("keydown", shortcut)
    return () => window.removeEventListener("keydown", shortcut)
  }, [selectedId])

  useEffect(() => {
    const media = window.matchMedia("(min-width: 1280px)")
    const update = () => setDesktopDetail(media.matches)
    media.addEventListener("change", update)
    return () => media.removeEventListener("change", update)
  }, [])

  useEffect(() => {
    const applyHash = () => {
      if (window.location.hash === lastHashRef.current) return
      lastHashRef.current = window.location.hash
      const route = parseRecordingHash(window.location.hash)
      if (!route) return
      if (route.libraryId !== undefined && (!snapshot.library_id || route.libraryId !== snapshot.library_id)) {
        toast.error(t("录音引用不属于当前录音库"))
        return
      }
      const hit = snapshot.tasks.find((item) => item.content_hash === route.recordingKey)
      if (!hit) {
        toast.error(t("找不到引用的录音"))
        return
      }
      setSelectedId(hit.id)
      const duration = typeof hit.duration_seconds === "number" ? hit.duration_seconds : undefined
      if (route.startSeconds !== undefined && duration !== undefined && route.startSeconds <= duration) {
        setAnchor({
          startSeconds: route.startSeconds,
          endSeconds: route.endSeconds !== undefined && route.endSeconds <= duration ? route.endSeconds : undefined,
        })
      } else {
        setAnchor(null)
      }
    }
    applyHash()
    window.addEventListener("hashchange", applyHash)
    return () => window.removeEventListener("hashchange", applyHash)
  }, [snapshot.library_id, snapshot.tasks, t])

  const filtered = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase()
    return snapshot.tasks.filter((recording) => {
      if (filter === "active" && !isActiveRecording(recording)) return false
      if (filter === "failed" && recording.status !== "failed" && recording.stage !== "failed") return false
      if (selectedDevice && recording.device_id !== selectedDevice && !recording.sources?.some((source) => source.device_id === selectedDevice)) return false
      if (!normalized) return true
      return [recordingTitle(recording), recording.filename, recording.preview?.text].some((value) => value?.toLocaleLowerCase().includes(normalized))
    })
  }, [filter, query, selectedDevice, snapshot.tasks])

  const grouped = useMemo(() => {
    const groups = new Map<string, typeof filtered>()
    for (const recording of filtered) {
      const label = groupLabel(recordingDate(recording), locale)
      groups.set(label, [...(groups.get(label) || []), recording])
    }
    return [...groups.entries()]
  }, [filtered, locale])

  const selected = snapshot.tasks.find((item) => item.id === selectedId)
  const device = (snapshot.devices !== undefined ? snapshot.devices : [{ ...snapshot.device, id: snapshot.device.id || "primary" }]).find((item) => item.id === selectedDevice)
  const visibleBatch = selectedDevice ? device?.batch : snapshot.batch
  const batchSecured = Boolean(device?.connected && visibleBatch?.all_supported_recordings_secured)

  const action = async (path: string, taskId?: string) => {
    try {
      const result = await postAction<{ accepted: boolean; message?: string }>(path, taskId ? { task_id: taskId } : {})
      toast.success(result.message || t("已提交"))
      await queryClient.invalidateQueries({ queryKey: ["snapshot"] })
    } catch (error) {
      toast.error(error instanceof Error ? t(error.message) : t("操作失败"))
    }
  }

  const selectedTitle = device ? deviceTitle(device) || t(isRecorderDevice(device) ? "可移动录音设备" : "本机目录") : t("设备录音")
  const title = selectedDevice ? selectedTitle : filter === "active" ? t("处理中") : filter === "failed" ? t("需处理") : t("录音库")

  return (
    <div className="flex min-h-0 flex-1 overflow-hidden">
      <div className="flex min-w-0 flex-1 flex-col bg-background">
        <header className="flex h-14 shrink-0 items-center gap-3 border-b px-4 lg:px-5">
          <SidebarTrigger className="md:hidden" />
          <h1 className="shrink-0 text-[17px] font-semibold tracking-[-0.025em]">{title}</h1>
          <div className="ml-auto flex items-center gap-1.5">
            <div className="relative hidden sm:block">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input ref={searchRef} value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t("搜索录音")} className="h-8 w-[260px] bg-muted/50 pl-8 pr-14 shadow-none" />
              {query ? <button onClick={() => setQuery("")} className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground" aria-label={t("清除搜索")}><X className="size-3.5" /></button> : <kbd className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 rounded border bg-background px-1.5 py-0.5 text-[10px] text-muted-foreground">⌘K</kbd>}
            </div>
            <Tooltip><TooltipTrigger asChild><Button variant="ghost" size="icon" className="size-8" aria-label={t("立即扫描")} onClick={() => action("/api/actions/scan")}><RefreshCw className="size-4" /></Button></TooltipTrigger><TooltipContent>{t("立即扫描")}</TooltipContent></Tooltip>
          </div>
        </header>

        {selectedDevice && device?.connected && (
          <div className="mx-4 mt-4 flex shrink-0 items-center gap-4 rounded-lg border bg-card px-4 py-3 lg:mx-5">
            <div className="size-2 rounded-full bg-emerald-500" />
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium">{t("已连接")}</div>
              {visibleBatch?.source_available && <div className="mt-0.5 text-xs text-muted-foreground">{t("扫描到 {files} 条 · 新增 {new}", { files: visibleBatch.files_seen || 0, new: visibleBatch.new_recordings || 0 })}</div>}
            </div>
            {batchSecured && <div className="whitespace-nowrap text-xs font-medium text-emerald-700 dark:text-emerald-400">{t("✓ 已全部入库")}</div>}
          </div>
        )}

        <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-12 pt-2 lg:px-5">
          <div className="mx-auto max-w-[920px]">
            <div className="mb-2 px-1 py-2 text-xs text-muted-foreground">
              <span>{filtered.length === 1 ? t("1 条录音") : t("{count} 条录音", { count: filtered.length })}</span>
            </div>
            {grouped.length ? grouped.map(([label, recordings]) => (
              <section key={label} className="mb-7">
                <h2 className="mb-2 px-1 text-xs font-medium text-muted-foreground">{label}</h2>
                <div className="overflow-hidden rounded-lg border bg-card">
                  {recordings.map((recording) => (
                    <RecordingRow
                      key={recording.id}
                      recording={recording}
                      selected={selectedId === recording.id}
                      onSelect={() => { setSelectedId(recording.id); setAnchor(null) }}
                      onRetry={() => action("/api/actions/retry", recording.id)}
                      onChanged={() => queryClient.invalidateQueries({ queryKey: ["snapshot"] })}
                      onRetranscribe={() => action("/api/actions/retranscribe", recording.id)}
                    />
                  ))}
                </div>
              </section>
            )) : (
              <div className="grid min-h-[420px] place-items-center text-center">
                <div><Filter className="mx-auto size-7 text-muted-foreground/50" /><div className="mt-3 text-sm font-medium">{t("没有匹配的录音")}</div><Button variant="ghost" size="sm" className="mt-2" onClick={() => setQuery("")}>{t("清除筛选")}</Button></div>
              </div>
            )}
          </div>
        </div>
      </div>

      {selectedId && desktopDetail && (
        <aside className="w-[420px] shrink-0 border-l bg-card">
          <RecordingDetail id={selectedId} fallback={selected} anchorStartSeconds={anchor?.startSeconds} anchorEndSeconds={anchor?.endSeconds} onClose={() => { setSelectedId(null); setAnchor(null) }} onChanged={() => queryClient.invalidateQueries({ queryKey: ["snapshot"] })} />
        </aside>
      )}
      {!desktopDetail && (
        <Sheet open={Boolean(selectedId)} onOpenChange={(open) => !open && setSelectedId(null)}>
          <SheetContent className="w-full p-0 sm:max-w-[440px]" side="right" showCloseButton={false}>
            <SheetTitle className="sr-only">{t("录音详情")}</SheetTitle>
            {selectedId && <RecordingDetail id={selectedId} fallback={selected} anchorStartSeconds={anchor?.startSeconds} anchorEndSeconds={anchor?.endSeconds} onClose={() => { setSelectedId(null); setAnchor(null) }} onChanged={() => queryClient.invalidateQueries({ queryKey: ["snapshot"] })} />}
          </SheetContent>
        </Sheet>
      )}
    </div>
  )
}
