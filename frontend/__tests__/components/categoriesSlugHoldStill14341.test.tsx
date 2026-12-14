import fs from "fs";
import path from "path";

const PAGE = path.resolve(__dirname, "../../app/categories/[slug]/page.tsx");

describe("/categories/[slug] hold-still (#14341)", () => {
  test("renders SkeletonGrid before feedData arrives even while authLoading holds SWR key null", () => {
    const src = fs.readFileSync(PAGE, "utf8");
    expect(src).toContain("{!feedData && !feedError && <SkeletonGrid count={6} />}");
    expect(src).not.toContain("{feedLoading && !feedData && <SkeletonGrid");
  });
});
