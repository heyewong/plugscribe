import { ArrowUpRight, Download } from "lucide-react"
import { BrandMark } from "@/components/brand-mark"
import { Button } from "@/components/ui/button"
import { SidebarTrigger } from "@/components/ui/sidebar"
import type { Snapshot } from "@/types"

export function AboutPage({ snapshot }: { snapshot: Snapshot }) {
  return <>
    <header className="flex h-14 shrink-0 items-center gap-3 border-b px-5">
      <SidebarTrigger className="md:hidden" />
      <h1 className="text-base font-semibold">关于 PlugScribe</h1>
    </header>
    <main className="flex-1 overflow-y-auto p-5 md:p-8">
      <div className="mx-auto max-w-xl space-y-8">
        <section className="space-y-4">
          <div className="flex items-center gap-4">
            <div className="grid size-14 place-items-center rounded-2xl bg-primary text-primary-foreground"><BrandMark className="size-8" /></div>
            <div><h2 className="text-2xl font-semibold tracking-tight">PlugScribe</h2><p className="mt-1 text-sm text-muted-foreground">版本 {snapshot.runtime?.release_version || "未获取"}</p></div>
          </div>
          <p className="text-base leading-7">让普通 USB 录音设备，变成你的 AI 录音卡。</p>
          <p className="text-sm text-muted-foreground">插入电脑，自动导入录音、转成文字并生成标题，导出 Markdown、TXT 或 SRT。</p>
          <div className="space-y-2">
            <Button asChild><a href="https://0ma.ai/plugscribe/download"><Download />下载与更新<ArrowUpRight /></a></Button>
            <p className="text-xs text-muted-foreground">下载新版，退出后覆盖安装。录音库与设置保留。</p>
          </div>
        </section>
        <section className="border-t pt-6 space-y-3">
          <p className="text-xs text-muted-foreground">由 0ma.ai 出品</p>
          <h2 className="text-xl font-semibold">让一人公司轻松运行。</h2>
          <p className="text-sm leading-6 text-muted-foreground">让一个人也能拥有过去需要团队才能获得的能力。</p>
          <Button variant="outline" asChild><a href="https://0ma.ai">探索 0ma.ai<ArrowUpRight /></a></Button>
        </section>
        <section className="rounded-xl bg-muted/50 p-5 space-y-3">
          <h2 className="font-semibold">0 人公司俱乐部</h2>
          <p className="text-sm text-muted-foreground">实用能力包、工作流与答疑，帮你把 AI 用进日常工作。</p>
          <Button variant="outline" asChild><a href="https://0ma.ai/club">了解会员服务<ArrowUpRight /></a></Button>
        </section>
      </div>
    </main>
  </>
}
