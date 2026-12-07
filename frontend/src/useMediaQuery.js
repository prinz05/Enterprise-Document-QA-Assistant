import { useEffect, useState } from "react";

const match = (query) => globalThis.window?.matchMedia?.(query);

/** Whether a CSS media query matches, kept up to date when the system setting changes. */
export function useMediaQuery(query) {
  const [matches, setMatches] = useState(() => match(query)?.matches ?? false);

  useEffect(() => {
    const list = match(query);
    if (!list) return undefined;
    const update = () => setMatches(list.matches);
    update();
    list.addEventListener("change", update);
    return () => list.removeEventListener("change", update);
  }, [query]);

  return matches;
}
