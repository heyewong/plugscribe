import { Activity, AlertCircle, AudioLines, CheckCircle2, FolderOpen, Info, Library, Settings2 } from "lucide-react"
import { BrandMark } from "@/components/brand-mark"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarSeparator,
} from "@/components/ui/sidebar"
import { deviceTitle, isRecorderDevice } from "@/lib/devices"
import { useI18n } from "@/lib/i18n"
import type { DeviceState, Snapshot } from "@/types"

export type LibraryFilter = "all" | "active" | "failed"

interface AppSidebarProps {
  snapshot: Snapshot
  filter: LibraryFilter
  selectedDevice: string | null
  onFilter: (filter: LibraryFilter) => void
  onDevice: (deviceId: string | null) => void
  onSettings: () => void
  settingsActive: boolean
  aboutActive: boolean
  onAbout: () => void
  updateAttention: boolean
}

export function AppSidebar({ snapshot, filter, selectedDevice, onFilter, onDevice, onSettings, settingsActive, aboutActive, onAbout, updateAttention }: AppSidebarProps) {
  const { t } = useI18n()
  const deviceName = (device: DeviceState) => deviceTitle(device) || t(isRecorderDevice(device) ? "可移动录音设备" : "本机目录")
  const devices = snapshot.devices !== undefined
    ? snapshot.devices
    : [{ ...snapshot.device, id: snapshot.device.id || "primary" }]
  const statusDevice = devices.find((item) => item.id === selectedDevice) || devices.find((item) => item.connected) || devices[0]
  const securedBatch = statusDevice?.batch?.all_supported_recordings_secured ? statusDevice.batch : null
  const securedCount = securedBatch?.files_seen || 0

  const chooseFilter = (next: LibraryFilter) => {
    onFilter(next)
  }

  return (
    <Sidebar collapsible="icon" className="border-r border-sidebar-border">
      <SidebarHeader className="px-3 py-3">
        <button className="flex h-10 items-center gap-2.5 rounded-lg px-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sidebar-ring" onClick={() => chooseFilter("all")}>
          <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary text-primary-foreground shadow-sm">
            <BrandMark />
          </span>
          <span className="truncate text-[15px] font-semibold tracking-[-0.02em] group-data-[collapsible=icon]:hidden">PlugScribe</span>
        </button>
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupLabel>{t("录音库")}</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton tooltip={t("全部录音")} isActive={!settingsActive && !aboutActive && !selectedDevice && filter === "all"} onClick={() => chooseFilter("all")}>
                  <Library /><span>{t("全部录音")}</span>
                </SidebarMenuButton>
                <SidebarMenuBadge>{snapshot.summary.tasks}</SidebarMenuBadge>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton tooltip={t("处理中")} isActive={!settingsActive && !aboutActive && !selectedDevice && filter === "active"} onClick={() => chooseFilter("active")}>
                  <Activity /><span>{t("处理中")}</span>
                </SidebarMenuButton>
                {snapshot.summary.active > 0 && <SidebarMenuBadge>{snapshot.summary.active}</SidebarMenuBadge>}
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton tooltip={t("需处理")} isActive={!settingsActive && !aboutActive && !selectedDevice && filter === "failed"} onClick={() => chooseFilter("failed")}>
                  <AlertCircle /><span>{t("需处理")}</span>
                </SidebarMenuButton>
                {snapshot.summary.failed > 0 && <SidebarMenuBadge className="text-destructive">{snapshot.summary.failed}</SidebarMenuBadge>}
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
        {devices.length > 0 && <>
          <SidebarSeparator />
          <SidebarGroup>
            <SidebarGroupLabel>{t("录音来源")}</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                {devices.slice(0, 5).map((device, index) => {
                const id = device.id || `device-${index}`
                const recorder = isRecorderDevice(device)
                return (
                  <SidebarMenuItem key={id}>
                    <SidebarMenuButton tooltip={deviceName(device)} isActive={!settingsActive && !aboutActive && selectedDevice === id} onClick={() => onDevice(id)}>
                      <span className="relative grid size-4 place-items-center">{recorder ? <AudioLines /> : <FolderOpen />}<i className={`absolute -right-1 -top-1 size-1.5 rounded-full ring-2 ring-sidebar ${device.connected ? "bg-emerald-500" : "bg-muted-foreground/45"}`} /></span>
                      <span>{deviceName(device)}</span>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                )
              })}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        </>}
      </SidebarContent>
      <SidebarFooter className="gap-1 px-2 pb-3">
        {securedBatch && (
          <div className="mx-1 flex items-center gap-2 rounded-md px-2 py-2 text-xs text-emerald-700 dark:text-emerald-400 group-data-[collapsible=icon]:justify-center group-data-[collapsible=icon]:px-0" title={t("{device}：最近一次完整扫描中的录音均有校验通过的本地副本", { device: deviceName(statusDevice) })}>
            <CheckCircle2 className="size-4 shrink-0" />
            <span className="truncate group-data-[collapsible=icon]:hidden">{securedCount === 1 ? t("最近核验 1 条已入库") : t("最近核验 {count} 条已入库", { count: securedCount })}</span>
          </div>
        )}
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton tooltip={t("设置")} isActive={settingsActive} onClick={onSettings}>
              <Settings2 /><span>{t("设置")}</span>
            </SidebarMenuButton>
          </SidebarMenuItem>
          <SidebarMenuItem>
            <SidebarMenuButton
              tooltip={updateAttention ? t("关于 PlugScribe · 有新版本") : t("关于 PlugScribe")}
              isActive={aboutActive}
              onClick={onAbout}
            >
              <span className="relative grid size-4 shrink-0 place-items-center">
                <Info className="size-4" />
                {updateAttention && <span aria-hidden="true" className="absolute -right-0.5 -top-0.5 size-1.5 rounded-full bg-red-500 ring-2 ring-sidebar" />}
              </span>
              <span>{t("关于 PlugScribe")}</span>
              {updateAttention && <span className="sr-only">{t("有新版本可用")}</span>}
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarFooter>
    </Sidebar>
  )
}
