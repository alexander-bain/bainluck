import type { Metadata } from "next";

import { selfCanonical } from "@/lib/routeMetadata";

export const metadata: Metadata = {
  ...selfCanonical("/grade/label/results"),
  title: "Helper Labeling Results",
  robots: { index: false, follow: false },
};

export default function OwnerLabelResultsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
