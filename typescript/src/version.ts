// Replaced at build time with the version from package.json, so a release
// cannot ship a version (or User-Agent) that disagrees with the published
// package.
declare const __VERSION__: string;

/** This package's version, as published to npm; "0.0.0-dev" when run from source. */
export const VERSION: string = typeof __VERSION__ === "string" ? __VERSION__ : "0.0.0-dev";
