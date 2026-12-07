/**
 * Remark plugin: turn citation markers such as [1] or [2, 3] in an answer into links to "#cite-N".
 * Only numbers that have a source are linked, and code and existing links are left alone.
 */
export function remarkCitations({ indexes }) {
  const known = new Set(indexes);

  const split = (value) => {
    const parts = [];
    let last = 0;
    for (const match of value.matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
      const numbers = match[1].split(",").map(Number);
      if (!numbers.every((n) => known.has(n))) continue;
      if (match.index > last) parts.push({ type: "text", value: value.slice(last, match.index) });
      for (const n of numbers) {
        parts.push({ type: "link", url: `#cite-${n}`, children: [{ type: "text", value: `[${n}]` }] });
      }
      last = match.index + match[0].length;
    }
    if (last === 0) return null;
    if (last < value.length) parts.push({ type: "text", value: value.slice(last) });
    return parts;
  };

  const walk = (node) => {
    if (!node.children || node.type === "link" || node.type === "linkReference") return;
    node.children = node.children.flatMap((child) => {
      if (child.type === "text") return split(child.value) ?? [child];
      walk(child);
      return [child];
    });
  };

  return walk;
}
