import fs from "node:fs";
import path from "node:path";

const SOURCE = fs.readFileSync(
  path.join(__dirname, "../../../components/collections/CollectionHub.tsx"),
  "utf8"
);

const PAGE_SOURCE = fs.readFileSync(
  path.join(__dirname, "../../../app/containers/[slug]/page.tsx"),
  "utf8"
);

describe("#14341: CollectionHub holds layout still while refreshing or initial loading", () => {
  it("reserves fixed status line height around Updating… so refresh never shifts cards", () => {
    expect(SOURCE).toContain('<div className="min-h-4">');
    expect(SOURCE).toContain("text-xs leading-4 text-text-muted\">Updating…</p>");
  });

  it("reserves viewport height while Loading collection… and Suspense fallback render", () => {
    expect(SOURCE).toContain(
      '<p role="status" className="min-h-[85vh] py-8 text-text-secondary">Loading collection…</p>'
    );
    expect(PAGE_SOURCE).toContain("min-h-[85vh]");
  });
});
