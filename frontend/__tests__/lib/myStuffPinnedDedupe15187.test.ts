import { dedupePinnedFuturesByParentBoard } from "@/lib/myStuffPinnedDedupe";

describe("dedupePinnedFuturesByParentBoard (#15187)", () => {
  const board = {
    id: 112868,
    market_type: "field",
    group_id: "polymarket:22448",
    parent_ladder: null,
  };
  const memberA = {
    id: 73766265,
    market_type: "container_member",
    group_id: "polymarket:22448",
    parent_ladder: { id: 112868, name: "Taylor Swift pregnant by...?" },
  };
  const memberB = {
    id: 13791150,
    market_type: "container_member",
    group_id: "polymarket:22448",
    parent_ladder: { id: 112868, name: "Taylor Swift pregnant by...?" },
  };

  it("collapses a container_member when its parent board is also pinned", () => {
    const out = dedupePinnedFuturesByParentBoard([memberA, board]);
    expect(out.map((item) => item.id)).toEqual([112868]);
  });

  it("keeps a container_member when pinned without its parent board", () => {
    const out = dedupePinnedFuturesByParentBoard([memberA]);
    expect(out.map((item) => item.id)).toEqual([73766265]);
  });

  it("keeps two distinct container_member markets when their parent board is not pinned", () => {
    const out = dedupePinnedFuturesByParentBoard([memberA, memberB]);
    expect(out.map((item) => item.id)).toEqual([73766265, 13791150]);
  });
});
