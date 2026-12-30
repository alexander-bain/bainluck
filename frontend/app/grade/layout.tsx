import type { Metadata } from "next";
import { selfCanonical } from "@/lib/routeMetadata";
import { HIDE_CODE_SCRIPT } from "@/lib/roundLink";
import { defaultShareCard } from "@/lib/shareCard";

const TITLE = "Play a round";
const SHARE_TITLE = "Play a round on Bain Luck";
const DESCRIPTION = "Six quick pairs. Tap your guess on each card, then pick the fun one.";

// Reached only by a link somebody sends (#16556), so it says what it is in the text
// message it arrives in, names itself (never the home page, #4193) and is never indexed.
export const metadata: Metadata = {
  ...selfCanonical("/grade"),
  title: TITLE,
  description: DESCRIPTION,
  robots: { index: false, follow: false },
  // No "open in the app" bar over the first card: the app does not have this page.
  other: { "apple-itunes-app": "" },
  openGraph: {
    url: "/grade",
    images: defaultShareCard(),
    title: SHARE_TITLE,
    description: DESCRIPTION,
  },
  twitter: { card: "summary_large_image", title: SHARE_TITLE, description: DESCRIPTION },
};

export default function GradeLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      {/* First, so no other script on the page can read a link's code from the address. */}
      <script dangerouslySetInnerHTML={{ __html: HIDE_CODE_SCRIPT }} />
      {children}
    </>
  );
}
