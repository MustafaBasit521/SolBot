// Feature flags.
//
// RESEARCH_FEATURES_ENABLED gates the research-only parts inherited from
// SolBot that are out of scope for the Lumen campus pilot: the
// Environmental check-in, the eco-anxiety article and the
// "Environmental thread" card in chat (and any future multimodal /
// vision / environment work). They are hidden, not deleted, so the
// research thread can be switched back on without re-building anything.
//
// Off by default: the flag is on only when the build sets
// VITE_ENABLE_RESEARCH_FEATURES=true exactly. A missing, empty or
// misspelled value keeps the pilot build clean. Vite reads this at build
// time, so changing it needs a dev-server restart / rebuild.
export const RESEARCH_FEATURES_ENABLED = import.meta.env.VITE_ENABLE_RESEARCH_FEATURES === "true";
