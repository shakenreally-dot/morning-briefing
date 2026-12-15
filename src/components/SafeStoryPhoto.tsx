import { useEffect, useState, type MouseEventHandler } from 'react';
import type { StoryMedia, WorkbenchTimelineMedia } from '../types/news';
import { normalizeUrlKey, safeLink } from '../utils/reading';

type MediaPhotoInput = Partial<
  Pick<
    StoryMedia,
    | 'src'
    | 'alt'
    | 'caption'
    | 'credit'
    | 'sourceUrl'
    | 'sourceLocator'
    | 'rightsUrl'
    | 'rightsLabel'
    | 'rightsLocator'
    | 'rightsNotice'
    | 'preview'
    | 'aspect'
    | 'editorialValue'
  >
> & { url?: string };

interface SafeStoryPhotoProps {
  photo?: MediaPhotoInput | WorkbenchTimelineMedia;
  src?: string;
  alt?: string;
  caption?: string;
  credit?: string;
  priority?: boolean;
  card?: boolean;
  compactCredit?: boolean;
  articleLink?: { href: string; label: string; onClick: MouseEventHandler<HTMLAnchorElement> };
  className?: string;
  imgClassName?: string;
  aspectClassName?: string;
  onAvailabilityChange?: (available: boolean) => void;
}

export function parseCardPreviews(content = '') {
  const result = new Map<string, string>();
  for (const token of content.split(' ')) {
    const match = /^(?:((?:news\/)?[a-z0-9_-]{1,100}\.(?:jpg|jpeg|png|webp))~)?([a-f0-9]{24})$/.exec(token);
    if (match) result.set(match[1] ?? match[2], match[2]);
  }
  return result;
}

const builtPreviews = parseCardPreviews(typeof document === 'undefined' ? '' :
  document.querySelector<HTMLMetaElement>('meta[name="news-card-previews"]')?.content);

export function cardPreview(src: string, manifest = builtPreviews): string | undefined {
  const match = /^\.\/media\/((?:news\/)?([a-z0-9_-]{1,100})\.(?:jpg|jpeg|png|webp))$/.exec(src);
  if (!match) return;
  const key = manifest.get(match[1]) ?? (match[1].startsWith('news/') && manifest.get(match[2]));
  if (key) return './media/previews/' + key + '.webp';
}

function isSafeLocalMediaPath(value?: string): boolean {
  if (!value) return false;
  const trimmed = value.trim();
  if (trimmed.includes('..')) return false;
  return /^(?:\.\/|\/)?media\/[\w./-]+\.(?:jpg|jpeg|png|webp|avif|gif)$/i.test(trimmed);
}

function resolvePhotoSrc(photo?: MediaPhotoInput, explicitSrc?: string): string | undefined {
  return (explicitSrc ?? photo?.src ?? photo?.url)?.trim() || undefined;
}

function isQualifiedRemotePhoto(photo: MediaPhotoInput | undefined, candidateSrc: string): boolean {
  if (!safeLink(candidateSrc)) return false;
  if (!safeLink(photo?.sourceUrl)) return false;
  const licensed = Boolean(photo?.rightsLabel && safeLink(photo?.rightsUrl));
  return licensed || Boolean(photo?.preview) || Boolean(safeLink(photo?.rightsUrl));
}

function StoryPhotoCredit({ photo }: { photo: MediaPhotoInput }) {
  const source = safeLink(photo.sourceUrl);
  const rights = safeLink(photo.rightsUrl);
  return (
    <>
      {photo.caption && <span>{photo.caption}</span>}
      {photo.credit && (
        <>
          {photo.caption ? ' · ' : ''}
          {source ? (
            <a
              href={source}
              target="_blank"
              rel="noreferrer"
              title={photo.sourceLocator}
              className="underline underline-offset-2"
            >
              {photo.credit}
            </a>
          ) : (
            <span>{photo.credit}</span>
          )}
        </>
      )}
      {rights && photo.rightsLabel && (
        <>
          {' · '}
          <a
            href={rights}
            target="_blank"
            rel="noreferrer"
            title={photo.rightsLocator}
            className="underline underline-offset-2"
          >
            {photo.rightsLabel}
          </a>
        </>
      )}
      {photo.preview && <span> · 原报道链接预览</span>}
      {photo.rightsNotice && <span className="block">{photo.rightsNotice}</span>}
    </>
  );
}

function photoPhrase(value: string) {
  return value.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
}

/**
 * Editorial photo selector preserving editorialValue scoring/placement and rights/preview gating.
 */
export function selectEditorialPhoto<T extends MediaPhotoInput>(
  photo: T | undefined,
  surface: 'lead' | 'feed' | 'detail',
): T | undefined {
  const src = resolvePhotoSrc(photo);
  if (!photo || !src || !photo.caption || !photo.credit || !safeLink(photo.sourceUrl)) {
    return undefined;
  }
  if (!isSafeLocalMediaPath(src) && !safeLink(src)) return undefined;
  const licensed = Boolean(photo.rightsLabel && safeLink(photo.rightsUrl));
  if (!licensed && !photo.preview) return undefined;

  const value = photo.editorialValue;
  if (value) {
    if (value.placement === 'omit') return undefined;
    // Allow both 'large' and 'small' qualified photos on lead (caller sizes 'small' compactly).
    return photo;
  }

  if (
    surface === 'lead' &&
    (!licensed || photo.aspect === 'portrait' || /资料照|资料图|示意图|示意照/u.test(photo.caption))
  ) {
    return undefined;
  }
  return photo;
}

