import { lazy, Suspense, useEffect, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { Outlet, Route, Routes, useLocation, useNavigate } from "react-router-dom"
import { AlertCircle, Loader2 } from "lucide-react"
import { AppSidebar, type LibraryFilter } from "@/components/app-sidebar"
import { VolumeAuthorizationBanner } from "@/components/volume-authorization-banner"
import { Button } from "@/components/ui/button"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { Toaster } from "@/components/ui/sonner"
import { fetchSnapshot, postAction } from "@/lib/api"
import { normalizeLocale, useI18n } from "@/lib/i18n"
import { LibraryPage } from "@/pages/library-page"
import type { Snapshot } from "@/types"

const AboutPage = lazy(() => import("@/pages/about-page").then((module) => ({ default: module.AboutPage })))

const SettingsPage = lazy(() => import("@/pages/settings-page").then((module) => ({ default: module.SettingsPage })))

const UPDATE_SEEN_KEY = "plugscribe.update-seen-version"

export default function App() {
  const snapshot = useQuery({ queryKey: ["snapshot"], queryFn: fetchSnapshot })

  if (snapshot.isLoading) return <Splash />
  if (!snapshot.data) return <Failure onRetry={() => snapshot.refetch()} />

  return <Shell snapshot={snapshot.data} onRefresh={() => snapshot.refetch()} />
}

function Shell({ snapshot, onRefresh }: { snapshot: Snapshot; onRefresh: () => void }) {
  const navigate = useNavigate()
  const location = useLocation()
  const { setLocale } = useI18n()
  const [filter, setFilter] = useState<LibraryFilter>("all")
  const [selectedDevice, setSelectedDevice] = useState<string | null>(null)
  const aboutActive = location.pathname === "/about"
  const settingsActive = location.pathname.startsWith("/settings")
  const update = snapshot.runtime?.update
  const updateVersion = update?.latest || ""
  const updateActionable = update?.state === "available" && update.signature === "verified"
  const updateReady = update?.download?.state === "ready"
  const [seenUpdateVersion, setSeenUpdateVersion] = useState(() => {
    try {
      return window.localStorage.getItem(UPDATE_SEEN_KEY) || ""
    } catch {
      return ""
    }
  })
  const updateAttention = Boolean(updateVersion) && (updateActionable || updateReady) && seenUpdateVersion !== updateVersion

  useEffect(() => {
    const configured = snapshot.settings?.ui_language
    if (typeof configured === "string") setLocale(normalizeLocale(configured), { persist: false })
  }, [setLocale, snapshot.settings?.ui_language])

  useEffect(() => {
    if (!snapshot.configured && !settingsActive && !aboutActive) navigate("/settings", { replace: true })
  }, [navigate, settingsActive, aboutActive, snapshot.configured])

  useEffect(() => {
    if (!aboutActive || !updateVersion || seenUpdateVersion === updateVersion) return
    try {
      window.localStorage.setItem(UPDATE_SEEN_KEY, updateVersion)
    } catch {
      // 本地存储不可用时仅隐藏本次红点。
    }
    setSeenUpdateVersion(updateVersion)
  }, [aboutActive, updateVersion, seenUpdateVersion])

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.key === "," && (event.metaKey || event.ctrlKey)) {
        event.preventDefault()
        navigate("/settings")
      }
    }
    window.addEventListener("keydown", shortcut)
    return () => window.removeEventListener("keydown", shortcut)
  }, [navigate])

  const openLibrary = (next: LibraryFilter) => {
    setFilter(next)
    setSelectedDevice(null)
    navigate("/")
  }
  const openDevice = (id: string | null) => {
    setFilter("all")
    setSelectedDevice(id)
    navigate("/")
  }
  const openAbout = () => {
    if (updateVersion) {
      try {
        window.localStorage.setItem(UPDATE_SEEN_KEY, updateVersion)
      } catch {
        // 本地存储不可用时不阻断进入关于页。
      }
      setSeenUpdateVersion(updateVersion)
    }
    navigate("/about")
  }

  return (
    <SidebarProvider style={{ "--sidebar-width": "14.5rem", "--sidebar-width-icon": "3.25rem" } as React.CSSProperties}>
      <AppSidebar snapshot={snapshot} filter={filter} selectedDevice={selectedDevice} onFilter={openLibrary} onDevice={openDevice} onSettings={() => navigate("/settings")} settingsActive={settingsActive} aboutActive={aboutActive} onAbout={openAbout} updateAttention={updateAttention} />
      <SidebarInset className="h-svh overflow-hidden">
        <VolumeAuthorizationBanner />
        <AnnouncementBanner snapshot={snapshot} onRefresh={onRefresh} />
        <Routes>
          <Route path="/" element={<LibraryPage snapshot={snapshot} filter={filter} selectedDevice={selectedDevice} />} />
          <Route path="/settings" element={<Suspense fallback={<Splash />}><SettingsPage snapshot={snapshot} onSaved={onRefresh} /></Suspense>} />
          <Route path="/about" element={<Suspense fallback={<Splash />}><AboutPage snapshot={snapshot} /></Suspense>} />
          <Route path="*" element={<Outlet />} />
        </Routes>
      </SidebarInset>
      <Toaster richColors position="bottom-right" />
    </SidebarProvider>
  )
}

function AnnouncementBanner({ snapshot, onRefresh }: { snapshot: Snapshot; onRefresh: () => void }) {
  const { t } = useI18n()
  const update = snapshot.runtime?.update
  const announcement = update?.announcement
  const [busy, setBusy] = useState(false)
  if (!announcement || announcement.level === "info" || update?.dismissed_announcement === announcement.id) return null
  const tone = announcement.level === "critical"
    ? "border-destructive/30 bg-destructive/10"
    : announcement.level === "warning"
      ? "border-amber-500/30 bg-amber-500/10"
      : "border-border bg-muted"
  const dismiss = async () => {
    setBusy(true)
    try {
      await postAction("/api/actions/dismiss-announcement", { id: announcement.id })
      onRefresh()
    } catch {
      // 关闭失败不阻断使用，公告保留到下次刷新。
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className={`flex items-start gap-3 border-b px-5 py-3 ${tone}`} role="status">
      <div className="min-w-0 flex-1">
        <div className="text-sm font-medium">{announcement.title}</div>
        {announcement.body && <div className="mt-0.5 text-xs leading-5 opacity-80">{announcement.body}</div>}
      </div>
      {announcement.url && <a className="shrink-0 self-center text-xs underline" href={announcement.url} target="_blank" rel="noreferrer">{t("了解更多")}</a>}
      <Button variant="ghost" size="sm" className="shrink-0" onClick={dismiss} disabled={busy}>{t("关闭")}</Button>
    </div>
  )
}

function Splash() {
  return <div className="grid min-h-svh place-items-center bg-background"><Loader2 className="size-5 animate-spin text-muted-foreground" /></div>
}

function Failure({ onRetry }: { onRetry: () => void }) {
  const { t } = useI18n()
  return <div className="grid min-h-svh place-items-center bg-background p-6"><div className="text-center"><AlertCircle className="mx-auto size-7 text-destructive" /><div className="mt-3 text-sm font-medium">{t("无法连接 PlugScribe")}</div><Button className="mt-4" size="sm" variant="outline" onClick={onRetry}>{t("重试")}</Button></div></div>
}
