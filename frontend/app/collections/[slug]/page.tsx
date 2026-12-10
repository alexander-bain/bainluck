import { notFound, permanentRedirect } from "next/navigation";
import { containerPath } from "@/lib/collections";

type CollectionPageProps = { params: { slug: string } };

export default function CollectionPage({ params }: CollectionPageProps) {
  const slug = typeof params?.slug === "string" ? params.slug : "";
  const target = containerPath(slug);
  if (target) {
    permanentRedirect(target);
  }
  notFound();
}
