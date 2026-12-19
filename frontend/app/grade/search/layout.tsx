import type { Metadata } from "next";

import { selfCanonical } from "@/lib/routeMetadata";

export const metadata: Metadata = {
  ...selfCanonical("/grade/search"),
  title: "Search Eval (200)",
  robots: { index: false, follow: false },
};

export default function GradeSearchLayout({ children }: { children: React.ReactNode }) {
  return children;
}
