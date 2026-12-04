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

function response(comments: unknown[], link?: string) {
  return Response.json(comments, { headers: link ? { Link: link } : undefined });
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
    .mockResolvedValueOnce(response([]))
    .mockResolvedValueOnce(response([windowPost]))
    .mockResolvedValueOnce(response([windowPost, ordinary]));
  const read = createWaitLampReader(fetcher, () => clock);

  expect((await read(nowIssue))?.lamps).toEqual({});
  clock += 60_000;
  const [second, shared] = await Promise.all([read(nowIssue), read(nowIssue)]);
  expect(second?.lamps.B?.on).toBe("coordinator");
  expect(shared).toEqual(second);
  clock += 60_000;
  expect((await read(nowIssue))?.lamps).toEqual({});
  expect(fetcher).toHaveBeenCalledTimes(3);
});

test("reads the last page and retains a good lamp through a GitHub failure", async () => {
  let clock = Date.parse(windowPost.created_at);
  const last = '<https://api.github.com/repos/alexander-bain/bainluck/issues/14274/comments?per_page=100&page=2>; rel="last"';
  const fetcher = jest.fn<ReturnType<typeof fetch>, Parameters<typeof fetch>>()
    .mockResolvedValueOnce(response([ownerPost], last))
    .mockResolvedValueOnce(response([windowPost]))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  const read = createWaitLampReader(fetcher, () => clock);

  const reading = await read(nowIssue);
  expect(reading?.lamps.B?.on).toBe("coordinator");
  expect(fetcher.mock.calls[1][0]).toContain("page=2");
  clock += 60_000;
  expect(await read(nowIssue)).toEqual(reading);
  expect(fetcher.mock.calls[2][0]).toContain("page=2");
});
