/**
 * #14822 Row 12 — Every shipping Apple target whose own source uses an Apple
 * required-reason API must declare that category and a true reason code in
 * that target's `PrivacyInfo.xcprivacy`.
 *
 * Precompiled third-party packages (Firebase, GoogleSignIn) ship their own
 * embedded privacy manifests and are excluded here; this source guard covers
 * every Swift/C/ObjC file compiled by our five shipping targets in
 * `project.pbxproj`.
 */

import { existsSync, readdirSync, readFileSync, statSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "..", "..", "..");
const IOS = join(REPO_ROOT, "ios", "Bain Luck");
const PBX_PATH = join(IOS, "Bain Luck.xcodeproj", "project.pbxproj");

const SHIPPING_TARGETS = [
  "Bain Luck",
  "BainLuckWidget",
  "BainLuckClip",
  "BainLuckWatch Watch App",
  "BainLuckComplication",
] as const;

const SOURCE_EXTENSIONS = new Set([".swift", ".m", ".mm", ".h", ".c"]);

function walkFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  const results: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      results.push(...walkFiles(full));
    } else {
      results.push(full);
    }
  }
  return results;
}

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function stripDebugBlocksAndComments(source: string): string {
  const lines = source.split(/\r?\n/);
  const kept: string[] = [];
  // Track #if DEBUG -> skip until matching #else or #endif
  const stack: Array<{ isDebug: boolean; inElse: boolean }> = [];

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (/^#if\b/.test(trimmed)) {
      const isDebug = /^#if\s+DEBUG\b/.test(trimmed) || /^#if\s+DEBUG\s*&&/.test(trimmed);
      stack.push({ isDebug, inElse: false });
      continue;
    }
    if (/^#elseif\b/.test(trimmed)) {
      if (stack.length > 0) {
        stack[stack.length - 1].isDebug = /^#elseif\s+DEBUG\b/.test(trimmed);
      }
      continue;
    }
    if (/^#else\b/.test(trimmed)) {
      if (stack.length > 0) {
        stack[stack.length - 1].inElse = true;
      }
      continue;
    }
    if (/^#endif\b/.test(trimmed)) {
      stack.pop();
      continue;
    }
    const skipped = stack.some((frame) => (frame.isDebug ? !frame.inElse : false));
    if (skipped) continue;
    if (trimmed.startsWith("//") || trimmed.startsWith("*")) continue;
    kept.push(rawLine);
  }
  return kept.join("\n");
}

