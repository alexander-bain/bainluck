import type { Metadata } from "next";

import { selfCanonical } from "@/lib/routeMetadata";

// #16310: an admin grading tool, never indexed.
export const metadata: Metadata = {
  ...selfCanonical("/grade/arena"),
  title: "Grade: Taste Arena",
  robots: { index: false, follow: false },
};

export default function TasteArenaLayout({ children }: { children: React.ReactNode }) {
  return children;
}
