// Rate a search, and its first result, with the id it returned.
// Run (Node 22.18+): npm install keenable && node feedback.ts

import { Keenable } from "keenable";

const keenable = new Keenable();

const results = await keenable.search("rust async runtimes");
if (results.id === undefined) throw new Error("the API sent no id to rate");

const first = results.results[0]?.id;
const found = first !== undefined;
const feedbackId = await keenable.feedback({ type: "search", id: results.id }, found ? "positive" : "negative", {
  results: found ? [{ id: first, rating: "positive" }] : null,
  comment: found ? null : "No results for a common topic.",
});
console.log(feedbackId);
