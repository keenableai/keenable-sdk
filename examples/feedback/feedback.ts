// Rate a search, and its first result, with the requestId it returned.
// Run (Node 22.18+): npm install keenable && node feedback.ts

import { Keenable } from "keenable";

const keenable = new Keenable();

const results = await keenable.search("rust async runtimes");
if (results.requestId === undefined) throw new Error("the API sent no request_id to rate");

const found = results.results.length > 0;
const feedbackId = await keenable.feedback({ type: "search", id: results.requestId }, found ? "positive" : "negative", {
  results: found ? [{ position: 1, rating: "positive" }] : null,
  comment: found ? null : "No results for a common topic.",
});
console.log(feedbackId);
