"use client";

import { CheckCircle2, AlertTriangle, XCircle, Loader2, Lock } from "lucide-react";

interface PageHeaderProps {
  question: string;
  /** `unauthorized` (#6024) is NOT a health verdict — see STATUS_CONFIG. */
  status: "good" | "warning" | "critical" | "loading" | "unauthorized";
  summary: string;
  ideal: string;
  subtitle?: string;
  /** `h2` inside a tab, where the section's own name is the page's `h1`. */
  as?: "h1" | "h2";
}

const STATUS_CONFIG = {
  good: {
    icon: CheckCircle2,
    color: "text-accent-live",
    bg: "bg-accent-live/10",
    label: "Healthy",
  },
  warning: {
    icon: AlertTriangle,
    color: "text-accent-warning",
    bg: "bg-accent-warning/10",
    label: "Needs attention",
  },
  critical: {
    icon: XCircle,
    color: "text-accent-danger",
    bg: "bg-accent-danger/10",
    label: "Critical",
  },
  loading: {
    icon: Loader2,
    color: "text-text-muted",
    bg: "bg-surface-elevated",
    label: "Loading",
  },
  // #6024. The page could not ask the question, so it has no verdict to give.
  // Neutral on purpose: red would still read as "the system is in trouble",
  // which is the exact claim a 403 does not support.
  unauthorized: {
    icon: Lock,
    color: "text-text-muted",
    bg: "bg-surface-elevated",
    label: "Not authorized",
  },
};

export default function PageHeader({
  question,
  status,
  summary,
  ideal,
  subtitle,
  as: Heading = "h1",
}: PageHeaderProps) {
  const cfg = STATUS_CONFIG[status];
  const Icon = cfg.icon;

  return (
    <div className="mb-6">
      <Heading className="text-lg font-bold text-text-primary">{question}</Heading>
      {subtitle && (
        <p className="text-xs text-text-secondary-strong mt-0.5">{subtitle}</p>
      )}
      <div className="flex items-center gap-2 mt-2">
        <span className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap px-2.5 py-1 rounded-full text-xs font-medium ${cfg.bg} ${cfg.color}`}>
          <Icon className={`w-3.5 h-3.5 ${status === "loading" ? "animate-spin" : ""}`} />
          {cfg.label}
        </span>
        <span className="min-w-0 text-sm text-text-secondary">{summary}</span>
      </div>
      <p className="text-xs text-text-secondary-strong mt-1.5">
        Target: {ideal}
      </p>
    </div>
  );
}
