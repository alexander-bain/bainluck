import { dedupePinnedFuturesByParentBoard } from "@/lib/myStuffPinnedDedupe";

describe("dedupePinnedFuturesByParentBoard (#15187)", () => {
  const board = {
    id: 900101,
    market_type: "field",
    group_id: "venue:harbor-gulls-2027",
    parent_ladder: null,
  };
  const memberA = {
    id: 900201,
    market_type: "container_member",
    group_id: "venue:harbor-gulls-2027",
    parent_ladder: { id: 900101, name: "Harbor Gulls win the 2027 cup" },
  };
  const memberB = {
    id: 900202,
    market_type: "container_member",
    group_id: "venue:harbor-gulls-2027",
    parent_ladder: { id: 900101, name: "Harbor Gulls win the 2027 cup" },
  };
  const memberGroupOnly = {
    id: 900203,
    market_type: "container_member",
    group_id: "venue:harbor-gulls-2027",
    parent_ladder: null,
  };
  const memberOtherGroup = {
    id: 900204,
    market_type: "container_member",
    group_id: "venue:other-cup-2027",
    parent_ladder: null,
  };

  it("collapses a container_member when its parent board is also pinned", () => {
    const out = dedupePinnedFuturesByParentBoard([memberA, board]);
    expect(out.map((item) => item.id)).toEqual([900101]);
  });

  it("keeps a container_member when pinned without its parent board", () => {
    const out = dedupePinnedFuturesByParentBoard([memberA]);
    expect(out.map((item) => item.id)).toEqual([900201]);
  });

  it("keeps two distinct container_member markets when their parent board is not pinned", () => {
    const out = dedupePinnedFuturesByParentBoard([memberA, memberB]);
    expect(out.map((item) => item.id)).toEqual([900201, 900202]);
  });

  it("keeps a member with no parent_ladder even when its group_id matches a pinned board", () => {
    const out = dedupePinnedFuturesByParentBoard([memberGroupOnly, board]);
    expect(out.map((item) => item.id)).toEqual([900203, 900101]);
  });

  it("keeps a member with no parent_ladder when its group_id matches nothing pinned", () => {
    const out = dedupePinnedFuturesByParentBoard([memberOtherGroup, board]);
    expect(out.map((item) => item.id)).toEqual([900204, 900101]);
  });
});
