import { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, App as AntdApp, Button, Input, Modal, Spin } from 'antd';
import type { InputRef } from 'antd';
import { formatDate } from '../api';
import {
  fetchThemeRoles,
  isStockMarked,
  type RoleItem,
  type StockMarksIndex,
  type ThemeRolesPayload,
} from '../dashboard';
import { dashboardWrite } from './admin';
import { errorText, resolveStockSymbol } from '../watchlist';

type RoleKey = 'leader' | 'mid' | 'follower' | 'strong';

type Columns = Record<RoleKey, RoleItem[]>;

const EMPTY_COLUMNS: Columns = { leader: [], mid: [], follower: [], strong: [] };
const ROLE_LABELS = ['龙一', '龙二', '龙三'];

function emptyColumns(): Columns {
  return { leader: [], mid: [], follower: [], strong: [] };
}

export default function RoleEditorModal({
  open,
  apiBase,
  theme,
  date,
  marks,
  onClose,
  onSaved,
}: {
  open: boolean;
  apiBase: string;
  theme: string;
  date?: string | null;
  marks: StockMarksIndex;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [data, setData] = useState<ThemeRolesPayload | null>(null);
  const [columns, setColumns] = useState<Columns>(EMPTY_COLUMNS);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState('');
  const [strongInput, setStrongInput] = useState('');
  const strongInputRef = useRef<InputRef>(null);
  const markedNamesRef = useRef<Record<string, true>>({});
  const marksDirtyRef = useRef(false);
  const dragRef = useRef('');
  const [dragging, setDragging] = useState('');

  useEffect(() => {
    if (!open || !theme) return;
    let cancelled = false;
    setData(null);
    setColumns(emptyColumns());
    setLoading(true);
    setError('');
    setAdding(false);
    setStrongInput('');
    markedNamesRef.current = {};
    marksDirtyRef.current = false;
    fetchThemeRoles(apiBase, theme, date || undefined)
      .then((payload) => {
        if (cancelled) return;
        setData(payload || null);
        const markedNames: Record<string, true> = {};
        (payload?.marked || []).forEach((name) => {
          markedNames[String(name)] = true;
        });
        markedNamesRef.current = markedNames;
        setColumns({
          leader: (payload?.leaders || []).map((item) => ({ ...item })),
          mid: (payload?.mids || []).map((item) => ({ ...item })),
          follower: (payload?.followers || []).map((item) => ({ ...item })),
          strong: (payload?.strong || []).map((item) => ({ ...item })),
        });
      })
      .catch((err) => {
        if (!cancelled) setError(errorText(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, theme, date, apiBase]);

  useEffect(() => {
    if (!open || !data || marksDirtyRef.current) return;
    setColumns((prev) => {
      const next: Columns = { ...prev };
      (['leader', 'mid', 'follower'] as RoleKey[]).forEach((role) => {
        next[role] = prev[role].map((item) => ({
          ...item,
          marked:
            markedNamesRef.current[String(item.name)] === true ||
            isStockMarked(marks, item.code, item.name),
        }));
      });
      return next;
    });
  }, [marks, open, data]);

  const limits = data?.limits || { leaders: 3 };
  const readOnly = Boolean(data && data.editable === false);
  const busy = loading || saving || !data || readOnly;

  const markedCount = useMemo(
    () =>
      (['leader', 'mid', 'follower'] as RoleKey[]).reduce(
        (sum, role) => sum + columns[role].filter((item) => item.marked).length,
        0,
      ),
    [columns],
  );

  if (!open || !theme) return null;

  const moveCard = (name: string, targetRole: RoleKey, beforeName: string) => {
    if (targetRole === 'strong') return;
    const roles: RoleKey[] = ['leader', 'mid', 'follower'];
    let foundRole: RoleKey | null = null;
    let foundIndex = -1;
    for (const role of roles) {
      const index = columns[role].findIndex((item) => item.name === name);
      if (index >= 0) {
        foundRole = role;
        foundIndex = index;
        break;
      }
    }
    if (!foundRole || foundIndex < 0) return;
    const cap = targetRole === 'leader' ? limits.leaders : Infinity;
    if (targetRole !== foundRole && columns[targetRole].length >= cap) {
      setError(`龙头最多 ${cap} 只`);
      dragRef.current = '';
      setDragging('');
      return;
    }
    setColumns((prev) => {
      const next: Columns = {
        leader: prev.leader.slice(),
        mid: prev.mid.slice(),
        follower: prev.follower.slice(),
        strong: prev.strong.slice(),
      };
      const index = next[foundRole!].findIndex((item) => item.name === name);
      if (index < 0) return prev;
      const [item] = next[foundRole!].splice(index, 1);
      const target = next[targetRole];
      let insertAt = -1;
      if (beforeName && beforeName !== name) {
        insertAt = target.findIndex((row) => row.name === beforeName);
      }
      if (insertAt < 0) target.push(item);
      else target.splice(insertAt, 0, item);
      return next;
    });
    setError('');
    dragRef.current = '';
    setDragging('');
  };

  const toggleMark = (name: string) => {
    if (saving || readOnly) return;
    setColumns((prev) => {
      const next: Columns = {
        leader: prev.leader.slice(),
        mid: prev.mid.slice(),
        follower: prev.follower.slice(),
        strong: prev.strong.slice(),
      };
      (['leader', 'mid', 'follower'] as RoleKey[]).forEach((role) => {
        next[role] = next[role].map((item) =>
          item.name === name ? { ...item, marked: !item.marked } : item,
        );
      });
      return next;
    });
    marksDirtyRef.current = true;
    setError('');
  };

  const addStrong = async () => {
    const text = strongInput.trim();
    if (!text || busy || adding) return;
    const tokens = text
      .split(/[,，、\s]+/)
      .map((token) => token.trim())
      .filter(Boolean);
    if (!tokens.length) return;
    setAdding(true);
    setError('');
    const added: Array<{ code: string; name: string }> = [];
    const failed: string[] = [];
    try {
      for (const token of tokens) {
        try {
          const symbol = await resolveStockSymbol(apiBase, token);
          const code = symbol.code;
          const duplicated =
            columns.strong.some((item) => item.code === code) ||
            added.some((item) => item.code === code);
          if (duplicated) {
            failed.push(`${token}（已在强势股中）`);
            continue;
          }
          added.push({ code, name: symbol.name || code });
        } catch (err) {
          failed.push(`${token}（${errorText(err)}）`);
        }
      }
      if (added.length) {
        setColumns((prev) => ({
          ...prev,
          strong: [
            ...prev.strong,
            ...added.filter(
              (item) => !prev.strong.some((row) => row.code === item.code),
            ),
          ],
        }));
        setStrongInput('');
      }
      if (failed.length) {
        setError(`以下标的未添加：${failed.join('；')}`);
      }
      strongInputRef.current?.focus();
    } finally {
      setAdding(false);
    }
  };

  const save = async () => {
    if (busy || adding) return;
    const leaders = columns.leader.map((item) => item.name);
    const mids = columns.mid.map((item) => item.name);
    if (leaders.length > limits.leaders) {
      setError(`龙头最多 ${limits.leaders} 只`);
      return;
    }
    const marked: string[] = [];
    (['leader', 'mid', 'follower'] as RoleKey[]).forEach((role) => {
      columns[role].forEach((item) => {
        if (item.marked) marked.push(item.name);
      });
    });
    const strong = columns.strong.map((item) => ({ code: item.code, name: item.name }));
    setSaving(true);
    setError('');
    try {
      await dashboardWrite(apiBase, '/api/theme-roles', 'PUT', {
        date: data?.editable_date || data?.date,
        theme: data?.theme || theme,
        leaders,
        mids,
        marked,
        strong,
      });
      message.success(
        `已保存 ${data?.theme || theme}：龙头 ${leaders.length}、中军 ${mids.length}、强势股 ${strong.length}`,
      );
      onClose();
      onSaved();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSaving(false);
    }
  };

  const renderList = (role: RoleKey) => {
    const items = columns[role];
    if (!items.length) {
      return (
        <div className="role-empty">{role === 'strong' ? '输入名称或代码添加' : '拖入标的'}</div>
      );
    }
    return items.map((item, index) => {
      if (role === 'strong') {
        return (
          <div className="role-card role-card--strong" key={item.code || item.name}>
            <span className="strong-flag">强</span>
            <span className="role-card-name" title={item.name}>
              {item.name}
            </span>
            {item.code && <span className="role-card-board">{item.code}</span>}
            <button
              className="strong-remove"
              type="button"
              title="移除强势股"
              disabled={busy}
              onClick={() =>
                setColumns((prev) => ({
                  ...prev,
                  strong: prev.strong.filter((row) => row.code !== item.code),
                }))
              }
            >
              ×
            </button>
          </div>
        );
      }
      const label = role === 'leader' ? ROLE_LABELS[index] || '龙头' : '';
      return (
        <div
          key={item.name}
          className={`role-card role-card--${role}${item.marked ? ' is-marked' : ''}${
            dragging === item.name ? ' is-dragging' : ''
          }`}
          draggable={!saving}
          data-role-card={item.name}
          onDragStart={(event) => {
            if (saving || (event.target as HTMLElement).closest('button')) {
              event.preventDefault();
              return;
            }
            dragRef.current = item.name;
            setDragging(item.name);
            event.dataTransfer.effectAllowed = 'move';
            try {
              event.dataTransfer.setData('text/plain', item.name);
            } catch {
              /* ignore */
            }
          }}
          onDragEnd={() => {
            dragRef.current = '';
            setDragging('');
          }}
        >
          <span className="role-card-grip" aria-hidden="true">
            ⋮⋮
          </span>
          <span className="role-card-name" title={item.name}>
            {item.name}
          </span>
          {item.board ? <span className="role-card-board">{item.board}板</span> : null}
          {label && <span className="role-card-label">{label}</span>}
          <button
            className={item.marked ? 'role-card-mark is-on' : 'role-card-mark'}
            type="button"
            draggable={false}
            title={item.marked ? '取消星标' : '加星标'}
            onClick={(event) => {
              event.stopPropagation();
              toggleMark(item.name);
            }}
          >
            ★
          </button>
        </div>
      );
    });
  };

  const dropProps = (role: RoleKey) => ({
    onDragOver: (event: React.DragEvent<HTMLDivElement>) => {
      if (!dragRef.current || role === 'strong') return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
    },
    onDrop: (event: React.DragEvent<HTMLDivElement>) => {
      const name = dragRef.current;
      if (!name || role === 'strong') return;
      event.preventDefault();
      const node = (event.target as HTMLElement).closest('.role-card') as HTMLElement | null;
      let beforeName = '';
      if (node) {
        const rect = node.getBoundingClientRect();
        if (event.clientY > rect.top + rect.height / 2) {
          let next = node.nextElementSibling as HTMLElement | null;
          while (next && !next.classList.contains('role-card')) {
            next = next.nextElementSibling as HTMLElement | null;
          }
          beforeName =
            (next && (next.getAttribute('data-role-card') || '')) || '';
        } else {
          beforeName = node.getAttribute('data-role-card') || '';
        }
      }
      moveCard(name, role, beforeName);
    },
  });

  return (
    <Modal
      open={open}
      onCancel={onClose}
      onOk={() => void save()}
      okText="保存"
      cancelText="取消"
      confirmLoading={saving}
      okButtonProps={{ disabled: busy || adding }}
      width={1380}
      getContainer={false}
      maskClosable={!saving}
      title={
        <span className="modal-title-line">
          {`调整题材标的 · ${theme}`}
          <span className="modal-sub-line">
            {data
              ? `${formatDate(data.date)} · 拖动卡片换标签；强势股可输入名称或代码添加`
              : '正在读取成分股…'}
          </span>
        </span>
      }
    >
      {error && <Alert className="modal-alert" type="error" showIcon message={error} />}
      {readOnly && (
        <Alert
          className="modal-alert"
          type="warning"
          showIcon
          message={`历史交易日只读：仅可修改最新交易日 ${formatDate(data?.editable_date)} 的题材标的。`}
        />
      )}
      <div className="tx-meta">
        {loading ? (
          <span>正在读取题材角色…</span>
        ) : (
          data && (
            <>
              <span>
                龙头 <strong>{columns.leader.length}</strong> / {limits.leaders}
              </span>
              <span>
                中军 <strong>{columns.mid.length}</strong>
              </span>
              <span>
                跟风 <strong>{columns.follower.length}</strong>
              </span>
              <span>
                强势股 <strong>{columns.strong.length}</strong>
              </span>
              <span>
                星标 <strong>{markedCount}</strong>
              </span>
              <span className={data.overridden ? 'tx-status is-pool' : 'tx-status'}>
                {data.overridden ? '已人工调整' : '当前为自动分配'}
              </span>
            </>
          )
        )}
      </div>
      <Spin spinning={loading}>
        <div className="role-board">
          {(['leader', 'mid', 'follower'] as RoleKey[]).map((role) => (
            <section className={`role-col role-col--${role}`} key={role}>
              <div className="role-col-head">
                <span className="role-col-title">
                  {role === 'leader' ? '龙头' : role === 'mid' ? '中军' : '跟风'}
                </span>
                <span className="role-col-hint">
                  {role === 'leader' ? '顺序即龙一 / 二 / 三' : role === 'mid' ? '最多 3 只' : '其余成分股'}
                </span>
              </div>
              <div className="role-col-body" data-role-drop={role} {...dropProps(role)}>
                {renderList(role)}
              </div>
            </section>
          ))}
          <section className="role-col role-col--strong">
            <div className="role-col-head">
              <span className="role-col-title">强势股</span>
              <span className="role-col-hint">手动添加</span>
            </div>
            <div className="role-col-body">{renderList('strong')}</div>
            <div className="strong-add">
              <Input
                className="wl-input"
                ref={strongInputRef}
                value={strongInput}
                onChange={(event) => setStrongInput(event.target.value)}
                onPressEnter={() => void addStrong()}
                maxLength={256}
                placeholder="名称或 6 位代码，可逗号分隔多个"
                disabled={busy}
              />
              <Button
                onClick={() => void addStrong()}
                loading={adding}
                disabled={busy}
              >
                添加
              </Button>
            </div>
          </section>
        </div>
      </Spin>
    </Modal>
  );
}
