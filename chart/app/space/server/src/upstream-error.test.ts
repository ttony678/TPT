// The Dec 20 2026 screenshot error must never reach the chart
// raw again; core's own honest messages still pass through.
import { describe, expect, test } from "bun:test";
import { friendlyUpstreamError } from "./upstream-error";

describe("friendlyUpstreamError", () => {
  test("urllib 403 becomes plain words, no plumbing", () => {
    const out = friendlyUpstreamError(
      new Error("urllib.error.HTTPError: HTTP Error 403: Forbidden"),
    );
    expect(out).toBe("Bitunix refused the request (403).");
    expect(out).not.toContain("urllib");
  });

  test("429, timeout, and DNS failures map to plain words", () => {
    expect(
      friendlyUpstreamError("urllib.error.HTTPError: HTTP Error 429: Too Many Requests"),
    ).toContain("rate-limited");
    expect(friendlyUpstreamError(new Error("The read operation timed out"))).toContain(
      "didn't answer in time",
    );
    expect(
      friendlyUpstreamError(
        "urllib.error.URLError: <urlopen error [Errno -2] Name or service not known>",
      ),
    ).toBe("Couldn't reach Bitunix.");
  });

  test("unknown raw plumbing falls back, never leaks", () => {
    expect(
      friendlyUpstreamError(
        'Traceback (most recent call last): File "analysis_chart.py", line 43, in fetch',
      ),
    ).toBe("Couldn't reach Bitunix.");
    expect(friendlyUpstreamError("")).toBe("Couldn't reach Bitunix.");
    expect(friendlyUpstreamError(null, "Nope.")).toBe("Nope.");
  });

  test("core honest messages pass through", () => {
    const honest =
      "1000PEPEUSDT trades on Bitunix futures, but has no Bitunix spot candles yet.";
    expect(friendlyUpstreamError(new Error(honest))).toBe(honest);
    expect(friendlyUpstreamError(new Error(`ValueError: ${honest}`))).toBe(honest);
  });
});
