import * as fs from "fs";
import * as path from "path";

const APP_PATH = path.resolve(
  __dirname,
  "../../../ios/Bain Luck/Bain Luck/Bain_LuckApp.swift"
);
const NOTIF_PATH = path.resolve(
  __dirname,
  "../../../ios/Bain Luck/Bain Luck/Services/NotificationManager.swift"
);
const COORDINATOR_PATH = path.resolve(
  __dirname,
  "../../../ios/Bain Luck/Bain Luck/Services/LiveActivityPushStartCoordinator254A.swift"
);

describe("#13081 — Live Activity observation starts at app launch, not only SwiftUI scene .task", () => {
  const appSource = fs.readFileSync(APP_PATH, "utf8");
  const notifSource = fs.readFileSync(NOTIF_PATH, "utf8");
  const coordSource = fs.readFileSync(COORDINATOR_PATH, "utf8");

  it("starts LiveActivityPushStartCoordinator254A inside BainLuckAppDelegate didFinishLaunchingWithOptions", () => {
    const delegateMatch = notifSource.match(
      /class BainLuckAppDelegate[\s\S]*?#elseif os\(macOS\)/
    );
    expect(delegateMatch).not.toBeNull();
    const delegateBody = delegateMatch![0];
    expect(delegateBody).toContain("didFinishLaunchingWithOptions");
    expect(delegateBody).toContain(
      "LiveActivityPushStartCoordinator254A.shared.start()"
    );
  });

  it("starts LiveActivityPushStartCoordinator254A inside Bain_LuckApp.init() under #if os(iOS) && canImport(ActivityKit)", () => {
    const initMatch = appSource.match(/\n    init\(\) \{[\s\S]*?\n    var body: some Scene/);
    expect(initMatch).not.toBeNull();
    const initBody = initMatch![0];
    expect(initBody).toContain("#if os(iOS)");
    expect(initBody).toContain("#if canImport(ActivityKit)");
    expect(initBody).toContain(
      "LiveActivityPushStartCoordinator254A.shared.start()"
    );
  });

  it("protects background registration with UIApplication.beginBackgroundTask and waits for updatePins before writing the device row", () => {
    expect(coordSource).toContain("beginBackgroundTask");
    expect(coordSource).toContain("endBackgroundTask");
    expect(coordSource).toContain("guard hasReceivedPins else { return }");
    expect(coordSource).toContain("if !hasSyncedOnce && hasReceivedPins {");
    expect(coordSource).not.toContain("isInBackground");
  });
});
