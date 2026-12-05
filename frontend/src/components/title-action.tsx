import { LoaderCircle, Sparkles } from "lucide-react"
import { useI18n } from "@/lib/i18n"

export function TitleAction({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  const { t } = useI18n()
  const Icon = busy ? LoaderCircle : Sparkles
  return (
    <button type="button" disabled={busy} onClick={(event) => { event.stopPropagation(); onClick() }} className="inline-flex cursor-pointer items-center gap-1.5 rounded px-1 py-0.5 text-xs text-primary transition-colors hover:bg-primary/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-70">
      <Icon className={busy ? "size-3.5 animate-spin" : "size-3.5"} />
      {busy ? t("生成中…") : t("生成标题")}
    </button>
  )
}
