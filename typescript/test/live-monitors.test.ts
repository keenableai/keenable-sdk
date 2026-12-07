import { it, expect } from "vitest";
import { Keenable } from "../src/index.js";
it("sends a flat v2 create and maps the delivery cursor and match fields", async () => {
  const client = new Keenable({
    apiKey: "test",
    fetch: async (url, init) => {
      if (init?.method === "POST") {
        expect(String(url)).toMatch(/\/v2\/monitors$/);
        expect(JSON.parse(String(init.body))).toEqual({
          query: "banks",
          max_matches: 5,
          metadata: { My_Key: "x" },
        });
        return Response.json({ id: "m", query: "banks" });
      }
      expect(String(url)).toMatch(/\/v2\/monitors\/m\/deliveries\?after=1$/);
      return Response.json({
        data: [{ id: "2", matches: [{ published_at: "today" }] }],
        has_more: false,
      });
    },
  });
  expect(
    (
      await client.monitors.create({
        query: "banks",
        maxMatches: 5,
        metadata: { My_Key: "x" },
      })
    ).id,
  ).toBe("m");
  expect(
    (await client.monitors.deliveries("m", { after: "1" })).data[0]?.matches[0]?.publishedAt,
  ).toBe("today");
});
