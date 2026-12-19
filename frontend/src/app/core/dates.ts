/** "6 days ago" from an ISO string. */
const RELATIVE = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 365 * 86_400_000],
  ['month', 30 * 86_400_000],
  ['week', 7 * 86_400_000],
  ['day', 86_400_000],
  ['hour', 3_600_000],
  ['minute', 60_000],
];

export function ago(iso: string | null): string {
  if (!iso) {
    return '';
  }
  const delta = Date.parse(iso) - Date.now();
  for (const [unit, ms] of UNITS) {
    if (Math.abs(delta) >= ms) {
      return RELATIVE.format(Math.round(delta / ms), unit);
    }
  }
  return 'just now';
}

export function daysSince(iso: string | null): number {
  return iso ? (Date.now() - Date.parse(iso)) / 86_400_000 : 0;
}

/** "just now", "12 min ago", then ago(): how long since a sync. */
export function syncedAgo(iso: string): string {
  const minutes = Math.floor((Date.now() - Date.parse(iso)) / 60_000);
  return minutes < 1 ? 'just now' : minutes < 60 ? `${minutes} min ago` : ago(iso);
}

/** "Dec 12" from YYYY-MM-DD, read as a calendar day (not UTC midnight). */
export function day(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString('en', { month: 'short', day: 'numeric' });
}

/** "Dec 1, 9:00 AM" in local time; the year too when it isn't this year. */
export function dateTime(iso: string): string {
  const date = new Date(iso);
  const year = date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric';
  return date.toLocaleString('en', { year, month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}
