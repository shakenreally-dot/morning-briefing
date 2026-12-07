import { useEffect, useState } from 'react';

interface SafeStoryPhotoProps {
  src?: string;
  alt?: string;
  caption?: string;
  credit?: string;
  priority?: boolean;
  className?: string;
  imgClassName?: string;
  aspectClassName?: string;
  onAvailabilityChange?: (available: boolean) => void;
}

/**
 * Renders only real authorized photography supplied by data.
 * Gracefully collapses to null if the asset is absent/unreadable — never fabricates images.
 */
export function SafeStoryPhoto({
  src,
  alt = '',
  caption,
  credit,
  priority = false,
  className = '',
  imgClassName = 'news-photo-img',
  aspectClassName = 'aspect-[16/9]',
  onAvailabilityChange,
}: SafeStoryPhotoProps) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
    onAvailabilityChange?.(Boolean(src));
  }, [onAvailabilityChange, src]);

  if (!src || failed) return null;

  const captionLine = [caption, credit].filter(Boolean).join(' · ');

  return (
    <figure className={`min-w-0 ${className}`}>
      <div className={`news-photo-frame ${aspectClassName}`}>
        <img
          src={src}
          alt={alt || caption || ''}
          loading={priority ? 'eager' : 'lazy'}
          decoding="async"
          onError={() => {
            setFailed(true);
            onAvailabilityChange?.(false);
          }}
          className={imgClassName}
        />
      </div>
      {captionLine && (
        <figcaption className="font-ui mt-1.5 text-[11.5px] leading-snug text-[var(--ink-muted)] break-words">
          {captionLine}
        </figcaption>
      )}
    </figure>
  );
}
