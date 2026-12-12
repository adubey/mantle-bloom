// Messages with light markup (#1225).

import type { ReactNode } from "react";
import { t, type MessageKey } from "./i18n";

// A message with light markup: [text](url) is a link that opens in a new tab and *text* is a
// title in italics. Everything else is plain text, so a translator cannot break the page.
const MARKUP = /\[([^\]]+)\]\((https:\/\/[^)\s]+)\)|\*([^*]+)\*/g;

function richParts(message: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let from = 0;
  for (const match of message.matchAll(MARKUP)) {
    if (match.index > from) parts.push(message.slice(from, match.index));
    if (match[2]) parts.push(<a key={match.index} href={match[2]} target="_blank" rel="noopener noreferrer">{match[1]}</a>);
    else parts.push(<cite key={match.index}>{match[3]}</cite>);
    from = match.index + match[0].length;
  }
  if (from < message.length) parts.push(message.slice(from));
  return parts;
}

export function Rich({ id, params }: { id: MessageKey; params?: Record<string, string | number> }) {
  return <>{richParts(t(id, params))}</>;
}
