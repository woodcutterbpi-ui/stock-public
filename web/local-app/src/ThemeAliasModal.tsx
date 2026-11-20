import { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, App as AntdApp, Button, Input, Modal, Space, Spin } from 'antd';
import { formatDate, parseAliases, requestJson, writeSummary } from './api';
import PickChip from './Chips';
import { editableAliases } from './theme';
import type { AliasCandidatesResult, ThemeConfigData, WriteResult } from './types';

const aliasCache = new Map<string, { candidates: string[]; warnings: string[] }>();

interface Props {
  open: boolean;
  theme: string | null;
  data: ThemeConfigData | null;
  apiBase: string;
  markRecompute: (dates: string[]) => void;
  onClose: () => void;
  onSaved: (date: string) => void;
}

export default function ThemeAliasModal({
  open,
  theme,
  data,
  apiBase,
  markRecompute,
  onClose,
  onSaved,
}: Props) {
  const { message } = AntdApp.useApp();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [candidates, setCandidates] = useState<string[]>([]);
  const [hint, setHint] = useState('');
  const [custom, setCustom] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const seqRef = useRef(0);

  const existing = useMemo(
    () => (theme && data ? editableAliases(data, theme) : []),
    [theme, data],
  );

  const applyCandidates = (
    currentTheme: string,
    currentExisting: string[],
    list: string[],
    warnings: string[],
  ) => {
    const seen = new Set<string>([currentTheme.trim().toLowerCase()]);
    currentExisting.forEach((alias) => seen.add(alias.trim().toLowerCase()));
    const fresh: string[] = [];
    list.forEach((alias) => {
      const key = alias.trim().toLowerCase();
      if (!key || seen.has(key)) return;
      seen.add(key);
      fresh.push(alias);
    });
    setCandidates(fresh);
    setHint(warnings.length ? warnings.join('；') : '来自东财，默认不勾选。');
  };

  const loadCandidates = async (
    seq: number,
    currentTheme: string,
    currentExisting: string[],
    force: boolean,
  ) => {
    const cached = aliasCache.get(currentTheme);
    if (!force && cached) {
      applyCandidates(currentTheme, currentExisting, cached.candidates, cached.warnings);
      return;
    }
    aliasCache.delete(currentTheme);
    setLoadingCandidates(true);
    setCandidates([]);
    setHint('正在从东财获取相关标签…（最长约 12 秒）');
    try {
      const result = await requestJson<AliasCandidatesResult>(
        apiBase,
        `/api/themes/aliases?theme=${encodeURIComponent(currentTheme)}`,
      );
      if (seq !== seqRef.current) return;
      const warnings = result.warnings || [];
      aliasCache.set(currentTheme, { candidates: result.candidates || [], warnings });
      applyCandidates(currentTheme, currentExisting, result.candidates || [], warnings);
    } catch (err) {
      if (seq !== seqRef.current) return;
      setCandidates([]);
      setHint('标签获取失败，可继续使用现有标签或手动填写。');
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === seqRef.current) setLoadingCandidates(false);
    }
  };

  useEffect(() => {
    if (!open || !theme || !data) return;
    const currentExisting = editableAliases(data, theme);
    setSelected(new Set(currentExisting));
    setCustom('');
    setError('');
    setCandidates([]);
    setHint('');
    seqRef.current += 1;
    void loadCandidates(seqRef.current, theme, currentExisting, false);
  }, [open, theme, data?.date]);

  const toggleAlias = (alias: string) => {
    setSelected((previous) => {
      const next = new Set(previous);
      if (next.has(alias)) next.delete(alias);
      else next.add(alias);
      return next;
    });
  };

  const collectAliases = () => {
    const result: string[] = [];
    const seen = new Set<string>();
    const push = (text: string) => {
      const value = text.trim();
      const key = value.toLowerCase();
      if (!value || seen.has(key)) return;
      seen.add(key);
      result.push(value);
    };
    selected.forEach(push);
    parseAliases(custom).forEach(push);
    return result;
  };

  const save = async () => {
    if (!theme || !data) return;
    if (!data.editable) {
      setError(`历史配置只读：仅可修改最新交易日 ${formatDate(data.editable_date)} 的配置。`);
      return;
    }
    const aliases = collectAliases();
    const tooLong = aliases.filter((alias) => alias.length > 64);
    if (tooLong.length) {
      setError(`单个标签不能超过 64 个字符：${tooLong.join('、')}`);
      return;
    }
    setSaving(true);
    setError('');
    try {
      const result = await requestJson<WriteResult>(apiBase, '/api/themes/aliases', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ theme, aliases, date: data.date }),
      });
      aliasCache.delete(theme);
      const savedAliases = result.aliases || [];
      let text = `已更新题材「${result.theme || theme}」标签：${savedAliases.join('、')}。`;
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
      setError(`保存题材标签失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={saving ? undefined : onClose}
      onOk={save}
      okText="保存标签"
      cancelText="取消"
      confirmLoading={saving}
      width={820}
      maskClosable={!saving}
      closable={!saving}
      title={theme ? `编辑题材：${theme}` : '编辑题材'}
    >
      {error && <Alert type="error" showIcon message={error} className="modal-alert" />}
      <div className="modal-section">
        <div className="modal-section-head">
          <span>现有标签</span>
          <span className="modal-section-hint">题材名固定保留，点击标签可取消或重新勾选</span>
        </div>
        <div className="chip-grid">
          {theme && <span className="chip-static chip-static--theme">{theme}</span>}
          {existing.map((alias) => (
            <PickChip
              key={`existing-${alias}`}
              label={alias}
              active={selected.has(alias)}
              onClick={() => toggleAlias(alias)}
            />
          ))}
          {!existing.length && <span className="tag-empty">仅题材名匹配</span>}
        </div>
      </div>

      <div className="modal-section">
        <div className="modal-section-head">
          <span>东财相关标签</span>
          <Space size={8}>
            <span className="modal-section-hint">{hint}</span>
            <Button
              size="small"
              onClick={() => {
                if (!theme || !data) return;
                seqRef.current += 1;
                void loadCandidates(seqRef.current, theme, existing, true);
              }}
              disabled={loadingCandidates || saving || !theme}
            >
              重新获取
            </Button>
          </Space>
        </div>
        {loadingCandidates ? (
          <div className="chip-loading">
            <Spin size="small" /> 正在获取…
          </div>
        ) : (
          <div className="chip-grid">
            {candidates.map((alias) => (
              <PickChip
                key={`candidate-${alias}`}
                label={alias}
                active={selected.has(alias)}
                onClick={() => toggleAlias(alias)}
              />
            ))}
            {!candidates.length && <span className="tag-empty">没有新的相关标签。</span>}
          </div>
        )}
      </div>

      <div className="modal-section">
        <div className="modal-section-head">
          <span>自定义标签</span>
          <span className="modal-section-hint">逗号、中文逗号或顿号分隔；回车保存</span>
        </div>
        <Input
          value={custom}
          placeholder="例如：沪企改革, 上海国资"
          onChange={(event) => setCustom(event.target.value)}
          onPressEnter={() => void save()}
        />
      </div>

      {data && (
        <div className="modal-scope">
          保存到最新交易日 {formatDate(data.date)} 的配置版本，并同步根配置。
          排名即时生效，保存后需点击页面顶部「重新计算」更新洞察数据。
        </div>
      )}
    </Modal>
  );
}
