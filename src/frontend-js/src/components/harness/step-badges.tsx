import { Ban, Check, Hourglass, Minus, TriangleAlert } from "lucide-react";
import type { ComponentType } from "react";

import { Pill } from "@/components/ui/pill";
import type { Tone } from "@/lib/logs";
import type { Step, StepStatus } from "@/lib/schemas";

const LOOK: Record<StepStatus, { tone: Tone; Icon: ComponentType<{ className?: string; "aria-hidden"?: boolean }>; word: string }> = {
  passed: { tone: "ok", Icon: Check, word: "passed" },
  denied: { tone: "danger", Icon: Ban, word: "refused" },
  pending_approval: { tone: "warn", Icon: Hourglass, word: "waiting for approval" },
  not_reached: { tone: "muted", Icon: Minus, word: "not reached" },
  error: { tone: "danger", Icon: TriangleAlert, word: "failed" },
};

/**
 * The six harness steps of one tool call, in order, each with its outcome in words and an icon (the
 * colour is never the only signal). The backend decides every status (src/backend/harness/trace.py);
 * this only draws them. Shared by the Logs page and the chat.
 */
export function StepBadges({ steps }: { steps: Step[] }) {
  return (
    <div>
      <ol className="flex flex-wrap gap-1.5" aria-label="The six harness steps">
        {steps.map((step, index) => {
          const { tone, Icon, word } = LOOK[step.status];
          return (
            <li key={step.step}>
              <Pill tone={tone} icon={<Icon className="size-3.5" aria-hidden />}>
                <span>
                  {index + 1}. {step.label}
                </span>
                <span className="sr-only">: {word}</span>
              </Pill>
            </li>
          );
        })}
      </ol>
      <ul className="mt-2 space-y-0.5 text-xs text-muted-foreground">
        {steps
          .filter((step) => step.detail && step.status !== "not_reached")
          .map((step) => (
            <li key={step.step}>
              <span className="font-medium text-foreground/80">{step.label}:</span> {step.detail}
            </li>
          ))}
      </ul>
    </div>
  );
}
