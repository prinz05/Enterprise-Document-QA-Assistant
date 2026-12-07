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
    const html = renderToString(
      <ChatMessage message={assistant('Hi <img src=x onerror="alert(1)"> <script>alert(2)</script>')} />,
    );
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

  it("renders tables", () => {
    const html = renderToString(<ChatMessage message={assistant("| Level | Days |\n|---|---|\n| Junior | 20 |")} />);
    expect(html).toContain("<table>");
    expect(html).toContain("<td>Junior</td>");
  });

  it("does not strike through text between single tildes", () => {
    const html = renderToString(<ChatMessage message={assistant("Takes ~5 to ~10 days")} />);
    expect(html).not.toContain("<del>");
  });

  it("turns citation markers into buttons, including grouped ones", () => {
    const citations = [1, 2].map((index) => ({ index, source: `doc${index}.pdf`, snippet: "text" }));
    const html = renderToString(<ChatMessage message={assistant("Yes [1][2]. Also [1, 2].", { citations })} />);
    expect(html.match(/class="cite-marker"/g)).toHaveLength(4);
    expect(html).toContain('title="doc2.pdf"');
  });

  it("leaves markers alone when they have no source, or are in code or a link", () => {
    const citations = [{ index: 1, source: "doc.pdf", snippet: "text" }];
    const content = "See [7], `items[1]` and [the [1] guide](https://example.com).";
    const html = renderToString(<ChatMessage message={assistant(content, { citations })} />);
    expect(html).not.toContain("cite-marker");
    expect(html).toContain("[7]");
    expect(html).toContain("<code>items[1]</code>");
    expect(html).toContain('href="https://example.com"');
  });

  it("offers thumbs up and down on a saved answer, showing the stored rating", () => {
    const html = renderToString(<ChatMessage message={assistant("Answer", { id: "m1", rating: "down" })} />);
    expect(html).toContain('aria-label="Good answer"');
    expect(html).toContain('class="tiny rate chosen" aria-pressed="true" aria-label="Bad answer"');
    expect(html).toContain('aria-pressed="false" aria-label="Good answer"');
    expect(html).toContain("Thanks for the feedback");
  });

  it("offers no rating while an answer is still streaming or not yet saved", () => {
    const streaming = renderToString(<ChatMessage message={assistant("Part", { id: "pending-1", streaming: true })} />);
    const unsaved = renderToString(<ChatMessage message={assistant("Answer")} />);
    expect(streaming).not.toContain("Good answer");
    expect(unsaved).not.toContain("Good answer");
  });

  it("shows a user's own question as plain text", () => {
    const html = renderToString(<ChatMessage message={{ role: "user", content: "**not bold**" }} />);
    expect(html).toContain("**not bold**");
    expect(html).not.toContain("<strong>");
  });
});
