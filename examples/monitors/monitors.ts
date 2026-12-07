import { Keenable } from "keenable";

const client = new Keenable();
const monitor = await client.monitors.create({
  query: "New open-weights LLM releases", importance: "notable", schedule: { every: "6h" },
});
console.log("Created", monitor.id);
let after = process.env.LAST_DELIVERY_ID;
for (;;) {
  const page = await client.monitors.deliveries(monitor.id, { after });
  for (const delivery of page.data) {
    for (const match of delivery.matches) console.log(match.title, match.url);
    after = delivery.id;
  }
  if (!page.hasMore) break;
}
