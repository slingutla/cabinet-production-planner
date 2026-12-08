export function shortDate(iso: string | null): string {
  if (!iso) return "Unknown";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    weekday: "short", month: "short", day: "numeric", timeZone: "UTC",
  });
}

export function daysLabel(days: number | null): string {
  if (days === null) return "";
  if (days < 0) return `${-days}d past`;
  if (days === 0) return "today";
  return `in ${days}d`;
}
