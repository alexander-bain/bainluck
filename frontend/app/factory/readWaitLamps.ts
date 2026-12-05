import { builderLanes, type NamedBuilder } from "./types";
import { addLanePosts, lampsFromPosts, type LanePost, type WaitLampReading } from "./waitLamps";

const ISSUE_VIEW = "https://github.com/alexander-bain/bainluck/issues/";
const ISSUE_API = "https://api.github.com/repos/alexander-bain/bainluck/issues/";
const EXPANDED_PAGE_SIZE = 150;
const REST_PAGE_SIZE = 100;
// The Factory also reads master and workflow activity from this public quota.
const REST_QUOTA_RESERVE = 6;
// The browser checks once a minute. A 45-second shared reading keeps a
// healthy source under two minutes without polling between visits.
// The issue view checks visibility and supplies the text when the public REST quota runs low.
const READ_INTERVAL_MS = 45_000;
const READ_TIMEOUT_MS = 4_500;
const REST_TIMEOUT_MS = 2_500;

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
  restReadAt?: number;
  nextIssue?: number;
  posts: Partial<Record<NamedBuilder, LanePost>>;
  reading?: WaitLampReading;
  attemptedAt: number;
  pending?: Promise<WaitLampReading | undefined>;
}

type ThreadComment = {
  id: number;
  body?: string;
  created_at?: string;
  author_association?: string;
};

function comments(timeline: Timeline, documented: ReadonlyMap<number, ThreadComment>) {
  const ids: number[] = [];
  const withheld: number[] = [];
  const visible: ThreadComment[] = [];
  for (const edge of timeline.edges) {
    const node = edge?.node;
    if (node?.__typename !== "IssueComment" || typeof node.databaseId !== "number" ||
        !Number.isSafeInteger(node.databaseId)) continue;
    const id = node.databaseId;
    ids.push(id);
    if (node.isHidden || node.isMinimized) {
      withheld.push(id);
      continue;
    }
    if (node.isHidden !== false || node.isMinimized !== false) {
      throw new Error("NOW did not confirm comment visibility");
    }
    // The view confirms visibility and can include a newer edit than REST.
    const restBody = documented.get(id)?.body;
    const body = typeof node.body === "string" && node.body !== restBody ? node.body : restBody;
    visible.push({
      id, body, created_at: node.createdAt,
      author_association: node.authorAssociation,
    });
  }
  return { ids, withheld, visible };
}

function rolloverIssue(recent: ThreadComment[], issue: number) {
  const move = /^\*{0,2}THIS THREAD IS FULL\b[^\r\n]{0,200}\bLanes post on #([1-9]\d*) from now on\. Every rule that names #([1-9]\d*) now means #\1\b/i;
  for (const comment of [...recent].reverse()) {
    if (comment.author_association !== "OWNER" || !comment.body) continue;
    const match = move.exec(comment.body);
    const target = Number(match?.[1]);
    if (Number(match?.[2]) === issue && Number.isSafeInteger(target) && target > issue) return target;
  }
}

function linkedPage(headers: Headers, relation: "next" | "last") {
  const links = headers.get("Link") ?? "";
  for (const [, address, rel] of links.matchAll(/<([^>]+)>;\s*rel="([^"]+)"/g)) {
    if (rel !== relation) continue;
    const page = Number(new URL(address).searchParams.get("page"));
    if (!Number.isSafeInteger(page) || page < 1) throw new Error("NOW returned an invalid page link");
    return page;
  }
}

