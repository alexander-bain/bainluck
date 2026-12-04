import { NextRequest } from "next/server";
import { ImageResponse } from "next/og";

import {
  GUESS_IMAGE_HEIGHT,
  GUESS_IMAGE_WIDTH,
  renderGuessShareCard,
} from "@/lib/guess/shareCardImage";
import {
  fetchPackForMetadata,
  maxPackScore,
  parseChallengeParams,
  pickPreviewSubjects,
} from "@/lib/guess/sharePreview";

export const runtime = "edge";

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const day = searchParams.get("day");
  const rawName = searchParams.get("n");
  const rawScore = searchParams.get("s");

  const pack = await fetchPackForMetadata(day);
  const picked = pack ? pickPreviewSubjects(pack.cards) : null;
  const challenge = pack
    ? parseChallengeParams(rawName, rawScore, maxPackScore(pack))
    : { name: null, score: null };

  return new ImageResponse(
    renderGuessShareCard({
      halfSentences: picked?.halfSentences ?? null,
      challengeName: challenge.name,
      challengeScore: challenge.score,
    }),
    {
      width: GUESS_IMAGE_WIDTH,
      height: GUESS_IMAGE_HEIGHT,
      headers: {
        "Cache-Control": "public, s-maxage=600, stale-while-revalidate=3600",
      },
    },
  );
}
