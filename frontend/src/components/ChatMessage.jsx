import { useState } from "react";
import ReactMarkdown from "react-markdown";
import { money } from "../format.js";

function Citation({ c }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="citation">
      <button className="link" onClick={() => setOpen(!open)}>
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
  return (
    <div className={`msg ${m.role}${m.streaming ? " streaming" : ""}`}>
      {m.streaming && !m.content ? (
        <p className="status muted">{m.status}…</p>
      ) : m.role === "assistant" ? (
        <ReactMarkdown>{m.content}</ReactMarkdown>
      ) : (
        <p>{m.content}</p>
      )}

      {m.citations?.length > 0 && (
        <div className="sources">
          <strong>Sources</strong>
          <ul>
            {m.citations.map((c) => (
              <Citation key={c.index} c={c} />
            ))}
          </ul>
        </div>
      )}

      {m.role === "assistant" && m.latency_ms != null && (
        <div className="meta muted">
          {(m.latency_ms / 1000).toFixed(2)} s · {m.input_tokens ?? 0} in / {m.output_tokens ?? 0} out tokens · {money(m.cost_usd)}
          {m.rewritten_query && <> · searched: “{m.rewritten_query}”</>}
        </div>
      )}
    </div>
  );
}
