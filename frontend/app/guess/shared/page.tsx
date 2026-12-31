import type { Metadata } from "next";

import { fetchFirstScreenExamples } from "@/lib/guess/examples";
import {
  buildGuessShareMetadata,
  fetchOpenerForMetadata,
  fetchPackForMetadata,
  openerNameFromLink,
} from "@/lib/guess/sharePreview";
import GuessPageClient from "../GuessPageClient";

interface GuessSharePageProps {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}

export async function generateMetadata({ searchParams }: GuessSharePageProps): Promise<Metadata> {
  const params = (await searchParams) ?? {};
  const opener = openerNameFromLink(params);
  const [pack, openerCard] = await Promise.all([
    fetchPackForMetadata(params.day),
    opener ? fetchOpenerForMetadata(opener) : null,
  ]);
  return buildGuessShareMetadata({
    pack,
    rawName: params.n,
    rawScore: params.s,
    rawDay: params.day,
    rawGroup: params.group,
    rawUtmSource: params.utm_source,
    rawUtmMedium: params.utm_medium,
    rawUtmCampaign: params.utm_campaign,
    rawContentType: params.content_type,
    rawItemId: params.item_id,
    rawC: params.c,
    rawUtmContent: params.utm_content,
    rawAsk: params.ask,
    rawCard: params.card,
    rawOpener: params.opener,
    rawFive: params.five,
    openerCard,
  });
}

export default async function GuessSharePage() {
  const examples = await fetchFirstScreenExamples();
  return <GuessPageClient initialExamples={examples} />;
}
