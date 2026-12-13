import { createHash } from "node:crypto";
import { unstable_cache } from "next/cache";
import { frontendCommitSha } from "@/lib/buildInfo";
import { createFactoryReader, FACTORY_CACHE_SECONDS, type FactoryRead } from "./data";
import { readGitHubActivity, type GitHubActivity } from "./githubActivity";
import type { WaitLampReading } from "./waitLamps";

const readFactory = createFactoryReader(undefined, load =>
  unstable_cache(load, ["factory-live-v4"], { revalidate: FACTORY_CACHE_SECONDS }),
);
// Cache master and collector activity together so visits share the public reads.
const readActivity = unstable_cache(() => readGitHubActivity(), ["factory-github-activity-v3"], { revalidate: 300 });

export type FactoryDisplayReading = FactoryRead & {
  activity?: GitHubActivity;
  waitReading?: WaitLampReading;
  snapshotDigest: string | null;
  renderedAt: string;
  buildCommit: string | null;
};

export async function loadFactoryReading(): Promise<FactoryDisplayReading> {
  const [reading, activity] = await Promise.all([
    readFactory(),
    readActivity().catch(() => undefined),
  ]);
  return {
    ...reading,
    activity,
    snapshotDigest: reading.data
      ? createHash("sha256").update(JSON.stringify(reading.data)).digest("hex")
      : null,
    renderedAt: new Date().toISOString(),
    buildCommit: frontendCommitSha(),
  };
}
