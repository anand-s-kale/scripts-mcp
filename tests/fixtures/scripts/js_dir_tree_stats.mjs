// Walk a directory tree and summarize file count and total bytes per extension.

import fs from "node:fs/promises";
import path from "node:path";

export async function collectStats(rootDir) {
  const stats = new Map();
  async function walk(dir) {
    const entries = await fs.readdir(dir, { withFileTypes: true });
    for (const entry of entries) {
      if (entry.name === "node_modules" || entry.name === ".git") continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        await walk(full);
      } else if (entry.isFile()) {
        const info = await fs.stat(full);
        const ext = path.extname(entry.name).toLowerCase() || "(none)";
        const cur = stats.get(ext) || { count: 0, bytes: 0 };
        cur.count += 1;
        cur.bytes += info.size;
        stats.set(ext, cur);
      }
    }
  }
  await walk(rootDir);
  return Object.fromEntries(stats.entries());
}

const target = process.argv[2] || ".";
console.log(JSON.stringify(await collectStats(target), null, 2));
