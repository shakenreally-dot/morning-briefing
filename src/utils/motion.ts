import { animate, cubicBezier, stagger } from 'animejs';

/**
 * OpenMotion Curated Motion Engine for Shaken Workbench & Morning Briefing
 * - True Center-Crease 3D Book Flip (seamless 0deg -> ±180deg, lower section sheet only)
 * - GPU-composited transform & opacity only (no per-frame box-shadow repaint)
 * - Clean interruption cancellation & full prefers-reduced-motion degradation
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

let activeFlipCleanup: (() => void) | null = null;

export function cancelActiveBookFlip(): void {
  if (activeFlipCleanup) {
    activeFlipCleanup();
    activeFlipCleanup = null;
  }
}

function getStickyHeaderBottom(): number {
  const stickyBar = document.querySelector<HTMLElement>('.sticky-masthead');
  if (!stickyBar || window.innerWidth < 768) return 0;
  const style = getComputedStyle(stickyBar);
  if (style.opacity === '0' || style.visibility === 'hidden' || style.display === 'none') {
    return 0;
  }
  return Math.max(0, Math.round(stickyBar.getBoundingClientRect().bottom));
}

function sanitizeClone(sourceEl: HTMLElement, width: number, minHeight: number): HTMLElement {
  const clone = sourceEl.cloneNode(true) as HTMLElement;
  clone.removeAttribute('id');
  clone.querySelectorAll<HTMLElement>('[id]').forEach((node) => node.removeAttribute('id'));
  clone.style.width = `${width}px`;
  clone.style.minHeight = `${minHeight}px`;
  clone.style.margin = '0';
  clone.style.pointerEvents = 'none';
  clone.style.contain = 'layout style';
  return clone;
}

/**
 * Capture an exact visual DOM snapshot of ONLY the outgoing lower section sheet,
 * aligned to the current viewport without forcing scroll back to page top.
 */
export function captureSheetSnapshot(sheetEl: HTMLElement): BookFlipSnapshot | null {
  if (prefersReducedMotion()) return null;

  const rect = sheetEl.getBoundingClientRect();
  if (rect.width < 120 || rect.height < 80) return null;

  const stickyBottom = getStickyHeaderBottom();
  const top = Math.max(stickyBottom, Math.round(rect.top));
  const availableHeight = window.innerHeight - top;
  // Skip flip overlay if the sheet sits almost entirely below the fold
  if (availableHeight < 110) return null;

  const visibleSheetHeight = Math.max(0, Math.round(rect.bottom) - top);
  if (visibleSheetHeight < 80) return null;

  const height = Math.max(140, Math.min(availableHeight, visibleSheetHeight));
  const contentOffsetY = Math.round(rect.top - top);
  const clone = sanitizeClone(sheetEl, rect.width, height);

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
 * Only overlays the lower section paper sheet; masthead, lead headline, Top 3, and 3-card switcher
 * remain crisp and completely stationary above, and scroll position is preserved.
 */
export function runCenterCreaseBookFlip(
  outgoing: BookFlipSnapshot,
  incomingSheetEl: HTMLElement,
  direction: 'next' | 'prev',
): Promise<void> {
  cancelActiveBookFlip();
  if (prefersReducedMotion()) return Promise.resolve();

  const inRect = incomingSheetEl.getBoundingClientRect();
  if (inRect.width < 120) return Promise.resolve();

  const stickyBottom = getStickyHeaderBottom();
  const top = Math.max(stickyBottom, Math.round(inRect.top));
  const availableHeight = window.innerHeight - top;
  if (availableHeight < 110) return Promise.resolve();

  const incomingVisibleHeight = Math.max(0, Math.round(inRect.bottom) - top);
  const height = Math.max(
    140,
    Math.min(availableHeight, Math.max(outgoing.height, incomingVisibleHeight)),
  );
  const inOffsetY = Math.round(inRect.top - top);

  const incomingClone = sanitizeClone(incomingSheetEl, inRect.width, height);
  incomingClone.querySelectorAll<HTMLElement>('article').forEach((el) => {
    el.style.opacity = '1';
    el.style.transform = 'none';
  });

  const overlay = document.createElement('div');
  overlay.className = 'book-flip-overlay';
  overlay.setAttribute('aria-hidden', 'true');
  overlay.style.left = `${inRect.left}px`;
  overlay.style.top = `${top}px`;
  overlay.style.width = `${inRect.width}px`;
  overlay.style.height = `${height}px`;

  const isNext = direction === 'next';

  // 1. Static half (holds outgoing opposite side until the turning leaf lands on top)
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

  // Pre-rendered GPU-composited edge shadow (animates opacity only — zero box-shadow repaint)
  const edgeShadow = document.createElement('div');
  edgeShadow.className = `book-flip-leaf-edge ${
    isNext ? 'book-flip-leaf-edge--next' : 'book-flip-leaf-edge--prev'
  }`;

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

  leaf.append(frontFace, backFace, edgeShadow);
  overlay.append(staticHalf, underShadow, crease, leaf);
  document.body.appendChild(overlay);

  const duration = 600;
  const targetDeg = isNext ? -180 : 180;

  return new Promise((resolve) => {
    const state = { progress: 0 };
    let settled = false;

    const finish = () => {
      if (settled) return;
      settled = true;
      overlay.remove();
      if (activeFlipCleanup === cleanup) activeFlipCleanup = null;
      resolve();
    };

    const anim = animate(state, {
      progress: [0, 1],
      duration,
      ease: EASE_SMOOTH,
      onUpdate: () => {
        const p = state.progress;
        const deg = targetDeg * p;
        const arch = Math.sin(p * Math.PI);

        leaf.style.transform = `rotateY(${deg.toFixed(2)}deg)`;
        edgeShadow.style.opacity = arch > 0.03 ? (arch * 0.85).toFixed(3) : '0';
        frontShade.style.opacity = Math.min(1, p * 1.4).toFixed(3);
        backShade.style.opacity = Math.max(0, (1 - p) * 1.3).toFixed(3);
        underShadow.style.opacity = (arch * 0.92).toFixed(3);
        crease.style.opacity = (0.35 + arch * 0.65).toFixed(3);
      },
      onComplete: finish,
    });

    const cleanup = () => {
      try {
        anim.pause();
      } catch {
        // Ignore if already finished
      }
      finish();
    };

    activeFlipCleanup = cleanup;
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
