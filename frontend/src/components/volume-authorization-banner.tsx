import { useMemo } from "react"
import { useNavigate } from "react-router-dom"
import { HardDrive } from "lucide-react"
import { Button } from "@/components/ui/button"
import { useVolumeCandidates } from "@/hooks/use-volume-candidates"
import { useI18n } from "@/lib/i18n"
import type { VolumeCandidate } from "@/types"

function volumeKey(volume: VolumeCandidate): string {
  return volume.root.toLocaleLowerCase()
}

export function VolumeAuthorizationBanner() {
  const { t } = useI18n()
  const navigate = useNavigate()
  const { data } = useVolumeCandidates()
  const volumes = useMemo(() => {
    const seen = new Set<string>()
    return [...(data?.pending || []), ...(data?.items || [])].filter((volume) => {
      const key = volumeKey(volume)
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
  }, [data])

  if (!volumes.length) return null
  const target = volumes[0]
  const name = target.label || target.root
  const openAuthorization = () => navigate({
    pathname: "/settings",
    search: `?pane=files&volume=${encodeURIComponent(target.root)}`,
  })

  return (
    <div className="flex items-center gap-3 border-b border-amber-500/30 bg-amber-500/10 px-5 py-3" role="status">
      <HardDrive className="size-4 shrink-0 text-amber-700 dark:text-amber-400" />
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium">
          {volumes.length === 1
            ? t("检测到可移动录音设备：{name}", { name })
            : t("检测到 {count} 个可移动录音设备待授权", { count: volumes.length })}
        </div>
        <div className="mt-0.5 truncate text-xs text-muted-foreground">
          {volumes.length === 1 ? target.root : t("确认设备身份后即可加入录音来源并自动转录。")}
        </div>
      </div>
      <Button size="sm" variant="outline" className="shrink-0" onClick={openAuthorization}>
        {t("去授权")}
      </Button>
    </div>
  )
}
