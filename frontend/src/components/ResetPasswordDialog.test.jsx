import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import ResetPasswordDialog from "./ResetPasswordDialog.jsx";

describe("ResetPasswordDialog", () => {
  it("renders masked password fields for the chosen user", () => {
    const html = renderToString(<ResetPasswordDialog email="a@b.co" onSubmit={() => {}} onClose={() => {}} />);
    expect(html).toContain("a@b.co");
    expect(html).toContain('type="password"');
    expect(html).toContain("Repeat new password");
  });
});
