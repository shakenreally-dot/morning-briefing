import { useLayoutEffect, useRef, type ReactNode } from 'react';
import '../styles/newspaper-columns.css';

/** Keep the DOM in editorial order while letting each newspaper column flow independently. */
export function NewspaperColumns({ children }: { children: ReactNode }) {
  const container = useRef<HTMLUListElement>(null);
  useLayoutEffect(() => {
    const grid = container.current;
    if (!grid || typeof ResizeObserver === 'undefined') return;
    const cards = Array.from(grid.children).filter((child): child is HTMLElement => child instanceof HTMLElement);
    const measure = () => {
      const step = Number.parseFloat(getComputedStyle(grid).getPropertyValue('--press-row'));
      if (!step || !grid.clientWidth) return;
      for (const card of cards) {
        const article = card.firstElementChild as HTMLElement | null;
        if (article) card.style.setProperty('--press-span', String(Math.ceil(article.offsetHeight / step)));
      }
      grid.dataset.measured = 'true';
    };
    measure();
    const observer = new ResizeObserver(measure);
    for (const card of cards) if (card.firstElementChild) observer.observe(card.firstElementChild);
    return () => observer.disconnect();
  }, [children]);
  return <ul ref={container} className="press-columns">{children}</ul>;
}
