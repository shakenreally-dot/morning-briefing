import { BarChart3, Bookmark, ChartCandlestick, LayoutGrid, Newspaper, type LucideIcon } from 'lucide-react';
import { editionHref, homeHref, marketHref, modelsHref, savedHref } from '../utils/reading';
import { BrandMark } from './BrandMark';

export type WorkbenchNavKey = 'featured' | 'briefing' | 'market' | 'models' | 'saved';

interface FloatingRailNavProps {
  active: WorkbenchNavKey;
  savedCount: number;
  currentEditionId?: string;
  reading?: boolean;
  onSelect: (target: WorkbenchNavKey) => void;
}

export function FloatingRailNav({ active, savedCount, currentEditionId, reading, onSelect }: FloatingRailNavProps) {
  const items: { key: WorkbenchNavKey; label: string; icon: LucideIcon; href: string }[] = [
    { key: 'featured', label: '精选', icon: LayoutGrid, href: homeHref() },
    { key: 'briefing', label: '日报', icon: Newspaper, href: editionHref(currentEditionId) },
    { key: 'market', label: '股市', icon: ChartCandlestick, href: marketHref(currentEditionId) },
    { key: 'models', label: '模型榜', icon: BarChart3, href: modelsHref() },
    { key: 'saved', label: '收藏', icon: Bookmark, href: savedHref() },
  ];

  return (
    <aside className={`workbench-sidebar${reading ? ' is-reading' : ''}`} aria-label="Shaken Workbench 主导航">
      <a className="workbench-sidebar-brand" href={homeHref()} aria-label="Shaken Workbench 首页"
        onClick={(event) => {
          if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          onSelect('featured');
        }}>
        <BrandMark size={28} />
        <span><strong>Shaken</strong><small>Workbench</small></span>
      </a>
      <nav aria-label="工作台视图切换">
        {items.map((item) => (
          <a key={item.key} href={item.href} aria-current={active === item.key ? 'page' : undefined}
            onClick={(event) => {
              if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              onSelect(item.key);
            }}>
            <item.icon size={18} strokeWidth={1.65} aria-hidden="true" />
            <span>{item.label}</span>
            {item.key === 'saved' && savedCount > 0 && <small>{savedCount}</small>}
          </a>
        ))}
      </nav>
    </aside>
  );
}
