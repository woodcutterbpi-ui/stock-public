import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { WatchGroup, WatchStock } from '../watchlist';

export interface ContextTarget {
  x: number;
  y: number;
  code: string;
  name: string;
}

export default function DashboardContextMenu({
  target,
  existing,
  groups,
  marked,
  onClose,
  onChart,
  onThemes,
  onMark,
  onQuickAdd,
  onEdit,
  onRemove,
}: {
  target: ContextTarget | null;
  existing: WatchStock | null;
  groups: WatchGroup[];
  marked: boolean;
  onClose: () => void;
  onChart: () => void;
  onThemes: () => void;
  onMark: () => void;
  onQuickAdd: (groupId: number) => void;
  onEdit: () => void;
  onRemove: () => void;
}) {
  const menuRef = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState({ left: 0, top: 0 });

  useLayoutEffect(() => {
    if (!target) return;
    const menu = menuRef.current;
    if (!menu) return;
    const rect = menu.getBoundingClientRect();
    setPosition({
      left: Math.max(8, Math.min(target.x, window.innerWidth - rect.width - 8)),
      top: Math.max(8, Math.min(target.y, window.innerHeight - rect.height - 8)),
    });
  }, [target]);

  useEffect(() => {
    if (!target) return;
    const onDown = (event: MouseEvent) => {
      if (menuRef.current && menuRef.current.contains(event.target as Node)) return;
      onClose();
    };
    const onScroll = () => onClose();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('scroll', onScroll, true);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', onClose);
    window.addEventListener('hashchange', onClose);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('scroll', onScroll, true);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', onClose);
      window.removeEventListener('hashchange', onClose);
    };
  }, [target, onClose]);

  if (!target) return null;

  const member = new Set((existing?.group_ids || []).map(Number));
  const run = (action: () => void) => () => {
    onClose();
    action();
  };

  return (
    <div
      className="dash-ctx"
      ref={menuRef}
      style={{ left: position.left, top: position.top }}
      role="menu"
      onContextMenu={(event) => event.preventDefault()}
    >
      <button className="dash-ctx-item" type="button" onClick={run(onChart)}>
        查看走势
      </button>
      <button className="dash-ctx-item" type="button" onClick={run(onThemes)}>
        编辑题材…
      </button>
      <button className="dash-ctx-item" type="button" onClick={run(onMark)}>
        {marked ? '取消标注 ★' : '标注该标的 ★'}
      </button>
      <div className="dash-ctx-sep" />
      {groups.length > 0 && (
        <>
          <div className="dash-ctx-label">加入分组</div>
          {groups.map((group) => {
            const on = member.has(Number(group.id));
            return (
              <button
                key={group.id}
                className={on ? 'dash-ctx-item dash-ctx-item--group is-on' : 'dash-ctx-item dash-ctx-item--group'}
                type="button"
                onClick={run(() => onQuickAdd(Number(group.id)))}
              >
                <span className="dash-ctx-tick">{on ? '✓' : ''}</span>
                <span>{group.name}</span>
              </button>
            );
          })}
          <div className="dash-ctx-sep" />
        </>
      )}
      {existing ? (
        <>
          <button className="dash-ctx-item" type="button" onClick={run(onEdit)}>
            编辑自选分组…
          </button>
          <button className="dash-ctx-item dash-ctx-item--danger" type="button" onClick={run(onRemove)}>
            从自选移除
          </button>
        </>
      ) : (
        <button className="dash-ctx-item" type="button" onClick={run(onEdit)}>
          加入自选…
        </button>
      )}
    </div>
  );
}
