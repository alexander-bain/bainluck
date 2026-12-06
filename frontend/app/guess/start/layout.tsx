import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Oddly Fun",
  description: "Guess what the world thinks will happen. Nothing to bet, nothing to buy.",
  alternates: { canonical: "/guess/start" },
  // Unlisted: a prototype reached only by a link someone sends (#14919).
  robots: { index: false, follow: false },
};

export default function StartLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
