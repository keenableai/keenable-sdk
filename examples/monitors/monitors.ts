import { Keenable } from "keenable";

const client = new Keenable();
const monitor = await client.monitors.create({
  search: { query: "Data breaches and zero-day exploits" },
  minImportance: "notable",
  schedule: "live",
});
console.log("Created", monitor.id);
let after = process.env.LAST_DELIVERY_ID;
for (;;) {
  const page = await client.monitors.deliveries(monitor.id, { after });
  for (const delivery of page.data) {
    for (const result of delivery.results) console.log(result.title, result.url);
    let cursor = delivery.nextCursor;
    while (cursor) {
      const rest = await client.monitors.deliveryPage(monitor.id, delivery.id, cursor);
      for (const result of rest.results) console.log(result.title, result.url);
      cursor = rest.nextCursor;
    }
    after = delivery.id;
  }
  if (!page.hasMore) break;
}
