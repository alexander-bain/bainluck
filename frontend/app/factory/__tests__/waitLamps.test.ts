import { createWaitLampReader } from "../readWaitLamps";
import type { NamedBuilder } from "../types";
import { addLanePosts, lampsFromPosts, type LanePost } from "../waitLamps";
import fixture from "./fixtures/dec4-now-wait-lamps.json";

const nowIssue = 14274;
const [ownerPost, windowPost] = fixture;

function lampsFor(comments: unknown[]) {
  const posts: Partial<Record<NamedBuilder, LanePost>> = {};
  addLanePosts(posts, comments);
  return lampsFromPosts(posts);
}

function post(body: string, offset = 0) {
  return {
    id: windowPost.id + offset + 1,
    created_at: new Date(Date.parse(windowPost.created_at) + (offset + 1) * 1000).toISOString(),
    author_association: "OWNER",
    body,
  };
}

type FixtureComment = typeof ownerPost;

function usingPublicIssueView(fetcher: typeof fetch, now: () => number) {
  return createWaitLampReader((url, options) => String(url).startsWith("https://api.github.com/")
    ? Promise.resolve(new Response(null, { status: 429, headers: { "Retry-After": "3600" } }))
    : fetcher(url, options), now);
}

function issueView(recent: FixtureComment[], options: {
  front?: FixtureComment[]; total?: number; older?: boolean; issue?: number;
} = {}) {
  const front = options.front ?? recent;
  const timeline = (comments: FixtureComment[], previous: boolean, next: boolean) => ({
    totalCount: options.total ?? comments.length,
    pageInfo: { hasPreviousPage: previous, hasNextPage: next },
    edges: comments.map(comment => ({
      node: {
        __typename: "IssueComment", databaseId: comment.id, body: comment.body,
        createdAt: comment.created_at, authorAssociation: comment.author_association,
      },
    })),
  });
  return Response.json({
    payload: { issueViewerRoute: { data: { repository: { issue: {
      number: options.issue ?? nowIssue,
      timelineItems: timeline(front, false, Boolean(options.older)),
      backTimelineItems: timeline(recent, Boolean(options.older), false),
    } } } } },
  });
}

test("replays Builder B’s 10:34 owner wait and 10:55 coordinator wait", () => {
  expect(lampsFor([ownerPost]).B).toEqual({
    on: "owner", at: ownerPost.created_at, reason: "#14516's dated-trade retention patch stopped in automatic review.",
  });
  const later = lampsFor([windowPost, ownerPost]).B;
  expect(later).toMatchObject({ on: "coordinator", at: windowPost.created_at });
  expect(later?.reason).toMatch(/^#14617 is still at /);
  expect(later?.reason.length).toBeLessThanOrEqual(90);
  expect(later?.reason).not.toContain("There is no open window");
});

test("keeps two lamps until the builder who posted next turns theirs off", () => {
  const atlasWait = post("Atlas · stuck: The merge window is closed.");
  expect(Object.keys(lampsFor([ownerPost, atlasWait])).sort()).toEqual(["B", "D"]);
  const ordinary = post("Builder B · The review is ready.", 1);
  expect(lampsFor([ordinary, ownerPost, atlasWait])).toEqual({
    D: { on: "coordinator", at: atlasWait.created_at, reason: "The merge window is closed." },
  });
});

test("ignores quoted and untrusted bylines", () => {
  const quote = post("Speed · I read this in the thread.\n> Builder B · stuck: The owner must approve.");
  const copied = post("> Builder B · stuck: The owner must approve.");
  const untrusted = { ...ownerPost, author_association: "NONE" };
  expect(lampsFor([quote, copied, untrusted])).toEqual({});
});

test("keeps personal detail out while showing an owner wait", () => {
  const privatePost = post("Builder B · stuck: The owner should confirm the release after dinner.");
  expect(lampsFor([privatePost]).B).toMatchObject({
    on: "owner", reason: "This change needs the owner’s go-ahead.",
  });
  expect(lampsFor([post("Atlas · stuck: A private nickname came up in the merge conversation.")]).D?.reason)
    .toBe("The builder reported a wait.");
});

test("reads a new stuck line and its ordinary successor on the next minute reads", async () => {
  let clock = Date.parse(windowPost.created_at);
  const ordinary = post("Builder B · The window is open.", 89);
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([]))
    .mockResolvedValueOnce(issueView([windowPost]))
    .mockResolvedValueOnce(issueView([windowPost, ordinary]));
  const read = usingPublicIssueView(fetcher, () => clock);

  expect((await read(nowIssue))?.lamps).toEqual({});
  clock += 60_000;
  const [second, shared] = await Promise.all([read(nowIssue), read(nowIssue)]);
  expect(second?.lamps.B?.on).toBe("coordinator");
  expect(shared).toEqual(second);
  clock += 60_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(fetcher).toHaveBeenCalledTimes(3);
});

