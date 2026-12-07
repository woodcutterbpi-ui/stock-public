import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  Divider,
  Input,
  Radio,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { ApiError, requestJson } from './api';

interface ProbeResult {
  ok?: boolean;
  checked_at?: string;
  capabilities?: Record<string, string>;
  mismatches?: Array<{ feature: string; kind: string; detected: string }>;
  warnings?: string[];
  error?: string | null;
}

interface PlanInfo {
  value: string;
  label: string;
  features: Record<string, boolean>;
  limits: Record<string, number | null>;
  basis: string;
}

interface ConfigPayload {
  source: string;
  enabled: boolean;
  plan: string | null;
  plan_source: string;
  api_key_masked: string | null;
  key_origin: string;
  key_error: string | null;
  encryption_configured: boolean;
  features: Record<string, boolean>;
  limits: Record<string, number | null>;
  referral_url: string | null;
  promo_code: string | null;
  last_probe: ProbeResult | null;
  updated_at?: string | null;
  updated_by?: string | null;
  database_configured: boolean;
  plans: PlanInfo[];
  feature_order: string[];
  feature_labels: Record<string, string>;
  limit_order: string[];
  limit_labels: Record<string, string>;
}

interface Props {
  apiBase: string;
  canEdit: boolean;
}

const PLAN_SOURCE_TEXT: Record<string, string> = {
  db: '数据库配置',
  env: '环境变量',
  default: '默认（Free）',
  none: '未选择套餐',
};

const KEY_ORIGIN_TEXT: Record<string, string> = {
  db: '数据库（加密存储）',
  none: '未配置',
};

const CAPABILITY_TEXT: Record<string, { text: string; color: string }> = {
  ok: { text: '可用', color: 'green' },
  permission_denied: { text: '无权限', color: 'red' },
  auth_failed: { text: '鉴权失败', color: 'red' },
  rate_limited: { text: '限流', color: 'orange' },
  timeout: { text: '超时', color: 'orange' },
  error: { text: '错误', color: 'orange' },
  not_tested: { text: '未测', color: 'default' },
  unknown: { text: '未知', color: 'default' },
};

function formatLimit(key: string, value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  if (key.endsWith('_ms')) return `${Math.round(Number(value) / 1000)}s`;
  if (key.endsWith('_ttl') || key.endsWith('_seconds')) return `${value}s`;
  return String(value);
}

function basisTag(basis: string) {
  return basis === 'documented' ? (
    <Tag color="blue" bordered={false}>
      文档核实
    </Tag>
  ) : (
    <Tag color="gold" bordered={false}>
      保守估值
    </Tag>
  );
}

