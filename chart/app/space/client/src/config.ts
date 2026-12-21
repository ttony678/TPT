// Chart config flags (Tony Dec 19 2026): flip a flag here and
// rebuild to enable/disable a feature; nothing else to touch.

// On-screen gesture debug log (Debug pill + panel + full-rate
// recording, debuglog.ts). Off hides all of it: no pill, no
// panel, no recording. Flip to true to bring it back exactly
// as before (pill toggles the panel, toggle persists). A
// one-off ?debug=1 (or legacy ?pickdebug=1) in the URL also
// enables it for that load without flipping this flag.
export const DEBUG_LOG_ENABLED = true;
