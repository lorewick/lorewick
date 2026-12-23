/* Lorewick — pure in-browser history search.
   Every word of the query must appear in a message (AND), case-insensitive
   for Latin and Cyrillic. No DOM, no dependencies — UI code calls this and
   renders the returned snippets with textContent/el(). */

const SNIPPET_LEN = 120;
const SNIPPET_BEFORE = 40;

function makeSnippet(content, lower, tokens) {
  let pos = -1;
  let firstWord = "";
  for (const tok of tokens) {
    const at = lower.indexOf(tok);
    if (at !== -1 && (pos === -1 || at < pos)) {
      pos = at;
      firstWord = tok;
    }
  }
  if (pos === -1 || content.length <= SNIPPET_LEN) return content;
  const start = Math.max(0, pos - SNIPPET_BEFORE);
  let end = Math.min(content.length, start + SNIPPET_LEN);
  if (end < pos + firstWord.length) {
    end = Math.min(content.length, pos + firstWord.length + 20);
  }
  const piece = content.slice(start, end);
  return (start > 0 ? "…" : "") + piece + (end < content.length ? "…" : "");
}

export function searchHistory(history, query, limit = 50) {
  const q = String(query ?? "").trim();
  if (!q) return [];
  const max = Number.isFinite(Number(limit)) ? Math.max(0, Math.floor(Number(limit))) : 50;
  if (max === 0) return [];
  const tokens = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!tokens.length) return [];
  const out = [];
  const list = Array.isArray(history) ? history : [];
  for (let i = 0; i < list.length && out.length < max; i++) {
    const m = list[i];
    if (!m || typeof m !== "object" || typeof m.content !== "string") continue;
    const content = m.content;
    const lower = content.toLowerCase();
    if (!tokens.every((tok) => lower.includes(tok))) continue;
    out.push({
      id: m.id ?? "",
      index: i,
      role: m.role || "",
      content,
      snippet: makeSnippet(content, lower, tokens),
    });
  }
  return out;
}
