import { useEffect, useMemo, useState } from 'react';
import { Alert, App as AntdApp, Input, Modal } from 'antd';
import { formatDate } from '../api';
import { fetchStockThemes, type ThemeConfigPayload } from '../dashboard';
import { dashboardWrite } from './admin';
import { errorText } from '../watchlist';

interface Target {
  code?: string;
  name?: string;
}

interface WriteResult {
  created_snapshot?: string | null;
  updated_snapshots?: string[];
  root_updated?: boolean;
}

export default function ThemeEditorModal({
  open,
  apiBase,
  target,
  onClose,
  onSaved,
}: {
  open: boolean;
  apiBase: string;
  target: Target | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [data, setData] = useState<ThemeConfigPayload | null>(null);
  const [manual, setManual] = useState<string[]>([]);
  const [exclude, setExclude] = useState<string[]>([]);
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open || !target) return;
    let cancelled = false;
    setData(null);
    setManual([]);
    setExclude([]);
    setSearch('');
    setError('');
    setLoading(true);
    fetchStockThemes(apiBase, { code: target.code, name: target.name })
      .then((payload) => {
        if (cancelled) return;
        setData(payload || null);
        setManual(Array.isArray(payload?.manual) ? payload.manual.slice() : []);
        setExclude(Array.isArray(payload?.exclude) ? payload.exclude.slice() : []);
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
  }, [open, target, apiBase]);

  const themes = useMemo(() => {
    const list = Array.isArray(data?.themes) ? data!.themes! : [];
    const parents = data?.parent_map || {};
    const ordered: string[] = [];
    list.forEach((theme) => {
      if (parents[theme]) return;
      ordered.push(theme);
      list.forEach((child) => {
        if (parents[child] === theme) ordered.push(child);
      });
    });
    list.forEach((theme) => {
      if (!ordered.includes(theme)) ordered.push(theme);
    });
    const keyword = search.trim().toLowerCase();
    return ordered.filter((theme) => !keyword || String(theme).toLowerCase().includes(keyword));
  }, [data, search]);

  if (!open || !target) return null;

  const enabledMap = data?.enabled || {};
  const parentMap = data?.parent_map || {};
  const readOnly = Boolean(data && data.editable === false);
  const metaText = data
    ? `最新交易日 ${formatDate(data.editable_date || data.date)} · 配置版本 ${data.config_version || '—'}`
    : loading
      ? '正在读取题材配置…'
      : '';

  const toggle = (group: 'manual' | 'exclude', theme: string) => {
    if (saving) return;
    const targetList = group === 'manual' ? manual : exclude;
    const other = group === 'manual' ? exclude : manual;
    if (targetList.includes(theme)) {
      const next = targetList.filter((item) => item !== theme);
      if (group === 'manual') setManual(next);
      else setExclude(next);
      return;
    }
    const nextOther = other.filter((item) => item !== theme);
    if (group === 'manual') {
      setManual([...manual, theme]);
      setExclude(nextOther);
    } else {
      setExclude([...exclude, theme]);
      setManual(nextOther);
    }
  };

  const save = async () => {
    if (!data || loading || saving) return;
    if (data.editable === false) {
      setError(`历史交易日只读：仅可修改最新交易日 ${formatDate(data.editable_date)} 的配置。`);
      return;
    }
    setSaving(true);
    setError('');
    try {
      const result = await dashboardWrite<WriteResult>(apiBase, '/api/stock-themes', 'PUT', {
        date: data.editable_date || data.date,
        code: data.code,
        name: data.name,
        manual,
        exclude,
      });
      const parts: string[] = [];
      if (result.created_snapshot) parts.push(`已创建 ${formatDate(result.created_snapshot)} 快照`);
      if (result.updated_snapshots && result.updated_snapshots.length) {
        parts.push(`已更新 ${result.updated_snapshots.map(formatDate).join('、')}`);
      }
      if (result.root_updated) parts.push('已同步最新配置');
      if (!parts.length) parts.push('配置未变化');
      message.success(`题材已保存：${data.name || data.code}（${parts.join('；')}）`);
      onClose();
      onSaved();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSaving(false);
    }
  };

  const renderChips = (group: 'manual' | 'exclude', selected: string[]) => {
    if (!data?.themes?.length) return <span className="tx-empty">暂无题材配置</span>;
    if (!themes.length) return <span className="tx-empty">没有匹配的题材</span>;
    return themes.map((theme) => {
      const active = selected.includes(theme);
      const enabled = enabledMap[theme] !== false;
      const isChild = Boolean(parentMap[theme]);
      const classes = [
        'tx-chip',
        active ? (group === 'manual' ? 'is-manual' : 'is-exclude') : '',
        enabled ? '' : 'is-off',
        isChild ? 'is-child' : '',
      ]
        .filter(Boolean)
        .join(' ');
      return (
        <button
          key={`${group}-${theme}`}
          className={classes}
          type="button"
          title={enabled ? undefined : '该题材已停用：保存后不参与统计'}
          onClick={() => toggle(group, theme)}
        >
          {isChild && <span className="tx-child-mark">子</span>}
          {theme}
        </button>
      );
    });
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      onOk={() => void save()}
      okText="保存"
      cancelText="取消"
      confirmLoading={saving}
      okButtonProps={{ disabled: loading || !data || readOnly }}
      width={920}
      getContainer={false}
      maskClosable={!saving}
      title={
        <span className="modal-title-line">
          {target.name ? `编辑题材 · ${target.name}` : '编辑题材'}
          <span className="modal-sub-line">
            {data?.code || target.code
              ? `${data?.code || target.code}${data?.date ? ` · ${formatDate(data.date)}` : ''}`
              : '保存时按名称解析代码'}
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
          message={`历史交易日只读：仅可修改最新交易日 ${formatDate(data?.editable_date)} 的配置。`}
        />
      )}
      <div className="tx-meta">
        {loading ? <span>正在读取题材配置…</span> : metaText && <span>{metaText}</span>}
        {data && (
          <span className={data.in_pool ? 'tx-status is-pool' : 'tx-status'}>
            {data.in_pool ? '当前涨停池标的' : '非当前涨停池标的'}
          </span>
        )}
      </div>
      <Input
        className="tx-search"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        placeholder="筛选题材…"
        autoComplete="off"
        style={{ marginTop: 10 }}
      />
      <div className="tx-section" style={{ marginTop: 12 }}>
        <div className="tx-label">
          手工所属题材 <span className="tx-hint">优先于概念匹配，可多选</span>
        </div>
        <div className="tx-chips">{renderChips('manual', manual)}</div>
      </div>
      <div className="tx-section" style={{ marginTop: 12 }}>
        <div className="tx-label">
          排除题材 <span className="tx-hint">最终否决，优先于手工与概念匹配</span>
        </div>
        <div className="tx-chips">{renderChips('exclude', exclude)}</div>
      </div>
      {data && (
        <div className="tx-assigned">
          {data.in_pool ? (
            <>
              <strong>当前实际归属</strong>：
              {(data.assigned || []).length
                ? (data.assigned || []).map((theme) => (
                    <span className="tx-tag" key={theme}>
                      {theme}
                      {(data.assigned_weak || []).includes(theme) && (
                        <em className="tx-weak">弱</em>
                      )}
                      {(data.assigned_ths || []).includes(theme) && (
                        <em className="tx-ths">同花顺</em>
                      )}
                    </span>
                  ))
                : '—（当前无题材归属）'}
              {(data.assigned_children || []).length > 0 && (
                <>
                  <br />
                  <strong>子板块细分</strong>：
                  {(data.assigned_children || []).map((theme) => (
                    <span className="tx-tag tx-tag--child" key={theme}>
                      子 {theme}
                    </span>
                  ))}
                </>
              )}
              {(data.concepts || []).length > 0 && (
                <>
                  <br />
                  <strong>概念热度</strong>：
                  {(data.concepts || [])
                    .slice(0, 8)
                    .map((concept) => `${concept.name} ${concept.heat}`)
                    .join(' · ')}
                </>
              )}
            </>
          ) : (
            '该股不在最新涨停池：保存的配置将在其下次进入涨停池时生效。'
          )}
        </div>
      )}
    </Modal>
  );
}
