import { lazy, Suspense, useEffect, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { Outlet, Route, Routes, useLocation, useNavigate } from "react-router-dom"
import { AlertCircle, Loader2 } from "lucide-react"
import { AppSidebar, type LibraryFilter } from "@/components/app-sidebar"
import { Button } from "@/components/ui/button"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { Toaster } from "@/components/ui/sonner"
import { fetchSnapshot } from "@/lib/api"
import { LibraryPage } from "@/pages/library-page"
import type { Snapshot } from "@/types"

const AboutPage = lazy(() => import("@/pages/about-page").then((module) => ({ default: module.AboutPage })))

const SettingsPage = lazy(() => import("@/pages/settings-page").then((module) => ({ default: module.SettingsPage })))

export default function App() {
  const snapshot = useQuery({ queryKey: ["snapshot"], queryFn: fetchSnapshot })

  if (snapshot.isLoading) return <Splash />
  if (!snapshot.data) return <Failure onRetry={() => snapshot.refetch()} />

  return <Shell snapshot={snapshot.data} onRefresh={() => snapshot.refetch()} />
}

function Shell({ snapshot, onRefresh }: { snapshot: Snapshot; onRefresh: () => void }) {
  const navigate = useNavigate()
  const location = useLocation()
  const [filter, setFilter] = useState<LibraryFilter>("all")
  const [selectedDevice, setSelectedDevice] = useState<string | null>(null)
  const aboutActive = location.pathname === "/about"
  const settingsActive = location.pathname.startsWith("/settings")

  useEffect(() => {
    if (!snapshot.configured && !settingsActive && !aboutActive) navigate("/settings", { replace: true })
  }, [navigate, settingsActive, aboutActive, snapshot.configured])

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

  return (
    <SidebarProvider style={{ "--sidebar-width": "14.5rem", "--sidebar-width-icon": "3.25rem" } as React.CSSProperties}>
      <AppSidebar snapshot={snapshot} filter={filter} selectedDevice={selectedDevice} onFilter={openLibrary} onDevice={openDevice} onSettings={() => navigate("/settings")} settingsActive={settingsActive} aboutActive={aboutActive} onAbout={() => navigate("/about")} />
      <SidebarInset className="h-svh overflow-hidden">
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

function Splash() {
  return <div className="grid min-h-svh place-items-center bg-background"><Loader2 className="size-5 animate-spin text-muted-foreground" /></div>
}

function Failure({ onRetry }: { onRetry: () => void }) {
  return <div className="grid min-h-svh place-items-center bg-background p-6"><div className="text-center"><AlertCircle className="mx-auto size-7 text-destructive" /><div className="mt-3 text-sm font-medium">无法连接 PlugScribe</div><Button className="mt-4" size="sm" variant="outline" onClick={onRetry}>重试</Button></div></div>
}