export function photosByParagraph(
  paragraphs: string[],
  photos: StoryMedia[] = [],
  references: { url: string; locator?: string }[][] = [],
) {
  const byParagraph = new Map<number, StoryMedia[]>();
  const used = new Set<string>();
  for (const photo of photos) {
    if (!selectEditorialPhoto(photo, 'detail')) continue;
    const match = photo.afterText;
    if (used.has(photo.src)) continue;
    let index = match ? paragraphs.findIndex((paragraph) => paragraph.includes(match)) : -1;
    const photoSource = safeLink(photo.sourceUrl);
    if (index < 0 && photoSource && photo.afterSource) {
      const sourceKey = normalizeUrlKey(photoSource);
      const context = photoPhrase(photo.afterSource);
      index = references.findIndex((refs) =>
        refs.some((ref) => {
          const url = safeLink(ref.url);
          const locator = photoPhrase(ref.locator ?? '');
          return (
            url &&
            normalizeUrlKey(url) === sourceKey &&
            locator.length >= 6 &&
            context.includes(locator)
          );
        }),
      );
    }
    if (index < 0) continue;
    used.add(photo.src);
    byParagraph.set(index, [...(byParagraph.get(index) ?? []), photo]);
  }
  return byParagraph;
}

/**
 * Covers both legacy story.media objects ({ src, caption, credit, aspect, sourceUrl? })
 * and qualified editorial photos with rights/preview/editorialValue metadata.
 */
export function SafeStoryPhoto({
  photo,
  src,
  alt = photo?.alt || '',
  caption = photo?.caption,
  credit = photo?.credit,
  priority = false,
  card = false,
  compactCredit = false,
  articleLink,
  className = '',
  imgClassName = 'news-photo-img',
  aspectClassName = photo?.aspect === 'portrait' ? 'aspect-[4/5]' : 'aspect-[16/9]',
  onAvailabilityChange,
}: SafeStoryPhotoProps) {
  const [failedSrc, setFailedSrc] = useState<string>();
  const [failedPreview, setFailedPreview] = useState<string>();
  const candidateSrc = resolvePhotoSrc(photo, src);
  const omitted = photo?.editorialValue?.placement === 'omit';
  const localPhoto = Boolean(candidateSrc && isSafeLocalMediaPath(candidateSrc));
  const linkedPhoto = Boolean(candidateSrc && isQualifiedRemotePhoto(photo, candidateSrc));
  const imageSrc = !omitted && (localPhoto || linkedPhoto) ? candidateSrc : undefined;

  useEffect(() => {
    onAvailabilityChange?.(Boolean(imageSrc && imageSrc !== failedSrc));
  }, [failedSrc, imageSrc, onAvailabilityChange]);

  if (!imageSrc || imageSrc === failedSrc) return null;

  const preview = card && failedPreview !== imageSrc ? cardPreview(imageSrc) : undefined;
  const frame = (
    <div className={`news-photo-frame ${aspectClassName}`}>
      <img
        key={preview || imageSrc}
        src={preview || imageSrc}
        alt={alt || caption || ''}
        loading={priority ? 'eager' : 'lazy'}
        fetchPriority={priority ? 'high' : undefined}
        decoding="async"
        referrerPolicy="no-referrer"
        onError={() => preview ? setFailedPreview(imageSrc) : setFailedSrc(imageSrc)}
        style={photo ? { filter: 'none' } : undefined}
        className={imgClassName}
      />
    </div>
  );

  return (
    <figure className={`min-w-0 ${className}`}>
      {articleLink ? (
        <a
          href={articleLink.href}
          aria-label={articleLink.label}
          onClick={articleLink.onClick}
          tabIndex={-1}
        >
          {frame}
        </a>
      ) : (
        frame
      )}
      {(caption || credit) && (
        <figcaption className="font-ui mt-1.5 break-words text-[11.5px] leading-snug text-[var(--ink-muted)]">
          {compactCredit && photo?.credit && safeLink(photo.sourceUrl) && photo.rightsLabel && safeLink(photo.rightsUrl) ? (
            <>
              <a href={safeLink(photo.sourceUrl)} target="_blank" rel="noreferrer">{photo.credit}</a>
              {' · '}
              <a href={safeLink(photo.rightsUrl)} title={photo.rightsLabel} target="_blank" rel="noreferrer">配图出处</a>
            </>
          ) : photo ? (
            <StoryPhotoCredit photo={photo} />
          ) : (
            [caption, credit].filter(Boolean).join(' · ')
          )}
        </figcaption>
      )}
    </figure>
  );
}
