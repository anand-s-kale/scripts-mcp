// Convert a CSV file into a formatted GitHub-flavored Markdown table.

import fs from "node:fs";

export function csvToMarkdown(csvText: string): string {
  const lines = csvText
    .trim()
    .split(/\r?\n/)
    .map((line) => line.split(",").map((cell) => cell.trim()));
  if (lines.length === 0) return "";
  const [header, ...rows] = lines;
  const headerLine = `| ${header.join(" | ")} |`;
  const sepLine = `| ${header.map(() => "---").join(" | ")} |`;
  const bodyLines = rows.map((row) => `| ${row.join(" | ")} |`);
  return [headerLine, sepLine, ...bodyLines].join("\n");
}

const inputPath = process.argv[2];
if (inputPath) {
  const raw = fs.readFileSync(inputPath, "utf8");
  console.log(csvToMarkdown(raw));
}
