import { useEffect, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { Check, Copy, ExternalLink, FileText, FolderOpen, Loader2, MoreHorizontal, Pencil, RotateCcw, Sparkles, X } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Skeleton } from "@/components/ui/skeleton"
import { Input } from "@/components/ui/input"
import { TitleAction } from "@/components/title-action"
import { StatusPill } from "@/components/status-pill"
import { fetchRecording, fetchVoiceprints, patchAction, postAction } from "@/lib/api"
import { formatDuration, formatFullDate, formatSize, recordingTitle } from "@/lib/format"
import type { Recording } from "@/types"

interface RecordingDetailProps {
  id: string
  fallback?: Recording
  onClose: () => void
  onChanged: () => void
}

type TranscriptSegment = NonNullable<NonNullable<Recording["preview"]>["transcript_segments"]>[number]

function speakerName(value: string | null | undefined): string {
  if (!value) return "未标记说话人"
  const short = /^S(\d+)$/i.exec(value)
  if (short) return `说话人 ${short[1]}`
  const long = /^speaker[_\s-]*(\d+)$/i.exec(value)
  if (long) return `说话人 ${long[1]}`
  return value
}

function transcriptTime(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  return `${String(Math.floor(total / 3600)).padStart(2, "0")}:${String(Math.floor(total % 3600 / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`
}

function speakerTurns(segments: TranscriptSegment[]) {
  const turns: Array<{ speaker: string | null; start: number; text: string[] }> = []
  for (const segment of segments) {
    if (!segment.text.trim()) continue
    const speaker = segment.speaker || null
    const previous = turns.at(-1)
    if (previous && previous.speaker === speaker) previous.text.push(segment.text.trim())
    else turns.push({ speaker, start: segment.start, text: [segment.text.trim()] })
  }
  return turns
}

