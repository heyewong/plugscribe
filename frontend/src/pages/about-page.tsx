import { useEffect, useState } from "react"
import { ArrowRight, ArrowUpRight, Download, Layers3, RefreshCw, Sparkles } from "lucide-react"
import { BrandMark } from "@/components/brand-mark"
import { Button } from "@/components/ui/button"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { postAction } from "@/lib/api"
import type { Snapshot, UpdateState } from "@/types"

function updateLabel(update?: UpdateState): string {
  switch (update?.state) {
    case "available":
      return `发现新版本 ${update.latest}`
    case "up_to_date":
      return "当前已是最新版本"
    case "unavailable":
      return update.message || "暂时无法获取更新信息"
    case "unsupported":
      return update.message || ""
    default:
      return "尚未检查更新"
  }
}

export function AboutPage({ snapshot }: { snapshot: Snapshot }) {
  const [update, setUpdate] = useState<UpdateState | undefined>(snapshot.runtime?.update)
  const [checking, setChecking] = useState(false)
  useEffect(() => { setUpdate(snapshot.runtime?.update) }, [snapshot.runtime?.update])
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
  const available = update?.state === "available"
  return <>
    <header className="flex h-14 shrink-0 items-center gap-3 border-b px-5">
      <SidebarTrigger className="md:hidden" />
      <h1 className="text-base font-semibold">关于 PlugScribe</h1>
    </header>
    <main className="flex-1 overflow-y-auto p-5 md:p-8">
      <div className="mx-auto max-w-2xl space-y-8">
        <section className="space-y-4">
          <div className="flex items-center gap-4">
            <div className="grid size-14 place-items-center rounded-2xl bg-primary text-primary-foreground"><BrandMark className="size-8" /></div>
            <div><h2 className="text-2xl font-semibold tracking-tight">PlugScribe</h2><p className="mt-1 text-sm text-muted-foreground">版本 {snapshot.runtime?.release_version || "未获取"}</p></div>
          </div>
          <p className="text-base leading-7">让普通 USB 录音设备，变成你的 AI 录音卡。</p>
          <p className="text-sm text-muted-foreground">插入电脑，自动导入录音、转成文字并生成标题，导出 Markdown、TXT 或 SRT。</p>
          <div className="space-y-2">
            <Button asChild><a href={available && update?.download_url ? update.download_url : "https://0ma.ai/plugscribe/download"}><Download />{available ? `下载新版本 ${update?.latest}` : "下载与更新"}<ArrowUpRight /></a></Button>
            <div className="flex items-center gap-3">
              <Button variant="outline" size="sm" onClick={check} disabled={checking}><RefreshCw className={checking ? "animate-spin" : undefined} />{checking ? "正在检查…" : "检查更新"}</Button>
              <span className="text-xs text-muted-foreground">{updateLabel(update)}</span>
            </div>
            <p className="text-xs text-muted-foreground">下载新版，退出后覆盖安装。录音库与设置保留。</p>
          </div>
        </section>
        <section className="overflow-hidden rounded-2xl border border-indigo-950/10 bg-[#171b35] text-white shadow-[0_12px_36px_-16px_rgba(35,43,93,0.4)]">
          <a href="https://0ma.ai" className="group relative block overflow-hidden px-6 py-7 outline-none transition-colors hover:bg-white/[0.03] focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-300 sm:px-8 sm:py-8">
            <div aria-hidden="true" className="pointer-events-none absolute -right-16 -top-24 size-80 rounded-full bg-indigo-500/15 blur-3xl" />
            <div className="relative flex items-center justify-between">
              <span className="text-sm font-semibold tracking-tight">0ma.ai <span className="ml-2 font-normal text-white/45">出品</span></span>
              <ArrowUpRight className="size-5 text-white/50 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-white" />
            </div>
            <div className="relative mt-6 flex items-center justify-between gap-5">
              <div>
                <h2 className="text-[26px] font-semibold leading-tight tracking-tight sm:text-[30px]">让一人公司<br />轻松运行。</h2>
                <p className="mt-4 max-w-[22rem] text-sm leading-6 text-indigo-100/70">让一个人也能拥有<br className="sm:hidden" />过去需要团队才能获得的能力。</p>
                <span className="mt-6 inline-flex items-center gap-2 rounded-lg bg-white px-4 py-2.5 text-sm font-medium text-[#171b35] shadow-sm transition-colors group-hover:bg-indigo-50">探索 0ma.ai<ArrowRight className="size-4 transition-transform group-hover:translate-x-1" /></span>
              </div>
              <div aria-hidden="true" className="relative hidden h-36 w-36 shrink-0 min-[480px]:block">
                <div className="absolute left-1 top-8 grid size-24 -rotate-12 place-items-center rounded-2xl border border-white/10 bg-indigo-400/10" />
                <div className="absolute left-5 top-4 grid size-24 rotate-6 place-items-center rounded-2xl border border-white/15 bg-indigo-300/10" />
                <div className="absolute left-9 top-0 grid size-24 place-items-center rounded-2xl border border-indigo-200/25 bg-gradient-to-br from-indigo-300/25 to-indigo-500/10 shadow-xl"><Layers3 className="size-10 text-indigo-200" strokeWidth={1.25} /></div>
                <div className="absolute bottom-4 right-1 grid size-9 place-items-center rounded-xl border border-white/20 bg-[#343b68]"><Sparkles className="size-4 text-indigo-100" /></div>
              </div>
            </div>
          </a>
          <a href="https://0ma.ai/club" className="group flex items-center gap-3 border-t border-white/10 bg-white/[0.035] px-6 py-4 outline-none transition-colors hover:bg-white/[0.08] focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-300 sm:px-8">
            <span className="grid size-9 shrink-0 place-items-center rounded-xl border border-amber-200/15 bg-amber-200/10"><Sparkles className="size-4 text-amber-200" /></span>
            <span className="min-w-0 flex-1"><span className="block text-sm font-medium">0 人公司俱乐部</span><span className="mt-1 block text-xs leading-5 text-white/55">能力包 · 工作流 · 答疑</span></span>
            <span className="hidden text-xs text-white/60 sm:block">了解会员</span>
            <ArrowUpRight className="size-4 shrink-0 text-white/60 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-white" />
          </a>
        </section>
      </div>
    </main>
  </>
}
