import { canOpenMessages, messagesHref } from "@/lib/guess/textMessage";

const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
const ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36";

describe("#15273: opening Messages with the message written", () => {
  it.each([
    ["an iPhone", IPHONE, true],
    ["Facebook on an iPhone", `${IPHONE} [FBAN/FBIOS;FBAV/500.0.0.0]`, true],
    ["Instagram on an iPhone", `${IPHONE} Instagram 400.0.0.0`, false],
    ["Chrome on an Android phone", ANDROID, true],
    ["Facebook on Android", `${ANDROID.replace("Pixel 9", "Pixel 9; wv")} [FB_IAB/FB4A]`, false],
    ["another Android app's browser", ANDROID.replace("Pixel 9", "Pixel 9; wv"), false],
    ["a computer", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36", false],
  ])("on %s", (_where, userAgent, opens) => {
    expect(canOpenMessages({ userAgent })).toBe(opens);
  });

  it("keeps every character of the message and the link", () => {
    const href = messagesHref("Is A & B likelier? 100% “yes” 🟩", "https://example.com/guess?a=1&b=2#x");
    expect(href).toMatch(/^sms:\?&body=[^&#\s]+$/);
    expect(decodeURIComponent(href.split("body=")[1])).toBe("Is A & B likelier? 100% “yes” 🟩\nhttps://example.com/guess?a=1&b=2#x");
  });
});
