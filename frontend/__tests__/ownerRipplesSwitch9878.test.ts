// The owner-only switch for "Moving now" (#9878). The rule it guards: a reader
// who never asked for the preview causes no admin check, and a failed check
// hides the strip instead of opening it.

import {
  OWNER_RIPPLES_STORAGE_SLOT,
  hasRequestedOwnerRipplesPreview,
  readOwnerRipplesPreference,
  resolveOwnerRipplesPreview,
  writeOwnerRipplesPreference,
} from "@/lib/moves/ownerRipplesSwitch";

class MemoryStorage {
  values = new Map<string, string>();
  getItem(key: string): string | null {
    return this.values.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    this.values.set(key, value);
  }
}

const brokenStorage = {
  getItem(): string | null {
    throw new Error("storage is blocked");
  },
  setItem(): void {
    throw new Error("storage is blocked");
  },
};

const params = (query: string) => new URLSearchParams(query);
const owner = () => jest.fn().mockResolvedValue({ token: "t" });
const notOwner = () => jest.fn().mockResolvedValue(null);

describe("who is asked", () => {
  it("a reader who never asked causes no admin check", async () => {
    const probe = owner();
    const shown = await resolveOwnerRipplesPreview({ storage: new MemoryStorage(), searchParams: params(""), probe });
    expect(shown).toBe(false);
    expect(probe).not.toHaveBeenCalled();
  });

  it.each(["moves=yes", "moves=", "moves=2", "nuggets=1", "Moves=1"])(
    "%s is not a request",
    async (query) => {
      const probe = owner();
      expect(await resolveOwnerRipplesPreview({ storage: new MemoryStorage(), searchParams: params(query), probe })).toBe(false);
      expect(probe).not.toHaveBeenCalled();
    },
  );

  it("a browser without storage or an address still answers", async () => {
    const probe = owner();
    expect(await resolveOwnerRipplesPreview({ storage: null, searchParams: null, probe })).toBe(false);
    expect(await resolveOwnerRipplesPreview({ storage: brokenStorage, searchParams: params(""), probe })).toBe(false);
    expect(probe).not.toHaveBeenCalled();
  });
});

describe("what the owner gets", () => {
  it("?moves=1 turns the preview on and remembers it", async () => {
    const storage = new MemoryStorage();
    expect(await resolveOwnerRipplesPreview({ storage, searchParams: params("moves=1"), probe: owner() })).toBe(true);
    expect(storage.getItem(OWNER_RIPPLES_STORAGE_SLOT)).toBe("1");
    // The next visit, with no link, still shows it.
    expect(await resolveOwnerRipplesPreview({ storage, searchParams: params(""), probe: owner() })).toBe(true);
  });

  it("?moves=0 turns it off and remembers that", async () => {
    const storage = new MemoryStorage();
    storage.setItem(OWNER_RIPPLES_STORAGE_SLOT, "1");
    expect(await resolveOwnerRipplesPreview({ storage, searchParams: params("moves=0"), probe: owner() })).toBe(false);
    expect(storage.getItem(OWNER_RIPPLES_STORAGE_SLOT)).toBe("0");
    expect(await resolveOwnerRipplesPreview({ storage, searchParams: params(""), probe: owner() })).toBe(false);
  });

  it("the link wins over the remembered choice", () => {
    const storage = new MemoryStorage();
    storage.setItem(OWNER_RIPPLES_STORAGE_SLOT, "0");
    expect(readOwnerRipplesPreference(storage, params("moves=1"))).toBe(true);
    storage.setItem(OWNER_RIPPLES_STORAGE_SLOT, "1");
    expect(readOwnerRipplesPreference(storage, params("moves=0"))).toBe(false);
    expect(readOwnerRipplesPreference(storage, params(""))).toBe(true);
  });

  it("works with the link alone when storage is blocked", async () => {
    expect(await resolveOwnerRipplesPreview({ storage: brokenStorage, searchParams: params("moves=1"), probe: owner() })).toBe(true);
    expect(() => writeOwnerRipplesPreference(true, brokenStorage)).not.toThrow();
  });
});

describe("what everyone else gets", () => {
  it("asking without being the owner shows nothing and stores nothing", async () => {
    const storage = new MemoryStorage();
    const probe = notOwner();
    expect(await resolveOwnerRipplesPreview({ storage, searchParams: params("moves=1"), probe })).toBe(false);
    expect(probe).toHaveBeenCalledTimes(1);
    expect(storage.values.size).toBe(0);
  });

  it("a remembered 'on' does not outlive the owner's sign-in", async () => {
    const storage = new MemoryStorage();
    storage.setItem(OWNER_RIPPLES_STORAGE_SLOT, "1");
    expect(await resolveOwnerRipplesPreview({ storage, searchParams: params(""), probe: notOwner() })).toBe(false);
  });

  it("a failed admin check hides the strip", async () => {
    const probe = jest.fn().mockRejectedValue(new Error("network"));
    expect(await resolveOwnerRipplesPreview({ storage: new MemoryStorage(), searchParams: params("moves=1"), probe })).toBe(false);
  });
});

describe("what counts as having asked", () => {
  it.each([
    ["moves=1", null, true],
    ["moves=0", null, true],
    ["", "1", true],
    ["", "0", true],
    ["", null, false],
    ["", "yes", false],
  ])("address %j, remembered %j", (query, stored, asked) => {
    const storage = new MemoryStorage();
    if (stored !== null) storage.setItem(OWNER_RIPPLES_STORAGE_SLOT, stored);
    expect(hasRequestedOwnerRipplesPreview(storage, params(query))).toBe(asked);
  });
});
