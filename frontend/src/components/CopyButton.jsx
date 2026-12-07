import { useEffect, useState } from "react";

/** Copies text to the clipboard. Hidden where the browser offers no clipboard (plain http on another machine). */
export default function CopyButton({ text }) {
  const [label, setLabel] = useState("Copy");

  useEffect(() => {
    if (label === "Copy") return undefined;
    const timer = setTimeout(() => setLabel("Copy"), 2000);
    return () => clearTimeout(timer);
  }, [label]);

  if (!globalThis.navigator?.clipboard) return null;

  const copy = () =>
    navigator.clipboard.writeText(text).then(
      () => setLabel("Copied"),
      () => setLabel("Copy failed"),
    );

  return (
    <button type="button" className="tiny" onClick={copy}>
      {label}
    </button>
  );
}
