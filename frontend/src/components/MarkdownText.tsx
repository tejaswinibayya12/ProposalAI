import type { ReactNode } from "react";

function inline(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*]+\*|_[^_]+_)/g;
  let start = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text))) {
    if (match.index > start) parts.push(text.slice(start, match.index));
    const token = match[0];
    const content = token.slice(token.startsWith("**") || token.startsWith("__") ? 2 : 1,
      token.startsWith("**") || token.startsWith("__") ? -2 : -1);
    if (token.startsWith("**") || token.startsWith("__")) {
      parts.push(<strong key={match.index}>{content}</strong>);
    } else if (token.startsWith("`")) {
      parts.push(<code key={match.index} className="rounded bg-slate-200 px-1 py-0.5 font-mono text-[0.9em]">{content}</code>);
    } else {
      parts.push(<em key={match.index}>{content}</em>);
    }
    start = match.index + token.length;
  }
  if (start < text.length) parts.push(text.slice(start));
  return parts;
}

function isBlockStart(line: string) {
  return /^#{1,6}\s/.test(line) || /^```/.test(line) || /^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line);
}

export default function MarkdownText({ text }: { text: string }) {
  const lines = text.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }

    if (line.startsWith("```")) {
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].startsWith("```")) {
        code.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      blocks.push(<pre key={`code-${index}`} className="overflow-x-auto rounded bg-slate-900 p-2 text-xs text-slate-50"><code>{code.join("\n")}</code></pre>);
      continue;
    }

    const heading = /^(#{1,6})\s+(.+)$/.exec(line);
    if (heading) {
      const level = Math.min(heading[1].length, 4);
      const className = "font-semibold leading-snug text-slate-900";
      const content = inline(heading[2]);
      blocks.push(level === 1 ? <h3 key={index} className={`text-base ${className}`}>{content}</h3>
        : level === 2 ? <h4 key={index} className={`text-sm ${className}`}>{content}</h4>
          : <h5 key={index} className={`text-sm ${className}`}>{content}</h5>);
      index += 1;
      continue;
    }

    const unordered = /^\s*[-*+]\s+(.+)$/.exec(line);
    const ordered = /^\s*\d+[.)]\s+(.+)$/.exec(line);
    if (unordered || ordered) {
      const items: ReactNode[] = [];
      const isOrdered = Boolean(ordered);
      while (index < lines.length) {
        const item = isOrdered
          ? /^\s*\d+[.)]\s+(.+)$/.exec(lines[index])
          : /^\s*[-*+]\s+(.+)$/.exec(lines[index]);
        if (!item) break;
        items.push(<li key={index}>{inline(item[1])}</li>);
        index += 1;
      }
      blocks.push(isOrdered
        ? <ol key={`list-${index}`} className="list-decimal space-y-0.5 pl-5">{items}</ol>
        : <ul key={`list-${index}`} className="list-disc space-y-0.5 pl-5">{items}</ul>);
      continue;
    }

    const paragraph = [line];
    index += 1;
    while (index < lines.length && lines[index].trim() && !isBlockStart(lines[index])) {
      paragraph.push(lines[index]);
      index += 1;
    }
    blocks.push(<p key={`paragraph-${index}`}>{inline(paragraph.join(" "))}</p>);
  }

  return <div className="chat-markdown break-words text-sm leading-6">{blocks}</div>;
}
