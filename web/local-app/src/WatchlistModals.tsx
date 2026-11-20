import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Input, Modal, Popconfirm, Tag } from 'antd';
import type { InputRef } from 'antd';
import type { WatchGroup, WatchStock } from './watchlist';

export function GroupPickerModal({
  open,
  stock,
  groups,
  counts,
  selected,
  busy,
  error,
  title,
  onToggle,
  onCreate,
  onSave,
  onClose,
}: {
  open: boolean;
  stock: WatchStock | null;
  groups: WatchGroup[];
  counts: Record<number, number>;
  selected: number[];
  busy: boolean;
  error: string;
  title?: string;
  onToggle: (groupId: number) => void;
  onCreate: (name: string) => Promise<boolean>;
  onSave: () => void;
  onClose: () => void;
}) {
  const [newName, setNewName] = useState('');
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (open) setNewName('');
  }, [open]);

  const create = async () => {
    const name = newName.trim();
    if (!name || creating || busy) return;
    setCreating(true);
    const ok = await onCreate(name);
    setCreating(false);
    if (ok) setNewName('');
  };

  return (
    <Modal
      open={open}
      title={
        <span className="modal-title-line">
          {title || '编辑自选分组'}
          <span className="modal-sub-line">
            {stock ? `${stock.name || '未命名标的'} · ${stock.code}` : ''}
          </span>
        </span>
      }
      onCancel={onClose}
      width={560}
      footer={[
        <Button key="cancel" onClick={onClose} disabled={busy}>
          取消
        </Button>,
        <Button key="save" type="primary" onClick={onSave} loading={busy}>
          保存
        </Button>,
      ]}
    >
      {error && <Alert className="modal-alert" type="error" showIcon message={error} />}
      <div className="watch-pick-list">
        {groups.length === 0 && <div className="watch-empty-inline">暂无分组，先在下方新建一个。</div>}
        {groups.map((group) => {
          const on = selected.includes(group.id);
          return (
            <button
              key={group.id}
              className={on ? 'watch-pick is-on' : 'watch-pick'}
              type="button"
              disabled={busy}
              onClick={() => onToggle(group.id)}
            >
              <span className="watch-pick-mark">{on ? '✓' : ''}</span>
              <span>{group.name}</span>
              <span className="watch-pick-count">{counts[group.id] || 0} 只</span>
            </button>
          );
        })}
      </div>
      <div className="watch-new-row">
        <Input
          value={newName}
          onChange={(event) => setNewName(event.target.value)}
          onPressEnter={() => void create()}
          maxLength={64}
          placeholder="新分组名称"
          disabled={busy}
        />
        <Button onClick={() => void create()} loading={creating} disabled={busy}>
          新建并选中
        </Button>
      </div>
    </Modal>
  );
}

