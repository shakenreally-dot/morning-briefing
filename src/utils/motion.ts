import { animate, cubicBezier, stagger } from 'animejs';

/**
 * OpenMotion Curated Motion Engine for the Broadsheet Newspaper
 * - True Center-Crease 3D Book Flip (seamless 0deg -> ±180deg, zero pause, zero blank frame)
 * - GPU-composited transforms & opacity only
 * - Full prefers-reduced-motion degradation
 */

export const EASE_SMOOTH = cubicBezier(0.42, 0, 0.18, 1);
export const EASE_EDITORIAL = cubicBezier(0.33, 1, 0.68, 1);
export const EASE_SNAPPY = cubicBezier(0.2, 0.8, 0.2, 1);

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined') return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export interface BookFlipSnapshot {
  clone: HTMLElement;
  left: number;
  width: number;
  top: number;
  height: number;
  contentOffsetY: number;
}

/**
 * Capture an exact visual DOM snapshot of the outgoing broadsheet page
 * aligned to the current viewport so the flip begins with zero visual jump.
 */
export function captureSheetSnapshot(sheetEl: HTMLElement): BookFlipSnapshot | null {
  if (prefersReducedMotion()) return null;

  const rect = sheetEl.getBoundingClientRect();
  const stickyBar = document.querySelector<HTMLElement>('.sticky-masthead');
  const stickyBottom =
    stickyBar && window.innerWidth >= 768 && getComputedStyle(stickyBar).opacity !== '0'
      ? Math.max(0, Math.round(stickyBar.getBoundingClientRect().bottom))
      : 0;

  const top = Math.max(stickyBottom, Math.round(rect.top));
  const height = Math.max(240, window.innerHeight - top);
  // If reader is near the top of the issue, align outgoing snapshot cleanly at row 0
  const contentOffsetY = rect.top >= stickyBottom ? 0 : rect.top - top;

  const clone = sheetEl.cloneNode(true) as HTMLElement;
  clone.removeAttribute('id');
  clone.style.width = `${rect.width}px`;
  clone.style.minHeight = `${height}px`;
  clone.style.margin = '0';
  clone.style.pointerEvents = 'none';

  return {
    clone,
    left: rect.left,
    width: rect.width,
    top,
    height,
    contentOffsetY,
  };
}

/**
 * Seamless single-pass Center-Crease Book Flip (0deg -> -180deg for next, 0deg -> +180deg for prev).
 *
 * Underneath, the incoming React sheet is ALREADY mounted and positioned at the target section's
 * first row. On top, this overlay mounts:
 *   1. Static half of the outgoing page (left for Next, right for Prev)
 *   2. Under-leaf cast shadow fading across the newly revealed incoming half
 *   3. A double-sided 3D turning leaf hinged on the exact center crease (50%):
 *      - Front face: outgoing page's flipping half
 *      - Back face:  incoming page's opposite half
 * As the leaf sweeps smoothly across 180deg with zero mid-flip pause, the new page is revealed
 * seamlessly and takes over cleanly the instant the leaf lands.
 */
