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
      <div className="mx-auto max-w-2xl space-y-8">
        <section className="space-y-4">
          <div className="flex items-center gap-4">
            <div className="grid size-14 place-items-center rounded-2xl bg-primary text-primary-foreground"><BrandMark className="size-8" /></div>
            <div><h2 className="text-2xl font-semibold tracking-tight">PlugScribe</h2><p className="mt-1 text-sm text-muted-foreground">当前版本 {snapshot.runtime?.release_version || "开发版"}</p></div>
          </div>
          <p className="text-base leading-7">插上录音设备，让录音变成可搜索、可整理、可继续工作的文字。</p>
          <p className="text-sm leading-6 text-muted-foreground">PlugScribe 自动发现并复制录音，校验和去重后完成转录，保存在本地录音库。你可以查看和播放录音，生成 AI 标题，导出 Markdown、TXT 和 SRT。</p>
          <p className="text-sm leading-6 text-muted-foreground">支持 MiniMax 和私有 STT Hub；macOS 还支持本机 Whisper。长录音可跳过长静默，失败重试会复用已成功的分片。使用云端转录时，音频会发送到所选服务，API 用量由该服务计费。</p>
        </section>
        <section className="rounded-xl border p-5 space-y-3">
          <h2 className="font-semibold">下载与更新</h2>
          <p className="text-sm leading-6 text-muted-foreground">前往官方下载页查看最新公开测试版、系统要求和版本说明。下载适合你系统的安装包，退出 PlugScribe 后覆盖安装，再重新打开。更新保留已有录音库与设置。</p>
          <p className="text-sm text-muted-foreground">当前采用手动更新；此页面显示的是已安装版本。</p>
          <Button asChild><a href="https://0ma.ai/plugscribe/download"><Download />查看最新版本<ArrowUpRight /></a></Button>
        </section>
        <section className="space-y-3">
          <h2 className="font-semibold">由 0ma.ai 出品</h2>
          <p className="text-sm leading-6 text-muted-foreground">把 AI 工具接进真实业务，让客户、资料和工作流程形成一套能持续工作的系统。访问 0ma.ai，了解更多产品与解决方案。</p>
          <Button variant="outline" asChild><a href="https://0ma.ai">访问 0ma.ai<ArrowUpRight /></a></Button>
        </section>
        <section className="rounded-xl bg-muted/50 p-5 space-y-3">
          <h2 className="font-semibold">0 人公司俱乐部</h2>
          <p className="text-sm leading-6 text-muted-foreground">想把工具用进日常业务？了解俱乐部会员服务，探索工具配置、工作方法与实践案例。会员权益和加入方式以官网说明为准。</p>
          <Button variant="outline" asChild><a href="https://0ma.ai/club">了解会员服务<ArrowUpRight /></a></Button>
        </section>
      </div>
    </main>
  </>
}