test("reads the public issue view and retains a good lamp through a GitHub failure", async () => {
  let clock = Date.parse(windowPost.created_at);
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([windowPost], { front: [ownerPost], total: 17, older: true }))
    .mockResolvedValueOnce(issueView([ownerPost, windowPost]))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  const read = usingPublicIssueView(fetcher, () => clock);

  const reading = await read(nowIssue);
  expect(reading?.lamps.B?.on).toBe("coordinator");
  expect(fetcher.mock.calls[0][0]).toBe("https://github.com/alexander-bain/bainluck/issues/14274");
  expect(fetcher.mock.calls[0][1]?.headers).toEqual({ Accept: "application/json" });
  expect(fetcher.mock.calls[1][0]).toContain("timeline_page=1");
  clock += 60_000;
  expect(await read(nowIssue)).toEqual(reading);
});

test("fills a gap in the newest comments before keeping a lamp on", async () => {
  let clock = Date.parse(windowPost.created_at);
  const ordinary = post("Builder B · The review is ready.");
  const newest = post("Fable · The review is open.", 1);
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([ownerPost]))
    .mockResolvedValueOnce(issueView([newest], { front: [ownerPost], total: 17, older: true }))
    .mockResolvedValueOnce(issueView([ownerPost, ordinary, newest]));
  const read = usingPublicIssueView(fetcher, () => clock);

  expect((await read(nowIssue))?.lamps.B?.on).toBe("owner");
  clock += 60_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(fetcher.mock.calls[2][0]).toContain("timeline_page=1");
});

test("follows the owner's NOW rollover and keeps a wait until the builder posts again", async () => {
  const rollover = post("**THIS THREAD IS FULL (2,500 comments). Nobody can comment here any more. Lanes post on #14725 from now on. Every rule that names #14274 now means #14725.**", 120);
  let clock = Date.parse(rollover.created_at);
  const ordinary = post("Builder B · The review is ready.", 130);
  const nextIssue = 14725;
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([ownerPost, rollover]))
    .mockResolvedValueOnce(issueView([], { issue: nextIssue }))
    .mockResolvedValueOnce(issueView([ordinary], { issue: nextIssue }));
  const read = usingPublicIssueView(fetcher, () => clock);

  expect((await read(nowIssue))?.lamps.B?.on).toBe("owner");
  clock += 60_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(fetcher.mock.calls.map(([url]) => new URL(String(url)).pathname.split("/").at(-1)))
    .toEqual(["14274", "14725", "14725"]);
});

