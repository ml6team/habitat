// The WebSocket client: the only network code in the frontend. It parses messages and hands
// them on; folding happens in the pure reducer.
import type { Envelope } from "../domain/types";

export interface StreamOptions {
  readonly speed: number;
  readonly fromSeq: number;
  readonly onEnvelope: (envelope: Envelope) => void;
  readonly onClose: (reason: string) => void;
}

export function streamUrl(
  location: Location,
  speed: number,
  fromSeq: number,
  apiOrigin?: string,
): string {
  const base = apiOrigin ? new URL(apiOrigin) : new URL(location.href);
  const protocol = base.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${base.host}/api/stream?speed=${speed}&from_seq=${fromSeq}`;
}

export function openStream(url: string, options: StreamOptions): () => void {
  const socket = new WebSocket(url);
  socket.onmessage = (message: MessageEvent<string>) => {
    options.onEnvelope(JSON.parse(message.data) as Envelope);
  };
  socket.onclose = (event) => options.onClose(event.reason || "stream ended");
  return () => socket.close();
}
