import { useEffect, useState, type MouseEventHandler } from 'react';
import type { StoryMedia } from '../types/news';
import { normalizeUrlKey, safeLink } from '../utils/reading';

interface SafeStoryPhotoProps {
  photo?: Partial<Pick<StoryMedia, 'src' | 'alt' | 'caption' | 'credit' | 'sourceUrl' | 'sourceLocator'
    | 'rightsUrl' | 'rightsLabel' | 'rightsLocator' | 'rightsNotice' | 'preview' | 'aspect'>>;
  src?: string;
  alt?: string;
  caption?: string;
  credit?: string;
  priority?: boolean;
  articleLink?: { href: string; label: string; onClick: MouseEventHandler<HTMLAnchorElement> };
  className?: string;
  imgClassName?: string;
  aspectClassName?: string;
  onAvailabilityChange?: (available: boolean) => void;
}

function StoryPhotoCredit({ photo }: { photo: NonNullable<SafeStoryPhotoProps['photo']> }) {
  const source = safeLink(photo.sourceUrl);
  const rights = safeLink(photo.rightsUrl);
  return (
    <>
      {photo.caption && <span>{photo.caption}</span>}
      {photo.credit && (
        <>
          {' · '}
          {source ? (
            <a href={source} target="_blank" rel="noreferrer" title={photo.sourceLocator} className="underline underline-offset-2">
              {photo.credit}
            </a>
          ) : <span>{photo.credit}</span>}
        </>
      )}
      {rights && photo.rightsLabel && (
        <>
          {' · '}
          <a href={rights} target="_blank" rel="noreferrer" title={photo.rightsLocator} className="underline underline-offset-2">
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

export function selectEditorialPhoto<T extends Partial<Pick<StoryMedia, 'src' | 'caption' | 'credit' | 'sourceUrl' | 'rightsUrl' | 'rightsLabel' | 'preview' | 'aspect' | 'editorialValue'>>>(
  photo: T | undefined,
  surface: 'lead' | 'feed' | 'detail',
): T | undefined {
  if (!photo?.src || !photo.caption || !photo.credit || !safeLink(photo.sourceUrl)) return undefined;
  const licensed = Boolean(photo.rightsLabel && safeLink(photo.rightsUrl));
  if (!licensed && !photo.preview) return undefined;
  const value = photo.editorialValue;
  if (value) {
    if (value.placement === 'omit' || (surface === 'lead' && value.placement !== 'large')) return undefined;
    return photo;
  }
  if (surface === 'lead' && (!licensed || photo.aspect === 'portrait' || /资料照|资料图|示意图|示意照/u.test(photo.caption))) return undefined;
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
      index = references.findIndex((refs) => refs.some((ref) => {
        const url = safeLink(ref.url);
        const locator = photoPhrase(ref.locator ?? '');
        return url && normalizeUrlKey(url) === sourceKey && locator.length >= 6 && context.includes(locator);
      }));
    }
    if (index < 0) continue;
    used.add(photo.src);
    byParagraph.set(index, [...(byParagraph.get(index) ?? []), photo]);
  }
  return byParagraph;
}

export function SafeStoryPhoto({
  photo,
  src = photo?.src,
  alt = photo?.alt || '',
  caption = photo?.caption,
  credit = photo?.credit,
  priority = false,
  articleLink,
  className = '',
  imgClassName = 'news-photo-img',
  aspectClassName = photo?.aspect === 'portrait' ? 'aspect-[4/5]' : 'aspect-[16/9]',
  onAvailabilityChange,
}: SafeStoryPhotoProps) {
  const [failedSrc, setFailedSrc] = useState<string>();
  const localPhoto = /^\.\/media\/[\w/-]+\.(?:jpg|jpeg|png|webp)$/i.test(src ?? '');
  const linkedPhoto = safeLink(src) && safeLink(photo?.sourceUrl) && (photo?.preview || safeLink(photo?.rightsUrl));
  const imageSrc = localPhoto || linkedPhoto ? src : undefined;

  useEffect(() => {
    onAvailabilityChange?.(Boolean(imageSrc && imageSrc !== failedSrc));
  }, [failedSrc, imageSrc, onAvailabilityChange]);

  if (!imageSrc || imageSrc === failedSrc) return null;

  const frame = (
    <div className={`news-photo-frame ${aspectClassName}`}>
      <img
        src={imageSrc}
        alt={alt || caption || ''}
        loading={priority ? 'eager' : 'lazy'}
        fetchPriority={priority ? 'high' : undefined}
        decoding="async"
        referrerPolicy="no-referrer"
        onError={() => setFailedSrc(imageSrc)}
        style={photo ? { filter: 'none' } : undefined}
        className={imgClassName}
      />
    </div>
  );
  return (
    <figure className={`min-w-0 ${className}`}>
      {articleLink ? (
        <a href={articleLink.href} aria-label={articleLink.label} onClick={articleLink.onClick} tabIndex={-1}>
          {frame}
        </a>
      ) : frame}
      {(caption || credit) && (
        <figcaption className="font-ui mt-1.5 text-[11.5px] leading-snug text-[var(--ink-muted)] break-words">
          {photo ? <StoryPhotoCredit photo={photo} /> : [caption, credit].filter(Boolean).join(' · ')}
        </figcaption>
      )}
    </figure>
  );
}
