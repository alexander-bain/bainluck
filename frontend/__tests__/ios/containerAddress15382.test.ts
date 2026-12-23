/**
 * #15382: a set shared from the app sent people to an address with our internal words in it
 * (`/collections/machinery-harbor-week`). The app shares `/containers/harbor-week` and opens both shapes.
 */
import fs from "fs";
import path from "path";
import { publicContainerSlug } from "@/lib/collections";

const IOS = path.resolve(__dirname, "../../../ios/Bain Luck");
const read = (file: string) => fs.readFileSync(path.join(IOS, "Bain Luck", file), "utf8");
const body = (source: string, signature: string): string => {
  const start = source.indexOf(signature);
  expect(start).toBeGreaterThan(-1);
  return source.slice(start, source.indexOf("\n}\n", start));
};

const swiftFiles = (dir: string): string[] =>
  fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return /Tests$/.test(entry.name) ? [] : swiftFiles(full);
    return entry.name.endsWith(".swift") ? [full] : [];
  });

describe("the address of a set in the app (#15382)", () => {
  it("is never built in the old shape", () => {
    const old = swiftFiles(IOS).filter((file) =>
      fs
        .readFileSync(file, "utf8")
        .split("\n")
        .some((line) => !/^\s*\/\//.test(line) && line.includes("/collections/")),
    );
    expect(old).toEqual([]);
  });

  it("is shared without the stored name's internal start, in the path and in item_id", () => {
    const share = body(read("Utilities/ShareURLs.swift"), "nonisolated func collectionShareURL(");
    expect(share).toContain("let name = LiveCollectionSlugMatcher16165.publicContainerSlug(");
    expect(share).toContain("path: LiveCollectionSlugMatcher16165.publicContainerPath(encoded)");
    expect(share).toContain("itemId: name");
    const matcher = read("Models/LiveCollections16165.swift");
    expect(matcher).toContain('static let machineryPrefix = "machinery-"');
    expect(matcher).toContain('"/containers/\\(publicContainerSlug(slug))"');
    expect(publicContainerSlug("machinery-harbor-week")).toBe("harbor-week");
  });

  it("opens the set from the new address and from the old one", () => {
    const router = read("Services/NavigationCoordinator.swift");
    const shared = router.slice(router.lastIndexOf('case "containers", "collections":'));
    expect(shared.slice(0, shared.indexOf("return true"))).toContain(
      'navigate(to: .containerHub(slug: slug, name: name ?? ""), tab: .discover)',
    );
  });

  it("asks once more with the stored name when the server does not know the shared one", () => {
    const load = read("Services/ContainerHubService.swift");
    expect(load).toMatch(
      /catch APIError\.httpError\(statusCode: 404, _\) where !slug\.hasPrefix\(storedStart\) \{\s+return try await client\.fetchContainerHub\(slug: storedStart \+ slug\)/,
    );
  });
});
