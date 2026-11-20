import { useEffect, useMemo, useState } from 'react';
import { Alert, App as AntdApp, Modal, Select } from 'antd';
import { formatDate, requestJson, writeSummary } from './api';
import { parentMapOf, topLevelThemes } from './theme';
import type { ThemeConfigData, WriteResult } from './types';

interface Props {
  open: boolean;
  theme: string | null;
  data: ThemeConfigData | null;
  apiBase: string;
  markRecompute: (dates: string[]) => void;
  onClose: () => void;
  onSaved: (date: string) => void;
}

export default function ThemeParentModal({
  open,
  theme,
  data,
  apiBase,
  markRecompute,
  onClose,
  onSaved,
}: Props) {
  const { message } = AntdApp.useApp();
  const [parent, setParent] = useState('');
  const [children, setChildren] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open || !theme || !data) return;
    const parents = parentMapOf(data);
    setParent(parents[theme] || '');
    setChildren(Object.keys(parents).filter((child) => parents[child] === theme));
    setError('');
  }, [open, theme, data]);

  const options = useMemo(
    () => [
      { value: '', label: '独立（顶级题材）' },
      ...topLevelThemes(data)
        .filter((name) => name !== theme)
        .map((name) => ({ value: name, label: name })),
    ],
    [data, theme],
  );

  const blocked = children.length > 0;

  const save = async () => {
    if (!theme || !data) return;
    if (!data.editable) {
      setError('历史配置只读，不能调整父题材。');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const result = await requestJson<WriteResult>(apiBase, '/api/themes/parent', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ theme, parent: parent || null, date: data.date }),
      });
      let text = result.parent
        ? `已将「${result.theme || theme}」归入父题材「${result.parent}」。`
        : `已将「${result.theme || theme}」独立为顶级题材。`;
      if (result.previous_parent === result.parent) {
        text = `题材「${result.theme || theme}」归属未变化。`;
      }
      text += writeSummary(result);
      const dates = result.recompute_dates || [];
      if (dates.length) {
        markRecompute(dates);
        message.success(`${text}待重新计算：${dates.map(formatDate).join('、')}。`, 7);
      } else {
        message.success(text);
      }
      onClose();
      onSaved(data.date);
    } catch (err) {
      setError(`调整父题材失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={saving ? undefined : onClose}
      onOk={save}
      okText="保存归属"
      cancelText="取消"
      confirmLoading={saving}
      okButtonProps={{ disabled: blocked }}
      width={560}
      maskClosable={!saving}
      closable={!saving}
      title={theme ? `调整父题材：${theme}` : '调整父题材'}
    >
      {error && <Alert type="error" showIcon message={error} className="modal-alert" />}
      {blocked && (
        <Alert
          type="warning"
          showIcon
          className="modal-alert"
          message={`该题材下已有子板块（${children.join('、')}），不能再挂到其他题材下；请先把这些子板块独立。`}
        />
      )}
      <div className="modal-section">
        <div className="modal-section-head">
          <span>父题材</span>
          <span className="modal-section-hint">父题材必须是顶级题材</span>
        </div>
        <Select
          style={{ width: '100%' }}
          value={parent}
          options={options}
          disabled={blocked || saving}
          onChange={setParent}
        />
      </div>
      <div className="modal-scope">
        只更新父子归属，所有题材的别名标签保持不变。保存后需点击页面顶部「重新计算」更新洞察数据。
      </div>
    </Modal>
  );
}
