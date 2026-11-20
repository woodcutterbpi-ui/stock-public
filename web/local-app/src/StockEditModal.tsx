import { useEffect, useMemo, useState } from 'react';
import { Alert, App as AntdApp, Modal, Space } from 'antd';
import { formatDate, requestJson } from './api';
import PickChip from './Chips';
import type { LimitUpData, LimitUpStock, WriteResult } from './types';

interface Props {
  open: boolean;
  stock: LimitUpStock | null;
  data: LimitUpData | null;
  apiBase: string;
  onClose: () => void;
  onSaved: (date: string) => void;
  markRecompute: (dates: string[]) => void;
}

export default function StockEditModal({
  open,
  stock,
  data,
  apiBase,
  onClose,
  onSaved,
  markRecompute,
}: Props) {
  const { message } = AntdApp.useApp();
  const [manual, setManual] = useState<string[]>([]);
  const [exclude, setExclude] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setManual(stock ? stock.manual.slice() : []);
    setExclude(stock ? stock.exclude.slice() : []);
    setError('');
  }, [stock]);

  const themes = useMemo(() => {
    const list = data ? data.themes.slice() : [];
    manual.concat(exclude).forEach((theme) => {
      if (!list.includes(theme)) list.push(theme);
    });
    return list;
  }, [data, manual, exclude]);

  const toggle = (group: 'manual' | 'exclude', theme: string) => {
    const target = group === 'manual' ? manual : exclude;
    const other = group === 'manual' ? exclude : manual;
    if (target.includes(theme)) {
      if (group === 'manual') setManual(manual.filter((item) => item !== theme));
      else setExclude(exclude.filter((item) => item !== theme));
      return;
    }
    if (group === 'manual') setManual([...manual, theme]);
    else setExclude([...exclude, theme]);
    if (other.includes(theme)) {
      if (group === 'manual') setExclude(exclude.filter((item) => item !== theme));
      else setManual(manual.filter((item) => item !== theme));
    }
  };

  const scopeText = useMemo(() => {
    if (!data) return '';
    const propagation = data.propagation || {};
    const parts: string[] = [];
    if (propagation.create_snapshot) {
      parts.push(`将新建 ${formatDate(data.date)} 快照（以 ${data.config_version} 为基底）`);
    }
    if (propagation.snapshots && propagation.snapshots.length) {
      parts.push(`将更新 ${propagation.snapshots.map(formatDate).join('、')} 快照`);
    }
    parts.push('并同步根目录最新配置');
    parts.push('仅修改该股票，其它股票保持不变');
    let text = `保存影响：${parts.join('；')}。`;
    if (data.root_differs) {
      text += ' 注意：工作副本与当前版本存在其它差异，本次不会改动其它条目。';
    }
    return text;
  }, [data]);

  const save = async () => {
    if (!stock || !data) return;
    if (!data.editable) {
      setError(`历史交易日只读：仅可修改最新交易日 ${formatDate(data.editable_date)} 的配置。`);
      return;
    }
    setSaving(true);
    setError('');
    try {
      const result = await requestJson<WriteResult>(apiBase, '/api/limit-up/stock', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          date: data.date,
          code: stock.code,
          name: stock.name,
          manual,
          exclude,
        }),
      });
      const parts: string[] = [];
      if (result.created_snapshot) parts.push(`已创建 ${formatDate(result.created_snapshot)} 快照`);
      if (result.updated_snapshots && result.updated_snapshots.length) {
        parts.push(`已更新 ${result.updated_snapshots.map(formatDate).join('、')}`);
      }
      if (result.root_updated) parts.push('已同步最新配置');
      if (!parts.length) parts.push('配置未变化');
      const dates = result.recompute_dates || [];
      if (dates.length) markRecompute(dates);
      const date = result.date || data.date;
      message.success(parts.join('；') + (dates.length ? '；待重新计算。' : ''));
      onClose();
      onSaved(date);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const renderGroup = (group: 'manual' | 'exclude', selected: string[]) => (
    <div className="chip-grid">
      {themes.map((theme) => {
        const known = Boolean(data && data.themes.includes(theme));
        return (
          <PickChip
            key={`${group}-${theme}`}
            label={theme}
            tone={group}
            active={selected.includes(theme)}
            unknown={!known}
            title={known ? undefined : '不在 theme_aliases.json 中，保存前需取消选择'}
            onClick={() => toggle(group, theme)}
          />
        );
      })}
    </div>
  );

  return (
    <Modal
      open={open}
      onCancel={onClose}
      onOk={save}
      okText="保存"
      cancelText="取消"
      confirmLoading={saving}
      width={860}
      title={
        stock ? (
          <span className="modal-title-line">
            <span>{stock.name}</span>
            <span className="modal-sub-line">
              {stock.code} · {stock.board}板 · {stock.industry || '—'}
            </span>
          </span>
        ) : (
          '编辑标的'
        )
      }
      maskClosable={!saving}
      closable={!saving}
    >
      {error && <Alert type="error" showIcon message={error} className="modal-alert" />}
      {data && !data.editable && (
        <Alert
          type="warning"
          showIcon
          className="modal-alert"
          message={`历史交易日只读：仅可修改最新交易日 ${formatDate(data.editable_date)} 的配置。`}
        />
      )}
      <div className="modal-section">
        <div className="modal-section-head">
          <span>手工所属题材</span>
          <span className="modal-section-hint">与排除题材互斥，点选切换</span>
        </div>
        {renderGroup('manual', manual)}
      </div>
      <div className="modal-section">
        <div className="modal-section-head">
          <span>排除题材</span>
          <span className="modal-section-hint">先从概念中排除，再按手工配置归属</span>
        </div>
        {renderGroup('exclude', exclude)}
      </div>
      {scopeText && (
        <div className="modal-scope">
          <Space direction="vertical" size={2}>
            <span>{scopeText}</span>
            <span className="admin-hint">
              保存只写配置，排名即时生效；洞察数据需点击顶部「重新计算」。
            </span>
          </Space>
        </div>
      )}
    </Modal>
  );
}
