import type { Metadata } from "next";

import { fetchFirstScreenExamples } from "@/lib/guess/examples";
import { buildGuessShareMetadata, fetchPackForMetadata } from "@/lib/guess/sharePreview";
import GuessPageClient from "../GuessPageClient";

interface GuessSharePageProps {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}

export async function generateMetadata({ searchParams }: GuessSharePageProps): Promise<Metadata> {
  const params = (await searchParams) ?? {};
  const pack = await fetchPackForMetadata(params.day);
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
  });
}

export default async function GuessSharePage() {
  const examples = await fetchFirstScreenExamples();
  return <GuessPageClient initialExamples={examples} />;
}
