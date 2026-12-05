import { ImageResponse } from "next/og";

import {
  GUESS_IMAGE_HEIGHT,
  GUESS_IMAGE_WIDTH,
  renderGuessShareCard,
} from "@/lib/guess/shareCardImage";
import { fetchPackForMetadata, pickPreviewSubjects } from "@/lib/guess/sharePreview";
import { unfurlImageOptions } from "@/lib/unfurlImageCache";

export const runtime = "edge";
export const alt = "Guess the Chance — 15 cards on Bain Luck. No betting.";
export const size = { width: GUESS_IMAGE_WIDTH, height: GUESS_IMAGE_HEIGHT };
export const contentType = "image/png";

export default async function Image() {
  const pack = await fetchPackForMetadata();
  const picked = pack ? pickPreviewSubjects(pack.cards) : null;

  return new ImageResponse(
    renderGuessShareCard({
      halfSentences: picked?.halfSentences ?? null,
      challengeName: null,
      challengeScore: null,
    }),
    unfurlImageOptions(size, "moving"),
  );
}
