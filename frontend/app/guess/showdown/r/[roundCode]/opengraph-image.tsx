import { ImageResponse } from "next/og";

import {
  GUESS_IMAGE_HEIGHT,
  GUESS_IMAGE_WIDTH,
  renderGuessShareCard,
} from "@/lib/guess/shareCardImage";
import { unfurlImageOptions } from "@/lib/unfurlImageCache";

export const runtime = "edge";
export const alt = "Oddly Fun Showdown: Ten cards on Bain Luck. No betting.";
export const size = { width: GUESS_IMAGE_WIDTH, height: GUESS_IMAGE_HEIGHT };
export const contentType = "image/png";

export default function Image() {
  return new ImageResponse(
    renderGuessShareCard({
      halfSentences: null,
      challengeName: null,
      challengeScore: null,
    }),
    unfurlImageOptions(size, "settled"),
  );
}
