/** Reads one emailed-link parameter (`invite`, `verify`, `reset`) from a query string, or null. */
export function readLinkToken(search, name) {
  return new URLSearchParams(search).get(name) || null;
}