export function runCenterCreaseBookFlip(
  outgoing: BookFlipSnapshot,
  incomingSheetEl: HTMLElement,
  direction: 'next' | 'prev',
): Promise<void> {
  if (prefersReducedMotion()) return Promise.resolve();

  const inRect = incomingSheetEl.getBoundingClientRect();
  const stickyBottom = window.innerWidth >= 768 && window.scrollY > 180 ? 48 : 0;

  const top = Math.max(stickyBottom, Math.round(inRect.top));
  const height = Math.max(280, window.innerHeight - top);
  const inOffsetY = inRect.top - top;

  // Clone incoming page cleanly for the back face of the turning leaf
  const incomingClone = incomingSheetEl.cloneNode(true) as HTMLElement;
  incomingClone.removeAttribute('id');
  incomingClone.style.width = `${inRect.width}px`;
  incomingClone.style.minHeight = `${height}px`;
  incomingClone.style.margin = '0';
  incomingClone.style.pointerEvents = 'none';

  // Ensure any reveal targets in the clone are fully crisp during the flip
  incomingClone.querySelectorAll<HTMLElement>('article').forEach((el) => {
    el.style.opacity = '1';
    el.style.transform = 'none';
  });

  // Build overlay root pinned over the exact visible broadsheet region
  const overlay = document.createElement('div');
  overlay.className = 'book-flip-overlay';
  overlay.style.left = `${inRect.left}px`;
  overlay.style.top = `${top}px`;
  overlay.style.width = `${inRect.width}px`;
  overlay.style.height = `${height}px`;

  const isNext = direction === 'next';

  // 1. Static half (holds outgoing opposite side until the turning leaf lands on top of it)
  const staticHalf = document.createElement('div');
  staticHalf.className = `book-flip-static-half ${
    isNext ? 'book-flip-static-half--left' : 'book-flip-static-half--right'
  }`;
  const staticSlice = document.createElement('div');
  staticSlice.className = `book-flip-slice ${
    isNext ? 'book-flip-slice--left' : 'book-flip-slice--right'
  }`;
  staticSlice.style.top = `${outgoing.contentOffsetY}px`;
  staticSlice.appendChild(outgoing.clone.cloneNode(true));
  staticHalf.appendChild(staticSlice);

  // 2. Under-shadow cast onto the exposed incoming half
  const underShadow = document.createElement('div');
  underShadow.className = `book-flip-under-shadow ${
    isNext ? 'book-flip-under-shadow--right' : 'book-flip-under-shadow--left'
  }`;

  // 3. Center crease line
  const crease = document.createElement('div');
  crease.className = 'book-flip-crease';

  // 4. Double-sided 3D turning leaf pivoting at 50% center fold
  const leaf = document.createElement('div');
  leaf.className = `book-flip-leaf ${isNext ? 'book-flip-leaf--next' : 'book-flip-leaf--prev'}`;

  // Front face: outgoing flipping half
  const frontFace = document.createElement('div');
  frontFace.className = 'book-flip-face book-flip-face--front';
  const frontSlice = document.createElement('div');
  frontSlice.className = `book-flip-slice ${
    isNext ? 'book-flip-slice--right' : 'book-flip-slice--left'
  }`;
  frontSlice.style.top = `${outgoing.contentOffsetY}px`;
  frontSlice.appendChild(outgoing.clone);
  const frontShade = document.createElement('div');
  frontShade.className = `book-flip-face-shade ${
    isNext ? 'book-flip-face-shade--front-next' : 'book-flip-face-shade--front-prev'
  }`;
  frontFace.append(frontSlice, frontShade);

  // Back face: incoming landing half
  const backFace = document.createElement('div');
  backFace.className = 'book-flip-face book-flip-face--back';
  const backSlice = document.createElement('div');
  backSlice.className = `book-flip-slice ${
    isNext ? 'book-flip-slice--left' : 'book-flip-slice--right'
  }`;
  backSlice.style.top = `${inOffsetY}px`;
  backSlice.appendChild(incomingClone);
  const backShade = document.createElement('div');
  backShade.className = `book-flip-face-shade ${
    isNext ? 'book-flip-face-shade--back-next' : 'book-flip-face-shade--back-prev'
  }`;
  backFace.append(backSlice, backShade);

  leaf.append(frontFace, backFace);
  overlay.append(staticHalf, underShadow, crease, leaf);
  document.body.appendChild(overlay);

  const duration = 740;
  const targetDeg = isNext ? -180 : 180;

  return new Promise((resolve) => {
    const state = { progress: 0 };

    animate(state, {
      progress: [0, 1],
      duration,
      ease: EASE_SMOOTH,
      onUpdate: () => {
        const p = state.progress;
        const deg = targetDeg * p;
        const arch = Math.sin(p * Math.PI); // 0 -> 1 at 90deg -> 0

        leaf.style.transform = `rotateY(${deg.toFixed(3)}deg)`;
        leaf.style.boxShadow = arch > 0.04
          ? `${(isNext ? -1 : 1) * Math.round(arch * 22)}px 0 ${Math.round(arch * 38)}px rgba(20, 20, 19, ${(arch * 0.22).toFixed(3)})`
          : 'none';
        // Front page deepens shade as it lifts toward 90deg; back page brightens as it lays flat
        frontShade.style.opacity = String(Math.min(1, p * 1.45));
        backShade.style.opacity = String(Math.max(0, (1 - p) * 1.35));
        underShadow.style.opacity = String((arch * 0.96).toFixed(3));
        crease.style.opacity = String((0.38 + arch * 0.62).toFixed(3));
      },
      onComplete: () => {
        overlay.remove();
        resolve();
      },
    });
  });
}

/**
 * OpenMotion Gentle Entrance for below-the-fold editorial blocks (max 3 simultaneous, 14px rise).
 */
export function animateStoryReveal(el: HTMLElement, delayMs = 0): void {
  if (prefersReducedMotion()) {
    el.style.opacity = '';
    el.style.transform = '';
    return;
  }
  animate(el, {
    opacity: [0.45, 1],
    translateY: [14, 0],
    duration: 480,
    delay: delayMs,
    ease: EASE_EDITORIAL,
    onComplete: () => {
      el.style.opacity = '';
      el.style.transform = '';
    },
  });
}

/**
 * Ink rule sweep from left to right when entering viewport.
 */
export function animateRuleDraw(el: HTMLElement, delayMs = 0): void {
  if (prefersReducedMotion()) {
    el.style.transform = 'scaleX(1)';
    return;
  }
  animate(el, {
    scaleX: [0, 1],
    duration: 580,
    delay: delayMs,
    ease: EASE_EDITORIAL,
  });
}

/**
 * Timeline accordion unfold: vertical ink spine draws down + nodes light up sequentially.
 */
export function animateTimelineOpen(container: HTMLElement): void {
  if (prefersReducedMotion()) return;
  const spine = container.querySelector<HTMLElement>('.timeline-rail-line');
  const items = container.querySelectorAll<HTMLElement>('.timeline-node');

  if (spine) {
    animate(spine, {
      scaleY: [0, 1],
      duration: 420,
      ease: EASE_EDITORIAL,
    });
  }

  if (items.length > 0) {
    animate(items, {
      opacity: [0, 1],
      translateY: [8, 0],
      duration: 360,
      delay: stagger(75, { start: 60 }),
      ease: EASE_EDITORIAL,
    });
  }
}

/**
 * Horizontal editorial bar growth (OpenMotion Bar Grow recipe).
 */
export function animateDataBars(container: HTMLElement): void {
  if (prefersReducedMotion()) return;
  const fills = container.querySelectorAll<HTMLElement>('.editorial-bar-fill');
  if (!fills.length) return;
  animate(fills, {
    scaleX: [0, 1],
    duration: 640,
    delay: stagger(110),
    ease: EASE_EDITORIAL,
  });
}

/**
 * OpenMotion Toggle Pulse (200ms subtle micro-feedback on bookmark/read toggle).
 */
export function animateTogglePulse(el: HTMLElement | null): void {
  if (!el || prefersReducedMotion()) return;
  animate(el, {
    scale: [1, 1.12, 1],
    duration: 210,
    ease: EASE_SNAPPY,
  });
}