export function createWaitLampReader(fetcher: typeof fetch = fetch, now = Date.now) {
  const issues = new Map<number, IssueReading>();
  let restPausedUntil = -Infinity;

  function issueState(issue: number) {
    const state: IssueReading = issues.get(issue) ?? { posts: {}, attemptedAt: -Infinity };
    issues.set(issue, state);
    return state;
  }

  async function followRollover(state: IssueReading, posts: IssueReading["posts"], nextIssue: number) {
    const next = issueState(nextIssue);
    next.posts = { ...posts, ...next.posts };
    if (next.reading) next.reading = { ...next.reading, lamps: lampsFromPosts(next.posts) };
    state.nextIssue = nextIssue;
    return (await read(nextIssue)) ?? state.reading;
  }

  function keepReading(state: IssueReading, posts: IssueReading["posts"], lastComment: number) {
    state.lastComment = lastComment || undefined;
    state.posts = posts;
    state.reading = { at: new Date(now()).toISOString(), lamps: lampsFromPosts(posts) };
    return state.reading;
  }

  async function readDocumentedComments(issue: number, state: IssueReading) {
    const started = now();
    if (started < restPausedUntil) return;
    const signal = AbortSignal.timeout(REST_TIMEOUT_MS);
    const documented = new Map<number, ThreadComment>();
    const since = state.restReadAt === undefined ? undefined : new Date(state.restReadAt - 1000).toISOString();

    async function page(number: number) {
      if (now() < restPausedUntil) throw new Error("NOW's public API quota is low");
      const query = new URLSearchParams({ per_page: String(REST_PAGE_SIZE), page: String(number) });
      if (since) query.set("since", since);
      const response = await fetcher(`${ISSUE_API}${issue}/comments?${query}`, {
        cache: "no-store", redirect: "error", signal, headers: { Accept: "application/vnd.github+json" },
      });
      const remaining = response.headers.get("x-ratelimit-remaining");
      if (remaining !== null && Number(remaining) <= REST_QUOTA_RESERVE) {
        const reset = Number(response.headers.get("x-ratelimit-reset")) * 1000;
        restPausedUntil = Math.max(now() + 60_000, Number.isFinite(reset) ? reset : 0);
      }
      if (!response.ok) {
        if (response.status === 403 || response.status === 429) {
          const retry = Number(response.headers.get("retry-after")) * 1000;
          restPausedUntil = Math.max(restPausedUntil, now() + (retry > 0 ? retry : 60_000));
        }
        throw new Error("NOW's issue comments could not be read");
      }
      const rows: ThreadComment[] = await response.json();
      if (!Array.isArray(rows) || rows.some(row => !Number.isSafeInteger(row?.id))) {
        throw new Error("NOW did not return issue comments");
      }
      return { rows, headers: response.headers };
    }

    function take(rows: ThreadComment[]) {
      for (const row of rows) documented.set(row.id, row);
    }

    const first = await page(1);
    if (since) {
      take(first.rows);
      for (let number = linkedPage(first.headers, "next"); number !== undefined;) {
        const next = await page(number);
        take(next.rows);
        const following = linkedPage(next.headers, "next");
        if (following !== undefined && following <= number) throw new Error("NOW's issue pages did not advance");
        number = following;
      }
    } else {
      const last = linkedPage(first.headers, "last");
      if (!last && linkedPage(first.headers, "next")) throw new Error("NOW's last issue page was missing");
      take((last && last > 1 ? await page(last) : first).rows);
    }
    return { documented, started };
  }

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

    const [{ front, back }, rest] = await Promise.all([
      page(), readDocumentedComments(issue, state).catch(() => undefined),
    ]);
    const documented = rest?.documented ?? new Map<number, ThreadComment>();
    const newest = back?.edges.length ? back : undefined;
    const first = comments(front, documented);
    const recent = newest ? comments(newest, documented) : first;
    const hasOlder = newest ? newest.pageInfo.hasPreviousPage : front.pageInfo.hasNextPage;
    const tailPage = hasOlder ? Math.max(1, Math.ceil((front.totalCount - front.edges.length) / EXPANDED_PAGE_SIZE)) : 0;
    const posts = { ...state.posts };
    const withheld = new Set(first.withheld);

    function applyTimeline(reading: ReturnType<typeof comments>) {
      for (const id of reading.withheld) withheld.add(id);
      let removed = false;
      for (const lane of builderLanes) {
        const previous = posts[lane];
        if (previous && withheld.has(previous.id)) {
          delete posts[lane];
          removed = true;
        }
      }
      addLanePosts(posts, reading.visible.filter(comment => !withheld.has(comment.id)));
      return removed;
    }

    const removed = applyTimeline(recent);
    const nextIssue = rolloverIssue(recent.visible.filter(comment => !withheld.has(comment.id)), issue);
    if (nextIssue) return followRollover(state, posts, nextIssue);
    const anchor = state.lastComment ?? 0;
    let gap = anchor > 0 && hasOlder && !recent.ids.some(id => id <= anchor);
    let history = removed ? tailPage : state.historyPage ?? tailPage;

    // The compact view includes the newest comments. If they no longer
    // overlap the previous reading, read through the gap before replacing it.
    for (let number = gap ? tailPage : history; number > 0 &&
         (gap || !builderLanes.every(lane => posts[lane])); number--) {
      try {
        const expanded = await page(number);
        const older = comments(expanded.front, documented);
        if (number === tailPage && expanded.front.pageInfo.hasNextPage) {
          throw new Error("NOW's last timeline page moved");
        }
        applyTimeline(older);
        if (gap && older.ids.some(id => id <= anchor)) gap = false;
        if (number === history) history--;
      } catch {
        break;
      }
    }
    if (gap) return state.reading;

    if (history === 0 && hasOlder) applyTimeline(first);
    state.historyPage = history;
    if (rest) state.restReadAt = rest.started;
    // An absent comment can be off this page. Only a visibility flag clears
    // a saved post without a newer lane line to replace it.
    return keepReading(state, posts, Math.max(anchor, ...recent.ids));
  }

  async function read(issue: number | undefined): Promise<WaitLampReading | undefined> {
    if (!issue || !Number.isSafeInteger(issue) || issue < 1) return;
    const state = issueState(issue);
    if (state.nextIssue) return (await read(state.nextIssue)) ?? state.reading;
    if (state.pending) return state.pending;
    if (now() - state.attemptedAt < READ_INTERVAL_MS) return state.reading;
    state.attemptedAt = now();
    state.pending = refresh(issue, state).catch(() => state.reading).finally(() => {
      state.pending = undefined;
    });
    return state.pending;
  }
  return read;
}

export const readWaitLamps = createWaitLampReader();
