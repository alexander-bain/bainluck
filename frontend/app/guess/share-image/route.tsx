import { NextRequest } from "next/server";
import { ImageResponse } from "next/og";

import {
  GUESS_IMAGE_HEIGHT,
  GUESS_IMAGE_WIDTH,
  renderGuessShareCard,
  renderQuestionShareCard,
} from "@/lib/guess/shareCardImage";
import { OPENER_NAME } from "@/lib/guess/adOpener";
import {
  fetchOpenerForMetadata,
  fetchPackForMetadata,
  maxPackScore,
  parseChallengeParams,
  pickPreviewSubjects,
} from "@/lib/guess/sharePreview";
import { readCardNumber } from "@/lib/guess/oneQuestion";
import { unfurlImageOptions } from "@/lib/unfurlImageCache";

export const runtime = "edge";

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const day = searchParams.get("day");
  const rawName = searchParams.get("n");
  const rawScore = searchParams.get("s");

  const opener = searchParams.get("opener") ?? "";
  const openerCard = OPENER_NAME.test(opener) ? await fetchOpenerForMetadata(opener) : null;
  if (openerCard) {
    return new ImageResponse(
      renderQuestionShareCard(openerCard),
      unfurlImageOptions({ width: GUESS_IMAGE_WIDTH, height: GUESS_IMAGE_HEIGHT }, "moving"),
    );
  }
  const pack = await fetchPackForMetadata(day);
  if (pack && searchParams.get("q") === "1") {
    return new ImageResponse(
      renderQuestionShareCard(pack.cards[(readCardNumber(searchParams.get("card")) ?? 1) - 1] ?? pack.cards[0]),
      unfurlImageOptions({ width: GUESS_IMAGE_WIDTH, height: GUESS_IMAGE_HEIGHT }, "moving"),
    );
  }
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
    unfurlImageOptions({ width: GUESS_IMAGE_WIDTH, height: GUESS_IMAGE_HEIGHT }, "moving"),
  );
}
