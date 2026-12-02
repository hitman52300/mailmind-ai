// Formatting helpers. Dates arrive as ISO strings with an offset, plus server-made human strings.

export function senderName(sender: string): string {
  const m = sender.match(/^\s*"?([^"<]+?)"?\s*<[^>]+>\s*$/)
  return (m ? m[1] : sender).trim()
}

export function senderAddress(sender: string): string {
  const m = sender.match(/<([^>]+)>/)
  return (m ? m[1] : sender).trim()
}

export function initials(name: string): string {
  const parts = name.replace(/\(.*?\)/g, '').trim().split(/\s+/).filter(Boolean)
  const letters = parts.filter((p) => /^[A-Za-z]/.test(p) && !/^(prof|dr|mr|ms|mrs)\.?$/i.test(p))
  return ((letters[0]?.[0] ?? '') + (letters[1]?.[0] ?? '')).toUpperCase() || '?'
}

/** "27 Nov 2026" from the server's "Fri, 27 Nov 2026 09:00 AM". */
export function serverDay(human: string | null | undefined): string {
  const m = human?.match(/(\d{1,2}) (\w{3}) (\d{4})/)
  return m ? `${Number(m[1])} ${m[2]} ${m[3]}` : ''
}

function parts(iso: string, timeZone?: string) {
  const d = new Date(iso)
  const fmt = (o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-GB', { timeZone, ...o }).format(d)
  return {
    day: fmt({ day: 'numeric', month: 'short', year: 'numeric' }),
    time: fmt({ hour: '2-digit', minute: '2-digit', hour12: false }),
    short: fmt({ day: 'numeric', month: 'short' }),
    weekday: fmt({ weekday: 'short' }),
    long: fmt({ weekday: 'long', day: 'numeric', month: 'long' }),
  }
}

/** Compact date for list rows: time if today, otherwise "26 Nov". */
export function listDate(iso: string, todayDay: string, timeZone?: string): string {
  if (!iso) return ''
  const p = parts(iso, timeZone)
  return p.day === todayDay ? p.time : p.short
}

export function dayKey(iso: string | null, timeZone?: string): string {
  return iso ? parts(iso, timeZone).day : 'No date'
}

export function longDay(iso: string, timeZone?: string): string {
  return parts(iso, timeZone).long
}

export function timeOf(iso: string, timeZone?: string): string {
  return parts(iso, timeZone).time
}

/** "Friday, 27 November 2026" from the server's "Fri, 27 Nov 2026 09:00 AM". */
export function longServerDate(human: string): string {
  const m = human.match(/(\d{1,2}) (\w{3}) (\d{4})/)
  if (!m) return human
  const d = new Date(`${m[2]} ${m[1]}, ${m[3]} 12:00`)
  if (Number.isNaN(d.getTime())) return human
  return new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }).format(d)
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

export function humanType(t: string): string {
  return t.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase())
}

export function pct(x: number): string {
  return `${Math.round(x * 100)}%`
}
