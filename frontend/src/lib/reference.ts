// Stable recording references for the workbench hash route.
// Format: #recording=<library_id>:<recording_key>[&t=<seconds>][&end=<seconds>]

const LIBRARY_ID_RE = /^v_[0-9A-HJKMNP-TV-Z]{10}$/
const RECORDING_KEY_RE = /^[0-9a-f]{64}$/
const TIME_RE = /^\d+(?:\.\d{1,3})?$/

export interface RecordingHashRoute {
  libraryId?: string
  recordingKey: string
  startSeconds?: number
  endSeconds?: number
}

function parseSeconds(value: string | null): number | undefined {
  if (value === null || !TIME_RE.test(value)) return undefined
  const seconds = Number(value)
  if (!Number.isFinite(seconds) || seconds < 0) return undefined
  return seconds
}

export function parseRecordingHash(hash: string): RecordingHashRoute | null {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash
  const params = new URLSearchParams(raw)
  const value = params.get("recording")
  if (!value) return null
  const parts = value.split(":")
  let libraryId: string | undefined
  let recordingKey: string
  if (parts.length === 1) {
    recordingKey = parts[0]
  } else if (parts.length === 2) {
    libraryId = parts[0]
    recordingKey = parts[1]
    if (!LIBRARY_ID_RE.test(libraryId)) return null
  } else {
    return null
  }
  if (!RECORDING_KEY_RE.test(recordingKey)) return null
  const startSeconds = parseSeconds(params.get("t"))
  const endSeconds = parseSeconds(params.get("end"))
  return {
    ...(libraryId !== undefined ? { libraryId } : {}),
    recordingKey,
    ...(startSeconds !== undefined ? { startSeconds } : {}),
    ...(endSeconds !== undefined && startSeconds !== undefined && endSeconds > startSeconds
      ? { endSeconds }
      : {}),
  }
}
