/** Decode the payload of a JWT without verifying it. Only for pre-filling the form: the server checks the token. */
function decodePayload(token) {
  try {
    const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(atob(part.padEnd(part.length + ((4 - (part.length % 4)) % 4), "=")));
  } catch {
    return null;
  }
}

/** Reads one emailed-link parameter (`verify`, `reset`) from a query string, or null. */
export function readLinkToken(search, name) {
  return new URLSearchParams(search).get(name) || null;
}

/** Reads `?invite=TOKEN` from a URL query string: { token, email } or null. */
export function readInvite(search) {
  const token = new URLSearchParams(search).get("invite");
  if (!token) return null;
  const payload = decodePayload(token);
  return { token, email: typeof payload?.sub === "string" ? payload.sub : "" };
}
