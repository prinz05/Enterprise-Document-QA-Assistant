import { useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { remarkCitations } from "../citations.js";
import { money } from "../format.js";
import CopyButton from "./CopyButton.jsx";
import FeedbackButtons from "./FeedbackButtons.jsx";
import StatusText from "./StatusText.jsx";

function Citation({ c, open, onToggle, itemRef }) {
  return (
    <li className="citation" ref={itemRef}>
      <button className="link" aria-expanded={open} onClick={onToggle}>
        [{c.index}] {c.source}
        {c.page ? `, p. ${c.page}` : ""}
        {c.score != null && <small className="muted"> · score {c.score.toFixed(2)}</small>}
      </button>
      {open && <blockquote>{c.snippet}</blockquote>}
    </li>
  );
}

export default function ChatMessage({ message }) {
  const m = message;
  const [openSources, setOpenSources] = useState(() => new Set());
  const sourceRefs = useRef({});
  const citations = m.citations ?? [];

  const setSource = (index, open) =>
    setOpenSources((current) => {
      const next = new Set(current);
      if (open) next.add(index);
      else next.delete(index);
      return next;
    });

  // A [n] marker in the answer opens that source and brings it into view.
  const showSource = (index) => {
    setSource(index, true);
    sourceRefs.current[index]?.scrollIntoView({ block: "nearest" });
  };

  const components = {
    a({ href, title, children }) {
      if (!href?.startsWith("#cite-")) {
        return (
          <a href={href} title={title}>
            {children}
          </a>
        );
      }
      const index = Number(href.slice("#cite-".length));
      const source = citations.find((c) => c.index === index);
      return (
        <button type="button" className="cite-marker" title={source?.source} onClick={() => showSource(index)}>
          {children}
        </button>
      );
    },
    // Wide tables scroll inside the message instead of stretching it.
    table({ children }) {
      return (
        <div className="table-scroll">
          <table>{children}</table>
        </div>
      );
    },
  };

  return (
    <div className={`msg ${m.role}${m.streaming ? " streaming" : ""}`}>
      {m.streaming && !m.content ? (
        <p className="status muted">
          <StatusText text={`${m.status}…`} />
        </p>
      ) : m.role === "assistant" ? (
        <ReactMarkdown
          remarkPlugins={[
            [remarkGfm, { singleTilde: false }], // "~5 to ~10" must not become struck-through text
            [remarkCitations, { indexes: citations.map((c) => c.index) }],
          ]}
          components={components}
        >
          {m.content}
        </ReactMarkdown>
      ) : (
        <p>{m.content}</p>
      )}

      {citations.length > 0 && (
        <div className="sources">
          <strong>Sources</strong>
          <ul>
            {citations.map((c) => (
              <Citation
                key={c.index}
                c={c}
                open={openSources.has(c.index)}
                onToggle={() => setSource(c.index, !openSources.has(c.index))}
                itemRef={(element) => {
                  sourceRefs.current[c.index] = element;
                }}
              />
            ))}
          </ul>
        </div>
      )}

      {m.role === "assistant" && !m.streaming && m.content && (
        <div className="msg-actions">
          <CopyButton text={m.content} />
          {m.id && <FeedbackButtons messageId={m.id} initial={m.rating ?? null} />}
        </div>
      )}

      {m.role === "assistant" && m.latency_ms != null && (
        <div className="meta muted">
          {(m.latency_ms / 1000).toFixed(2)} s · {m.input_tokens ?? 0} in / {m.output_tokens ?? 0} out tokens ·{" "}
          {money(m.cost_usd)}
          {m.rewritten_query && <> · searched: “{m.rewritten_query}”</>}
        </div>
      )}
    </div>
  );
}
