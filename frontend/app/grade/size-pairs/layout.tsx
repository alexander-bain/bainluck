import type { Metadata } from "next";

import { selfCanonical } from "@/lib/routeMetadata";

// #11937: an admin grading tool, never indexed.
export const metadata: Metadata = {
  ...selfCanonical("/grade/size-pairs"),
  title: "Grade: which is bigger?",
  robots: { index: false, follow: false },
};

export default function SizePairsLayout({ children }: { children: React.ReactNode }) {
  return children;
}
