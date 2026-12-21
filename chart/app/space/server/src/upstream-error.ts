// Upstream error wording (Tony Dec 20 2026 screenshot): a
// Bitunix 403 reached the chart as the raw Python exception
// ("urllib.error.HTTPError: HTTP Error 403: Forbidden") in a
// full-screen dim over a chart that was already painted.
// Core/privileged errors are implementation detail; everything
// user-facing goes through here so the chart can say what
// happened in plain words and keep the stale cache up.
// Core's own honest messages (e.g. a futures-only symbol with
// no spot candles) pass through untouched: they are written
// for Tony already and carry no exception plumbing.

const RAW_PLUMBING =
  /urllib|traceback|urlopen|socket|ssl\.|connectionpool|http\.client|File "|line \d+, in /i;

export function friendlyUpstreamError(
  error: unknown,
  fallback = "Couldn't reach Bitunix.",
): string {
  const raw =
    error instanceof Error
      ? error.message
      : typeof error === "string"
        ? error
        : "";
  const message = raw.trim();
  if (!message) return fallback;
  if (/\b403\b|forbidden/i.test(message)) {
    return "Bitunix refused the request (403).";
  }
  if (/\b429\b|too many requests|rate.?limit/i.test(message)) {
    return "Bitunix rate-limited the request (429).";
  }
  if (/timed?\s?out|timeout/i.test(message)) {
    return "Bitunix didn't answer in time.";
  }
  if (
    /name or service not known|nodename|getaddrinfo|connection refused|connection reset|network is unreachable|temporary failure in name resolution/i.test(
      message,
    )
  ) {
    return "Couldn't reach Bitunix.";
  }
  if (RAW_PLUMBING.test(message)) return fallback;
  // Strip a bare exception-class prefix ("ValueError: ...")
  // when what follows is a plain sentence core wrote.
  const stripped = message.replace(/^[A-Za-z_][\w.]*Error:\s*/, "");
  if (RAW_PLUMBING.test(stripped) || stripped.length > 200) return fallback;
  return stripped;
}
