import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import type { Metadata } from "next";
import { headers } from "next/headers";
import type { ReactNode } from "react";

import { currentUser } from "@/lib/server/backend";
import { Shell } from "@/components/shell";
import { ThemeProvider } from "@/components/theme-provider";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Fitwise", template: "%s · Fitwise" },
  description: "Score your CV against job postings, with every tool call checked and logged.",
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  // The nonce src/proxy.ts put in the Content-Security-Policy; the theme script needs it to run.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  // Who is signed in (null when there is no login, or nobody yet): shown in the sidebar.
  const user = await currentUser().catch(() => null);
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${GeistSans.variable} ${GeistMono.variable}`}>
        <ThemeProvider attribute="class" defaultTheme="system" enableSystem nonce={nonce}>
          <Shell user={user}>{children}</Shell>
        </ThemeProvider>
      </body>
    </html>
  );
}
