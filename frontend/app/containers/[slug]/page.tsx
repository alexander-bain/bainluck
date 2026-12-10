import { Suspense } from "react";
import { notFound, permanentRedirect } from "next/navigation";
import { containerPath, MACHINERY_SLUG_PREFIX } from "@/lib/collections";
import CollectionPageClient from "./CollectionPageClient";
import { loadServerCollection } from "./serverCollection";

type ContainerPageProps = { params: { slug: string } };

async function ContainerPageContent({ slug }: { slug: string }) {
  const initialHub = slug ? await loadServerCollection(slug) : null;
  return <CollectionPageClient slug={slug} initialHub={initialHub} />;
}

export default function ContainerPage({ params }: ContainerPageProps) {
  const slug = typeof params?.slug === "string" ? params.slug : "";
  const canonical = containerPath(slug);
  if (slug.startsWith(MACHINERY_SLUG_PREFIX)) {
    if (canonical) {
      permanentRedirect(canonical);
    }
    notFound();
  }
  return (
    <Suspense
      fallback={
        <div className="mx-auto w-full max-w-4xl py-8" aria-busy="true" />
      }
    >
      <ContainerPageContent slug={slug} />
    </Suspense>
  );
}
