// Fetch paginated JSON results from a REST API using next-page cursor or page number.

import fs from "node:fs/promises";

export async function fetchAllPages(baseUrl, maxPages = 20) {
  const results = [];
  let page = 1;
  while (page <= maxPages) {
    const url = new URL(baseUrl);
    url.searchParams.set("page", String(page));
    const resp = await fetch(url);
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status} on page ${page}`);
    }
    const data = await resp.json();
    const items = Array.isArray(data) ? data : data.items || [];
    if (items.length === 0) break;
    results.push(...items);
    if (!data.nextPage) break;
    page += 1;
  }
  return results;
}

if (process.argv[2]) {
  const rows = await fetchAllPages(process.argv[2]);
  await fs.writeFile("output.json", JSON.stringify(rows, null, 2));
  console.log(`Saved ${rows.length} items to output.json`);
}
