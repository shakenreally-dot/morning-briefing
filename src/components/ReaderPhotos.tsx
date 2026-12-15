import { createContext, useContext, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ArrowDown, ArrowUpRight, ChevronLeft, ChevronRight, Expand, X, ZoomIn, ZoomOut } from 'lucide-react';
import type { AihotBlock, AihotInlineNode, AihotPhoto } from '../types/news';
import { safeLink } from '../utils/reading';
import '../styles/reader-photos.css';

type Picture = AihotPhoto & { src: string };
type Album = { pictures: Picture[]; open: (src: string) => void };
const PhotoContext = createContext<Album | null>(null);

/** Keep the publisher's sequence. Only preview credited files in our release. */
export function articlePictures(blocks: AihotBlock[]): Picture[] {
  const pictures = new Map<string, Picture>();
  function collect(photo?: AihotPhoto) {
    const src = photo?.src;
    if (!src || !/^\.\/media\/news\/[\w-]+\.(?:webp|png|jpe?g|gif|avif)$/i.test(src)
        || !photo.credit?.trim() || !safeLink(photo.sourceUrl) || pictures.has(src)) return;
    pictures.set(src, { ...photo, src });
  }
  function inline(nodes?: AihotInlineNode[]) {
    for (const node of nodes ?? []) {
      if (node.tag === 'img') collect(node.photo);
      inline(node.children);
    }
  }
  function walk(rows?: AihotBlock[]) {
    for (const block of rows ?? []) {
      if (block.kind === 'image') collect(block.photo);
      inline(block.inline);
      walk(block.blocks);
      for (const entry of block.entries ?? []) walk(entry.blocks);
      walk(block.captionBlocks);
    }
  }
  walk(blocks);
  return [...pictures.values()];
}

function PictureDialog({ pictures, initial, dismiss }: {
  pictures: Picture[]; initial: number; dismiss: () => void;
}) {
  const modal = useRef<HTMLDialogElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const touch = useRef<{ x: number; y: number } | null>(null);
  const [index, setIndex] = useState(initial);
  const [zoomed, setZoomed] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const photo = pictures[index];
  const move = (amount: number) => {
    if (pictures.length < 2) return;
    setZoomed(false);
    setUnavailable(false);
    setIndex((value) => (value + amount + pictures.length) % pictures.length);
  };
  useEffect(() => {
    if (!modal.current?.open) modal.current?.showModal();
  }, []);
  useEffect(() => {
    const el = viewport.current;
    if (el) el.scrollTo({ left: zoomed ? (el.scrollWidth - el.clientWidth) / 2 : 0, top: 0 });
  }, [index, zoomed]);
  if (!photo) return null;
  return (
    <dialog ref={modal} aria-label="报道原图" className="reader-viewer" onClose={dismiss}
      onKeyDown={(event) => {
        if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
          event.preventDefault();
          move(event.key === 'ArrowRight' ? 1 : -1);
        }
      }}>
      <div className="reader-viewer-bar">
        <span aria-live="polite" aria-atomic="true">原图 {index + 1} / {pictures.length}</span>
        <button type="button" className="reader-magnify" disabled={unavailable}
          onClick={() => setZoomed(!zoomed)} aria-label={zoomed ? '适应屏幕' : '放大图片'}>
          {zoomed ? <ZoomOut size={20} /> : <ZoomIn size={20} />}
          {zoomed ? '适应屏幕' : '放大'}
        </button>
        <button type="button" aria-label="关闭原图" onClick={() => modal.current?.close()}><X size={23} /></button>
      </div>
      <div className="reader-viewer-stage" ref={viewport} data-zoom={zoomed}
        onTouchStart={event => {
          const finger = event.touches[0];
          touch.current = !zoomed && event.touches.length === 1
            ? { x: finger.clientX, y: finger.clientY } : null;
        }}
        onTouchCancel={() => { touch.current = null; }}
        onTouchEnd={event => {
          const start = touch.current;
          touch.current = null;
          if (!start || !event.changedTouches.length || zoomed) return;
          const finger = event.changedTouches[0];
          const dx = finger.clientX - start.x;
          if (Math.abs(dx) >= 52 && Math.abs(dx) > 1.5 * Math.abs(finger.clientY - start.y)) {
            move(dx < 0 ? 1 : -1);
          }
        }}>
        {unavailable ? <p role="status">图片加载失败，可从下方来源链接核对原图。</p> : (
          <button key={photo.src} type="button" onClick={() => setZoomed(!zoomed)}
            aria-label={zoomed ? '缩回图片' : '放大查看'}>
            <img src={photo.src} alt={photo.alt || photo.caption || ('来源配图 ' + (index + 1))}
              onError={() => setUnavailable(true)} />
          </button>
        )}
      </div>
      <div className="reader-viewer-foot">
        {pictures.length > 1 && <button type="button" aria-label="上一张" onClick={() => move(-1)}><ChevronLeft /></button>}
        <div>
          {photo.caption && <p>{photo.caption}</p>}
          <a href={safeLink(photo.sourceUrl)} target="_blank" rel="noreferrer">
            {photo.credit} <ArrowUpRight size={14} />
          </a>
        </div>
        {pictures.length > 1 && <button type="button" aria-label="下一张" onClick={() => move(1)}><ChevronRight /></button>}
      </div>
    </dialog>
  );
}

