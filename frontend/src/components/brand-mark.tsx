import { cn } from "@/lib/utils"

// The PlugScribe app icon: a brand blue rounded square holding a white
// three-layer recording card with five blue waveform columns. It is the
// shipped artwork, drawn inline so it stays crisp at every size the sidebar
// and the about page use.
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 100 100"
      fill="none"
      aria-hidden="true"
      className={cn("size-5", className)}
    >
      <rect x="0" y="0" width="100" height="100" rx="24" fill="#3865e8" />
      <path d="M25 22Q25 14 33 14H67Q75 14 75 22ZM18 34Q18 26 26 26H74Q82 26 82 34Z" fill="#ffffff" />
      <rect x="11" y="38" width="78" height="48" rx="10" fill="#ffffff" />
      <g fill="#3865e8">
        <rect x="25" y="57.2" width="6" height="9.6" rx="3" />
        <rect x="36" y="46" width="6" height="32" rx="3" />
        <rect x="47" y="50.8" width="6" height="22.4" rx="3" />
        <rect x="58" y="54" width="6" height="16" rx="3" />
        <rect x="69" y="57.2" width="6" height="9.6" rx="3" />
      </g>
    </svg>
  )
}