export function requiredAPICategoriesForSource(source: string): Record<string, Set<string>> {
  const clean = stripDebugBlocksAndComments(source);
  const reqs: Record<string, Set<string>> = {};
  const add = (cat: string, reason: string) => {
    if (!reqs[cat]) reqs[cat] = new Set<string>();
    reqs[cat].add(reason);
  };

  for (const line of clean.split(/\r?\n/)) {
    // 1. UserDefaults
    if (
      /\bUserDefaults\.standard\b/.test(line) ||
      /\bNSUserDefaults\b/.test(line) ||
      /@AppStorage\b/.test(line)
    ) {
      add("NSPrivacyAccessedAPICategoryUserDefaults", "CA92.1");
    }
    if (
      /UserDefaults\s*\(\s*suiteName:/.test(line) ||
      /NSUserDefaults\s*\(\s*suiteName:/.test(line)
    ) {
      add("NSPrivacyAccessedAPICategoryUserDefaults", "1C8F.1");
    }

    // 2. File timestamps
    const hasDotStat = /\.\s*stat\s*\(/.test(line);
    if (
      !hasDotStat &&
      /\b(contentModificationDateKey|contentModificationDate|creationDateKey|creationDate|addedToDirectoryDateKey|fileModificationDate|fileCreationDate|attributesOfItem|NSFileModificationDate|NSFileCreationDate|getattrlist|getattrlistbulk|fgetattrlist|getattrlistat|\bstat\s*\(|\bfstat\s*\(|\blstat\s*\(|\bfstatat\s*\()/.test(
        line,
      )
    ) {
      add("NSPrivacyAccessedAPICategoryFileTimestamp", "C617.1");
    }

    // 3. System boot time
    if (
      /\b(systemUptime|mach_absolute_time|mach_continuous_time|CACurrentMediaTime|clock_gettime_nsec_np|KERN_BOOTTIME)\b/.test(
        line,
      ) ||
      /kern\.boottime/i.test(line)
    ) {
      add("NSPrivacyAccessedAPICategorySystemBootTime", "35F9.1");
    }

    // 4. Disk space
    if (
      /\b(volumeAvailableCapacityKey|volumeAvailableCapacityForImportantUsageKey|volumeAvailableCapacityForOpportunisticUsageKey|volumeTotalCapacityKey|systemFreeSize|systemSize|NSFileSystemFreeSize|NSFileSystemSize|statfs|statvfs|fstatfs|fstatvfs)\b/.test(
        line,
      )
    ) {
      add("NSPrivacyAccessedAPICategoryDiskSpace", "E174.1");
    }

    // 5. Active keyboards
    if (/\bactiveInputModes\b/.test(line)) {
      add("NSPrivacyAccessedAPICategoryActiveKeyboards", "54BD.1");
    }
  }
  return reqs;
}

export function parseDeclaredManifest(xml: string): Record<string, Set<string>> {
  const declared: Record<string, Set<string>> = {};
  const keyMatch = /<key>NSPrivacyAccessedAPITypes<\/key>\s*<array>/.exec(xml);
  if (!keyMatch) return declared;
  let cursor = keyMatch.index + keyMatch[0].length;
  let depth = 1;
  while (cursor < xml.length && depth > 0) {
    const nextOpen = xml.indexOf("<array>", cursor);
    const nextClose = xml.indexOf("</array>", cursor);
    if (nextClose === -1) break;
    if (nextOpen !== -1 && nextOpen < nextClose) {
      depth += 1;
      cursor = nextOpen + "<array>".length;
    } else {
      depth -= 1;
      if (depth === 0) {
        const inner = xml.slice(keyMatch.index + keyMatch[0].length, nextClose);
        for (const dm of inner.matchAll(/<dict>([\s\S]*?)<\/dict>/g)) {
          const dictBody = dm[1];
          const typeMatch = dictBody.match(/<key>NSPrivacyAccessedAPIType<\/key>\s*<string>([^<]+)<\/string>/);
          const reasonsMatch = dictBody.match(/<key>NSPrivacyAccessedAPITypeReasons<\/key>\s*<array>([\s\S]*?)<\/array>/);
          if (!typeMatch || !reasonsMatch) continue;
          const reasons = Array.from(reasonsMatch[1].matchAll(/<string>([^<]+)<\/string>/g), (m) => m[1].trim());
          declared[typeMatch[1].trim()] = new Set(reasons);
        }
      }
      cursor = nextClose + "</array>".length;
    }
  }
  return declared;
}

function resolveShippingTargetFiles(pbx: string): Record<string, { sources: string[]; manifestPaths: string[] }> {
  const rootGroups: Record<string, { path: string; exceptionIds: string[] }> = {};
  const rgRegex = /([0-9A-F]+) \/\* [^*]+ \*\/ = \{\s*isa = PBXFileSystemSynchronizedRootGroup;([\s\S]*?)\n\t\t\};/g;
  for (const m of pbx.matchAll(rgRegex)) {
    const body = m[2];
    const pathM = body.match(/path = "?([^";\n]+)"?;/);
    const exBlock = body.match(/exceptions = \(([\s\S]*?)\);/);
    const exceptionIds = exBlock ? Array.from(exBlock[1].matchAll(/([0-9A-F]+) \/\*/g), (x) => x[1]) : [];
    if (pathM) {
      rootGroups[m[1]] = { path: pathM[1], exceptionIds };
    }
  }

  const exceptions: Record<string, { targetName: string; members: string[] }> = {};
  const exRegex = /([0-9A-F]+) \/\* [^*]+ \*\/ = \{\s*isa = PBXFileSystemSynchronizedBuildFileExceptionSet;([\s\S]*?)\n\t\t\};/g;
  for (const m of pbx.matchAll(exRegex)) {
    const body = m[2];
    const targetM = body.match(/target = [0-9A-F]+ \/\* ([^*]+) \*\/;/);
    const memM = body.match(/membershipExceptions = \(([\s\S]*?)\);/);
    const members = memM
      ? memM[1]
          .split(",")
          .map((s) => s.trim().replace(/^"|"$/g, ""))
          .filter(Boolean)
      : [];
    if (targetM) {
      exceptions[m[1]] = { targetName: targetM[1].trim(), members };
    }
  }

  // Classic PBXResourcesBuildPhase -> PBXBuildFile -> PBXFileReference
  const fileRefs: Record<string, string> = {};
  for (const m of pbx.matchAll(/([0-9A-F]+) \/\* [^*]+ \*\/ = \{isa = PBXFileReference;[^}]*\bpath = "?([^";\n]+)"?;/g)) {
    fileRefs[m[1]] = m[2];
  }
  const buildFileToPath: Record<string, string> = {};
  for (const m of pbx.matchAll(/([0-9A-F]+) \/\* [^*]+ \*\/ = \{isa = PBXBuildFile; fileRef = ([0-9A-F]+) \/\*/g)) {
    if (fileRefs[m[2]]) buildFileToPath[m[1]] = fileRefs[m[2]];
  }
  const resourcesPhases: Record<string, string[]> = {};
  for (const m of pbx.matchAll(/([0-9A-F]+) \/\* Resources \*\/ = \{\s*isa = PBXResourcesBuildPhase;[\s\S]*?files = \(([\s\S]*?)\);/g)) {
    const bIds = Array.from(m[2].matchAll(/([0-9A-F]+) \/\*/g), (x) => x[1]);
    resourcesPhases[m[1]] = bIds.map((id) => buildFileToPath[id]).filter(Boolean);
  }

  const working: Record<string, { sources: Set<string>; manifestPaths: string[] }> = {};
  const targetGroups: Record<string, string[]> = {};

  for (const targetName of SHIPPING_TARGETS) {
    const tRegex = new RegExp(
      `([0-9A-F]+) \\/\\* ${escapeRegExp(targetName)} \\*\\/ = \\{\\s*isa = PBXNativeTarget;([\\s\\S]*?)\\n\\t\\t\\};`,
    );
    const tMatch = pbx.match(tRegex);
    if (!tMatch) throw new Error(`Missing target in pbxproj: ${targetName}`);
    const body = tMatch[2];
    const sgMatch = body.match(/fileSystemSynchronizedGroups = \(([\s\S]*?)\);/);
    const groupIds = sgMatch ? Array.from(sgMatch[1].matchAll(/([0-9A-F]+) \/\*/g), (x) => x[1]) : [];
    targetGroups[targetName] = groupIds;

    const sources = new Set<string>();
    const manifestPaths = new Set<string>();

    for (const gid of groupIds) {
      const group = rootGroups[gid];
      const absGroup = join(IOS, group.path);
      const excluded = new Set<string>();
      for (const eid of group.exceptionIds) {
        if (exceptions[eid]?.targetName === targetName) {
          for (const rel of exceptions[eid].members) excluded.add(rel);
        }
      }
      for (const full of walkFiles(absGroup)) {
        const rel = full.slice(absGroup.length + 1);
        if (excluded.has(rel)) continue;
        if (rel === "PrivacyInfo.xcprivacy" || rel.endsWith("/PrivacyInfo.xcprivacy")) {
          manifestPaths.add(full);
        } else if (SOURCE_EXTENSIONS.has(rel.slice(rel.lastIndexOf(".")))) {
          sources.add(full);
        }
      }
    }

    const resMatch = body.match(/([0-9A-F]+) \/\* Resources \*\//);
    if (resMatch && resourcesPhases[resMatch[1]]) {
      for (const relPath of resourcesPhases[resMatch[1]]) {
        if (relPath.endsWith("PrivacyInfo.xcprivacy")) {
          manifestPaths.add(join(IOS, relPath));
        }
      }
    }

    working[targetName] = { sources, manifestPaths: Array.from(manifestPaths) };
  }

  for (const group of Object.values(rootGroups)) {
    const absGroup = join(IOS, group.path);
    for (const eid of group.exceptionIds) {
      const ex = exceptions[eid];
      if (!ex || !(ex.targetName in working)) continue;
      if (targetGroups[ex.targetName].some((gid) => rootGroups[gid].path === group.path)) continue;
      for (const rel of ex.members) {
        const full = join(absGroup, rel);
        if (rel.endsWith("PrivacyInfo.xcprivacy")) {
          working[ex.targetName].manifestPaths.push(full);
        } else if (SOURCE_EXTENSIONS.has(rel.slice(rel.lastIndexOf(".")))) {
          working[ex.targetName].sources.add(full);
        }
      }
    }
  }

  const out: Record<string, { sources: string[]; manifestPaths: string[] }> = {};
  for (const targetName of SHIPPING_TARGETS) {
    out[targetName] = {
      sources: Array.from(working[targetName].sources).sort(),
      manifestPaths: working[targetName].manifestPaths,
    };
  }

  return out;
}

export function findMissingDeclarations(
  required: Record<string, Set<string>>,
  declared: Record<string, Set<string>>,
): string[] {
  const missing: string[] = [];
  for (const [cat, reasons] of Object.entries(required)) {
    const declaredReasons = declared[cat];
    if (!declaredReasons || declaredReasons.size === 0) {
      missing.push(`${cat} (${Array.from(reasons).sort().join(", ")})`);
      continue;
    }
    for (const r of reasons) {
      if (!declaredReasons.has(r)) {
        missing.push(`${cat}:${r}`);
      }
    }
  }
  return missing;
}

describe("#14822 Row 12 — every shipping target declares required reasons for its APIs", () => {
  const pbx = readFileSync(PBX_PATH, "utf8");
  const resolved = resolveShippingTargetFiles(pbx);

  test.each(SHIPPING_TARGETS)("%s bundles a valid PrivacyInfo.xcprivacy matching its source APIs", (targetName) => {
    const target = resolved[targetName];
    expect(target.sources.length).toBeGreaterThan(0);
    expect(target.manifestPaths).toHaveLength(1);
    const manifestPath = target.manifestPaths[0];
    expect(existsSync(manifestPath)).toBe(true);

    const declared = parseDeclaredManifest(readFileSync(manifestPath, "utf8"));
    const combinedRequired: Record<string, Set<string>> = {};
    for (const srcPath of target.sources) {
      const req = requiredAPICategoriesForSource(readFileSync(srcPath, "utf8"));
      for (const [cat, reasons] of Object.entries(req)) {
        if (!combinedRequired[cat]) combinedRequired[cat] = new Set<string>();
        for (const r of reasons) combinedRequired[cat].add(r);
      }
    }

    const missing = findMissingDeclarations(combinedRequired, declared);
    expect(missing).toEqual([]);
  });

  test("source guard catches each Apple required-reason API category when missing from a manifest", () => {
    const samples: Array<{ snippet: string; expectedCat: string; expectedReason: string }> = [
      {
        snippet: `let x = UserDefaults.standard.bool(forKey: "k")`,
        expectedCat: "NSPrivacyAccessedAPICategoryUserDefaults",
        expectedReason: "CA92.1",
      },
      {
        snippet: `let s = UserDefaults(suiteName: "group.com.bainluck.Bain-Luck")`,
        expectedCat: "NSPrivacyAccessedAPICategoryUserDefaults",
        expectedReason: "1C8F.1",
      },
      {
        snippet: `let d = try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate`,
        expectedCat: "NSPrivacyAccessedAPICategoryFileTimestamp",
        expectedReason: "C617.1",
      },
      {
        snippet: `let t = ProcessInfo.processInfo.systemUptime`,
        expectedCat: "NSPrivacyAccessedAPICategorySystemBootTime",
        expectedReason: "35F9.1",
      },
      {
        snippet: `let b = try? url.resourceValues(forKeys: [.volumeAvailableCapacityKey])`,
        expectedCat: "NSPrivacyAccessedAPICategoryDiskSpace",
        expectedReason: "E174.1",
      },
      {
        snippet: `let m = UITextInputMode.activeInputModes`,
        expectedCat: "NSPrivacyAccessedAPICategoryActiveKeyboards",
        expectedReason: "54BD.1",
      },
    ];

    for (const s of samples) {
      const req = requiredAPICategoriesForSource(s.snippet);
      expect(Array.from(req[s.expectedCat] ?? [])).toContain(s.expectedReason);
      const missing = findMissingDeclarations(req, {});
      expect(missing.length).toBeGreaterThan(0);
    }
  });
});
