import { useTheme } from "../theme.js";
import { useMediaQuery } from "../useMediaQuery.js";
import ShinyText from "../vendor/react-bits/ShinyText.jsx";

/** The "Searching documents…" line, with a passing shine unless reduced motion is requested. */
export default function StatusText({ text }) {
  const dark = useTheme() === "dark";
  if (useMediaQuery("(prefers-reduced-motion: reduce)")) return text;

  // The component needs real colour values, not CSS variables: these mirror --muted and --text / --accent.
  return (
    <ShinyText text={text} color={dark ? "#9aa3b2" : "#6b7280"} shineColor={dark ? "#ffffff" : "#2f5bea"} speed={1.6} />
  );
}
