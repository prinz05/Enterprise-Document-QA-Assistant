import { useTheme } from "../theme.js";
import { useMediaQuery } from "../useMediaQuery.js";
import Aurora from "../vendor/react-bits/Aurora.jsx";

const COLORS = ["#2f5bea", "#7b5cf0", "#2fb4ea"];

/** Soft moving colour behind the sign-in card. Left out entirely when reduced motion is requested. */
export default function AuthBackdrop() {
  const dark = useTheme() === "dark";
  if (useMediaQuery("(prefers-reduced-motion: reduce)")) return null;

  return (
    <div className="auth-backdrop" aria-hidden="true">
      <Aurora
        colorStops={COLORS}
        lightMode={!dark}
        opacity={dark ? 0.55 : 0.45}
        speed={0.6}
        mouseInteraction={false}
        dpr={0.5}
      />
    </div>
  );
}