export function GroupManageModal({
  open,
  groups,
  counts,
  busy,
  error,
  focusNew,
  onMove,
  onReorder,
  onRename,
  onDelete,
  onCreate,
  onClose,
}: {
  open: boolean;
  groups: WatchGroup[];
  counts: Record<number, number>;
  busy: boolean;
  error: string;
  focusNew: boolean;
  onMove: (groupId: number, delta: number) => void;
  onReorder: (dragId: number, targetId: number, after: boolean) => void;
  onRename: (groupId: number, name: string) => Promise<boolean>;
  onDelete: (groupId: number) => Promise<void>;
  onCreate: (name: string) => Promise<boolean>;
  onClose: () => void;
}) {
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [newName, setNewName] = useState('');
  const [creating, setCreating] = useState(false);
  const [dragId, setDragId] = useState<number | null>(null);
  const [drop, setDrop] = useState<{ id: number; after: boolean } | null>(null);
  const dragRef = useRef<{ id: number; targetId: number | null; after: boolean } | null>(null);
  const newInputRef = useRef<InputRef>(null);

  useEffect(() => {
    if (!open || !focusNew) return;
    const timer = window.setTimeout(() => newInputRef.current?.focus(), 120);
    return () => window.clearTimeout(timer);
  }, [open, focusNew]);

  useEffect(() => {
    if (!open) return;
    setDrafts(Object.fromEntries(groups.map((group) => [group.id, group.name])));
    setNewName('');
    setDragId(null);
    setDrop(null);
    dragRef.current = null;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setDrafts((previous) => {
      const next: Record<number, string> = {};
      groups.forEach((group) => {
        next[group.id] = previous[group.id] ?? group.name;
      });
      return next;
    });
  }, [groups, open]);

  const clearDrag = () => {
    dragRef.current = null;
    setDragId(null);
    setDrop(null);
  };

  const create = async () => {
    const name = newName.trim();
    if (!name || creating || busy) return;
    setCreating(true);
    const ok = await onCreate(name);
    setCreating(false);
    if (ok) setNewName('');
  };

  const last = groups.length - 1;

  return (
    <Modal
      open={open}
      title={
        <span className="modal-title-line">
          管理分组
          <span className="modal-sub-line">
            重命名或删除分组；默认分组不可删除，删除只清成员关系，标的仍保留在「全部」。
          </span>
        </span>
      }
      onCancel={onClose}
      width={720}
      footer={[
        <Button key="close" onClick={onClose}>
          关闭
        </Button>,
      ]}
    >
      {error && <Alert className="modal-alert" type="error" showIcon message={error} />}
      <div className="watch-group-list" onDragOver={(event) => event.preventDefault()} onDrop={() => {
        if (!dragRef.current || dragRef.current.targetId === null) {
          clearDrag();
          return;
        }
        onReorder(dragRef.current.id, dragRef.current.targetId, dragRef.current.after);
        clearDrag();
      }}>
        {groups.length === 0 && <div className="watch-empty-inline">暂无分组</div>}
        {groups.map((group, index) => (
          <div
            key={group.id}
            className={[
              'watch-group-row',
              dragId === group.id ? 'is-dragging' : '',
              drop?.id === group.id && !drop.after ? 'is-drop-before' : '',
              drop?.id === group.id && drop.after ? 'is-drop-after' : '',
            ]
              .filter(Boolean)
              .join(' ')}
            onDragOver={(event) => {
              if (!dragRef.current) return;
              if (dragRef.current.id === group.id) return;
              event.preventDefault();
              const rect = event.currentTarget.getBoundingClientRect();
              const after = event.clientY > rect.top + rect.height / 2;
              dragRef.current.targetId = group.id;
              dragRef.current.after = after;
              setDrop({ id: group.id, after });
            }}
            onDrop={(event) => {
              event.preventDefault();
              if (!dragRef.current || dragRef.current.targetId === null) {
                clearDrag();
                return;
              }
              onReorder(dragRef.current.id, dragRef.current.targetId, dragRef.current.after);
              clearDrag();
            }}
          >
            <span
              className="watch-group-grip"
              draggable={!busy}
              title="拖拽调整显示顺序"
              onDragStart={(event) => {
                if (busy) {
                  event.preventDefault();
                  return;
                }
                dragRef.current = { id: group.id, targetId: null, after: false };
                setDragId(group.id);
                event.dataTransfer.effectAllowed = 'move';
                try {
                  event.dataTransfer.setData('text/plain', String(group.id));
                } catch {
                  /* ignore */
                }
              }}
              onDragEnd={clearDrag}
            >
              ⋮⋮
            </span>
            <Input
              value={drafts[group.id] ?? group.name}
              maxLength={64}
              disabled={busy}
              onChange={(event) =>
                setDrafts((previous) => ({ ...previous, [group.id]: event.target.value }))
              }
              onPressEnter={() => void onRename(group.id, (drafts[group.id] ?? '').trim())}
            />
            <span className="watch-group-count">{counts[group.id] || 0} 只</span>
            {group.is_default && <Tag className="watch-default-tag">默认</Tag>}
            <Button
              size="small"
              type="text"
              disabled={busy || index <= 0}
              title="上移"
              onClick={() => onMove(group.id, -1)}
            >
              ↑
            </Button>
            <Button
              size="small"
              type="text"
              disabled={busy || index >= last}
              title="下移"
              onClick={() => onMove(group.id, 1)}
            >
              ↓
            </Button>
            <Button
              size="small"
              disabled={busy}
              onClick={() => void onRename(group.id, (drafts[group.id] ?? '').trim())}
            >
              保存
            </Button>
            <Popconfirm
              title={`删除分组「${group.name}」？`}
              description="分组内标的仍会保留在「全部」中。"
              okText="删除"
              cancelText="取消"
              okButtonProps={{ danger: true }}
              disabled={group.is_default || busy}
              onConfirm={() => onDelete(group.id)}
            >
              <Button size="small" danger disabled={group.is_default || busy}>
                删除
              </Button>
            </Popconfirm>
          </div>
        ))}
      </div>
      <div className="watch-new-row">
        <Input
          ref={newInputRef}
          value={newName}
          onChange={(event) => setNewName(event.target.value)}
          onPressEnter={() => void create()}
          maxLength={64}
          placeholder="新分组名称"
          disabled={busy}
        />
        <Button onClick={() => void create()} loading={creating} disabled={busy}>
          新建分组
        </Button>
      </div>
    </Modal>
  );
}

export function BatchGroupModal({
  open,
  action,
  groups,
  selectedStocks,
  busy,
  error,
  onPick,
  onClose,
}: {
  open: boolean;
  action: 'add' | 'remove';
  groups: WatchGroup[];
  selectedStocks: WatchStock[];
  busy: boolean;
  error: string;
  onPick: (groupId: number) => void;
  onClose: () => void;
}) {
  const isRemove = action === 'remove';
  const memberCount: Record<number, number> = {};
  groups.forEach((group) => {
    memberCount[group.id] = 0;
  });
  selectedStocks.forEach((stock) => {
    (stock.group_ids || []).forEach((groupId) => {
      if (memberCount[groupId] !== undefined) memberCount[groupId] += 1;
    });
  });

  return (
    <Modal
      open={open}
      title={
        <span className="modal-title-line">
          {isRemove ? '移除分组' : '加入分组'}
          <span className="modal-sub-line">
            已选 {selectedStocks.length} 只标的，点击一个分组立即应用。
          </span>
        </span>
      }
      onCancel={onClose}
      width={520}
      footer={null}
      maskClosable={!busy}
    >
      {error && <Alert className="modal-alert" type="error" showIcon message={error} />}
      <div className="watch-pick-list">
        {groups.length === 0 && <div className="watch-empty-inline">暂无分组</div>}
        {groups.map((group) => {
          const count = memberCount[group.id] || 0;
          const disabled =
            busy || (isRemove ? count === 0 : count === selectedStocks.length);
          return (
            <button
              key={group.id}
              className="watch-pick"
              type="button"
              disabled={disabled}
              onClick={() => onPick(group.id)}
            >
              <span>{group.name}</span>
              <span className="watch-pick-count">
                {isRemove ? `${count} 只在本组` : `已含 ${count} 只`}
              </span>
            </button>
          );
        })}
      </div>
    </Modal>
  );
}
