import { Fragment, useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import { ArrowUpRight, ChevronDown, ChevronRight, ChevronUp, RotateCw } from 'lucide-react';
import type {
  AihotBlock,
  AihotInlineNode,
  AihotPage,
  AihotPublicationPart,
  AihotRelatedReport,
  AihotSection,
  StoryMedia,
  WorkbenchEventIndex,
  WorkbenchFeatureEvent,
} from '../types/news';
import {
  eventHref,
  featureHref,
  findFeatureEvent,
  isValidFeatureId,
  normalizeUrlKey,
  safeHttpsLink,
  safeLink,
} from '../utils/reading';
import { SafeStoryPhoto, selectEditorialPhoto } from './SafeStoryPhoto';
import { JumpToBody, OpenPicture, PicturePreview, ReaderPhotos } from './ReaderPhotos';
import '../styles/aihot-reader.css';

const ALLOWED_VIDEO_EMBED_HOSTS = new Set([
  'youtube.com',
  'www.youtube.com',
  'www.youtube-nocookie.com',
  'player.vimeo.com',
  'player.bilibili.com',
]);

function isAllowedVideoEmbedHost(url: string): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:') return false;
    if (parsed.hostname === 'audiovisual.ec.europa.eu') {
      return parsed.pathname === '/corporateplayer/index.html' && /^I-\d+$/.test(parsed.searchParams.get('video') ?? '');
    }
    return ALLOWED_VIDEO_EMBED_HOSTS.has(parsed.hostname.toLowerCase());
  } catch {
    return false;
  }
}

export function isDirectVideoUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' || parsed.username || parsed.password) return false;
    // AIHOT publishes some original clips through its own signed media
    // endpoint. Keep that URL intact and only use the path to identify MP4.
    if (parsed.origin === 'https://aihot.news' && parsed.pathname === '/api/img-proxy') {
      const sources = parsed.searchParams.getAll('u');
      if (sources.length !== 1) return false;
      const media = new URL(sources[0]);
      return media.origin === 'https://video.twimg.com' && !media.username && !media.password &&
        /^\/(?:amplify_video|ext_tw_video|tweet_video)\/[\w./-]+\.mp4$/i.test(media.pathname);
    }
    return /\.(?:mp4|webm|mov|m4v|ogv)$/i.test(parsed.pathname);
  } catch {
    return false;
  }
}

function isDirectAudioUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:') return false;
    return /\.(?:mp3|m4a|aac|ogg|oga|opus|wav|flac|webm)$/i.test(parsed.pathname);
  } catch {
    return false;
  }
}

function readerImageSrc(value?: string) {
  return value && /^\.\/media\/(?:[\w-]+\/)*[\w-]+\.(?:jpe?g|png|gif|webp|avif)$/i.test(value)
    ? value
    : safeLink(value);
}

function collectInlineImageKeys(nodes: AihotInlineNode[] | undefined, out: Set<string>) {
  for (const node of nodes ?? []) {
    if (node?.tag === 'img') {
      const src = readerImageSrc(node.photo?.src || node.photo?.url);
      if (src) {
        out.add(src);
        if (safeLink(src)) out.add(normalizeUrlKey(src));
      }
    }
    if (node?.children) collectInlineImageKeys(node.children, out);
  }
}

export function collectBlockImageKeys(blocks: AihotBlock[] | undefined, out = new Set<string>()): Set<string> {
  if (!Array.isArray(blocks)) return out;
  for (const block of blocks) {
    if (!block || typeof block !== 'object') continue;
    collectInlineImageKeys(block.inline, out);
    if (block.kind === 'image') {
      const raw = (block.photo?.src || block.photo?.url)?.trim();
      if (raw) {
        out.add(raw);
        const safe = safeLink(raw);
        if (safe) out.add(normalizeUrlKey(safe));
      }
    }
    if (Array.isArray(block.blocks)) collectBlockImageKeys(block.blocks, out);
    if (Array.isArray(block.captionBlocks)) collectBlockImageKeys(block.captionBlocks, out);
    if (Array.isArray(block.entries)) {
      for (const entry of block.entries) {
        if (Array.isArray(entry.blocks)) collectBlockImageKeys(entry.blocks, out);
      }
    }
  }
  return out;
}

export function isMediaDuplicateOfKeys(media: StoryMedia | undefined, keys: Set<string>): boolean {
  const raw = media?.src?.trim();
  if (!raw || keys.size === 0) return false;
  if (keys.has(raw)) return true;
  const safe = safeLink(raw);
  return Boolean(safe && keys.has(normalizeUrlKey(safe)));
}

function SafeBlockImage({
  src,
  alt,
  captionBlocks,
  captionText,
  credit,
  photoSourceUrl,
  container,
  keyPrefix,
  allEvents,
  onOpenFeature,
}: {
  src: string;
  alt: string;
  captionBlocks?: AihotBlock[];
  captionText?: string;
  credit?: string;
  photoSourceUrl?: string;
  container?: string;
  keyPrefix: string;
  allEvents?: WorkbenchFeatureEvent[];
  onOpenFeature?: (id: string) => void;
}) {
  const [failed, setFailed] = useState(false);
  if (failed) return null;

  const hasCaptionBlocks = Array.isArray(captionBlocks) && captionBlocks.length > 0;
  const hasCaption = Boolean(hasCaptionBlocks || captionText || credit);
  const imgEl = (
    <OpenPicture src={src}>
      <img
        src={src}
        alt={alt}
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
      />
    </OpenPicture>
  );

  if (container === 'p' && !hasCaption) {
    return <div className="aihot-img-wrap">{imgEl}</div>;
  }

  return (
    <figure>
      {imgEl}
      {hasCaption && (
        <figcaption>
          {hasCaptionBlocks ? (
            <OrderedBodyBlocks
              blocks={captionBlocks}
              keyPrefix={`${keyPrefix}-cap`}
              allEvents={allEvents}
              onOpenFeature={onOpenFeature}
            />
          ) : (
            captionText && <span>{captionText}</span>
          )}
          {credit && (
            <span>
              {captionText || hasCaptionBlocks ? ' · ' : ''}
              {photoSourceUrl ? (
                <a href={photoSourceUrl} target="_blank" rel="noopener noreferrer">
                  {credit}
                </a>
              ) : (
                credit
              )}
            </span>
          )}
        </figcaption>
      )}
    </figure>
  );
}

