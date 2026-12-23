/* Pure helpers for selecting up to 4 active characters (group scenes). */

export function toggleCast(selected, id, max = 4) {
  const cur = Array.isArray(selected) ? selected.slice() : [];
  if (cur.includes(id)) return cur.filter((x) => x !== id);
  if (cur.length >= max) return cur;
  return [...cur, id];
}

export function castNames(characters, ids) {
  const byId = new Map();
  for (const c of characters || []) {
    if (c && c.id) byId.set(c.id, c);
  }
  const names = [];
  for (const id of ids || []) {
    const c = byId.get(id);
    if (c && c.name) names.push(c.name);
  }
  return names.join(" + ");
}
