import { useEffect, useRef, useState } from "react"
import { AlertCircle, ArrowUpRight, Check, CheckCircle2, Download, LoaderCircle, PackageOpen, RefreshCw } from "lucide-react"
import { BrandMark } from "@/components/brand-mark"
import { EcosystemCard } from "@/components/ecosystem-card"
import { Button } from "@/components/ui/button"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { postAction } from "@/lib/api"
import { useI18n } from "@/lib/i18n"
import { cn } from "@/lib/utils"
import type { Snapshot, UpdateDownloadState, UpdateState } from "@/types"

type Translate = (source: string, vars?: Record<string, string | number>) => string

function updateLabel(update: UpdateState | undefined, t: Translate): string {
  switch (update?.state) {
    case "available":
      return t("发现新版本 {version}", { version: update.latest || "" })
    case "up_to_date":
      return t(update.message || "当前已是最新版本")
    case "unavailable":
      return t(update.message || "暂时无法获取更新信息")
    case "unsupported":
      return update.message ? t(update.message) : ""
    default:
      return t("尚未检查更新")
  }
}

function downloadLabel(download: UpdateDownloadState | undefined, t: Translate): string {
  switch (download?.state) {
    case "downloading": {
      const total = download.total || 0
      const received = download.received || 0
      const percent = total > 0 ? Math.min(100, Math.round((received / total) * 100)) : 0
      return t("正在下载更新 {percent}%", { percent })
    }
    case "ready":
      return t("安装包已准备好")
    case "launching":
      return t("正在启动安装程序…")
    case "restarting":
      return t("正在完成更新…")
    case "launched":
      return t("安装包已打开，请退出 PlugScribe 后按向导完成安装。")
    case "failed":
      return t(download.error || "更新失败，请稍后重试")
    default:
      return ""
  }
}