function VideoBlock({
  block,
  label,
  keyPrefix,
  allEvents,
  onOpenFeature,
}: {
  block: AihotBlock;
  label: string;
  keyPrefix: string;
  allEvents?: WorkbenchFeatureEvent[];
  onOpenFeature?: (id: string) => void;
}) {
  const [videoFailed, setVideoFailed] = useState(false);
  const [retried, setRetried] = useState(false);
  const [posterFailed, setPosterFailed] = useState(false);
  const player = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    if (retried && !videoFailed) player.current?.focus({ preventScroll: true });
  }, [retried, videoFailed]);

  const safeVideoUrl = safeHttpsLink(block.url);
  const safePoster = safeHttpsLink(block.poster) || (block.poster?.startsWith('./media/') ? block.poster : undefined);
  const safeSource = safeLink(block.sourceUrl || block.photo?.sourceUrl || block.url);
  const captionText = block.text?.trim() || block.photo?.caption?.trim();
  const credit = block.photo?.credit?.trim();
  const hasCaptionBlocks = Array.isArray(block.captionBlocks) && block.captionBlocks.length > 0;

  if (!safeVideoUrl && !safeSource) return null;

  const canEmbed = Boolean(block.embed && safeVideoUrl && isAllowedVideoEmbedHost(safeVideoUrl));
  const canPlayDirect = Boolean(!block.embed && safeVideoUrl && isDirectVideoUrl(safeVideoUrl) && !videoFailed);

  return (
    <figure className="aihot-video-figure">
      {canEmbed && safeVideoUrl ? (
        <div className="aihot-video-embed">
          <iframe
            src={safeVideoUrl}
            title={captionText || label}
            loading="lazy"
            allowFullScreen
            referrerPolicy="strict-origin-when-cross-origin"
            sandbox="allow-scripts allow-same-origin allow-presentation"
          />
        </div>
      ) : canPlayDirect && safeVideoUrl ? (
        <video
          ref={player}
          aria-label={captionText || label}
          className="aihot-video-player"
          controls
          preload={!retried && safeVideoUrl.startsWith('https://aihot.news/api/img-proxy?') ? 'none' : 'metadata'}
          playsInline
          autoPlay={false}
          poster={!posterFailed ? safePoster : undefined}
          src={safeVideoUrl}
          onError={() => setVideoFailed(true)}
        />
      ) : (
        <div className="aihot-video-fallback">
          {safePoster && !posterFailed && (
            <img
              src={safePoster}
              alt={captionText || '视频封面'}
              loading="lazy"
              decoding="async"
              referrerPolicy="no-referrer"
              className="aihot-video-fallback-poster"
              onError={() => setPosterFailed(true)}
            />
          )}
          {videoFailed && (
            <p role="status" className="aihot-video-status">
              {label}{retried ? '仍无法加载。' : '暂时无法加载。'}
            </p>
          )}
          <div className="aihot-video-actions">
            {videoFailed && !retried && (
              <button type="button" onClick={() => {
                setRetried(true);
                setVideoFailed(false);
              }}>
                <RotateCw size={14} aria-hidden="true" />
                重新加载视频
              </button>
            )}
            {safeSource && (
              <a
                href={safeSource}
                target="_blank"
                rel="noopener noreferrer"
                className="aihot-video-fallback-link"
              >
                <span>前往来源观看视频</span>
                <ArrowUpRight size={14} aria-hidden="true" />
              </a>
            )}
          </div>
        </div>
      )}
      {(hasCaptionBlocks || captionText || credit || (canEmbed && safeSource)) && (
        <figcaption>
          {hasCaptionBlocks ? (
            <OrderedBodyBlocks
              blocks={block.captionBlocks}
              keyPrefix={`${keyPrefix}-vcap`}
              allEvents={allEvents}
              onOpenFeature={onOpenFeature}
            />
          ) : (
            captionText && <span>{captionText}</span>
          )}
          {credit && (
            <span>
              {captionText || hasCaptionBlocks ? ' · ' : ''}
              {safeSource ? (
                <a href={safeSource} target="_blank" rel="noopener noreferrer">
                  {credit}
                </a>
              ) : (
                credit
              )}
            </span>
          )}
          {(canEmbed || canPlayDirect) && safeSource && !credit && (
            <span>
              {captionText || hasCaptionBlocks ? ' · ' : ''}
              <a href={safeSource} target="_blank" rel="noopener noreferrer">
                去来源观看
              </a>
            </span>
          )}
        </figcaption>
      )}
    </figure>
  );
}

function AudioBlock({
  block,
  keyPrefix,
  allEvents,
  onOpenFeature,
}: {
  block: AihotBlock;
  keyPrefix: string;
  allEvents?: WorkbenchFeatureEvent[];
  onOpenFeature?: (id: string) => void;
}) {
  const [audioFailed, setAudioFailed] = useState(false);

  const safeAudioUrl = safeHttpsLink(block.url);
  const safeSource = safeLink(block.sourceUrl || block.photo?.sourceUrl || block.url);
  const captionText = block.text?.trim() || block.photo?.caption?.trim();
  const credit = block.photo?.credit?.trim();
  const hasCaptionBlocks = Array.isArray(block.captionBlocks) && block.captionBlocks.length > 0;

  if (!safeAudioUrl && !safeSource) return null;

  const canPlayDirect = Boolean(safeAudioUrl && isDirectAudioUrl(safeAudioUrl) && !audioFailed);

  return (
    <figure className="aihot-audio-figure">
      {canPlayDirect && safeAudioUrl ? (
        <div className="aihot-audio-player-wrap">
          <audio
            className="aihot-audio-player"
            controls
            preload="none"
            src={safeAudioUrl}
            onError={() => setAudioFailed(true)}
          />
        </div>
      ) : (
        <div className="aihot-audio-fallback">
          {safeSource && (
            <a
              href={safeSource}
              target="_blank"
              rel="noopener noreferrer"
              className="aihot-audio-fallback-link"
            >
              <span>前往来源收听音频</span>
              <ArrowUpRight size={14} aria-hidden="true" />
            </a>
          )}
        </div>
      )}
      {(hasCaptionBlocks || captionText || credit || (canPlayDirect && safeSource)) && (
        <figcaption>
          {hasCaptionBlocks ? (
            <OrderedBodyBlocks
              blocks={block.captionBlocks}
              keyPrefix={`${keyPrefix}-acap`}
              allEvents={allEvents}
              onOpenFeature={onOpenFeature}
            />
          ) : (
            captionText && <span>{captionText}</span>
          )}
          {credit && (
            <span>
              {captionText || hasCaptionBlocks ? ' · ' : ''}
              {safeSource ? (
                <a href={safeSource} target="_blank" rel="noopener noreferrer">
                  {credit}
                </a>
              ) : (
                credit
              )}
            </span>
          )}
          {canPlayDirect && safeSource && !credit && (
            <span>
              {captionText || hasCaptionBlocks ? ' · ' : ''}
              <a href={safeSource} target="_blank" rel="noopener noreferrer">
                来源音频
              </a>
            </span>
          )}
        </figcaption>
      )}
    </figure>
  );
}


type XWidgets = {
  widgets: { createTweet: (id: string, element: HTMLElement, options: { dnt: boolean }) => Promise<unknown> };
};

let xWidgets: Promise<XWidgets> | undefined;

function loadXWidgets(): Promise<XWidgets> {
  const target = window as Window & { twttr?: XWidgets };
  if (target.twttr?.widgets) return Promise.resolve(target.twttr);
  if (xWidgets) return xWidgets;
  xWidgets = new Promise<XWidgets>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'https://platform.twitter.com/widgets.js';
    script.async = true;
    script.onload = () => {
      if (target.twttr?.widgets) resolve(target.twttr);
      else reject(new Error('X widgets unavailable'));
    };
    script.onerror = () => { script.remove(); reject(new Error('X widgets unavailable')); };
    document.head.append(script);
  }).catch((error: unknown) => {
    xWidgets = undefined;
    throw error;
  });
  return xWidgets;
}

