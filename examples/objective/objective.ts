// Pass the goal behind a search as `objective`, and keep `query` short.
// Run (Node 22.18+): npm install keenable && node objective.ts

import { Keenable } from "keenable";

const keenable = new Keenable();

const results = await keenable.search("vercel pro seat price", {
  objective:
    "I am comparing hosting costs for a 5-person team; " +
    "need the current per-seat price, not older blog posts.",
});

for (const result of results) console.log(`${result.url}\n  ${result.title}`);
