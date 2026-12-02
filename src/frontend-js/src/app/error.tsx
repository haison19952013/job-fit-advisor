"use client";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";

/** The last net: a page that threw something we did not expect. The message is fixed, never the error's. */
export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <section className="mx-auto max-w-2xl space-y-4">
      <Notice tone="error" title="Something went wrong">
        This page could not be shown. Your data is not affected.
      </Notice>
      <Button variant="outline" onClick={reset}>Try again</Button>
    </section>
  );
}
