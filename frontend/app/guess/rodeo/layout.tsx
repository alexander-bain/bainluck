import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Oddly Fun Rodeo",
  description: "Sliders, one after another. Stay within 20 of what the world thinks and keep the run going.",
  alternates: { canonical: "/guess/rodeo" },
  // Unlisted: a prototype reached only by a link someone sends (#14919).
  robots: { index: false, follow: false },
};

export default function RodeoLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
