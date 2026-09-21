import { cn } from "@/lib/utils"

export function BrandMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className={cn("size-5", className)}
    >
      <path d="M7.25 3.75v4.5M11.25 3.75v4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M5.25 8.25h8v1.5a4 4 0 0 1-4 4v0a4 4 0 0 1-4-4v-1.5Z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
      <path d="M9.25 13.75v3.5c0 1.1.9 2 2 2h1.25" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M14.25 17.25c.7-1.35 1.55-2.05 2.55-2.05 1.15 0 1.7 1.3 2.95 1.3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M14.25 20.25c.7-1.35 1.55-2.05 2.55-2.05 1.15 0 1.7 1.3 2.95 1.3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  )
}
