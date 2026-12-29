import { For, Match, Switch, createMemo, type JSX } from "solid-js";

import { safeExternalUrl } from "../../lib/safeUrl";

type Block =
  | { type: "p"; lines: string[] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] };

const INLINE_TOKEN_RE = /`([^`]+)`|\*\*([^*]+)\*\*|\*([^*]+)\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;

function renderInline(value: string): JSX.Element[] {
  const nodes: JSX.Element[] = [];
  let lastIndex = 0;

  for (const match of value.matchAll(INLINE_TOKEN_RE)) {
    const start = match.index ?? 0;
    if (start > lastIndex) {
      nodes.push(value.slice(lastIndex, start));
    }

    if (match[1] !== undefined) {
      nodes.push(<code>{match[1]}</code>);
    } else if (match[2] !== undefined) {
      nodes.push(<strong>{match[2]}</strong>);
    } else if (match[3] !== undefined) {
      nodes.push(<em>{match[3]}</em>);
    } else if (match[4] !== undefined && match[5] !== undefined) {
      const href = safeExternalUrl(match[5]);
      if (href) {
        nodes.push(
          <a href={href} target="_blank" rel="noopener noreferrer">
            {match[4]}
          </a>,
        );
      } else {
        nodes.push(match[0]);
      }
    }

    lastIndex = start + match[0].length;
  }

  if (lastIndex < value.length) {
    nodes.push(value.slice(lastIndex));
  }

  return nodes;
}

function parseBlocks(value: string): Block[] {
  const lines = value.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  let unordered: string[] = [];
  let ordered: string[] = [];

  const flushParagraph = () => {
    if (paragraph.length === 0) return;
    blocks.push({ type: "p", lines: paragraph });
    paragraph = [];
  };

  const flushUnordered = () => {
    if (unordered.length === 0) return;
    blocks.push({ type: "ul", items: unordered });
    unordered = [];
  };

  const flushOrdered = () => {
    if (ordered.length === 0) return;
    blocks.push({ type: "ol", items: ordered });
    ordered = [];
  };

  for (const rawLine of lines) {
    const line = rawLine.trim();
    const unorderedMatch = line.match(/^[-*]\s+(.+)$/);
    const orderedMatch = line.match(/^\d+\.\s+(.+)$/);

    if (!line) {
      flushParagraph();
      flushUnordered();
      flushOrdered();
      continue;
    }

    if (unorderedMatch) {
      flushParagraph();
      flushOrdered();
      unordered.push(unorderedMatch[1]);
      continue;
    }

    if (orderedMatch) {
      flushParagraph();
      flushUnordered();
      ordered.push(orderedMatch[1]);
      continue;
    }

    flushUnordered();
    flushOrdered();
    paragraph.push(line);
  }

  flushParagraph();
  flushUnordered();
  flushOrdered();

  return blocks;
}

type MarkdownProps = {
  content?: string | null;
  class?: string;
};

export function Markdown(props: MarkdownProps) {
  const blocks = createMemo(() => parseBlocks(props.content?.trim() ?? ""));

  return (
    <div class={props.class}>
      <For each={blocks()}>
        {(block) => (
          <Switch>
            <Match when={block.type === "p"}>
              <p>
                <For each={(block as Extract<Block, { type: "p" }>).lines}>
                  {(line, index) => (
                    <>
                      {index() > 0 && <br />}
                      {renderInline(line)}
                    </>
                  )}
                </For>
              </p>
            </Match>
            <Match when={block.type === "ul"}>
              <ul>
                <For each={(block as Extract<Block, { type: "ul" }>).items}>
                  {(item) => <li>{renderInline(item)}</li>}
                </For>
              </ul>
            </Match>
            <Match when={block.type === "ol"}>
              <ol>
                <For each={(block as Extract<Block, { type: "ol" }>).items}>
                  {(item) => <li>{renderInline(item)}</li>}
                </For>
              </ol>
            </Match>
          </Switch>
        )}
      </For>
    </div>
  );
}