test("a copied rollover cannot redirect the lamp reader", async () => {
  const fakeMove = {
    ...post("**THIS THREAD IS FULL. Lanes post on #14725 from now on. Every rule that names #14274 now means #14725.**"),
    author_association: "COLLABORATOR",
  };
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([ownerPost, fakeMove]));
  const read = usingPublicIssueView(fetcher, () => Date.parse(fakeMove.created_at));
  expect((await read(nowIssue))?.lamps.B?.on).toBe("owner");
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test("reads the documented issue comments and later edits without reading the issue page", async () => {
  let clock = Date.parse(windowPost.created_at);
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json([ownerPost, { ...windowPost, minimized: true }]))
    .mockResolvedValueOnce(Response.json([{ ...ownerPost, body: "Builder B · The review is ready." }]));
  const read = createWaitLampReader(fetcher, () => clock);

  expect((await read(nowIssue))?.lamps.B?.on).toBe("owner");
  clock += 60_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  const [first, latest] = fetcher.mock.calls.map(([url]) => new URL(String(url)));
  expect(first.href).toBe("https://api.github.com/repos/alexander-bain/bainluck/issues/14274/comments?per_page=100&page=1");
  expect(latest.searchParams.get("since")).toBe(new Date(clock - 61_000).toISOString());
  expect(latest.pathname).toBe(first.pathname);
  expect(fetcher.mock.calls[0][1]?.headers).toEqual({ Accept: "application/vnd.github+json" });
});

test("starts at the newest issue-comment page and reads older pages when needed", async () => {
  const normal = post("Builder B · The review is ready.");
  const atlas = post("Atlas · stuck: The merge window is closed.", 1);
  const link = (page: number, relation: string) =>
    `<https://api.github.com/repositories/123/issues/14274/comments?per_page=100&page=${page}>; rel="${relation}"`;
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json([ownerPost], { headers: { Link: `${link(2, "next")}, ${link(3, "last")}` } }))
    .mockResolvedValueOnce(Response.json([atlas]))
    .mockResolvedValueOnce(Response.json([windowPost, normal]));
  const read = createWaitLampReader(fetcher, () => Date.parse(atlas.created_at));

  expect((await read(nowIssue))?.lamps).toEqual({
    D: { on: "coordinator", at: atlas.created_at, reason: "The merge window is closed." },
  });
  expect(fetcher.mock.calls.map(([url]) => new URL(String(url)).searchParams.get("page")))
    .toEqual(["1", "3", "2"]);
});

test("follows the status thread rollover from documented issue comments", async () => {
  const rollover = post("**THIS THREAD IS FULL. Lanes post on #14725 from now on. Every rule that names #14274 now means #14725.**");
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json([ownerPost, rollover]))
    .mockResolvedValueOnce(Response.json([post("Builder B · Checks have finished.", 1)]));
  const read = createWaitLampReader(fetcher, () => Date.parse(rollover.created_at));

  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(fetcher.mock.calls.map(([url]) => new URL(String(url)).pathname.split("/").at(-2)))
    .toEqual(["14274", "14725"]);
});

test("keeps the last good lamp and backs off when the REST quota and public issue view both fail", async () => {
  let clock = Date.parse(windowPost.created_at);
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json([ownerPost]))
    .mockResolvedValueOnce(new Response(null, { status: 403, headers: {
      "x-ratelimit-remaining": "0", "x-ratelimit-reset": String(Math.ceil(clock / 1000) + 180),
    } }))
    .mockResolvedValueOnce(Response.json({ changedPageLayout: true }))
    .mockResolvedValueOnce(issueView([ownerPost, windowPost]))
    .mockResolvedValueOnce(Response.json([post("Builder B · The review is ready.", 170)]));
  const read = createWaitLampReader(fetcher, () => clock);

  const good = await read(nowIssue);
  clock += 60_000;
  expect(await read(nowIssue)).toEqual(good);
  clock += 60_000;
  expect((await read(nowIssue))?.lamps.B?.on).toBe("coordinator");
  clock += 61_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(fetcher.mock.calls.map(([url]) => new URL(String(url)).hostname)).toEqual([
    "api.github.com", "api.github.com", "github.com", "github.com", "api.github.com",
  ]);
});