export function RecordingDetail({ id, fallback, onClose, onChanged }: RecordingDetailProps) {
  const [editingTitle, setEditingTitle] = useState(false)
  const [draftTitle, setDraftTitle] = useState("")
  const [savingTitle, setSavingTitle] = useState(false)
  const [confirmRegenerate, setConfirmRegenerate] = useState(false)
  const [requestingTitle, setRequestingTitle] = useState(false)
  const [editingSpeaker, setEditingSpeaker] = useState<string | null>(null)
  const [speakerTarget, setSpeakerTarget] = useState("")
  const [speakerDraft, setSpeakerDraft] = useState("")
  const [savingSpeaker, setSavingSpeaker] = useState(false)
  const [rememberVoice, setRememberVoice] = useState(false)
  const detail = useQuery({
    queryKey: ["recording", id],
    queryFn: () => fetchRecording(id),
    placeholderData: fallback,
  })
  const voiceprints = useQuery({ queryKey: ["voiceprints"], queryFn: fetchVoiceprints, enabled: editingSpeaker !== null })
  const recording = detail.data
  const transcriptSegments = recording?.preview?.transcript_segments || []
  const hasSpeakers = transcriptSegments.some((segment) => segment.speaker)
  const turns = hasSpeakers ? speakerTurns(transcriptSegments) : []
  const speakerLabels = [...new Set(transcriptSegments.flatMap((segment) => segment.speaker ? [segment.speaker] : []))]
  const names = recording?.preview?.speaker_names || {}
  const nameFor = (label: string | null) => label ? names[label] || speakerName(label) : speakerName(null)

  useEffect(() => {
    if (recording) setDraftTitle(recordingTitle(recording))
  }, [recording])

  useEffect(() => { setEditingSpeaker(null) }, [id])

  if (!recording) {
    return <div className="space-y-3 p-5"><Skeleton className="h-7 w-3/4" /><Skeleton className="h-4 w-1/2" /><Skeleton className="mt-8 h-44 w-full" /></div>
  }

  const openArtifact = async (kind: "markdown" | "txt" | "srt" | "output") => {
    try {
      await postAction("/api/actions/open", { task_id: recording.id, kind })
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "无法打开文件")
    }
  }

  const retry = async (type: "retry" | "retranscribe") => {
    try {
      await postAction(`/api/actions/${type}`, { task_id: recording.id })
      toast.success(type === "retry" ? "已加入重试队列" : "已加入重新转录队列")
      onChanged()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败")
    }
  }

  const saveTitle = async () => {
    const title = draftTitle.trim()
    if (!title) return toast.error("标题不能为空")
    setSavingTitle(true)
    try {
      await patchAction(`/api/recordings/${encodeURIComponent(recording.id)}/title`, { title })
      toast.success("标题已更新")
      setEditingTitle(false)
      await detail.refetch()
      onChanged()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "无法保存标题")
    } finally {
      setSavingTitle(false)
    }
  }

  const startSpeakerEdit = (label: string) => {
    setEditingSpeaker(label)
    setSpeakerTarget("")
    setSpeakerDraft(names[label] || "")
    setRememberVoice(false)
  }
  const saveSpeaker = async () => {
    if (!editingSpeaker || savingSpeaker) return
    if (!speakerTarget && !speakerDraft.trim()) return toast.error("请输入说话人名字")
    setSavingSpeaker(true)
    try {
      await patchAction(`/api/recordings/${encodeURIComponent(recording.id)}/speaker`, {
        speaker: editingSpeaker,
        ...(speakerTarget ? { target: speakerTarget } : { name: speakerDraft.trim() }),
      })
      if (rememberVoice) {
        const canonical = speakerTarget || speakerLabels.find((label) => label !== editingSpeaker && names[label] === speakerDraft.trim()) || editingSpeaker
        try {
          await postAction(`/api/recordings/${encodeURIComponent(recording.id)}/voiceprint`, { speaker: canonical })
          toast.success("已记住声音，下次会尝试自动认人")
        } catch (error) {
          toast.error(`名字已保存；${error instanceof Error ? error.message : "声纹保存失败"}`)
        }
      }
      toast.success("整份稿件的说话人已更新")
      setEditingSpeaker(null)
      await detail.refetch()
      onChanged()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "无法更新说话人")
      await detail.refetch()
      onChanged()
    } finally { setSavingSpeaker(false) }
  }

  const hasTitle = Boolean(recording.topic_title?.trim()) && ["llm", "manual"].includes(recording.title_source || "")
  const titleBusy = requestingTitle || recording.title_status === "generating"
  const canGenerateTitle = recording.stage === "completed"
  const titleAction = titleBusy ? "标题生成中" : hasTitle ? "重新生成标题" : "生成标题"

  const regenerateTitle = async () => {
    if (titleBusy || !canGenerateTitle) return
    if (recording.title_source === "manual" && !confirmRegenerate) {
      setConfirmRegenerate(true)
      return
    }
    setConfirmRegenerate(false)
    setRequestingTitle(true)
    try {
      await postAction(`/api/recordings/${encodeURIComponent(recording.id)}/title/generate`, { replace_manual: hasTitle })
      toast.success("已加入标题生成队列")
      await detail.refetch()
      onChanged()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "无法生成标题")
    } finally {
      setRequestingTitle(false)
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-card">
      <div className="border-b px-5 pb-4 pt-5">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            {editingTitle ? (
              <div className="flex items-center gap-1.5">
                <Input autoFocus value={draftTitle} maxLength={22} onChange={(event) => setDraftTitle(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") saveTitle(); if (event.key === "Escape") setEditingTitle(false) }} className="h-8 text-sm font-semibold" />
                <Button variant="ghost" size="icon" className="size-8" disabled={savingTitle} onClick={saveTitle} aria-label="保存标题">{savingTitle ? <Loader2 className="animate-spin" /> : <Check />}</Button>
                <Button variant="ghost" size="icon" className="size-8" onClick={() => setEditingTitle(false)} aria-label="取消编辑"><X /></Button>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <h2 className="min-w-0 truncate text-lg font-semibold tracking-[-0.025em]">{recordingTitle(recording)}</h2>
                <Button variant="ghost" size="icon" className="size-7 shrink-0" aria-label="编辑标题" onClick={() => setEditingTitle(true)}><Pencil className="size-3.5" /></Button>
              </div>
            )}
            <div className="mt-1 truncate text-xs text-muted-foreground" title={recording.filename}>{recording.filename}</div>
          </div>
          <Button variant="ghost" size="icon" className="-mr-2 -mt-1 size-8" onClick={onClose} aria-label="关闭详情"><X className="size-4" /></Button>
        </div>
        <div className="mt-4 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            {canGenerateTitle && !hasTitle ? <TitleAction busy={titleBusy} onClick={regenerateTitle} /> : <StatusPill recording={recording} />}
          </div>
          <div className="flex items-center gap-1.5">
            {recording.markdown_path && <Button size="sm" variant="outline" onClick={() => openArtifact("markdown")}><FileText />打开稿件</Button>}
            {recording.output_dir && <Button size="sm" variant="ghost" onClick={() => openArtifact("output")}><FolderOpen /></Button>}
            <DropdownMenu>
              <DropdownMenuTrigger asChild><Button size="sm" variant="ghost" aria-label="更多操作"><MoreHorizontal /></Button></DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => retry("retranscribe")}><RotateCcw />重新转录</DropdownMenuItem>
                {canGenerateTitle && hasTitle && <DropdownMenuItem disabled={titleBusy} onSelect={regenerateTitle}><Sparkles />{titleAction}</DropdownMenuItem>}
                <DropdownMenuSeparator />
                {recording.txt_path && <DropdownMenuItem onSelect={() => openArtifact("txt")}><ExternalLink />打开纯文本</DropdownMenuItem>}
                {recording.srt_path && <DropdownMenuItem onSelect={() => openArtifact("srt")}><ExternalLink />打开字幕文件</DropdownMenuItem>}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </div>
      <ScrollArea className="min-h-0 flex-1">
        <div className="space-y-6 p-5">
          {recording.last_error && (
            <div className="rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive">
              <div className="font-medium">{recording.last_error}</div>
              <Button variant="outline" size="sm" className="mt-3 border-destructive/25 bg-background" onClick={() => retry("retry")}>重试</Button>
            </div>
          )}
          <div className="grid grid-cols-2 gap-x-4 gap-y-3 text-xs">
            <Meta label="录音时间" value={formatFullDate(recording.source_mtime)} />
            <Meta label="时长" value={formatDuration(recording.duration_seconds)} />
            <Meta label="大小" value={formatSize(recording.source_size)} />
            <Meta label="转录片段" value={`${recording.preview?.segments || 0} 段`} />
          </div>
          <section>
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-xs font-medium text-muted-foreground">转录</h3>
              {recording.preview?.text && <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => navigator.clipboard.writeText(hasSpeakers ? turns.map((turn) => `${nameFor(turn.speaker)}  ${transcriptTime(turn.start)}\n${turn.text.join("\n")}`).join("\n\n") : recording.preview?.text || "").then(() => toast.success("已复制"))}><Copy className="size-3.5" />复制</Button>}
            </div>
            {recording.preview?.processing?.diarization_warnings?.length ? <p className="mb-3 rounded-md bg-muted p-3 text-xs text-muted-foreground">说话人归属存在待确认片段，请对照音频核实。标签不代表已确认的真实姓名。</p> : null}
            {hasSpeakers ? (
              <div className="space-y-4">
                {turns.map((turn, index) => (
                  <div key={`${turn.start}-${index}`} className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-3 text-[13px] leading-7">
                    <div className="pt-0.5">
                      {turn.speaker && recording.stage === "completed" ? <button type="button" className="flex max-w-full items-center gap-1 text-left font-medium text-foreground/80 hover:text-primary" aria-label={`编辑${nameFor(turn.speaker)}`} onClick={() => startSpeakerEdit(turn.speaker!)}><span className="break-all">{nameFor(turn.speaker)}</span><Pencil className="size-3 shrink-0" /></button> : <div className="font-medium text-foreground/80">{nameFor(turn.speaker)}</div>}
                      <div className="font-mono text-[11px] leading-5 text-muted-foreground">{transcriptTime(turn.start)}</div>
                    </div>
                    <p className="min-w-0 whitespace-pre-wrap break-words text-foreground/90">{turn.text.join("\n")}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="whitespace-pre-wrap text-[13px] leading-7 text-foreground/90">
                {recording.preview?.text || (recording.stage === "no_speech" ? "未识别到有效语音。" : "转录完成后会显示在这里。")}
              </div>
            )}
          </section>
          <details className="group rounded-lg border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
            <summary className="cursor-pointer select-none py-1 font-medium text-foreground/75">来源与技术信息</summary>
            <div className="space-y-2 pb-2 pt-3">
              {(recording.sources?.length ? recording.sources : [{ device_name: recording.device_name, source_path: recording.source_path }]).map((source, index) => (
                <div key={`${source.source_path}-${index}`} className="rounded-md bg-background px-3 py-2">
                  <div className="font-medium text-foreground/80">{source.device_name || "来源设备"}</div>
                  <div className="mt-1 break-all">{source.source_path || "—"}</div>
                </div>
              ))}
              <div>引擎：{recording.preview?.processing?.engine || recording.preview?.processing?.provider || "—"}</div>
              <div>模型：{recording.preview?.processing?.model || "—"}</div>
            </div>
          </details>
        </div>
      </ScrollArea>
      <Dialog open={editingSpeaker !== null} onOpenChange={(open) => { if (!open && !savingSpeaker) setEditingSpeaker(null) }}>
        <DialogContent>
          <DialogHeader><DialogTitle>编辑说话人</DialogTitle><DialogDescription>修改本条录音中“{nameFor(editingSpeaker)}”的全部发言，稿件和导出文件一起更新。</DialogDescription></DialogHeader>
          <div className="space-y-3">
            <label className="block space-y-2 text-sm"><span>归属</span><select className="h-9 w-full rounded-md border bg-background px-3" value={speakerTarget} disabled={savingSpeaker} onChange={(event) => setSpeakerTarget(event.target.value)}><option value="">填写名字</option>{speakerLabels.filter((label) => label !== editingSpeaker).map((label) => <option key={label} value={label}>{nameFor(label)}</option>)}</select></label>
            {!speakerTarget && <label className="block space-y-2 text-sm"><span>名字</span><Input autoFocus list="known-speaker-names" value={speakerDraft} maxLength={40} disabled={savingSpeaker} placeholder="例如：宝爷" onChange={(event) => setSpeakerDraft(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") saveSpeaker() }} /><datalist id="known-speaker-names">{voiceprints.data?.profiles.map((profile) => <option key={profile.id} value={profile.name} />)}</datalist></label>}
            {speakerTarget && <p className="text-sm text-muted-foreground">全部归到“{nameFor(speakerTarget)}”。请确认这两个标签确实是同一个人。</p>}
            {recording.preview?.processing?.voiceprint_labels?.length ? <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={rememberVoice} disabled={savingSpeaker} onChange={(event) => setRememberVoice(event.target.checked)} /><span>记住这个人的声音，下次自动认人<span className="mt-1 block text-xs text-muted-foreground">请先确认这个标签的发言属于同一人。声纹仅保存在本机，不上传。</span></span></label> : null}
            <p className="text-xs text-muted-foreground">名字修改作用于当前稿件；已保存的声纹可用于新录音，匹配不确定时仍显示匿名标签。</p>
          </div>
          <DialogFooter><Button variant="outline" disabled={savingSpeaker} onClick={() => setEditingSpeaker(null)}>取消</Button><Button disabled={savingSpeaker} onClick={saveSpeaker}>{savingSpeaker && <Loader2 className="animate-spin" />}保存</Button></DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={confirmRegenerate} onOpenChange={setConfirmRegenerate}>
        <DialogContent>
          <DialogHeader><DialogTitle>替换手工标题？</DialogTitle><DialogDescription>重新生成会替换你编辑过的标题。原始文件名不会改变。</DialogDescription></DialogHeader>
          <DialogFooter><Button variant="outline" onClick={() => setConfirmRegenerate(false)}>取消</Button><Button onClick={regenerateTitle}>重新生成</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function Meta({ label, value }: { label: string; value: string }) {
  return <div><div className="text-muted-foreground">{label}</div><div className="mt-1 font-medium text-foreground/80">{value}</div></div>
}
