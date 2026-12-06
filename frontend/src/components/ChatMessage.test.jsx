import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import ChatMessage from "./ChatMessage.jsx";

const assistant = (content, extra = {}) => ({ role: "assistant", content, ...extra });

describe("ChatMessage", () => {
  it("renders the markdown in an answer", () => {
    const html = renderToString(
      <ChatMessage message={assistant("You get **20 days**.\n\n- carry over 5\n- forfeit the rest\n\n`HR-HBK-001`")} />,
    );
    expect(html).toContain("<strong>20 days</strong>");
    expect(html).toContain("<li>carry over 5</li>");
    expect(html).toContain("<code>HR-HBK-001</code>");
  });

  it("does not turn raw HTML in an answer into live markup", () => {
    const html = renderToString(<ChatMessage message={assistant('Hi <img src=x onerror="alert(1)"> <script>alert(2)</script>')} />);
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<script");
  });

  it("shows sources as buttons with the file name and page", () => {
    const citations = [{ index: 1, source: "handbook.pdf", page: 4, score: 0.91, snippet: "text" }];
    const html = renderToString(<ChatMessage message={assistant("Answer [1]", { citations })} />);
    expect(html).toContain("Sources");
    expect(html).toContain("handbook.pdf");
    expect(html).toContain("p. 4");
  });

  it("shows a user's own question as plain text", () => {
    const html = renderToString(<ChatMessage message={{ role: "user", content: "**not bold**" }} />);
    expect(html).toContain("**not bold**");
    expect(html).not.toContain("<strong>");
  });
});
