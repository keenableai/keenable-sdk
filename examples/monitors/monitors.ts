import { Keenable } from "keenable";

const client = new Keenable();
const monitor = await client.monitors.create({
  search: { query: "New open-weights LLM releases" },
  minImportance: "notable",
  schedule: { interval: "6h" },
});
console.log("Created", monitor.id);
let after = process.env.LAST_DELIVERY_ID;
for (;;) {
  const page = await client.monitors.deliveries(monitor.id, { after });
  for (const delivery of page.data) {
    for (const result of delivery.results) console.log(result.title, result.url);
    after = delivery.id;
  }
  if (!page.hasMore) break;
}
