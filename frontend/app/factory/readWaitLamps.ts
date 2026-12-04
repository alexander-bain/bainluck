import { builderLanes, type NamedBuilder } from "./types";
import { addLanePosts, lampsFromPosts, type LanePost, type WaitLampReading } from "./waitLamps";

const ISSUE_VIEW = "https://github.com/alexander-bain/bainluck/issues/";
const EXPANDED_PAGE_SIZE = 150;
// The browser checks once a minute. A 45-second shared reading keeps a
// healthy source under two minutes without polling between visits.
const READ_INTERVAL_MS = 45_000;
const READ_TIMEOUT_MS = 4_500;

type Timeline = {
  totalCount: number;
  edges: ({ node?: {
    __typename?: string;
    databaseId?: number;
    body?: string;
    createdAt?: string;
    authorAssociation?: string;
    isHidden?: boolean;
    isMinimized?: boolean;
  } | null } | null)[];
  pageInfo: { hasPreviousPage: boolean; hasNextPage: boolean };
};
type IssueReading = {
  lastComment?: number;
  historyPage?: number;
  posts: Partial<Record<NamedBuilder, LanePost>>;
  reading?: WaitLampReading;
  attemptedAt: number;
  pending?: Promise<WaitLampReading | undefined>;
}

function comments(timeline: Timeline) {
  return timeline.edges.flatMap(edge => {
    const node = edge?.node;
    if (node?.__typename !== "IssueComment" || node.isHidden || node.isMinimized ||
        typeof node.databaseId !== "number" || !Number.isSafeInteger(node.databaseId)) return [];
    return [{
      id: node.databaseId, body: node.body, created_at: node.createdAt,
      author_association: node.authorAssociation,
    }];
  });
}

export function createWaitLampReader(fetcher: typeof fetch = fetch, now = Date.now) {
  const issues = new Map<number, IssueReading>();

  async function refresh(issue: number, state: IssueReading) {
    const signal = AbortSignal.timeout(READ_TIMEOUT_MS);
    async function page(number?: number) {
      const url = ISSUE_VIEW + issue + (number ? "?timeline_page=" + number : "");
      const response = await fetcher(url, {
        cache: "no-store", redirect: "error", signal, headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error("NOW could not be read");
      const payload = await response.json();
      const view = payload?.payload?.issueViewerRoute?.data?.repository?.issue;
      const front: Timeline | undefined = view?.timelineItems;
      const back: Timeline | undefined = view?.backTimelineItems;
      if (view?.number !== issue || !front || !Array.isArray(front.edges) ||
          !Number.isSafeInteger(front.totalCount) || !front.pageInfo ||
          (back && (!Array.isArray(back.edges) || !back.pageInfo))) {
        throw new Error("NOW did not return its issue timeline");
      }
      return { front, back };
    }

    // Use the public issue view's JSON, which has the same timeline a visitor
    // sees and does not use the anonymous GitHub REST API quota.
    const { front, back } = await page();
    const recent = comments(back?.edges.length ? back : front);
    const hasOlder = back?.edges.length ? back.pageInfo.hasPreviousPage : front.pageInfo.hasNextPage;
    const tailPage = hasOlder ? Math.max(1, Math.ceil((front.totalCount - front.edges.length) / EXPANDED_PAGE_SIZE)) : 0;
    const posts = { ...state.posts };
    addLanePosts(posts, recent);
    const anchor = state.lastComment ?? 0;
    let gap = anchor > 0 && hasOlder && !recent.some(comment => comment.id <= anchor);
    let history = state.historyPage ?? tailPage;

    // The compact view includes the newest comments. If they no longer
    // overlap the previous reading, read through the gap before replacing it.
    for (let number = gap ? tailPage : history; number > 0 &&
         (gap || !builderLanes.every(lane => posts[lane])); number--) {
      try {
        const expanded = await page(number);
        const older = comments(expanded.front);
        if (number === tailPage && expanded.front.pageInfo.hasNextPage) {
          throw new Error("NOW's last timeline page moved");
        }
        addLanePosts(posts, older);
        if (gap && older.some(comment => comment.id <= anchor)) gap = false;
        if (number === history) history--;
      } catch {
        break;
      }
    }
    if (gap) return state.reading;

    if (history === 0 && hasOlder) addLanePosts(posts, comments(front));
    state.historyPage = history;
    state.lastComment = Math.max(anchor, ...recent.map(comment => comment.id)) || undefined;
    state.posts = posts;
    state.reading = { at: new Date(now()).toISOString(), lamps: lampsFromPosts(posts) };
    return state.reading;
  }

  return async function read(issue: number | undefined) {
    if (!issue || !Number.isSafeInteger(issue) || issue < 1) return;
    const state: IssueReading = issues.get(issue) ?? { posts: {}, attemptedAt: -Infinity };
    issues.set(issue, state);
    if (state.pending) return state.pending;
    if (now() - state.attemptedAt < READ_INTERVAL_MS) return state.reading;
    state.attemptedAt = now();
    state.pending = refresh(issue, state).catch(() => state.reading).finally(() => {
      state.pending = undefined;
    });
    return state.pending;
  };
}

export const readWaitLamps = createWaitLampReader();