export default function DataSourcePage({ apiBase, canEdit }: Props) {
  const { message, modal } = AntdApp.useApp();
  const [config, setConfig] = useState<ConfigPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [plan, setPlan] = useState<string | null>(null);
  const [apiKey, setApiKey] = useState('');
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [hasProbed, setHasProbed] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const payload = await requestJson<ConfigPayload>(apiBase, '/api/data-source/config');
      setConfig(payload);
      setEnabled(Boolean(payload.enabled));
      setPlan(payload.plan || null);
      setApiKey('');
      setProbe(payload.last_probe || null);
      setHasProbed(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [apiBase]);

  useEffect(() => {
    void load();
  }, [load]);

  const plans = config?.plans || [];
  const featureOrder = config?.feature_order || [];
  const featureLabels = config?.feature_labels || {};
  const limitOrder = config?.limit_order || [];
  const limitLabels = config?.limit_labels || {};

  const previewLimits = useMemo(() => {
    const match = plans.find((item) => item.value === plan);
    return match?.limits || config?.limits || {};
  }, [plans, plan, config]);

  const probeCapabilities = probe?.capabilities || {};

  const doSave = async (force = false) => {
    if (!canEdit) return;
    setSaving(true);
    try {
      const body: Record<string, unknown> = { enabled, plan, force };
      if (apiKey.trim()) body.api_key = apiKey.trim();
      const result = await requestJson<ConfigPayload & { warnings?: string[] }>(
        apiBase,
        '/api/data-source/config',
        { method: 'PUT', body: JSON.stringify(body) },
      );
      const warnings = (result.warnings || []).filter(Boolean);
      if (warnings.length) {
        message.warning(`已保存，但存在提示：${warnings.join('；')}`, 8);
      } else {
        message.success('数据源配置已保存。');
      }
      await load();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        modal.confirm({
          title: '套餐能力与实际权限不一致',
          content: err.message,
          okText: '仍然保存',
          cancelText: '返回修改',
          onOk: () => doSave(true),
        });
      } else {
        message.error(`保存失败：${err instanceof Error ? err.message : String(err)}`);
      }
    } finally {
      setSaving(false);
    }
  };

  const runProbe = async () => {
    if (!canEdit) return;
    setProbing(true);
    try {
      const body: Record<string, unknown> = {};
      if (plan) body.plan = plan;
      if (apiKey.trim()) body.api_key = apiKey.trim();
      const result = await requestJson<ProbeResult>(apiBase, '/api/data-source/probe', {
        method: 'POST',
        body: JSON.stringify(body),
      });
      setProbe(result);
      setHasProbed(true);
      if (result.ok) {
        message.success('能力检测通过。');
      } else {
        message.warning(result.error || '能力检测未通过，请查看矩阵状态。', 8);
      }
    } catch (err) {
      message.error(`检测失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setProbing(false);
    }
  };

  const save = (force = false) => {
    if (!canEdit) return;
    if (force || hasProbed) {
      void doSave(force);
      return;
    }
    modal.confirm({
      title: '尚未检测能力',
      content: '保存前建议先检测 API Key 的实际能力，确认与所选套餐匹配；也可以不检测直接保存。',
      okText: '去检测',
      cancelText: '直接保存',
      onOk: () => runProbe(),
      onCancel: () => void doSave(false),
    });
  };

  const deleteKey = () => {
    if (!canEdit) return;
    modal.confirm({
      title: '删除 API Key',
      content: '将清除数据库中加密存储的 API Key，实时行情与分时等功能会降级。确认删除？',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await requestJson(apiBase, '/api/data-source/config/key', { method: 'DELETE' });
          message.success('API Key 已删除。');
          await load();
        } catch (err) {
          message.error(`删除失败：${err instanceof Error ? err.message : String(err)}`);
        }
      },
    });
  };

  const featureColumns: ColumnsType<{ feature: string }> = [
    {
      title: '能力',
      key: 'feature',
      dataIndex: 'feature',
      width: 160,
      render: (feature: string) => featureLabels[feature] || feature,
    },
    ...plans.map<ColumnsType<{ feature: string }>[number]>((item) => ({
      title: item.label,
      key: item.value,
      align: 'center',
      width: 96,
      render: (_value, record) => {
        const supported = Boolean(item.features[record.feature]);
        return supported ? <span className="ds-check">✓</span> : <span className="ds-mute">—</span>;
      },
    })),
    {
      title: '生效',
      key: 'effective',
      align: 'center',
      width: 72,
      render: (_value, record) =>
        Boolean(config?.features?.[record.feature]) ? (
          <span className="ds-check">✓</span>
        ) : (
          <span className="ds-mute">—</span>
        ),
    },
    {
      title: '实测',
      key: 'probe',
      align: 'center',
      width: 96,
      render: (_value, record) => {
        const status = probeCapabilities[record.feature];
        if (!status) return <span className="ds-mute">—</span>;
        const meta = CAPABILITY_TEXT[status] || { text: status, color: 'default' };
        return (
          <Tag color={meta.color} bordered={false}>
            {meta.text}
          </Tag>
        );
      },
    },
  ];

  const limitColumns: ColumnsType<{ key: string }> = [
    {
      title: '节奏项',
      dataIndex: 'key',
      key: 'key',
      width: 160,
      render: (key: string) => limitLabels[key] || key,
    },
    ...plans.map<ColumnsType<{ key: string }>[number]>((item) => ({
      title: item.label,
      key: item.value,
      align: 'center',
      width: 96,
      render: (_value, record) => formatLimit(record.key, item.limits[record.key]),
    })),
    {
      title: '生效',
      key: 'effective_limit',
      align: 'center',
      width: 72,
      render: (_value, record) => formatLimit(record.key, config?.limits?.[record.key]),
    },
    {
      title: '依据',
      key: 'basis',
      align: 'center',
      width: 96,
      render: () => {
        const item = plans.find((entry) => entry.value === plan) || plans[0];
        return item ? basisTag(item.basis) : '—';
      },
    },
  ];

  const statusHints: string[] = [];
  if (config) {
    if (config.plan_source === 'default') statusHints.push('尚未显式选择套餐，默认按 Free 档节奏运行。');
    if (config.plan_source === 'env') statusHints.push('套餐来自环境变量，保存后将写入数据库。');
    if (!config.encryption_configured) {
      statusHints.push('未配置加密密钥（DATA_SOURCE_SECRET_KEY / SERVICE_TOKEN），无法保存 API Key。');
    }
    if (config.key_error === 'decrypt_failed') {
      statusHints.push('数据库中的 API Key 解密失败，请重新录入 API Key。');
    }
    if (config.key_error === 'encryption_not_configured') {
      statusHints.push('缺少加密密钥，数据库中的 API Key 无法解密。');
    }
  }

  return (
    <div className="ds-page">
      <header className="admin-hero">
        <div className="admin-hero-head">
          <div className="admin-brand">
            <span className="admin-brand-mark">源</span>
            <div>
              <span className="admin-hero-title">数据源配置</span>
              <span className="admin-hero-sub">套餐、能力矩阵与采集节奏</span>
            </div>
          </div>
          <div className="admin-hero-actions">
            <Button onClick={() => void load()} loading={loading}>
              刷新
            </Button>
          </div>
        </div>
      </header>

      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}

      {statusHints.map((hint) => (
        <Alert key={hint} type="warning" showIcon message={hint} style={{ marginBottom: 8 }} />
      ))}

      <Card size="small" title="数据源配置" className="ds-card">
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <div className="ds-row">
            <span className="ds-label">数据源</span>
            <Typography.Text strong>{config?.source || 'tickflow'}</Typography.Text>
            <Tag bordered={false}>{PLAN_SOURCE_TEXT[config?.plan_source || 'none']}</Tag>
          </div>
          <div className="ds-row">
            <span className="ds-label">启用</span>
            <Switch
              checked={enabled}
              onChange={setEnabled}
              disabled={!canEdit}
              checkedChildren="开"
              unCheckedChildren="关"
            />
            <span className="ds-hint">关闭后价格层与实时行情停止工作。</span>
          </div>
          <div className="ds-row ds-row-top">
            <span className="ds-label">套餐</span>
            <Radio.Group
              value={plan || ''}
              onChange={(event) => setPlan(event.target.value || null)}
              disabled={!canEdit}
              optionType="button"
              buttonStyle="solid"
            >
              {plans.map((item) => (
                <Radio.Button key={item.value} value={item.value}>
                  {item.label}
                </Radio.Button>
              ))}
            </Radio.Group>
            {plan && (
              <span className="ds-hint">
                批次 {formatLimit('batch_interval_seconds', previewLimits.batch_interval_seconds)} ·
                页面 {formatLimit('page_refresh_ms', previewLimits.page_refresh_ms)} ·
                现价 {formatLimit('quote_poll_ms', previewLimits.quote_poll_ms)}
              </span>
            )}
          </div>

          <Divider style={{ margin: 0 }} />

          <div className="ds-row">
            <span className="ds-label">API Key</span>
            <Typography.Text code>{config?.api_key_masked || '未配置'}</Typography.Text>
            <Tag bordered={false}>{KEY_ORIGIN_TEXT[config?.key_origin || 'none']}</Tag>
          </div>
          <Input.Password
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            placeholder="留空则不修改；填写后加密存库"
            disabled={!canEdit}
            autoComplete="new-password"
          />
          <Space wrap>
            <Button
              danger
              onClick={deleteKey}
              disabled={!canEdit || config?.key_origin === 'none'}
            >
              删除 API Key
            </Button>
            <Button onClick={() => void runProbe()} loading={probing} disabled={!canEdit}>
              检测能力
            </Button>
            <Typography.Link
              href={config?.referral_url || 'https://tickflow.org/auth/register?ref=JVZJXG4LR7'}
              target="_blank"
              rel="noreferrer"
              onClick={() => {
                requestJson(apiBase, '/api/data-source/referral-click', {
                  method: 'POST',
                  body: JSON.stringify({ source: 'datasource_page' }),
                }).catch(() => undefined);
              }}
            >
              购买 TickFlow 套餐 →
            </Typography.Link>
            {config?.promo_code && (
              <span className="ds-hint">渠道码：{config.promo_code}</span>
            )}
          </Space>
          {probe?.warnings && probe.warnings.length > 0 && (
            <Alert type="info" showIcon message={probe.warnings.join('；')} />
          )}

          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            {canEdit && (
              <Button type="primary" onClick={() => void save(false)} loading={saving}>
                保存
              </Button>
            )}
          </div>
        </Space>
      </Card>

      <Card
        size="small"
        title="能力矩阵"
        className="ds-card"
        extra={
          probe?.checked_at ? (
            <span className="ds-hint">实测时间：{probe.checked_at}</span>
          ) : null
        }
      >
        <Table
          size="small"
          rowKey="feature"
          pagination={false}
          columns={featureColumns}
          dataSource={featureOrder.map((feature) => ({ feature }))}
        />
      </Card>

      <Card size="small" title="采集与刷新节奏" className="ds-card">
        <Table
          size="small"
          rowKey="key"
          pagination={false}
          columns={limitColumns}
          dataSource={limitOrder.map((key) => ({ key }))}
        />
      </Card>
    </div>
  );
}
