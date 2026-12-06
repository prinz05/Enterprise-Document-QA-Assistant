import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import AuthScreen from "./AuthScreen.jsx";

function renderAt(search) {
  globalThis.window = { location: { search, pathname: "/" }, history: { replaceState() {} } };
  return renderToString(<AuthScreen onSignedIn={() => {}} />);
}

afterEach(() => delete globalThis.window);

describe("AuthScreen first render", () => {
  it("shows the sign-in form", () => {
    const html = renderAt("");
    expect(html).toContain("Sign in");
    expect(html).toContain("Forgot your password?");
  });

  it("opens the reset form from an emailed link", () => {
    const html = renderAt("?reset=abc");
    expect(html).toContain("Set new password");
    expect(html).not.toContain("Forgot your password?");
  });

  it("opens sign-up from an invitation link", () => {
    expect(renderAt("?invite=garbage")).toContain("Create account");
  });

  it("renders for a verification link", () => {
    expect(renderAt("?verify=abc")).toContain("Sign in");
  });
});
