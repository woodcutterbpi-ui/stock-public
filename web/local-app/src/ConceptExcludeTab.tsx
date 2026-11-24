import { useCallback, useEffect, useState } from 'react';
import { Alert, App as AntdApp, Button, Card, Input, Space, Tag, Typography } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import { requestJson } from './api';

interface Props {
  apiBase: string;
  canEdit: boolean;
  markRecompute: (dates: string[]) => void;
}

interface ExclusionsPayload {
  keywords: string[];
  defaults: string[];
  updated_at: string | null;
}

interface SaveResult {
  ok: boolean;
  keywords: string[];
  updated_at: string | null;
  recompute_dates?: string[];
}

const MAX_LEN = 64;
const MAX_KEYWORDS = 100;

const marker = (value: string) => value.trim().toUpperCase();

const sameList = (a: string[], b: string[]) =>
  a.length === b.length &&
  a.every((value, index) => marker(value) === marker(b[index]));

export default function ConceptExcludeTab({ apiBase, canEdit, markRecompute }: Props) {
  const { message } = AntdApp.useApp();
  const [keywords, setKeywords] = useState<string[]>([]);
  const [saved, setSaved] = useState<string[]>([]);
  const [defaults, setDefaults] = useState<string[]>([]);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await requestJson<ExclusionsPayload>(apiBase, '/api/concept-exclusions');
      const list = Array.isArray(data.keywords) ? data.keywords : [];
      setKeywords(list);
      setSaved(list);
      setDefaults(Array.isArray(data.defaults) ? data.defaults : []);
      setUpdatedAt(data.updated_at || null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [apiBase]);

  useEffect(() => {
    void load();
  }, [load]);

  const addKeyword = () => {
    const text = input.trim();
    if (!text) return;
    if (text.length > MAX_LEN) {
      message.warning(`关键词最长 ${MAX_LEN} 个字符`);
      return;
    }
    if (keywords.some((item) => marker(item) === marker(text))) {
      message.info('该关键词已存在');
      return;
    }
    if (keywords.length >= MAX_KEYWORDS) {
      message.warning(`最多 ${MAX_KEYWORDS} 个关键词`);
      return;
    }
    setKeywords((previous) => [...previous, text]);
    setInput('');
  };

  const removeKeyword = (value: string) => {
    setKeywords((previous) => previous.filter((item) => marker(item) !== marker(value)));
  };

  const dirty = !sameList(keywords, saved);

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      const data = await requestJson<SaveResult>(apiBase, '/api/concept-exclusions', {
        method: 'PUT',
        body: JSON.stringify({ keywords }),
      });
      const list = Array.isArray(data.keywords) ? data.keywords : keywords;
      setKeywords(list);
      setSaved(list);
      setUpdatedAt(data.updated_at || null);
      markRecompute(Array.isArray(data.recompute_dates) ? data.recompute_dates : []);
      message.success('已保存，榜单与盘中实时生效；洞察页需重新计算');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const resetDefaults = () => setKeywords(defaults.length ? [...defaults] : []);

  return (
    <Card size="small" className="section-card" loading={loading}>
      <div className="section-title">
        别名排除
        <small>{updatedAt ? `更新于 ${updatedAt}` : '未保存时使用默认值'}</small>
      </div>
      <div className="section-note">
        命中这些关键词的概念（大小写不敏感的子串匹配）不参与题材的别名匹配、热度求和与热度上限；
        默认内置「次新股」「ST股」。保存后题材排名、标的配置与盘中强度实时生效，洞察页需要重新计算。
      </div>
      {error && <Alert type="error" showIcon message={error} className="tab-alert" />}
      <Space size={[6, 6]} wrap style={{ margin: '10px 0' }}>
        {keywords.map((value) => (
          <Tag
            key={value}
            className="alias-chip"
            closable={canEdit}
            onClose={canEdit ? () => removeKeyword(value) : undefined}
          >
            {value}
          </Tag>
        ))}
        {!keywords.length && (
          <Typography.Text type="secondary">未配置任何关键词</Typography.Text>
        )}
      </Space>
      {canEdit ? (
        <div className="add-theme-box">
          <Space.Compact style={{ width: '100%' }}>
            <Input
              value={input}
              placeholder="输入概念关键词，例如 次新股 / ST股"
              maxLength={MAX_LEN}
              onChange={(event) => setInput(event.target.value)}
              onPressEnter={addKeyword}
            />
            <Button onClick={addKeyword} disabled={!input.trim()}>
              添加
            </Button>
          </Space.Compact>
          <Space className="add-theme-actions" wrap>
            <Button type="primary" loading={saving} disabled={!dirty} onClick={() => void save()}>
              保存修改
            </Button>
            <Button
              icon={<ReloadOutlined />}
              disabled={saving || !defaults.length || sameList(keywords, defaults)}
              onClick={resetDefaults}
            >
              恢复默认
            </Button>
            <Typography.Text type="secondary">
              默认：{defaults.join('、') || '—'}
            </Typography.Text>
          </Space>
        </div>
      ) : (
        <div className="section-note" style={{ marginTop: 10 }}>
          需要管理员权限才能修改。
        </div>
      )}
    </Card>
  );
}