export function AboutPage({ snapshot }: { snapshot: Snapshot }) {
  const { t } = useI18n()
  const [update, setUpdate] = useState<UpdateState | undefined>(snapshot.runtime?.update)
  const [checking, setChecking] = useState(false)
  const [preparing, setPreparing] = useState(false)
  const [switching, setSwitching] = useState(false)
  const prepareRequested = useRef(false)
  useEffect(() => { setUpdate(snapshot.runtime?.update) }, [snapshot.runtime?.update])
  const channel = update?.channel || "stable"
  const available = update?.state === "available"
  const download = update?.download
  const ready = available && download?.state === "ready"
  const downloading = download?.state === "downloading"
  const launching = download?.state === "launching"
  const launched = download?.state === "launched"
  const installing = preparing || downloading || launching
  useEffect(() => {
    if (prepareRequested.current) return
    if (!available || update?.signature !== "verified") return
    if (["downloading", "ready", "launching", "launched"].includes(download?.state || "")) return
    prepareRequested.current = true
    void postAction("/api/actions/update-prepare").catch(() => {
      // 后台准备失败时保留当前状态，用户仍可手动重试。
    })
  }, [available, download?.state, update?.signature])
  const check = async () => {
    setChecking(true)
    try {
      setUpdate(await postAction<UpdateState>("/api/actions/update-check"))
    } catch {
      // 检查更新失败不打断使用，保留现有状态。
    } finally {
      setChecking(false)
    }
  }
  const install = async () => {
    if (installing || launched) return
    setPreparing(true)
    try {
      await postAction(ready ? "/api/actions/update-launch" : "/api/actions/update-install")
      setUpdate((current) => current ? {
        ...current,
        download: {
          state: ready ? "launched" : "downloading",
          received: ready ? current.download?.received ?? 0 : 0,
          total: ready ? current.download?.total ?? current.size ?? 0 : current.size ?? 0,
          version: current.latest ?? null,
          error: null,
          path: ready ? current.download?.path ?? null : null,
        },
      } : current)
    } catch {
      // 失败状态由服务端返回并在下一次刷新中体现。
    } finally {
      setPreparing(false)
    }
  }
  const switchChannel = async (target: "stable" | "beta") => {
    if (target === channel) return
    setSwitching(true)
    try {
      await postAction("/api/actions/update-channel", { channel: target })
      setUpdate(await postAction<UpdateState>("/api/actions/update-check"))
    } catch {
      // 切换失败时保留原通道，下一次快照会恢复真实状态。
    } finally {
      setSwitching(false)
    }
  }
  const downloadMessage = downloadLabel(download, t)
  const upToDate = update?.state === "up_to_date"
  const checkFailed = update?.state === "unavailable" || update?.state === "unsupported"
  return <>
    <header className="flex h-14 shrink-0 items-center gap-3 border-b px-5">
      <SidebarTrigger className="md:hidden" />
      <h1 className="text-base font-semibold">{t("关于 PlugScribe")}</h1>
    </header>
    <main className="flex-1 overflow-y-auto p-5 md:p-8">
      <div className="mx-auto max-w-2xl space-y-8">
        <section className="space-y-4">
          <div className="flex items-center gap-4">
            <BrandMark className="size-14 shrink-0" />
            <div><h2 className="text-2xl font-semibold tracking-tight">PlugScribe</h2><p className="mt-1 text-sm text-muted-foreground">{t("当前版本 {version}", { version: snapshot.runtime?.release_version || t("未获取") })}</p></div>
          </div>
          <p className="text-base leading-7">{t("让普通 USB 录音设备，变成你的 AI 录音卡。")}</p>
          <p className="text-sm text-muted-foreground">{t("插入电脑，自动导入录音、转成文字并生成标题，导出 Markdown、TXT 或 SRT。")}</p>
          <div className="overflow-hidden rounded-xl border bg-card">
            <div className="flex flex-wrap items-start justify-between gap-3 px-4 py-3.5">
              <div className="space-y-0.5">
                <p className="text-sm font-medium">{t("软件更新")}</p>
                <p className="text-xs text-muted-foreground">{t("当前版本 {version}", { version: snapshot.runtime?.release_version || t("未知版本") })}</p>
              </div>
              <Button variant="outline" size="sm" onClick={check} disabled={checking}>
                <RefreshCw className={checking ? "animate-spin" : undefined} />
                {checking ? t("正在检查…") : t("检查更新")}
              </Button>
            </div>
            <div className="flex items-start gap-2.5 border-t bg-muted/40 px-4 py-3">
              {available ? <Download className="mt-0.5 size-4 shrink-0 text-primary" /> : checkFailed ? <AlertCircle className="mt-0.5 size-4 shrink-0 text-muted-foreground" /> : <CheckCircle2 className={cn("mt-0.5 size-4 shrink-0", upToDate ? "text-emerald-600" : "text-muted-foreground")} />}
              <div className="min-w-0 flex-1 space-y-0.5">
                <p className="text-sm">{updateLabel(update, t)}</p>
                <p className="text-xs text-muted-foreground">
                  {available
                    ? ready
                      ? t("安装包已下载并校验完成。点击“打开安装程序”即可开始安装；录音库与设置保留。")
                      : downloading
                        ? t("安装包正在后台下载并校验，完成后即可一键打开安装程序。")
                        : t("下载并校验后会打开系统安装程序；录音库与设置保留。")
                    : t("需要手动安装时，可从官网下载最新安装包。")}
                </p>
              </div>
              {!available && <a href="https://0ma.ai/plugscribe/download" className="mt-0.5 inline-flex shrink-0 items-center gap-0.5 text-xs text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">{t("手动下载")}<ArrowUpRight className="size-3" /></a>}
            </div>
            {available && (
              <div className="flex flex-wrap gap-2 border-t px-4 py-3">
                <Button onClick={install} disabled={installing || launched}>
                  {installing ? <LoaderCircle className="animate-spin" /> : ready ? <PackageOpen /> : <Download />}
                  {launched ? t("安装包已打开") : installing ? t("正在准备更新…") : ready ? t("打开安装程序") : t("下载并安装")}
                </Button>
                {!ready && update?.download_url && <Button variant="outline" asChild><a href={update.download_url}>{t("仅下载安装包")}<ArrowUpRight /></a></Button>}
              </div>
            )}
            {downloadMessage && <p className="border-t px-4 py-3 text-xs text-muted-foreground">{downloadMessage}</p>}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t px-4 py-3">
              <div className="space-y-0.5">
                <p className="text-sm font-medium">{t("更新通道")}</p>
                <p className="text-xs text-muted-foreground">{t("测试版会先收到新功能，可自动升级到更高的正式版。")}</p>
              </div>
              <div role="radiogroup" aria-label={t("更新通道")} className="inline-flex shrink-0 rounded-lg border bg-muted p-0.5">
                {(["stable", "beta"] as const).map((value) => {
                  const selected = channel === value
                  return (
                    <button
                      key={value}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      disabled={switching}
                      onClick={() => switchChannel(value)}
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-[7px] px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60",
                        selected ? "bg-primary text-primary-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {selected && <Check className="size-3.5" />}
                      {t(value === "stable" ? "稳定版" : "测试版")}
                    </button>
                  )
                })}
              </div>
            </div>
          </div>
        </section>
        <EcosystemCard />
      </div>
    </main>
  </>
}