export function ReaderPhotos({ blocks, children }: { blocks: AihotBlock[]; children: ReactNode }) {
  const pictures = articlePictures(blocks);
  const [src, setSrc] = useState<string>();
  const initial = pictures.findIndex(picture => picture.src === src);
  return (
    <PhotoContext.Provider value={pictures.length ? { pictures, open: setSrc } : null}>
      {children}
      {initial >= 0 && <PictureDialog pictures={pictures} initial={initial} dismiss={() => setSrc(undefined)} />}
    </PhotoContext.Provider>
  );
}

export function OpenPicture({ src, children }: { src: string; children: ReactNode }) {
  const album = useContext(PhotoContext);
  const index = album?.pictures.findIndex(pic => pic.src === src) ?? -1;
  if (!album || index < 0) return <>{children}</>;
  return (
    <button className="reader-open-picture" type="button" aria-label={'查看第 ' + (index + 1) + ' 张原图'}
      onClick={() => album.open(src)}>{children}</button>
  );
}

export function JumpToBody({ label = '读全文' }: { label?: string }) {
  return (
    <button type="button" className="reader-jump" onClick={(event) => {
      const body = event.currentTarget.closest('article')?.querySelector<HTMLElement>('[data-reader-body]');
      body?.focus({ preventScroll: true });
      body?.scrollIntoView({ block: 'start' });
    }}>{label}<ArrowDown size={14} aria-hidden="true" /></button>
  );
}

export function PicturePreview() {
  const album = useContext(PhotoContext);
  const [missing, setMissing] = useState<string[]>([]);
  if (!album) return null;
  const visible = album.pictures.filter(picture => !missing.includes(picture.src)).slice(0, 3);
  if (!visible.length) return null;
  return (
    <div className="reader-preview" role="group" aria-label="文中配图">
      <div className="reader-preview-images">
        {visible.map(picture => (
          <button key={picture.src} type="button" onClick={() => album.open(picture.src)}
            aria-label={'放大第 ' + (album.pictures.indexOf(picture) + 1) + ' 张原图'}>
            <img src={picture.src} alt={picture.caption || picture.alt || ''} decoding="async"
              onError={() => setMissing(items => [...items, picture.src])} />
          </button>
        ))}
      </div>
      <button type="button" className="reader-preview-label" onClick={() => album.open(visible[0].src)}
        aria-label={'查看报道原图，共 ' + album.pictures.length + ' 张'}>
        <Expand aria-hidden="true" size={16} />原图 {album.pictures.length} 张
      </button>
    </div>
  );
}
