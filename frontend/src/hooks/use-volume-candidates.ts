import { useQuery } from "@tanstack/react-query"
import { fetchVolumeCandidates } from "@/lib/api"

const REFRESH_INTERVAL_MS = 2000

export function useVolumeCandidates(enabled = true) {
  return useQuery({
    queryKey: ["volume-candidates"],
    queryFn: fetchVolumeCandidates,
    enabled,
    refetchInterval: enabled ? REFRESH_INTERVAL_MS : false,
    refetchIntervalInBackground: false,
    staleTime: 0,
  })
}
