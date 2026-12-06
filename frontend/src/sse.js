/**
 * Incremental Server-Sent Events parser. Feed it text as it arrives; it returns the JSON payload of
 * every complete event and keeps any partial event buffered for the next call.
 */
export function createSseParser() {
  let buffer = "";
  return {
    push(text) {
      buffer += text;
      const events = [];
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const data = block
          .split("\n")
          .filter((line) => line.startsWith("data: "))
          .map((line) => line.slice(6))
          .join("\n");
        if (data) events.push(JSON.parse(data));
      }
      return events;
    },
  };
}
