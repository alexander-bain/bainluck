import type { Metadata } from "next";

import { selfCanonical } from "@/lib/routeMetadata";

export const metadata: Metadata = {
  ...selfCanonical("/grade/label/cu-facts"),
  title: "Market Understanding Fact Labeling",
  robots: { index: false, follow: false },
};

export default function CuFactsLabelLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
