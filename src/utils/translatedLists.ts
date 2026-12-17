import type { AihotBlock, AihotInlineNode, ReadingArticle } from '../types/news';

function hasMedia(parts: AihotInlineNode[] = []): boolean {
  return parts.some(node => node.photo || node.tag === 'img' || hasMedia(node.children));
}

// Match link labels only where the same words occur unambiguously in the translation.
// All of the original inline formatting and destinations remain in the English disclosure.
function translatedLine(text: string, source: AihotBlock): AihotInlineNode[] {
  const parts: AihotInlineNode[] = [];
  const heading = /^(?:[^：]{1,60}：)/u.exec(text);
  let start = 0;
  if (heading && ['strong', 'b'].includes(source.inline?.[0]?.tag ?? '')) {
    parts.push({ tag: 'strong', text: heading[0] });
    start = heading[0].length;
  }
  const links = (source.links ?? []).filter(link => link.text?.trim() && link.url)
    .map(link => ({ ...link, at: text.indexOf(link.text) }))
    .sort((a,b) => a.at - b.at || b.text.length - a.text.length);
  for (const link of links) {
    if (link.at < start || link.at !== text.lastIndexOf(link.text)) continue;
    if (start < link.at) parts.push({ text: text.slice(start, link.at) });
    parts.push({ tag: 'a', text: link.text, url: link.url });
    start = link.at + link.text.length;
  }
  if (start < text.length) parts.push({ text: text.slice(start) });
  return parts;
}

/** Older approved translations sometimes copied the English list layout verbatim.
 * Adapt only a simple one-paragraph match, leaving both signed artifacts untouched. */
export function readerBlocks(article: ReadingArticle): AihotBlock[] {
  const body = article.bodyBlocks ?? [];
  const source = article.originalBodyBlocks;
  if (!article.translationByline || !source || source.length !== body.length ||
      !['zh', 'zh-CN'].includes(article.bodyLanguage ?? '')) return body;
  return body.map((block, i) => {
    const original = source[i];
    if (block.kind !== 'list' || original?.kind !== 'list' || !block.entries?.length ||
        block.entries.length !== block.items?.length || block.entries.length !== original.entries?.length ||
        block.items.length !== original.items?.length) return block;
    const entries = block.entries.map((entry, j) => {
      const translated = block.items![j];
      const line = entry.blocks?.[0];
      if (typeof translated !== 'string' || !/[\u3400-\u9fff]/u.test(translated) ||
          translated === original.items![j] || entry.blocks?.length !== 1 ||
          line?.kind !== 'paragraph' || !line.text || line.photo || line.blocks?.length ||
          hasMedia(line.inline) || hasMedia(entry.inline) ||
          JSON.stringify(entry) !== JSON.stringify(original.entries![j])) return entry;
      return { blocks: [{ ...line, text: translated, inline: translatedLine(translated, line) }] };
    });
    return { ...block, entries };
  });
}
