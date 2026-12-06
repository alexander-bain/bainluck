import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Oddly Fun Showdown",
  description: "Ten sliders, one phone, no clock. The lowest average miss wins.",
  alternates: { canonical: "/guess/showdown" },
  // Unlisted: a prototype reached only by a link someone sends (#14919).
  robots: { index: false, follow: false },
};

export default function ShowdownLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
