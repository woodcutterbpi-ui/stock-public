import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { MoveAction, WatchGroup, WatchStock } from './watchlist';

export interface ContextMenuState {
  x: number;
  y: number;
  stock: WatchStock;
}

interface Props {
  state: ContextMenuState | null;
  groups: WatchGroup[];
  visibleCodes: string[];
  canEdit: boolean;
  onClose: () => void;
  onOpenChart: (stock: WatchStock) => void;
  onMove: (code: string, action: MoveAction) => void;
  onGroup: (code: string, groupId: number, mode: 'add' | 'move') => void;
  onRemove: (code: string) => void;
}

export default function WatchlistContextMenu({
  state,
  groups,
  visibleCodes,
  canEdit,
  onClose,
  onOpenChart,
  onMove,
  onGroup,
  onRemove,
}: Props) {
  const menuRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);

  useLayoutEffect(() => {
    if (!state || !menuRef.current) {
      setPos(null);
      return;
    }
    const rect = menuRef.current.getBoundingClientRect();
    setPos({
      left: Math.max(8, Math.min(state.x, window.innerWidth - rect.width - 8)),
      top: Math.max(8, Math.min(state.y, window.innerHeight - rect.height - 8)),
    });
  }, [state]);

  useEffect(() => {
    if (!state) return;
    const closeOutside = (event: MouseEvent) => {
      if (menuRef.current && event.target instanceof Node && menuRef.current.contains(event.target)) return;
      onClose();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('mousedown', closeOutside);
    document.addEventListener('scroll', onClose, true);
    window.addEventListener('resize', onClose);
    window.addEventListener('hashchange', onClose);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', closeOutside);
      document.removeEventListener('scroll', onClose, true);
      window.removeEventListener('resize', onClose);
      window.removeEventListener('hashchange', onClose);
      document.removeEventListener('keydown', onKey);
    };
  }, [state, onClose]);

  if (!state) return null;

  const { stock } = state;
  const member = new Set((stock.group_ids || []).map(Number));
  const visibleIndex = visibleCodes.indexOf(stock.code);
  const lastVisible = visibleCodes.length - 1;
  const atTop = visibleIndex <= 0;
  const atBottom = visibleIndex === -1 || visibleIndex >= lastVisible;

  const run = (action: () => void) => {
    onClose();
    action();
  };

  return (
    <div
      ref={menuRef}
      className="watch-ctx"
      role="menu"
      style={{ left: pos?.left ?? state.x, top: pos?.top ?? state.y }}
    >
      <button className="watch-ctx-item" type="button" onClick={() => run(() => onOpenChart(stock))}>
        查看走势
      </button>
      {canEdit && <div className="watch-ctx-sep" />}
      {canEdit && (
        <>
      {(
        [
          ['top', '置顶'],
          ['up', '上移'],
          ['down', '下移'],
          ['bottom', '置底'],
        ] as Array<[MoveAction, string]>
      ).map(([action, label]) => (
        <button
          key={action}
          className="watch-ctx-item"
          type="button"
          disabled={action === 'top' || action === 'up' ? atTop : atBottom}
          onClick={() => run(() => onMove(stock.code, action))}
        >
          {label}
        </button>
      ))}
      {groups.length > 0 && <div className="watch-ctx-sep" />}
      {groups.length > 0 && <div className="watch-ctx-label">加入分组（保留原有）</div>}
      {groups.map((group) => (
        <button
          key={`add-${group.id}`}
          className={member.has(group.id) ? 'watch-ctx-item watch-ctx-group is-on' : 'watch-ctx-item watch-ctx-group'}
          type="button"
          onClick={() => run(() => onGroup(stock.code, group.id, 'add'))}
        >
          <span className="watch-ctx-tick">{member.has(group.id) ? '✓' : ''}</span>
          <span>{group.name}</span>
        </button>
      ))}
      {groups.length > 0 && <div className="watch-ctx-sep" />}
      {groups.length > 0 && <div className="watch-ctx-label">移动到分组（替换原有）</div>}
      {groups.map((group) => {
        const marked = member.has(group.id) && member.size === 1;
        return (
          <button
            key={`move-${group.id}`}
            className={marked ? 'watch-ctx-item watch-ctx-group is-on' : 'watch-ctx-item watch-ctx-group'}
            type="button"
            onClick={() => run(() => onGroup(stock.code, group.id, 'move'))}
          >
            <span className="watch-ctx-tick">{marked ? '✓' : ''}</span>
            <span>{group.name}</span>
          </button>
        );
      })}
      <div className="watch-ctx-sep" />
      <button
        className="watch-ctx-item watch-ctx-danger"
        type="button"
        onClick={() => run(() => onRemove(stock.code))}
      >
        从自选移除
      </button>
        </>
      )}
      {(
        [
          ['top', '置顶'],
          ['up', '上移'],
          ['down', '下移'],
          ['bottom', '置底'],
        ] as Array<[MoveAction, string]>
      ).map(([action, label]) => (
        <button
          key={action}
          className="watch-ctx-item"
          type="button"
          disabled={action === 'top' || action === 'up' ? atTop : atBottom}
          onClick={() => run(() => onMove(stock.code, action))}
        >
          {label}
        </button>
      ))}
      {groups.length > 0 && <div className="watch-ctx-sep" />}
      {groups.length > 0 && <div className="watch-ctx-label">加入分组（保留原有）</div>}
      {groups.map((group) => (
        <button
          key={`add-${group.id}`}
          className={member.has(group.id) ? 'watch-ctx-item watch-ctx-group is-on' : 'watch-ctx-item watch-ctx-group'}
          type="button"
          onClick={() => run(() => onGroup(stock.code, group.id, 'add'))}
        >
          <span className="watch-ctx-tick">{member.has(group.id) ? '✓' : ''}</span>
          <span>{group.name}</span>
        </button>
      ))}
      {groups.length > 0 && <div className="watch-ctx-sep" />}
      {groups.length > 0 && <div className="watch-ctx-label">移动到分组（替换原有）</div>}
      {groups.map((group) => {
        const marked = member.has(group.id) && member.size === 1;
        return (
          <button
            key={`move-${group.id}`}
            className={marked ? 'watch-ctx-item watch-ctx-group is-on' : 'watch-ctx-item watch-ctx-group'}
            type="button"
            onClick={() => run(() => onGroup(stock.code, group.id, 'move'))}
          >
            <span className="watch-ctx-tick">{marked ? '✓' : ''}</span>
            <span>{group.name}</span>
          </button>
        );
      })}
      <div className="watch-ctx-sep" />
      <button
        className="watch-ctx-item watch-ctx-danger"
        type="button"
        onClick={() => run(() => onRemove(stock.code))}
      >
        从自选移除
      </button>
    </div>
  );
}
