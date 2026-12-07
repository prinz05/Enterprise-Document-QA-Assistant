import { useState } from "react";
import { api } from "../api.js";

const ThumbUp = () => (
  <path d="M7 10v11H3V10h4zm0 0 4-8a3 3 0 0 1 3 3v4h5.5a2 2 0 0 1 2 2.3l-1.4 8a2 2 0 0 1-2 1.7H7" />
);

const ThumbDown = () => (
  <path d="M17 14V3h4v11h-4zm0 0-4 8a3 3 0 0 1-3-3v-4H4.5a2 2 0 0 1-2-2.3l1.4-8a2 2 0 0 1 2-1.7H17" />
);

const icon = (Shape) => (
  <svg
    viewBox="0 0 24 24"
    width="14"
    height="14"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <Shape />
  </svg>
);

const CHOICES = [
  { value: "up", label: "Good answer", Shape: ThumbUp },
  { value: "down", label: "Bad answer", Shape: ThumbDown },
];

/** Thumbs up / down on an answer. Pressing the chosen one again takes the rating back. */
export default function FeedbackButtons({ messageId, initial = null, rate = api.rateAnswer }) {
  const [rating, setRating] = useState(initial);
  const [error, setError] = useState("");

  const choose = async (value) => {
    const previous = rating;
    const next = rating === value ? null : value;
    setRating(next); // show it at once; undo if the server says no
    setError("");
    try {
      await rate(messageId, next);
    } catch (e) {
      setRating(previous);
      setError(e.message || "Could not save your rating");
    }
  };

  return (
    <span className="feedback" role="group" aria-label="Rate this answer">
      {CHOICES.map(({ value, label, Shape }) => (
        <button
          key={value}
          type="button"
          className={`tiny rate${rating === value ? " chosen" : ""}`}
          aria-pressed={rating === value}
          aria-label={label}
          title={label}
          onClick={() => choose(value)}
        >
          {icon(Shape)}
        </button>
      ))}
      {rating && !error && <span className="muted feedback-thanks">Thanks for the feedback</span>}
      {error && (
        <span className="error-text" role="alert">
          {error}
        </span>
      )}
    </span>
  );
}
