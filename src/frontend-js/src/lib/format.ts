/**
 * Times for people. The backend sends ISO times in UTC; the page shows them in the viewer's own time
 * zone (a time zone is only known in the browser, so a server render shows UTC and says so).
 */

export type TimeStyle = "clock" | "minute" | "day";

const OPTIONS: Record<TimeStyle, Intl.DateTimeFormatOptions> = {
  clock: { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false },
  minute: { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false },
  day: { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false },
};

/** `ts` as the viewer's local time (`timeZone` undefined) or in the given zone ("UTC" for a server render). */
export function formatTime(ts: string | number, style: TimeStyle, timeZone?: string): string {
  const date = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  if (Number.isNaN(date.getTime())) return "unknown time";
  return new Intl.DateTimeFormat("en-GB", { ...OPTIONS[style], timeZone }).format(date).replace(",", "");
}