function OfficialXPost({ url, text }: { url: string; text: string }) {
  const post = /^https:\/\/(?:x\.com|twitter\.com)\/[A-Za-z0-9_]+\/status\/(\d{8,25})$/.exec(url);
  const id = post?.[1];
  const container = useRef<HTMLDivElement>(null);
  const [enabled, setEnabled] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const element = container.current;
    if (!enabled || !id || !element) return;
    let active = true;
    loadXWidgets().then(async ({ widgets }) => {
      if (active && !await widgets.createTweet(id, element, { dnt: true })) setFailed(true);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [enabled, id]);
  if (!id) return null;
  return (
    <section className="my-5" aria-label="来源方嵌入">
      {!enabled && (
        <button type="button" onClick={() => setEnabled(true)} className="mr-3 underline">
          加载 X 原帖与媒体
        </button>
      )}
      <a href={url} target="_blank" rel="noopener noreferrer" className="underline">{text}</a>
      {failed && <p role="status">播放器暂不可用，可通过原帖查看。</p>}
      <div ref={container} />
    </section>
  );
}

function followInternal(e: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  action();
}

function resolveAihotInSiteFeature(
  url: string | undefined,
  allEvents: WorkbenchFeatureEvent[],
  explicitId?: string,
): WorkbenchFeatureEvent | undefined {
  if (explicitId) {
    const byExplicit =
      findFeatureEvent(allEvents, `aihot-item-${explicitId}`) ??
      findFeatureEvent(allEvents, `aihot-${explicitId}`) ??
      findFeatureEvent(allEvents, explicitId);
    if (byExplicit) return byExplicit;
  }
  const safe = safeLink(url);
  if (!safe) return undefined;
  try {
    const parsed = new URL(safe);
    if (parsed.hostname !== 'aihot.news' && parsed.hostname !== 'www.aihot.news') return undefined;
    const itemMatch = /^\/items\/([A-Za-z0-9_-]{1,100})\/?$/.exec(parsed.pathname);
    if (itemMatch) {
      return (
        findFeatureEvent(allEvents, `aihot-item-${itemMatch[1]}`) ??
        findFeatureEvent(allEvents, `company-item-${itemMatch[1]}`)
      );
    }
    const storyMatch = /^\/story\/([A-Za-z0-9_-]{1,100})\/?$/.exec(parsed.pathname);
    if (storyMatch) {
      return findFeatureEvent(allEvents, `aihot-${storyMatch[1]}`);
    }
  } catch {
    return undefined;
  }
  return undefined;
}

export function renderInlineNodes(
  nodes: AihotInlineNode[] | undefined,
  keyPrefix = 'in',
  options?: {
    allEvents?: WorkbenchFeatureEvent[];
    onOpenFeature?: (id: string) => void;
  },
): ReactNode {
  if (!Array.isArray(nodes) || nodes.length === 0) return null;
  return nodes.map((node, index) => {
    const key = `${keyPrefix}-${index}`;
    if (!node || typeof node !== 'object') return null;

    if (!node.tag) {
      return typeof node.text === 'string' ? <Fragment key={key}>{node.text}</Fragment> : null;
    }

    const tag = node.tag.toLowerCase();
    const children = node.children
      ? renderInlineNodes(node.children, key, options)
      : node.text ?? null;

    if (tag === 'br') {
      return <br key={key} />;
    }
    if (tag === 'img') {
      const src = readerImageSrc(node.photo?.src || node.photo?.url);
      if (!src) return null;
      return (
        <img
          key={key}
          src={src}
          alt={node.photo?.alt ?? ''}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
        />
      );
    }
    if (tag === 'a') {
      const href = safeLink(node.url);
      if (!href) return <Fragment key={key}>{children}</Fragment>;
      const matched =
        options?.allEvents && options?.onOpenFeature
          ? resolveAihotInSiteFeature(href, options.allEvents)
          : undefined;
      if (matched && options?.onOpenFeature) {
        return (
          <a
            key={key}
            href={featureHref(matched.id)}
            onClick={(e) => followInternal(e, () => options.onOpenFeature!(matched.id))}
          >
            {children}
          </a>
        );
      }
      return (
        <a key={key} href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      );
    }
    if (tag === 'strong' || tag === 'b') {
      return <strong key={key}>{children}</strong>;
    }
    if (tag === 'em' || tag === 'i') {
      return <em key={key}>{children}</em>;
    }
    if (tag === 'u') {
      return <u key={key}>{children}</u>;
    }
    if (tag === 'mark') {
      return <mark key={key}>{children}</mark>;
    }
    if (tag === 'code') {
      return <code key={key}>{children}</code>;
    }
    if (tag === 'sup') {
      return <sup key={key}>{children}</sup>;
    }
    return <Fragment key={key}>{children}</Fragment>;
  });
}

function renderHeadingTag(
  level: number | undefined,
  id: string | undefined,
  content: ReactNode,
  key: string,
) {
  const clamped = Math.min(6, Math.max(2, Math.round(level ?? 2)));
  if (clamped === 2) return <h2 key={key} id={id}>{content}</h2>;
  if (clamped === 3) return <h3 key={key} id={id}>{content}</h3>;
  if (clamped === 4) return <h4 key={key} id={id}>{content}</h4>;
  if (clamped === 5) return <h5 key={key} id={id}>{content}</h5>;
  return <h6 key={key} id={id}>{content}</h6>;
}

function CodeBlock({ code }: { code: string }) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'error'>('idle');
  const timerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    return () => {
      if (timerRef.current !== undefined) window.clearTimeout(timerRef.current);
    };
  }, []);

  const handleCopy = async () => {
    if (timerRef.current !== undefined) {
      window.clearTimeout(timerRef.current);
      timerRef.current = undefined;
    }
    let ok = true;
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error('Clipboard API unavailable');
      }
      await navigator.clipboard.writeText(code);
    } catch {
      ok = false;
    }
    setStatus(ok ? 'copied' : 'error');
    timerRef.current = window.setTimeout(() => {
      timerRef.current = undefined;
      setStatus('idle');
    }, ok ? 1500 : 2400);
  };

  return (
    <div className="code-block">
      <div className="code-block-head">
        <span>代码</span>
        <button
          type="button"
          className="code-block-copy"
          aria-label="复制代码"
          data-status={status === 'idle' ? undefined : status}
          onClick={() => void handleCopy()}
        >
          {status === 'copied' ? '已复制' : status === 'error' ? '请手动复制' : '复制'}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

export function OrderedBodyBlocks({
  blocks,
  keyPrefix = 'blk',
  allEvents,
  onOpenFeature,
  showImageCredit = false,
}: {
  blocks: AihotBlock[] | undefined;
  keyPrefix?: string;
  allEvents?: WorkbenchFeatureEvent[];
  onOpenFeature?: (id: string) => void;
  showImageCredit?: boolean;
}) {
  if (!Array.isArray(blocks) || blocks.length === 0) return null;
  const inlineOpts = { allEvents, onOpenFeature };
  let clip = 0;

  return (
    <>
      {blocks.map((block, index) => {
        const key = `${keyPrefix}-${index}`;
        if (!block || typeof block !== 'object') return null;
        const kind = block.kind;

        if (kind === 'paragraph') {
          // Some wire services print the very same caption as the next paragraph.
          // Keep its exact source text in the archive and show it once in the figure.
          const previous = blocks[index - 1];
          const photo = previous?.kind === 'image' ? previous.photo : undefined;
          if (showImageCredit && photo?.caption && block.text) {
            const normalize = (value: string) => value.replace(/\s/g, '');
            const text = normalize(block.text);
            if (text === normalize(photo.caption + (photo.credit || '')) ||
                (text.startsWith(normalize(photo.caption)) && text.endsWith('资料照片') &&
                 normalize(photo.caption) + '资料照片' === text && photo.credit?.includes('资料照片'))) {
              return null;
            }
          }
          const content = block.inline?.length
            ? renderInlineNodes(block.inline, key, inlineOpts)
            : block.text;
          if (!content) return null;
          return <p key={key}>{content}</p>;
        }

        if (kind === 'heading') {
          const content = block.inline?.length
            ? renderInlineNodes(block.inline, key, inlineOpts)
            : block.text;
          if (!content) return null;
          return renderHeadingTag(block.level, block.id, content, key);
        }

        if (kind === 'figure' || kind === 'figcaption') {
          if (!block.blocks?.length) return null;
          const Container = kind === 'figure' ? 'figure' : 'figcaption';
          return (
            <Container key={key} className={kind === 'figure' ? 'aihot-rich-figure' : undefined}>
              <OrderedBodyBlocks
                blocks={block.blocks}
                keyPrefix={key + '-f'}
                allEvents={allEvents}
                onOpenFeature={onOpenFeature}
                showImageCredit={showImageCredit}
              />
            </Container>
          );
        }

        if (kind === 'quote') {
          if (block.blocks?.length) {
            return (
              <blockquote key={key}>
                <OrderedBodyBlocks
                  blocks={block.blocks}
                  keyPrefix={`${key}-q`}
                  allEvents={allEvents}
                  onOpenFeature={onOpenFeature}
                  showImageCredit={showImageCredit}
                />
              </blockquote>
            );
          }
          if (block.text?.trim()) {
            return (
              <blockquote key={key}>
                <p>{block.text}</p>
              </blockquote>
            );
          }
          return null;
        }

        if (kind === 'list') {
          const ListTag = block.ordered ? 'ol' : 'ul';
          if (block.entries?.length) {
            return (
              <ListTag key={key}>
                {block.entries.map((entry, idx) => (
                  <li key={`${key}-li-${idx}`}>
                    {entry.blocks?.length ? (
                      <OrderedBodyBlocks
                        blocks={entry.blocks}
                        keyPrefix={`${key}-li-${idx}`}
                        allEvents={allEvents}
                        onOpenFeature={onOpenFeature}
                        showImageCredit={showImageCredit}
                      />
                    ) : entry.inline?.length ? (
                      renderInlineNodes(entry.inline, `${key}-li-${idx}`, inlineOpts)
                    ) : (
                      entry.text
                    )}
                  </li>
                ))}
              </ListTag>
            );
          }
          if (block.items?.length) {
            return (
              <ListTag key={key}>
                {block.items.map((item, idx) => (
                  <li key={`${key}-item-${idx}`}>{item}</li>
                ))}
              </ListTag>
            );
          }
          return null;
        }

        if (kind === 'image') {
          const rawSrc = block.photo?.src || block.photo?.url;
          const src = readerImageSrc(rawSrc);
          if (!src) return null;
          const alt = block.photo?.alt ?? '';
          const captionText = block.photo?.caption?.trim();
          const credit = showImageCredit ? block.photo?.credit?.trim() : '';
          const photoSourceUrl = showImageCredit ? safeLink(block.photo?.sourceUrl) : undefined;
          return (
            <SafeBlockImage
              key={key}
              src={src}
              alt={alt}
              captionBlocks={block.captionBlocks}
              captionText={captionText}
              credit={credit}
              photoSourceUrl={photoSourceUrl}
              container={block.container}
              keyPrefix={key}
              allEvents={allEvents}
              onOpenFeature={onOpenFeature}
            />
          );
        }

        if (kind === 'video') {
          return (
            <VideoBlock
              key={key + '-' + block.url}
              block={block}
              label={`第 ${++clip} 段视频`}
              keyPrefix={key}
              allEvents={allEvents}
              onOpenFeature={onOpenFeature}
            />
          );
        }

        if (kind === 'audio') {
          return (
            <AudioBlock
              key={key}
              block={block}
              keyPrefix={key}
              allEvents={allEvents}
              onOpenFeature={onOpenFeature}
            />
          );
        }

        if (kind === 'table') {
          if (block.tableRows?.length) {
            const theadRows = block.tableRows.filter((r) => r.group === 'thead');
            const tbodyRows = block.tableRows.filter((r) => r.group !== 'thead' && r.group !== 'tfoot');
            const tfootRows = block.tableRows.filter((r) => r.group === 'tfoot');
            const renderRow = (row: (typeof block.tableRows)[number], rIdx: number, prefix: string) => (
              <tr key={`${prefix}-${rIdx}`}>
                {row.cells.map((cell, cIdx) => {
                  const CellTag = cell.tag === 'th' ? 'th' : 'td';
                  const cellContent = cell.inline?.length
                    ? renderInlineNodes(cell.inline, `${prefix}-${rIdx}-${cIdx}`, inlineOpts)
                    : cell.text ?? '';
                  return (
                    <CellTag key={`${prefix}-${rIdx}-${cIdx}`}
                      colSpan={cell.colspan} rowSpan={cell.rowspan} scope={cell.scope}>
                      {cellContent}
                    </CellTag>
                  );
                })}
              </tr>
            );
            return (
              <div key={key} className="aihot-table-wrap">
                <table>
                  {!!block.captionInline?.length && (
                    <caption>{renderInlineNodes(block.captionInline, key + '-caption', inlineOpts)}</caption>
                  )}
                  {theadRows.length > 0 && (
                    <thead>{theadRows.map((r, i) => renderRow(r, i, `${key}-th`))}</thead>
                  )}
                  {tbodyRows.length > 0 && (
                    <tbody>{tbodyRows.map((r, i) => renderRow(r, i, `${key}-tb`))}</tbody>
                  )}
                  {tfootRows.length > 0 && (
                    <tfoot>{tfootRows.map((r, i) => renderRow(r, i, `${key}-tf`))}</tfoot>
                  )}
                </table>
              </div>
            );
          }

          if (block.headers?.length || block.rows?.length) {
            return (
              <div key={key} className="aihot-table-wrap">
                <table>
                  {block.headers && block.headers.length > 0 && (
                    <thead>
                      <tr>
                        {block.headers.map((header, hIdx) => (
                          <th key={`${key}-h-${hIdx}`}>{header}</th>
                        ))}
                      </tr>
                    </thead>
                  )}
                  {block.rows && block.rows.length > 0 && (
                    <tbody>
                      {block.rows.map((row, rIdx) => (
                        <tr key={`${key}-r-${rIdx}`}>
                          {row.map((cell, cIdx) => (
                            <td key={`${key}-r-${rIdx}-c-${cIdx}`}>{cell}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  )}
                </table>
              </div>
            );
          }
          return null;
        }

        if (kind === 'code') {
          if (!block.text) return null;
          return <CodeBlock key={key} code={block.text} />;
        }

        if (kind === 'separator') {
          return <hr key={key} />;
        }

        return null;
      })}
    </>
  );
}

function partPlainText(part: AihotPublicationPart): string {
  if (part.text) return part.text.trim();
  return (part.inline ?? [])
    .map((n) => n.text ?? '')
    .join('')
    .trim();
}

function isExactDateTime(value: string | undefined): value is string {
  if (!value) return false;
  const trimmed = value.trim();
  if (!trimmed || /^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return false;
  return (trimmed.includes('T') || /\d{2}:\d{2}/.test(trimmed)) && Number.isFinite(Date.parse(trimmed));
}

function formatTimeAgoZh(iso: string): string | null {
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return null;
  const diffMs = Date.now() - ts;
  if (diffMs < 0) return null;
  const diffSec = Math.floor(diffMs / 1000);
  if (diffSec < 60) return '刚刚';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffHour = Math.floor(diffMin / 60);
  if (diffHour < 24) return `${diffHour} 小时前`;
  const diffDay = Math.floor(diffHour / 24);
  if (diffDay < 30) return `${diffDay} 天前`;
  const diffMonth = Math.floor(diffDay / 30);
  if (diffMonth < 12) return `${diffMonth} 个月前`;
  const diffYear = Math.floor(diffDay / 365);
  return `${diffYear} 年前`;
}

function isVerdictPart(part: AihotPublicationPart): { selected?: boolean; score?: string } | null {
  const txt = partPlainText(part);
  if (txt === '精选') return { selected: true };
  const scoreMatch = /^AI\s*评分\s*(\d+(?:\.\d+)?)$/.exec(txt);
  if (scoreMatch) return { score: scoreMatch[1] };
  return null;
}

function RelatedReportsSection({
  section,
  allEvents,
  onOpenFeature,
}: {
  section: AihotSection;
  allEvents: WorkbenchFeatureEvent[];
  onOpenFeature: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const heading = section.heading?.trim();
  const reports = Array.isArray(section.reports) ? section.reports : [];
  const fallbackHref = safeLink(section.fallbackUrl);

  // Case 1: Section has explicit blocks (e.g. "事件后续 · 1")
  if (section.blocks && section.blocks.length > 0 && reports.length === 0) {
    const viewAllLink = section.links?.[0];
    const viewAllHref = safeLink(viewAllLink?.url);
    const viewAllMatched = resolveAihotInSiteFeature(viewAllHref, allEvents);
    return (
      <section className="aihot-related-story">
        <div className="aihot-related-story-head">
          {heading && <h2>{heading}</h2>}
          {viewAllLink && viewAllHref && (
            viewAllMatched ? (
              <a
                href={featureHref(viewAllMatched.id)}
                onClick={(e) => followInternal(e, () => onOpenFeature(viewAllMatched.id))}
                className="aihot-related-story-all"
              >
                {viewAllLink.text}
                <ChevronRight size={14} aria-hidden="true" />
              </a>
            ) : (
              <a
                href={viewAllHref}
                target="_blank"
                rel="noopener noreferrer"
                className="aihot-related-story-all"
              >
                {viewAllLink.text}
                <ChevronRight size={14} aria-hidden="true" />
              </a>
            )
          )}
        </div>
        <div className="aihot-prose">
          <OrderedBodyBlocks
            blocks={section.blocks}
            keyPrefix="rr-blk"
            allEvents={allEvents}
            onOpenFeature={onOpenFeature}
          />
        </div>
      </section>
    );
  }

  // Case 2: Section has real reports[] -> collapsible disclosure in API order
  if (reports.length > 0) {
    return (
      <section className="aihot-related-reports" aria-label={heading || '相关报道'}>
        <button
          type="button"
          className="aihot-reports-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
        >
          <span>{heading || `${reports.length} 篇报道`}</span>
          {expanded ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
        </button>
        {expanded && (
          <ul className="aihot-reports-list">
            {reports.map((report: AihotRelatedReport, idx: number) => {
              const matched = resolveAihotInSiteFeature(report.url, allEvents, report.id);
              const reportHref = matched ? featureHref(matched.id) : safeLink(report.url);
              const origHref = safeLink(report.originalUrl);
              return (
                <li key={report.id || `${idx}-${report.title}`} className="aihot-report-row">
                  <div className="aihot-report-main">
                    {report.sourceName && (
                      <span className="aihot-report-source">{report.sourceName}</span>
                    )}
                    {reportHref ? (
                      matched ? (
                        <a
                          href={reportHref}
                          onClick={(e) => followInternal(e, () => onOpenFeature(matched.id))}
                          className="aihot-report-title"
                        >
                          {report.title}
                        </a>
                      ) : (
                        <a
                          href={reportHref}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="aihot-report-title"
                        >
                          {report.title}
                        </a>
                      )
                    ) : (
                      <span className="aihot-report-title">{report.title}</span>
                    )}
                  </div>
                  {origHref && (
                    <a
                      href={origHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="aihot-report-orig"
                      aria-label={`打开原文：${report.title}`}
                      title="打开原文"
                    >
                      <span>原文</span>
                      <ArrowUpRight size={13} aria-hidden="true" />
                    </a>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    );
  }

  // Case 3: No reports & no blocks -> real fallbackUrl link (never a dead button)
  if (heading && fallbackHref) {
    return (
      <section className="aihot-related-reports" aria-label={heading}>
        <a
          href={fallbackHref}
          target="_blank"
          rel="noopener noreferrer"
          className="aihot-reports-fallback"
        >
          <span>{heading}</span>
          <ArrowUpRight size={13} aria-hidden="true" />
        </a>
      </section>
    );
  }

  return null;
}

interface AihotPageReaderProps {
  page: AihotPage;
  headingId?: string;
  allEvents: WorkbenchFeatureEvent[];
  eventIndex?: WorkbenchEventIndex | null;
  onOpenFeature: (id: string) => void;
  onOpenEvent?: (eventId: string) => void;
  originalUrl?: string;
  aihotEntryUrl?: string;
  fullTextStatus?: 'complete' | 'unavailable' | string;
  fullTextReason?: string;
  sourceName?: string;
  byline?: string;
  translationByline?: string;
  supplementBodyBlocks?: AihotBlock[];
  warmPaperTheme?: boolean;
  embedded?: boolean;
  hideTitle?: boolean;
  leadMedia?: StoryMedia;
}

export function AihotPageReader({
  page,
  headingId = 'feature-detail-heading',
  allEvents,
  eventIndex,
  onOpenFeature,
  onOpenEvent,
  originalUrl,
  aihotEntryUrl,
  fullTextStatus,
  fullTextReason,
  sourceName,
  byline,
  translationByline,
  supplementBodyBlocks,
  warmPaperTheme = false,
  embedded = false,
  hideTitle = false,
  leadMedia,
}: AihotPageReaderProps) {
  const parts = Array.isArray(page.publicationParts) ? page.publicationParts : [];
  let hasSelectedBadge = false;
  let scoreValue: string | undefined;
  const metaParts: AihotPublicationPart[] = [];
  for (const part of parts) {
    const verdict = isVerdictPart(part);
    if (verdict?.selected) {
      hasSelectedBadge = true;
    } else if (verdict?.score) {
      scoreValue = verdict.score;
    } else {
      metaParts.push(part);
    }
  }

  const hasRelativePart = metaParts.some((part) =>
    /(?:刚刚|(?:秒|分钟|小时|天|周|个月|年)前)/.test(partPlainText(part)),
  );
  const relativeTime =
    !hasRelativePart && isExactDateTime(page.publishedAt)
      ? formatTimeAgoZh(page.publishedAt)
      : null;
  const firstTimeIdx = metaParts.findIndex((part) => part.kind === 'time');

  const sourceSections = Array.isArray(page.sections) ? page.sections : [];
  const firstBody = sourceSections.find(section => section.kind === 'body' && section.blocks?.length);
  const primaryCopy = firstBody?.blocks ?? supplementBodyBlocks ?? [];
  const isPost = /^https?:\/\/(?:www\.)?(x|twitter)\.com\//i.test(originalUrl ?? page.source?.url ?? '');
  const complete = fullTextStatus === 'complete' && primaryCopy.length > 0;
  const shortPost = complete && isPost && Boolean(firstBody) &&
    primaryCopy.reduce((sum,b) => sum + (b.text?.length ?? 0) + (b.items?.join('').length ?? 0),0) <= 320;
  // Preserve the order of the publisher's text, figures and tables. Keep
  // auxiliary reports below the story, and give a short source post priority.
  const trailing = new Set(['reason','related-reports','same-event','topics','related-story']);
  if (shortPost) trailing.add('guide');
  const sections = complete && firstBody
    ? [...sourceSections.filter(s => !trailing.has(s.kind)), ...sourceSections.filter(s => trailing.has(s.kind))]
    : sourceSections;
  const albumBlocks = complete
    ? [...primaryCopy, ...sections.filter(s => s.kind === 'gallery').flatMap(s => s.blocks ?? [])] : [];
  const hasPageBodySection = sections.some(
    (s) => s.kind === 'body' && Array.isArray(s.blocks) && s.blocks.length > 0,
  );
  const hasSupplementBody = Boolean(
    !hasPageBodySection && Array.isArray(supplementBodyBlocks) && supplementBodyBlocks.length > 0,
  );
  const hasAnyFullText = hasPageBodySection || hasSupplementBody;
  const lastGuideOrReasonIdx = (() => {
    let idx = -1;
    sections.forEach((s, i) => {
      if (s.kind === 'guide' || s.kind === 'reason') idx = i;
    });
    return idx;
  })();

  const reasonSection = sections.find((s) => s.kind === 'reason');
  const topicsSection = sections.find((s) => s.kind === 'topics');
  const safeOriginal = safeLink(originalUrl || page.source?.url);
  const safeAihotEntry = safeLink(aihotEntryUrl);
  const publisherName = sourceName?.trim() || page.source?.name?.trim();
  const authorByline = byline?.trim() || page.byline?.trim();
  const defaultBodyLabel = translationByline?.trim()
    ? (isPost ? '原帖完整译文' : '完整中文译文') : (isPost ? '原帖全文' : '出版方原文');

  const hasRightRail = !embedded && Boolean(
    safeOriginal ||
      reasonSection ||
      (topicsSection && topicsSection.links && topicsSection.links.length > 0) ||
      hasSelectedBadge ||
      scoreValue,
  );

  const qualifiedLeadMedia = (() => {
    const selected = selectEditorialPhoto(leadMedia, 'detail');
    if (!selected) return undefined;
    const bodyImageKeys = collectBlockImageKeys(supplementBodyBlocks);
    for (const sec of sections) {
      if (Array.isArray(sec.blocks)) collectBlockImageKeys(sec.blocks, bodyImageKeys);
    }
    return isMediaDuplicateOfKeys(selected, bodyImageKeys) ? undefined : selected;
  })();

  const renderSupplementOrShortStatus = () => {
    if (hasSupplementBody && supplementBodyBlocks) {
      return (
        <section className="aihot-body-section" data-reader-body tabIndex={-1}>
          <div className="aihot-body-bar">
            <span className="aihot-body-label">{defaultBodyLabel}</span>
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-[var(--aihot-ink-4)]">
              {publisherName && <span>{publisherName}</span>}
              {authorByline && authorByline !== publisherName && <span>{authorByline}</span>}
              {translationByline && <span>{translationByline}</span>}
              {safeOriginal && (
                <a
                  href={safeOriginal}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-0.5 text-[var(--aihot-accent)] no-underline hover:underline"
                >
                  <span>查看原文</span>
                  <ArrowUpRight size={12} aria-hidden="true" />
                </a>
              )}
            </div>
          </div>
          <div className="aihot-prose">
            <OrderedBodyBlocks
              blocks={supplementBodyBlocks}
              keyPrefix="supp-body"
              allEvents={allEvents}
              onOpenFeature={onOpenFeature}
              showImageCredit
            />
          </div>
        </section>
      );
    }

    if (!hasAnyFullText && (fullTextStatus === 'unavailable' || safeOriginal || safeAihotEntry)) {
      const reasonText =
        fullTextReason?.trim() ||
        '当前仅收录 AIHOT 导读，未获取原发布方完整正文。请通过下方链接前往原发布方阅读完整内容。';
      return (
        <section className="aihot-fulltext-notice" role="note" aria-label="全文状态说明">
          <p className="m-0">{reasonText}</p>
          {(safeOriginal || safeAihotEntry) && (
            <div className="aihot-fulltext-notice-actions">
              {safeOriginal && (
                <a href={safeOriginal} target="_blank" rel="noopener noreferrer">
                  <span>前往{publisherName ? ` ${publisherName} ` : ''}阅读原文</span>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </a>
              )}
              {safeAihotEntry && safeAihotEntry !== safeOriginal && (
                <a href={safeAihotEntry} target="_blank" rel="noopener noreferrer">
                  <span>查看 AIHOT 条目</span>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </a>
              )}
            </div>
          )}
        </section>
      );
    }

    return null;
  };

  const verdictBadges = (hasSelectedBadge || scoreValue) && (
    <>
      {hasSelectedBadge && <span className="aihot-badge-selected">精选</span>}
      {scoreValue && (
        <span className="aihot-badge-score">
          AI 评分 <b>{scoreValue}</b>
        </span>
      )}
    </>
  );

  return (
    <div className={`aihot-reader-root${warmPaperTheme ? ' wb-event-surface' : ''}${embedded ? ' is-embedded' : ''}`}>
      <div className={embedded ? 'wb-event-embedded-page' : `aihot-item-layout${hasRightRail ? '' : ' is-single-col'}`}>
        <ReaderPhotos key={originalUrl ?? page.title} blocks={albumBlocks}>
        <article className={embedded ? 'wb-event-embedded-article' : 'aihot-item-main'} aria-labelledby={hideTitle ? undefined : headingId}>
          {!hideTitle && (metaParts.length > 0 || hasSelectedBadge || scoreValue) && (
            <div className="aihot-pub-meta">
              {metaParts.map((part, idx) => {
                const content = part.inline?.length
                  ? renderInlineNodes(part.inline, `pub-${idx}`, { allEvents, onOpenFeature })
                  : part.text;
                if (!content) return null;
                if (part.kind === 'time') {
                  return (
                    <Fragment key={idx}>
                      <time dateTime={page.publishedAt} className="aihot-pub-time">
                        {content}
                      </time>
                      {idx === firstTimeIdx && relativeTime && <span>· {relativeTime}</span>}
                    </Fragment>
                  );
                }
                return (
                  <span key={idx} className={idx === 0 ? 'aihot-pub-source' : undefined}>
                    {content}
                  </span>
                );
              })}
              {verdictBadges && (
                <span className="aihot-inline-flex-only items-center gap-1.5 ml-1">
                  {verdictBadges}
                </span>
              )}
            </div>
          )}

          {!hideTitle && (
            <h1 id={headingId} tabIndex={-1} className="aihot-title">
              {page.titleInline?.length
                ? renderInlineNodes(page.titleInline, 'title', { allEvents, onOpenFeature })
                : page.title}
            </h1>
          )}

          {qualifiedLeadMedia && (
            <div className="my-5">
              <SafeStoryPhoto
                photo={qualifiedLeadMedia}
                className={
                  qualifiedLeadMedia.aspect === 'portrait' ||
                  qualifiedLeadMedia.editorialValue?.placement === 'small'
                    ? 'max-w-sm'
                    : ''
                }
                priority
              />
            </div>
          )}

          {sections.map((section, sIdx) => {
            const skey = `sec-${sIdx}-${section.kind}`;

            if (section.kind === 'subtitle') {
              const firstBlock = section.blocks?.[0];
              if (!firstBlock) return null;
              return (
                <p key={skey} className="aihot-subtitle">
                  {firstBlock.inline?.length
                    ? renderInlineNodes(firstBlock.inline, skey, { allEvents, onOpenFeature })
                    : firstBlock.text}
                </p>
              );
            }

            if (section.kind === 'guide') {
              const rawHeading = section.heading?.trim();
              const guideLabel =
                !rawHeading || rawHeading === 'AI 导读' ? 'AIHOT 导读' : rawHeading;
              return (
                <Fragment key={skey}>
                  <section className="aihot-guide-section">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="aihot-guide-heading">{guideLabel}</div>
                      {complete && !shortPost && <JumpToBody label={isPost ? '读原帖' : '读全文'} />}
                      {safeAihotEntry && (
                        <a
                          href={safeAihotEntry}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-0.5 text-[12px] text-[var(--aihot-ink-4)] no-underline hover:text-[var(--aihot-accent)] hover:underline"
                        >
                          <span>AIHOT 条目</span>
                          <ArrowUpRight size={12} aria-hidden="true" />
                        </a>
                      )}
                    </div>
                    <div className="aihot-guide-body">
                      <OrderedBodyBlocks
                        blocks={section.blocks}
                        keyPrefix={skey}
                        allEvents={allEvents}
                        onOpenFeature={onOpenFeature}
                      />
                    </div>
                    {!qualifiedLeadMedia && !shortPost && <PicturePreview />}
                  </section>
                  {sIdx === lastGuideOrReasonIdx && renderSupplementOrShortStatus()}
                </Fragment>
              );
            }

            if (section.kind === 'reason') {
              return (
                <Fragment key={skey}>
                  <section className={hasRightRail ? 'aihot-reason-section aihot-inline-only' : 'aihot-reason-section'}>
                    {section.heading && <div className="aihot-reason-heading">{section.heading}</div>}
                    <div className="aihot-reason-body">
                      <OrderedBodyBlocks
                        blocks={section.blocks}
                        keyPrefix={skey}
                        allEvents={allEvents}
                        onOpenFeature={onOpenFeature}
                      />
                    </div>
                  </section>
                  {sIdx === lastGuideOrReasonIdx && renderSupplementOrShortStatus()}
                </Fragment>
              );
            }

            if (section.kind === 'same-event') {
              if (!section.blocks?.length) return null;
              return (
                <section key={skey} className="aihot-same-event">
                  <OrderedBodyBlocks
                    blocks={section.blocks}
                    keyPrefix={skey}
                    allEvents={allEvents}
                    onOpenFeature={onOpenFeature}
                  />
                </section>
              );
            }

            if (section.kind === 'item-progress' && section.heading && section.reports?.length) {
              return (
                <details key={skey} className="aihot-related-reports aihot-progress">
                  <summary>{section.heading}</summary>
                  <ul className="aihot-reports-list">
                    {section.reports.map((row) => {
                      const href = safeHttpsLink(row.url);
                      return (
                        <li key={row.id || row.url} className="aihot-report-row">
                          <time dateTime={row.timelineAt || undefined}>{row.timeText}</time>
                          {href ? (
                            <a href={href} className="aihot-report-title" target="_blank" rel="noopener noreferrer">
                              {row.title}
                            </a>
                          ) : <span className="aihot-report-title">{row.title}</span>}
                          <span className="aihot-report-source">{row.sourceName}</span>
                        </li>
                      );
                    })}
                  </ul>
                </details>
              );
            }

            if (section.kind === 'related-reports') {
              return (
                <RelatedReportsSection
                  key={skey}
                  section={section}
                  allEvents={allEvents}
                  onOpenFeature={onOpenFeature}
                />
              );
            }

            if (section.kind === 'body') {
              const variants = Array.isArray(section.variants) ? section.variants : [];
              const notices = Array.isArray(section.notices) ? section.notices : [];
              const isCompleteFullText = fullTextStatus === 'complete';
              const originalAfterTranslation = Boolean(translationByline && firstBody && section !== firstBody &&
                /原文/.test(section.heading ?? ''));
              const bodyHeading = isCompleteFullText
                ? (originalAfterTranslation ? (isPost ? '原帖' : '出版方原文') : defaultBodyLabel)
                : section.heading?.trim() || defaultBodyLabel;
              return (
                <section key={skey} className="aihot-body-section"
                  data-reader-body={section === firstBody ? true : undefined} tabIndex={-1}>
                  <div className="aihot-body-bar">
                    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                      <span className="aihot-body-label">{bodyHeading}</span>
                      {publisherName && (
                        <span className="text-[12px] text-[var(--aihot-ink-4)]">{publisherName}</span>
                      )}
                      {authorByline && authorByline !== publisherName && (
                        <span className="text-[12px] text-[var(--aihot-ink-4)]">{authorByline}</span>
                      )}
                      {translationByline && !originalAfterTranslation && (
                        <span className="text-[12px] text-[var(--aihot-ink-4)]">{translationByline}</span>
                      )}
                      {safeOriginal && (
                        <a
                          href={safeOriginal}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-0.5 text-[12px] text-[var(--aihot-accent)] no-underline hover:underline"
                        >
                          <span>原文入口</span>
                          <ArrowUpRight size={12} aria-hidden="true" />
                        </a>
                      )}
                    </div>
                    {variants.length > 0 && (
                      <div className="aihot-variant-tabs" aria-label="正文语言">
                        {variants.map((variant, vIdx) => {
                          const href = safeLink(variant.url);
                          if (variant.current || !href) {
                            return (
                              <span
                                key={vIdx}
                                aria-current={variant.current ? 'page' : undefined}
                                className={`aihot-variant-tab${variant.current ? ' is-current' : ''}`}
                              >
                                {variant.text}
                              </span>
                            );
                          }
                          return (
                            <a
                              key={vIdx}
                              href={href}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="aihot-variant-tab"
                            >
                              {variant.text}
                            </a>
                          );
                        })}
                      </div>
                    )}
                  </div>
                  {typeof section.disclosure === 'string' && section.disclosure.trim() && (
                    <p className="aihot-body-disclosure">{section.disclosure.trim()}</p>
                  )}
                  {notices.length > 0 && (
                    <div className="aihot-body-notice">
                      <OrderedBodyBlocks
                        blocks={notices}
                        keyPrefix={`${skey}-notice`}
                        allEvents={allEvents}
                        onOpenFeature={onOpenFeature}
                      />
                    </div>
                  )}
                  <div className="aihot-prose">
                    <OrderedBodyBlocks
                      blocks={section.blocks}
                      keyPrefix={`${skey}-body`}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                      showImageCredit
                    />
                  </div>
                </section>
              );
            }

            if (section.kind === 'gallery') {
              return (
                <section key={skey} className="aihot-gallery aihot-prose">
                  <OrderedBodyBlocks
                    blocks={section.blocks}
                    keyPrefix={skey}
                    allEvents={allEvents}
                    onOpenFeature={onOpenFeature}
                    showImageCredit
                  />
                </section>
              );
            }

            if (section.kind === 'quoted-post') {
              const quotedLinks = (section.links ?? []).filter((l) => Boolean(safeLink(l?.url)));
              const rawDisclosure = section.disclosure;
              const disclosureText =
                typeof rawDisclosure === 'string' ? rawDisclosure.trim() : '';
              const disclosureObj =
                rawDisclosure && typeof rawDisclosure === 'object' ? rawDisclosure : null;
              const disclosureBlocks =
                disclosureObj && Array.isArray(disclosureObj.blocks)
                  ? disclosureObj.blocks
                  : [];
              const disclosureHeading =
                disclosureObj && typeof disclosureObj.heading === 'string' && disclosureObj.heading.trim()
                  ? disclosureObj.heading.trim()
                  : '原文';
              const hasDisclosure = Boolean(disclosureText || disclosureBlocks.length > 0);
              const hasHeading = Boolean(section.headingInline?.length || section.heading?.trim());
              const parts = section.headingInline;
              const accountHeading = parts?.length === 4 && parts.every(node => !node?.tag && node?.text?.trim()) &&
                parts[0].text === '引用' && parts[2].text === '@';

              return (
                <section key={skey} className="aihot-quoted-post">
                  {hasHeading && (
                    <div className="aihot-quoted-head">
                      {accountHeading ? (
                        <>{parts[0].text} <strong>{parts[1].text}</strong> <span>@{parts[3].text}</span></>
                      ) : section.headingInline?.length
                        ? renderInlineNodes(section.headingInline, `${skey}-qh`, {
                            allEvents,
                            onOpenFeature,
                          })
                        : section.heading?.trim()}
                    </div>
                  )}
                  <div className="aihot-prose">
                    <OrderedBodyBlocks
                      blocks={section.blocks}
                      keyPrefix={skey}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                  {quotedLinks.length > 0 && (
                    <div className="aihot-quoted-links">
                      {quotedLinks.map((link, lIdx) => {
                        const href = safeLink(link.url)!;
                        const matched = resolveAihotInSiteFeature(href, allEvents);
                        if (matched) {
                          return (
                            <a
                              key={lIdx}
                              href={featureHref(matched.id)}
                              onClick={(e) => followInternal(e, () => onOpenFeature(matched.id))}
                              className="aihot-quoted-link"
                            >
                              <span>{link.text}</span>
                              <ChevronRight size={13} aria-hidden="true" />
                            </a>
                          );
                        }
                        return (
                          <a
                            key={lIdx}
                            href={href}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="aihot-quoted-link"
                          >
                            <span>{link.text}</span>
                            <ArrowUpRight size={13} aria-hidden="true" />
                          </a>
                        );
                      })}
                    </div>
                  )}
                  {hasDisclosure && (
                    <details className="aihot-quoted-disclosure">
                      <summary className="aihot-quoted-disclosure-summary">
                        <span>{disclosureHeading}</span>
                        <ChevronDown size={14} aria-hidden="true" className="aihot-quoted-disclosure-icon" />
                      </summary>
                      <div className="aihot-quoted-disclosure-body aihot-prose">
                        {disclosureBlocks.length > 0 ? (
                          <OrderedBodyBlocks
                            blocks={disclosureBlocks}
                            keyPrefix={`${skey}-disc`}
                            allEvents={allEvents}
                            onOpenFeature={onOpenFeature}
                          />
                        ) : (
                          <p>{disclosureText}</p>
                        )}
                      </div>
                    </details>
                  )}
                </section>
              );
            }

            if (section.kind === 'x-embed') {
              const link = section.links?.[0];
              return link ? <OfficialXPost key={skey} url={link.url} text={link.text} /> : null;
            }

            if (section.kind === 'source') {
              return (
                <div key={skey} className="aihot-source-section">
                  <OrderedBodyBlocks
                    blocks={section.blocks}
                    keyPrefix={skey}
                    allEvents={allEvents}
                    onOpenFeature={onOpenFeature}
                  />
                </div>
              );
            }

            if (section.kind === 'topics') {
              const links = (section.links ?? []).filter((l) => Boolean(safeLink(l.url)));
              if (links.length === 0) return null;
              return (
                <div key={skey} className="aihot-topics-list aihot-topics-inline aihot-inline-flex-only">
                  {links.map((link, lIdx) => (
                    <a
                      key={lIdx}
                      href={safeLink(link.url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="aihot-chip"
                    >
                      {link.text}
                    </a>
                  ))}
                </div>
              );
            }

            if (section.kind === 'related-story') {
              const links = (section.links ?? []).filter((l) => Boolean(safeLink(l.url)));
              if (links.length === 0) return null;
              const viewAll = links.find((l) => l.text.includes('查看完整事件'));
              const storyItems = links.filter((l) => l !== viewAll);
              const renderStoryLink = (
                link: { text: string; url: string },
                className: string,
                withChevron = false,
                k?: string | number,
              ) => {
                const safeHref = safeLink(link.url);
                if (!safeHref) return null;
                try {
                  const parsed = new URL(safeHref);
                  if (parsed.hostname === 'aihot.news' || parsed.hostname === 'www.aihot.news') {
                    const storyMatch = /^\/story\/([A-Za-z0-9_-]{1,100})\/?$/.exec(parsed.pathname);
                    if (storyMatch && onOpenEvent) {
                      const mappedEventId = eventIndex?.features?.[`aihot-${storyMatch[1]}`];
                      if (mappedEventId && isValidFeatureId(mappedEventId)) {
                        return (
                          <a
                            key={k}
                            href={eventHref(mappedEventId)}
                            onClick={(e) => followInternal(e, () => onOpenEvent(mappedEventId))}
                            className={className}
                          >
                            {link.text}
                            {withChevron && <ChevronRight size={14} aria-hidden="true" />}
                          </a>
                        );
                      }
                    }
                  }
                } catch {
                  // fall through
                }
                const matched = resolveAihotInSiteFeature(safeHref, allEvents);
                if (matched) {
                  return (
                    <a
                      key={k}
                      href={featureHref(matched.id)}
                      onClick={(e) => followInternal(e, () => onOpenFeature(matched.id))}
                      className={className}
                    >
                      {link.text}
                      {withChevron && <ChevronRight size={14} aria-hidden="true" />}
                    </a>
                  );
                }
                return (
                  <a
                    key={k}
                    href={safeHref}
                    target="_blank"
                    rel="noopener noreferrer"
                    className={className}
                  >
                    {link.text}
                    {withChevron && <ChevronRight size={14} aria-hidden="true" />}
                  </a>
                );
              };

              return (
                <section key={skey} className="aihot-related-story">
                  <div className="aihot-related-story-head">
                    <h2>{section.heading || '所属事件'}</h2>
                    {viewAll && renderStoryLink(viewAll, 'aihot-related-story-all', true)}
                  </div>
                  {storyItems.map((item, idx) =>
                    renderStoryLink(item, 'aihot-related-story-link', false, idx),
                  )}
                </section>
              );
            }

            const fallbackTitle = section.heading?.trim() || section.title?.trim();
            const hasFallbackHeading = Boolean(section.headingInline?.length || fallbackTitle);
            const fallbackBlocks = Array.isArray(section.blocks) ? section.blocks : [];
            const fallbackNotices = Array.isArray(section.notices) ? section.notices : [];
            const fallbackLinks = (section.links ?? []).filter((l) => Boolean(safeLink(l?.url)));
            if (
              !hasFallbackHeading &&
              fallbackBlocks.length === 0 &&
              fallbackNotices.length === 0 &&
              fallbackLinks.length === 0
            ) {
              return null;
            }
            return (
              <section key={skey} className="aihot-generic-section">
                {hasFallbackHeading && (
                  <h2 className="aihot-generic-heading">
                    {section.headingInline?.length
                      ? renderInlineNodes(section.headingInline, `${skey}-gh`, {
                          allEvents,
                          onOpenFeature,
                        })
                      : fallbackTitle}
                  </h2>
                )}
                {fallbackNotices.length > 0 && (
                  <div className="aihot-body-notice">
                    <OrderedBodyBlocks
                      blocks={fallbackNotices}
                      keyPrefix={`${skey}-gnotice`}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                )}
                {fallbackBlocks.length > 0 && (
                  <div className="aihot-prose">
                    <OrderedBodyBlocks
                      blocks={fallbackBlocks}
                      keyPrefix={`${skey}-gblk`}
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                )}
                {fallbackLinks.length > 0 && (
                  <ul className="aihot-generic-links">
                    {fallbackLinks.map((link, lIdx) => {
                      const href = safeLink(link.url)!;
                      const matched = resolveAihotInSiteFeature(href, allEvents);
                      return (
                        <li key={lIdx}>
                          {matched ? (
                            <a
                              href={featureHref(matched.id)}
                              onClick={(e) => followInternal(e, () => onOpenFeature(matched.id))}
                            >
                              {link.text}
                            </a>
                          ) : (
                            <a href={href} target="_blank" rel="noopener noreferrer">
                              {link.text}
                            </a>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>
            );
          })}
          {lastGuideOrReasonIdx === -1 && renderSupplementOrShortStatus()}
        </article>
        </ReaderPhotos>

        {hasRightRail && (
          <aside className="aihot-item-rail" aria-label="文章侧栏">
            {safeOriginal && (
              <div className="aihot-rail-actions">
                <a
                  href={safeOriginal}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="aihot-original-btn"
                >
                  <span>打开原文</span>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </a>
              </div>
            )}

            {(reasonSection || hasSelectedBadge || scoreValue) && (
              <section className="aihot-rail-section">
                <h2 className="aihot-rail-title">
                  {reasonSection?.heading || (scoreValue ? 'AI 评分' : '推荐理由')}
                </h2>
                {verdictBadges && <div className="aihot-rail-verdict">{verdictBadges}</div>}
                {reasonSection && (
                  <div className="aihot-rail-reason">
                    <OrderedBodyBlocks
                      blocks={reasonSection.blocks}
                      keyPrefix="rail-reason"
                      allEvents={allEvents}
                      onOpenFeature={onOpenFeature}
                    />
                  </div>
                )}
              </section>
            )}

            {topicsSection && topicsSection.links && topicsSection.links.length > 0 && (
              <section className="aihot-rail-section">
                <h2 className="aihot-rail-title">主题</h2>
                <div className="aihot-topics-list">
                  {topicsSection.links
                    .filter((l) => Boolean(safeLink(l.url)))
                    .map((link, idx) => (
                      <a
                        key={idx}
                        href={safeLink(link.url)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="aihot-chip"
                      >
                        {link.text}
                      </a>
                    ))}
                </div>
              </section>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
