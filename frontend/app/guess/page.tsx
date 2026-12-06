import type { Metadata } from "next";

import { buildGuessShareMetadata, fetchPackForMetadata } from "@/lib/guess/sharePreview";
import GuessPageClient from "./GuessPageClient";

export interface GuessPageProps {
  searchParams?: Promise<{
    n?: string | string[];
    s?: string | string[];
    day?: string | string[];
    group?: string | string[];
    utm_source?: string | string[];
    utm_medium?: string | string[];
    utm_campaign?: string | string[];
    content_type?: string | string[];
    item_id?: string | string[];
  }>;
}

export async function generateMetadata({ searchParams }: GuessPageProps): Promise<Metadata> {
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
  });
}

export default function GuessPage() {
  return <GuessPageClient />;
}
