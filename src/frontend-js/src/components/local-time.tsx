"use client";

import { useSyncExternalStore } from "react";

import { formatTime, type TimeStyle } from "@/lib/format";

const never = () => () => {};

/**
 * A time in the viewer's own zone. The server cannot know the zone, so it renders UTC (and says so);
 * once in the browser the text switches to local time. The full UTC time is the tooltip.
 */
export function LocalTime({ value, style = "clock" }: { value: string | number; style?: TimeStyle }) {
  const inBrowser = useSyncExternalStore(never, () => true, () => false);
  const date = typeof value === "number" ? new Date(value * 1000) : new Date(value);
  const valid = !Number.isNaN(date.getTime());
  const text = inBrowser ? formatTime(value, style) : `${formatTime(value, style, "UTC")} UTC`;
  return (
    <time dateTime={valid ? date.toISOString() : undefined} title={valid ? date.toUTCString() : undefined} suppressHydrationWarning>
      {text}
    </time>
  );
}
