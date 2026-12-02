import type { Metadata } from "next";

import { selfCanonical } from "@/lib/routeMetadata";

export const metadata: Metadata = {
  ...selfCanonical("/grade/label"),
  title: "Label",
  robots: { index: false, follow: false },
};

export default function UnifiedLabelLayout({ children }: { children: React.ReactNode }) {
  return children;
}
