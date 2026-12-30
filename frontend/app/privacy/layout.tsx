import type { Metadata } from "next";

import { selfCanonical } from "@/lib/routeMetadata";
import { defaultShareCard } from "@/lib/shareCard";

const PRIVACY_DESCRIPTION =
  "You can use Bain Luck without an account. See what we keep, who helps us and your choices.";
const privacyCanonical = selfCanonical("/privacy");

export const metadata: Metadata = {
  ...privacyCanonical,
  title: "Privacy",
  description: PRIVACY_DESCRIPTION,
  openGraph: {
    ...privacyCanonical.openGraph,
    title: "Privacy · Bain Luck",
    description: PRIVACY_DESCRIPTION,
    images: defaultShareCard(),
  },
  twitter: {
    card: "summary_large_image",
    title: "Privacy · Bain Luck",
    description: PRIVACY_DESCRIPTION,
    images: defaultShareCard().map((c) => c.url),
  },
};

export default function PrivacyLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
