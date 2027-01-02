import { NextRequest } from "next/server";
import { ImageResponse } from "next/og";

import {
  challengeWords,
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
import { isSingleCardShareable } from "@/lib/guess/callHighlights";
import { readCardNumber } from "@/lib/guess/oneQuestion";
import type { GamePack, PackCard } from "@/lib/guess/types";
import { unfurlImageOptions } from "@/lib/unfurlImageCache";

export const runtime = "edge";

/**
 * The one card this address asks for. Null unless the day, the number and the card all hold up: a
 * picture of some other card would promise a friend something the link doesn't open.
 */
function askedCard(pack: GamePack, params: URLSearchParams): PackCard | null {
  if (params.get("q") !== "1" || params.get("day") !== pack.id) return null;
  const number = readCardNumber(params.get("card"));
  const card = number === null ? undefined : pack.cards[number - 1];
  return card && isSingleCardShareable(card) ? card : null;
}

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const day = searchParams.get("day");
  const rawName = searchParams.get("n");
  const rawScore = searchParams.get("s");

  const opener = searchParams.get("opener") ?? "";
  const openerCard = OPENER_NAME.test(opener) ? await fetchOpenerForMetadata(opener) : null;
  if (openerCard) {
    return new ImageResponse(
      renderQuestionShareCard(challengeWords(openerCard)),
      unfurlImageOptions({ width: GUESS_IMAGE_WIDTH, height: GUESS_IMAGE_HEIGHT }, "moving"),
    );
  }
  const pack = await fetchPackForMetadata(day);
  const asked = pack ? askedCard(pack, searchParams) : null;
  if (asked) {
    return new ImageResponse(
      renderQuestionShareCard(challengeWords(asked)),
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
