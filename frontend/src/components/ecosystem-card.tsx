import { ArrowUpRight } from "lucide-react"
import { useI18n } from "@/lib/i18n"

const ECOSYSTEM_PRODUCTS = [
  {
    name: "FeedVault 萃流",
    description: "多模态自媒体剪藏引擎，把刷过的视频与直播变成可检索的本地资产库",
    href: "https://0ma.ai/feedvault",
  },
  {
    name: "Wark",
    description: "让 AI 直连你的微信聊天记录",
    href: "https://0ma.ai/wark",
  },
  {
    name: "Runex",
    description: "AI 业务与自媒体指挥中枢，驱动 Agent 自动执行跨平台任务",
    href: "https://runex.work",
  },
]

export function EcosystemCard() {
  const { t } = useI18n()
  return (
    <section className="overflow-hidden rounded-2xl border bg-card" aria-labelledby="ecosystem-title">
      <div className="flex flex-wrap items-start justify-between gap-4 px-5 py-4">
        <div className="min-w-0">
          <h2 id="ecosystem-title" className="text-sm font-semibold tracking-tight">{t("0ma.ai 产品矩阵")}</h2>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">Build a company that runs itself.</p>
        </div>
        <a
          href="https://0ma.ai"
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex shrink-0 items-center gap-1 rounded-lg border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {t("访问 0ma.ai")}
          <ArrowUpRight className="size-3" />
        </a>
      </div>
      <div className="border-t">
        {ECOSYSTEM_PRODUCTS.map((product) => (
          <div key={product.name} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-5 px-5 py-3.5 transition-colors hover:bg-muted/40">
            <div className="min-w-0">
              <p className="text-[13.5px] font-semibold leading-5">{product.name}</p>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">{t(product.description)}</p>
            </div>
            <a
              href={product.href}
              target="_blank"
              rel="noopener noreferrer"
              className="group inline-flex shrink-0 items-center gap-0.5 text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              {t("了解详情")}
              <ArrowUpRight className="size-3 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
            </a>
          </div>
        ))}
      </div>
    </section>
  )
}
