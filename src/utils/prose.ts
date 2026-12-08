/**
 * Pure text normalization, sentence deduplication, concise abstract building,
 * and natural paragraph segmentation for Chinese/English editorial news.
 *
 * Strict anti-fabrication guarantee:
 * - Never invents facts, words, or prose from a title alone.
 * - Only removes verbatim/near-verbatim duplicate sentences and cleans crawler spacing.
 */

const CJK_CHAR = /[\u3400-\u9fff\uf900-\ufaff]/;

export function normalizeCompareText(value?: string): string {
  if (!value) return '';
  return value
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\s\u200b-\u200d\ufeff]/g, '')
    .replace(/[，。！？、；：“”‘’（）()【】[\]《》〈〉「」『』—–\-·.,!?;:'"`~|\\/]+/g, '');
}

/**
 * Clean accidental crawler spaces inserted between CJK characters (e.g. "美国银行 策略师",
 * "SpaceX与 特斯拉 的") while preserving valid spaces between Latin words/numbers.
 */
export function cleanNewsSpacing(text: string): string {
  if (!text) return '';
  let out = text.replace(/\r\n?/g, '\n').replace(/[ \t\u00a0]+/g, ' ');
  // Remove spaces between two CJK characters (run twice for chains like "与 特 斯 拉 的")
  for (let i = 0; i < 3; i++) {
    out = out.replace(/([\u3400-\u9fff\uf900-\ufaff])[ ]+([\u3400-\u9fff\uf900-\ufaff])/g, '$1$2');
    // Remove space between CJK punctuation and CJK/Latin
    out = out.replace(/([，。！？；：、（）【】《》“”‘’])[ ]+/g, '$1');
    out = out.replace(/[ ]+([，。！？；：、（）【】《》”’])/g, '$1');
  }
  return out.trim();
}

/**
 * Split a single block of prose into sentences without breaking decimals, abbreviations,
 * or quoted closings.
 */
export function splitSentences(block: string): string[] {
  const cleaned = cleanNewsSpacing(block);
  if (!cleaned) return [];

  const sentences: string[] = [];
  let start = 0;
  const len = cleaned.length;

  for (let i = 0; i < len; i++) {
    const ch = cleaned[i];
    const next = cleaned[i + 1] ?? '';

    const isCjkEnd = ch === '。' || ch === '！' || ch === '？';
    const isLatinEnd =
      (ch === '.' || ch === '!' || ch === '?') &&
      (next === '' || /\s/.test(next)) &&
      // Avoid breaking on decimal numbers (5.5), initials (U.S.), or common abbreviations
      !(i > 0 && /\d/.test(cleaned[i - 1]) && /\d/.test(next)) &&
      !/\b(?:Mr|Mrs|Ms|Dr|Prof|Jr|Sr|St|vs|etc|Inc|Ltd|Corp|Co|No|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec|U\.S|U\.K)\.$/.test(
        cleaned.slice(Math.max(0, i - 10), i + 1),
      );

    if (isCjkEnd || isLatinEnd) {
      // Absorb trailing closing quotes/brackets
      let end = i + 1;
      while (end < len && /[”’"'」』）)\]]/.test(cleaned[end])) {
        end++;
      }
      const chunk = cleaned.slice(start, end).trim();
      if (chunk) sentences.push(chunk);
      start = end;
      while (start < len && /\s/.test(cleaned[start])) start++;
      i = start - 1;
    }
  }

  const tail = cleaned.slice(start).trim();
  if (tail) sentences.push(tail);
  return sentences;
}

/**
 * Remove verbatim/near-verbatim repeated sentences (such as Sina's duplicated lead lines)
 * while keeping every unique fact in original order.
 */
export function dedupeParagraphText(text: string): string {
  if (!text) return '';
  const blocks = text
    .replace(/\r\n?/g, '\n')
    .split(/\n+/)
    .map((line) => line.trim())
    .filter(Boolean);

  const seenFingerprints = new Set<string>();
  const keptBlocks: string[] = [];

  for (const block of blocks) {
    const sentences = splitSentences(block);
    const keptSentences: string[] = [];
    for (const sentence of sentences) {
      const fp = normalizeCompareText(sentence);
      if (!fp) continue;
      if (seenFingerprints.has(fp)) continue;
      // Also guard against an already-seen sentence containing this exact short repeat
      let duplicated = false;
      if (fp.length >= 12) {
        for (const existing of seenFingerprints) {
          if (existing === fp || (existing.length > fp.length && existing.includes(fp))) {
            duplicated = true;
            break;
          }
        }
      }
      if (duplicated) continue;
      seenFingerprints.add(fp);
      keptSentences.push(sentence);
    }
    if (keptSentences.length) {
      const joiner = keptSentences.some((s) => CJK_CHAR.test(s)) ? '' : ' ';
      keptBlocks.push(keptSentences.join(joiner));
    }
  }

  return keptBlocks.join('\n\n');
}

/**
 * Check whether candidate body/summary text has substantive content beyond merely echoing the title.
 */
export function isSubstantiveText(text?: string, title?: string): boolean {
  const cleaned = dedupeParagraphText(text ?? '');
  const fpText = normalizeCompareText(cleaned);
  if (fpText.length < 4) return false;
  const fpTitle = normalizeCompareText(title);
  if (!fpTitle) return true;
  if (fpText === fpTitle) return false;
  if (fpTitle.includes(fpText)) return false;
  // If text is merely title + tiny source suffix (< 6 extra chars), treat as non-substantive
  if (fpText.startsWith(fpTitle) && fpText.length - fpTitle.length < 6) return false;
  return true;
}

/**
 * Build a concise, non-repeating abstract suitable for 3-4 line newspaper/briefing cards and leads.
 */
export function buildConciseAbstract(
  text?: string,
  options?: { title?: string; maxChars?: number; maxSentences?: number },
): string {
  if (!text) return '';
  const deduped = dedupeParagraphText(text);
  if (!isSubstantiveText(deduped, options?.title)) return '';

  const maxChars = options?.maxChars ?? 165;
  const maxSentences = options?.maxSentences ?? 3;
  const titleFp = normalizeCompareText(options?.title);
  const allSentences = deduped
    .split(/\n+/)
    .flatMap((block) => splitSentences(block))
    .filter((s) => {
      const fp = normalizeCompareText(s);
      return fp.length > 0 && fp !== titleFp;
    });

  if (!allSentences.length) return '';

  const isMostlyCjk = allSentences.some((s) => CJK_CHAR.test(s));
  const joiner = isMostlyCjk ? '' : ' ';
  const picked: string[] = [];
  let total = 0;

  for (const sentence of allSentences) {
    if (picked.length >= maxSentences) break;
    const nextLen = total + (picked.length ? joiner.length : 0) + sentence.length;
    if (picked.length > 0 && nextLen > maxChars) break;
    picked.push(sentence);
    total = nextLen;
  }

  let result = picked.join(joiner);
  // If even the first sentence is extraordinarily long (e.g. PBOC FX table), trim cleanly at a clause boundary
  if (result.length > maxChars + 40) {
    const slice = result.slice(0, maxChars + 12);
    const clauseBreak = Math.max(
      slice.lastIndexOf('，'),
      slice.lastIndexOf('；'),
      slice.lastIndexOf(', '),
      slice.lastIndexOf('; '),
    );
    result = (clauseBreak > maxChars * 0.55 ? slice.slice(0, clauseBreak) : slice.slice(0, maxChars)).trim() + '…';
  }
  return result;
}

const TRANSITION_START =
  /^(?:[“"「]|与此同时|此外|不过|尽管|但是|然而|另一方面|值得关注的是|展望未来|据悉|当地时间|公告(?:显示|称|指出)|美股成交额第|报道(?:指出|称|同时)|他(?:表示|补充|指出)|她(?:表示|补充|指出)|该行(?:表示|预计|认为)|这些策略师)/;

/**
 * Segment real archived prose into natural, readable paragraphs without adding or changing facts.
 * - Preserves explicit multi-paragraph breaks.
 * - Splits single long wall-of-text blocks (e.g. Sina archived full text) at natural sentence & topic boundaries.
 * - Returns [] if content merely repeats the title.
 */
export function segmentNaturalParagraphs(
  text?: string,
  options?: { title?: string; targetChars?: number; maxSentencesPerParagraph?: number },
): string[] {
  if (!text) return [];
  const deduped = dedupeParagraphText(text);
  if (!isSubstantiveText(deduped, options?.title)) return [];

  const titleFp = normalizeCompareText(options?.title);
  const targetChars = options?.targetChars ?? 165;
  const maxSentences = options?.maxSentencesPerParagraph ?? 3;

  const rawBlocks = deduped
    .split(/\n+/)
    .map((b) => b.trim())
    .filter((b) => {
      const fp = normalizeCompareText(b);
      return fp.length > 0 && fp !== titleFp;
    });

  const result: string[] = [];

  for (const block of rawBlocks) {
    const sentences = splitSentences(block).filter((s) => normalizeCompareText(s) !== titleFp);
    if (!sentences.length) continue;

    // Keep short blocks intact as a single paragraph
    if (block.length <= targetChars + 45 || sentences.length <= 2) {
      const joiner = sentences.some((s) => CJK_CHAR.test(s)) ? '' : ' ';
      result.push(sentences.join(joiner));
      continue;
    }

    const isCjk = sentences.some((s) => CJK_CHAR.test(s));
    const joiner = isCjk ? '' : ' ';
    let current: string[] = [];
    let currentLen = 0;

    for (const sentence of sentences) {
      const startsNewTopic = current.length >= 1 && currentLen >= 75 && TRANSITION_START.test(sentence);
      const exceedsBudget =
        current.length >= maxSentences ||
        (current.length >= 1 && currentLen + sentence.length > targetChars + 35);

      if (current.length > 0 && (startsNewTopic || exceedsBudget)) {
        result.push(current.join(joiner));
        current = [];
        currentLen = 0;
      }

      current.push(sentence);
      currentLen += (current.length > 1 ? joiner.length : 0) + sentence.length;
    }

    if (current.length) {
      result.push(current.join(joiner));
    }
  }

  return result;
}
