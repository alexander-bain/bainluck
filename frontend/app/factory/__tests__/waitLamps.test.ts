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

function splitSources(rest: typeof fetch, view: typeof fetch): typeof fetch {
  return (url, options) => (new URL(String(url)).hostname === "api.github.com" ? rest : view)(url, options);
}

function usingPublicIssueView(fetcher: typeof fetch, now: () => number) {
  return createWaitLampReader(splitSources(
    async () => new Response(null, { status: 429, headers: { "Retry-After": "3600" } }), fetcher,
  ), now);
}

function issueView(recent: FixtureComment[], options: {
  front?: FixtureComment[]; total?: number; older?: boolean; issue?: number;
  visibility?: Record<number, { isHidden?: boolean; isMinimized?: boolean }>;
  omitBodies?: boolean;
} = {}) {
  const front = options.front ?? recent;
  const timeline = (comments: FixtureComment[], previous: boolean, next: boolean) => ({
    totalCount: options.total ?? comments.length,
    pageInfo: { hasPreviousPage: previous, hasNextPage: next },
    edges: comments.map(comment => ({
      node: {
        __typename: "IssueComment", databaseId: comment.id,
        body: options.omitBodies ? undefined : comment.body,
        createdAt: comment.created_at, authorAssociation: comment.author_association,
        ...(options.visibility?.[comment.id] ?? { isHidden: false, isMinimized: false }),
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

test("uses documented comment text only for posts the public issue view shows", async () => {
  let clock = Date.parse(windowPost.created_at);
  const rest = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json(fixture))
    .mockResolvedValueOnce(Response.json(fixture));
  const edit = { ...ownerPost, body: "Builder B · The review is ready." };
  const visibility = { [windowPost.id]: { isHidden: false, isMinimized: true } };
  const view = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView(fixture, { visibility, omitBodies: true }))
    .mockResolvedValueOnce(issueView([edit, windowPost], { visibility }));
  const read = createWaitLampReader(splitSources(rest, view), () => clock);

  // The saved REST response still includes the newer, minimized wait.
  expect((await read(nowIssue))?.lamps.B?.on).toBe("owner");
  clock += 60_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  const [first, latest] = rest.mock.calls.map(([url]) => new URL(String(url)));
  expect(first.href).toBe("https://api.github.com/repos/alexander-bain/bainluck/issues/14274/comments?per_page=100&page=1");
  expect(latest.searchParams.get("since")).toBe(new Date(clock - 61_000).toISOString());
  expect(latest.pathname).toBe(first.pathname);
  expect(rest.mock.calls[0][1]?.headers).toEqual({ Accept: "application/vnd.github+json" });
});

test("clears a previously lit lamp when its post becomes hidden", async () => {
  let clock = Date.parse(windowPost.created_at);
  const rest = async () => Response.json([ownerPost]);
  const view = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([ownerPost]))
    .mockResolvedValueOnce(issueView([ownerPost], {
      visibility: { [ownerPost.id]: { isHidden: true, isMinimized: false } },
    }));
  const read = createWaitLampReader(splitSources(rest, view), () => clock);

  expect((await read(nowIssue))?.lamps.B?.on).toBe("owner");
  clock += 60_000;
  expect(await read(nowIssue)).toEqual({ at: new Date(clock).toISOString(), lamps: {} });
});

test("keeps the last dated reading when REST succeeds but visibility cannot be checked", async () => {
  let clock = Date.parse(windowPost.created_at);
  const rest = async () => Response.json(fixture);
  const view = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([ownerPost]))
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(issueView(fixture, { visibility: { [windowPost.id]: { isHidden: false } } }))
    .mockResolvedValueOnce(issueView(fixture));
  const read = createWaitLampReader(splitSources(rest, view), () => clock);

  const good = await read(nowIssue);
  expect(good?.lamps.B?.on).toBe("owner");
  clock += 60_000;
  expect(await read(nowIssue)).toEqual(good);
  clock += 60_000;
  expect(await read(nowIssue)).toEqual(good);
  clock += 60_000;
  expect(await read(nowIssue)).toMatchObject({ at: new Date(clock).toISOString(), lamps: { B: { on: "coordinator" } } });
});

test("starts at the newest REST page and uses the timeline to read earlier visible posts", async () => {
  const normal = post("Builder B · The review is ready.");
  const atlas = post("Atlas · stuck: The merge window is closed.", 1);
  const link = (page: number, relation: string) =>
    `<https://api.github.com/repositories/123/issues/14274/comments?per_page=100&page=${page}>; rel="${relation}"`;
  const rest = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json([ownerPost], { headers: { Link: `${link(2, "next")}, ${link(3, "last")}` } }))
    .mockResolvedValueOnce(Response.json([atlas]));
  const view = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([atlas], { front: [ownerPost], total: 17, older: true }))
    .mockResolvedValueOnce(issueView([windowPost, normal, atlas]));
  const read = createWaitLampReader(splitSources(rest, view), () => Date.parse(atlas.created_at));

  expect((await read(nowIssue))?.lamps).toEqual({
    D: { on: "coordinator", at: atlas.created_at, reason: "The merge window is closed." },
  });
  expect(rest.mock.calls.map(([url]) => new URL(String(url)).searchParams.get("page")))
    .toEqual(["1", "3"]);
  expect(view.mock.calls[1][0]).toContain("timeline_page=1");
});

test("follows a rollover posted in the public timeline even when REST also returns it", async () => {
  const rollover = post("**THIS THREAD IS FULL. Lanes post on #14725 from now on. Every rule that names #14274 now means #14725.**");
  const ordinary = post("Builder B · Checks have finished.", 1);
  const rest = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json([ownerPost, rollover]))
    .mockResolvedValueOnce(Response.json([ordinary]));
  const view = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([ownerPost, rollover]))
    .mockResolvedValueOnce(issueView([ordinary], { issue: 14725 }));
  const read = createWaitLampReader(splitSources(rest, view), () => Date.parse(rollover.created_at));

  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(rest.mock.calls[1][0]).toContain("/14725/comments");
  expect(view.mock.calls[1][0]).toBe("https://github.com/alexander-bain/bainluck/issues/14725");
});

test("keeps the last good lamp and backs off when the REST quota and public issue view both fail", async () => {
  let clock = Date.parse(windowPost.created_at);
  const ordinary = post("Builder B · The review is ready.", 170);
  const rest = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(Response.json([ownerPost]))
    .mockResolvedValueOnce(new Response(null, { status: 403, headers: {
      "x-ratelimit-remaining": "0", "x-ratelimit-reset": String(Math.ceil(clock / 1000) + 180),
    } }))
    .mockResolvedValueOnce(Response.json([ordinary]));
  const view = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(issueView([ownerPost]))
    .mockResolvedValueOnce(Response.json({ changedPageLayout: true }))
    .mockResolvedValueOnce(issueView([ownerPost, windowPost]))
    .mockResolvedValueOnce(issueView([ownerPost, windowPost, ordinary]));
  const read = createWaitLampReader(splitSources(rest, view), () => clock);

  const good = await read(nowIssue);
  clock += 60_000;
  expect(await read(nowIssue)).toEqual(good);
  clock += 60_000;
  expect((await read(nowIssue))?.lamps.B?.on).toBe("coordinator");
  expect(rest).toHaveBeenCalledTimes(2);
  clock += 61_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(rest).toHaveBeenCalledTimes(3);
  expect(view).toHaveBeenCalledTimes(4);
});
