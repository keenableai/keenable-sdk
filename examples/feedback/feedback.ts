// Rate a search, and its first result, with the id it returned.
// Run (Node 22.18+): npm install keenable && node feedback.ts

import { Keenable } from "keenable";

const keenable = new Keenable();

const results = await keenable.search("rust async runtimes");
if (results.id === undefined) throw new Error("the API sent no id to rate");

const found = results.results.length > 0;
const feedbackId = await keenable.feedback({ type: "search", id: results.id }, found ? "positive" : "negative", {
  results: found ? [{ position: 1, rating: "positive" }] : null,
  comment: found ? null : "No results for a common topic.",
});
console.log(feedbackId);
