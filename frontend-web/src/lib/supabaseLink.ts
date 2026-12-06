/** Supabase's email links come back as https://<site>/#access_token=…&type=signup|recovery (or #error=…). */
export function readSupabaseLink(): URLSearchParams | null {
  const h = window.location.hash.replace(/^#\/?/, '')
  if (!/(^|&)(access_token|error)=/.test(h)) return null
  return new URLSearchParams(h)
}
