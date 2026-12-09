import type { DeviceState } from "@/types"

export function isRecorderDevice(device: DeviceState): boolean {
  return device.removable === true || Boolean(device.manufacturer) || Boolean(device.model)
}

export function deviceLabel(device: DeviceState): string {
  return device.display_name || [device.manufacturer, device.model].filter(Boolean).join(" ")
}

export function directoryName(path?: string | null): string {
  const normalized = (path || "").trim().replace(/[\\/]+$/, "")
  if (!normalized) return ""
  return normalized.split(/[\\/]+/).pop() || normalized
}

export function localDirectoryNames(device: DeviceState): string[] {
  const names = (device.sources || [])
    .map((source) => source.display_name?.trim() || directoryName(source.root_path))
    .filter(Boolean)
  return [...new Set(names)]
}

export function deviceTitle(device: DeviceState): string {
  const label = deviceLabel(device)
  if (label) return label
  const names = localDirectoryNames(device)
  if (names.length === 0) return directoryName(device.source_dir)
  return names.length === 1 ? names[0] : `${names[0]} +${names.length - 1}`
}
