import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert,
  App as AntdApp,
  Button,
  Card,
  Checkbox,
  Col,
  Input,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Tooltip,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import { formatDate, parseAliases, requestJson, writeSummary } from './api';
import ThemeAliasModal from './ThemeAliasModal';
import ThemeParentModal from './ThemeParentModal';
import { mapRows, orderThemes, parentMapOf, topLevelThemes } from './theme';
import type { ThemeConfigData, WriteResult } from './types';

interface Props {
  apiBase: string;
  canEdit: boolean;
  showOfficialSync: boolean;
  markRecompute: (dates: string[]) => void;
}

interface ThemeRow {
  key: string;
  name: string;
  aliases: string[];
  enabled: boolean;
  parent: string;
}

interface MapRow {
  stock: string;
  themes: string[];
}

interface PullTokenStatus {
  configured: boolean;
  source: 'env' | 'stored' | 'none';
  phone_masked?: string;
  created_at?: string;
  applied_at?: string;
}

interface SyncResult {
  ok: boolean;
  counts?: { themes?: number; manual?: number; exclude?: number; disabled?: number };
  applied_date?: string | null;
  recompute_dates?: string[];
}

interface ClearOfficialResult {
  ok: boolean;
  root_cleared: boolean;
  deleted_version: string | null;
  token_cleared: boolean;
  recompute_dates: string[];
}

export default function ConfigTab({
  apiBase,
  canEdit,
  showOfficialSync,
  markRecompute,
}: Props) {
  const { message } = AntdApp.useApp();
  const [data, setData] = useState<ThemeConfigData | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [syncing, setSyncing] = useState<'sync' | 'apply' | 'clear' | null>(null);
  const [error, setError] = useState('');
  const [addOpen, setAddOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [newAliases, setNewAliases] = useState('');
  const [newParent, setNewParent] = useState('');
  const [autoDiscover, setAutoDiscover] = useState(true);
  const [editingTheme, setEditingTheme] = useState<string | null>(null);
  const [parentTheme, setParentTheme] = useState<string | null>(null);
  const [pullOpen, setPullOpen] = useState(false);
  const [pullStatus, setPullStatus] = useState<PullTokenStatus | null>(null);
  const [pullLoading, setPullLoading] = useState(false);
  const [pullPhone, setPullPhone] = useState('');
  const [pullConsent, setPullConsent] = useState(false);
  const [pullReissue, setPullReissue] = useState(false);
  const [pullError, setPullError] = useState('');
  const [clearOpen, setClearOpen] = useState(false);
  const [clearToken, setClearToken] = useState(false);
  const loadingRef = useRef(false);

  const readonly = Boolean(data && data.editable === false);
  const needsPullToken =
    pullStatus?.source === 'none' ||
    (pullStatus?.source === 'stored' && pullReissue);

  const loadConfig = useCallback(
    async (date?: string) => {
      if (loadingRef.current) return;
      loadingRef.current = true;
      setLoading(true);
      setError('');
      try {
        const path = `/api/theme-config${date ? `?date=${encodeURIComponent(date)}` : ''}`;
        const result = await requestJson<ThemeConfigData>(apiBase, path);
        setData(result);
        setAddOpen(false);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        loadingRef.current = false;
        setLoading(false);
      }
    },
    [apiBase],
  );

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  const requireEditable = () => {
    if (data && data.editable === false) {
      setError(`历史配置只读：仅可修改最新交易日 ${formatDate(data.editable_date)} 的配置。`);
      return false;
    }
    return true;
  };

  const pendingSuffix = (dates: string[]) =>
    dates.length ? `待重新计算：${dates.map(formatDate).join('、')}。` : '';

  const toggleTheme = async (name: string, enabled: boolean) => {
    if (busy || loading || !data || !requireEditable()) return;
    setBusy(true);
    setError('');
    try {
      const result = await requestJson<WriteResult>(apiBase, '/api/themes/state', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ theme: name, enabled, date: data.date }),
      });
      const dates = result.recompute_dates || [];
      if (dates.length) markRecompute(dates);
      const suffix = pendingSuffix(dates);
      message.success(`${enabled ? '已启用「' : '已停用「'}${name}」。${writeSummary(result)}${suffix}`, 6);
      await loadConfig(data.date);
    } catch (err) {
      setError(
        `${enabled ? '启用「' : '停用「'}${name}」失败：${err instanceof Error ? err.message : String(err)}`,
      );
    } finally {
      setBusy(false);
    }
  };

  const runSync = async () => {
    const result = await requestJson<SyncResult>(
      apiBase,
      '/api/theme-config/sync-official',
      { method: 'POST' },
    );
    const counts = result.counts || {};
    const dates = result.recompute_dates || [];
    if (dates.length) markRecompute(dates);
    const applied = result.applied_date
      ? `并应用到最新交易日 ${formatDate(result.applied_date)}`
      : '（暂无交易日数据，尚未生成日期副本）';
    message.success(
      `已把官方题材配置写入根配置${applied}：题材 ${counts.themes ?? 0}、手工 ${counts.manual ?? 0}、排除 ${counts.exclude ?? 0}。`,
      8,
    );
    await loadConfig(result.applied_date || data?.date);
  };

  const loadPullStatus = async () => {
    setPullLoading(true);
    setPullError('');
    try {
      const status = await requestJson<PullTokenStatus>(
        apiBase,
        '/api/theme-config/pull-token',
      );
      setPullStatus(status);
    } catch (err) {
      setPullStatus(null);
      setPullError(
        `读取拉取令牌状态失败：${err instanceof Error ? err.message : String(err)}`,
      );
    } finally {
      setPullLoading(false);
    }
  };

  const openPullModal = () => {
    if (!canEdit || busy) return;
    setPullOpen(true);
    setPullStatus(null);
    setPullPhone('');
    setPullConsent(false);
    setPullReissue(false);
    setPullError('');
    void loadPullStatus();
  };

  const syncFromModal = async () => {
    if (syncing || !canEdit) return;
    setSyncing('sync');
    setPullError('');
    try {
      await runSync();
      setPullOpen(false);
    } catch (err) {
      setPullError(
        `同步官方题材配置失败：${err instanceof Error ? err.message : String(err)}`,
      );
    } finally {
      setSyncing(null);
    }
  };

  const applyTokenAndSync = async () => {
    if (syncing || !canEdit) return;
    const phone = pullPhone.trim();
    if (!/^1[3-9]\d{9}$/.test(phone)) {
      setPullError('请输入 11 位有效手机号');
      return;
    }
    if (!pullConsent) {
      setPullError('请先勾选同意将手机号发送至官方');
      return;
    }
    setSyncing('sync');
    setPullError('');
    try {
      const status = await requestJson<PullTokenStatus>(
        apiBase,
        '/api/theme-config/pull-token',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ phone }),
        },
      );
      setPullStatus(status);
      setPullPhone('');
      await runSync();
      setPullOpen(false);
    } catch (err) {
      setPullError(
        `申请或同步失败：${err instanceof Error ? err.message : String(err)}`,
      );
    } finally {
      setSyncing(null);
    }
  };

  const applyRoot = async () => {
    if (busy || syncing || !canEdit) return;
    setSyncing('apply');
    setError('');
    try {
      const result = await requestJson<WriteResult>(
        apiBase,
        '/api/theme-config/apply-root',
        { method: 'POST' },
      );
      const dates = result.recompute_dates || [];
      if (dates.length) markRecompute(dates);
      message.success(
        `已将根配置应用到最新交易日。${writeSummary(result)}${pendingSuffix(dates)}`,
        8,
      );
      await loadConfig(data?.date);
    } catch (err) {
      setError(`应用根配置失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSyncing(null);
    }
  };

  const clearOfficial = async () => {
    if (syncing || !canEdit) return;
    setSyncing('clear');
    setError('');
    try {
      const result = await requestJson<ClearOfficialResult>(
        apiBase,
        '/api/theme-config/clear-official',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ clear_token: clearToken }),
        },
      );
      setClearOpen(false);
      const dates = result.recompute_dates || [];
      if (dates.length) markRecompute(dates);
      message.success(
        `已清除官方配置：根配置已清空` +
          (result.deleted_version
            ? `，并删除最新交易日 ${formatDate(result.deleted_version)} 的配置副本`
            : '') +
          (result.token_cleared ? '，本机拉取令牌已删除' : '') +
          `。排名实时生效（无更早快照时个股归入「其它」），洞察页已按当前生效配置入队重算（若未自动刷新，可手动点「重新计算」）。`,
        8,
      );
      await loadConfig();
    } catch (err) {
      setError(`清除官方配置失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSyncing(null);
    }
  };

  const deleteTheme = async (name: string) => {
    if (busy || loading || !data || !requireEditable()) return;
    setBusy(true);
    setError('');
    try {
      const result = await requestJson<WriteResult>(apiBase, '/api/themes', {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ theme: name, date: data.date }),
      });
      const dates = result.recompute_dates || [];
      if (dates.length) markRecompute(dates);
      const suffix = pendingSuffix(dates);
      message.success(`已删除题材「${result.theme || name}」。${writeSummary(result)}${suffix}`, 6);
      await loadConfig(data.date);
    } catch (err) {
      setError(`删除题材失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const addTheme = async () => {
    if (busy || loading || !data || !requireEditable()) return;
    const name = newName.trim();
    if (!name) {
      setError('请填写题材名。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const result = await requestJson<WriteResult>(apiBase, '/api/themes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          theme: name,
          aliases: parseAliases(newAliases),
          enabled: true,
          parent: newParent || null,
          date: data.date,
          discover_aliases: autoDiscover,
        }),
      });
      let text = result.parent
        ? `已新增子板块「${result.theme || name}」（父题材「${result.parent}」）。`
        : `已新增题材「${result.theme || name}」。`;
      if (result.aliases && result.aliases.length) {
        text += `标签：${result.aliases.join('、')}。`;
      }
      if (result.auto_aliases && result.auto_aliases.length) {
        text += `东财自动补充：${result.auto_aliases.join('、')}。`;
      }
      if (result.warnings && result.warnings.length) {
        text += `${result.warnings.join('；')}。`;
      }
      text += writeSummary(result);
      const dates = result.recompute_dates || [];
      if (dates.length) markRecompute(dates);
      const suffix = pendingSuffix(dates);
      message.success(text + suffix, 8);
      setNewName('');
      setNewAliases('');
      setNewParent('');
      setAddOpen(false);
      await loadConfig(data.date);
    } catch (err) {
      setError(`新增题材失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const themeRows = useMemo<ThemeRow[]>(() => {
    if (!data) return [];
    const names = Object.keys(data.aliases || {});
    const parents = parentMapOf(data);
    return orderThemes(names, parents).map((name) => ({
      key: name,
      name,
      aliases: data.aliases[name] || [],
      enabled: data.enabled[name] !== false,
      parent: parents[name] || '',
    }));
  }, [data]);

  const addParentOptions = useMemo(
    () => [
      { value: '', label: '顶级题材' },
      ...topLevelThemes(data).map((name) => ({ value: name, label: name })),
    ],
    [data],
  );

  const actionDisabled = busy || loading || readonly || !canEdit;

  const themeColumns: ColumnsType<ThemeRow> = [
    {
      title: '题材',
      key: 'name',
      width: 190,
      render: (_, row) => (
        <div className={row.parent ? 'theme-name-cell is-child' : 'theme-name-cell'}>
          <span className="theme-name-text">{row.name}</span>
          {row.parent && (
            <Tooltip
              title={`子板块，隶属于「${row.parent}」；别名自动并入父题材匹配`}
            >
              <Tag className="chip-child">子</Tag>
            </Tooltip>
          )}
        </div>
      ),
    },
    {
      title: '别名',
      key: 'aliases',
      render: (_, row) => {
        const tags = row.aliases.filter(
          (alias) => alias.trim().toLowerCase() !== row.name.trim().toLowerCase(),
        );
        return (
          <span className="tag-line">
            <Tag className="theme-name-chip">{row.name}</Tag>
            {tags.map((alias) => (
              <Tag key={alias} className="alias-chip">
                {alias}
              </Tag>
            ))}
            {!tags.length && <span className="tag-empty">仅题材名匹配</span>}
          </span>
        );
      },
    },
    {
      title: '操作',
      key: 'actions',
      width: 300,
      render: (_, row) => (
        <Space size={4} wrap>
          <Button size="small" disabled={actionDisabled} onClick={() => setParentTheme(row.name)}>
            父题材
          </Button>
          <Button size="small" disabled={actionDisabled} onClick={() => setEditingTheme(row.name)}>
            编辑
          </Button>
          <Tooltip
            title={
              row.enabled
                ? '停用后排名与洞察不展示，股票归入其它'
                : '重新启用该题材的统计展示'
            }
          >
            <Switch
              size="small"
              checked={row.enabled}
              checkedChildren="启用"
              unCheckedChildren="停用"
              disabled={actionDisabled}
              onChange={(checked) => void toggleTheme(row.name, checked)}
            />
          </Tooltip>
          <Popconfirm
            title={`删除题材「${row.name}」？`}
            description="会移除题材、别名和开关，并清理引用它的手工映射；父题材会连同子板块一并删除。"
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            disabled={actionDisabled}
            onConfirm={() => void deleteTheme(row.name)}
          >
            <Button size="small" danger disabled={actionDisabled}>
              删除
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const mapColumns: ColumnsType<MapRow> = [
    { title: '股票', dataIndex: 'stock', key: 'stock', width: 150 },
    {
      title: '题材',
      key: 'themes',
      render: (_, row) =>
        row.themes.length ? (
          <span className="tag-line">
            {row.themes.map((theme) => (
              <Tag key={theme} className="map-tag">
                {theme}
              </Tag>
            ))}
          </span>
        ) : (
          <span className="tag-empty">—</span>
        ),
    },
  ];

  const manualRows = useMemo(() => mapRows(data?.manual), [data]);
  const excludeRows = useMemo(() => mapRows(data?.exclude), [data]);

  const versionOptions = useMemo(() => {
    if (!data) return [];
    if (!data.snapshots || !data.snapshots.length) {
      return [{ value: 'root', label: '根配置（未冻结）' }];
    }
    return data.snapshots.map((snap) => ({
      value: snap.date,
      label:
        `${snap.date}（题材 ${snap.themes}｜手工 ${snap.manual}｜排除 ${snap.exclude}` +
        `${snap.disabled ? `｜停用 ${snap.disabled}` : ''}）`,
    }));
  }, [data]);

  const versionValue = useMemo(() => {
    if (!data) return undefined;
    if (data.config_version === 'root') return 'root';
    if ((data.snapshots || []).some((snap) => snap.date === data.config_version)) {
      return data.config_version;
    }
    return data.snapshots?.[0]?.date || 'root';
  }, [data]);

  const rootText = data
    ? `${data.root_counts.themes} / ${data.root_counts.manual} / ${data.root_counts.exclude}` +
      `${data.root_counts.disabled ? `（停用 ${data.root_counts.disabled}）` : ''}`
    : '—';

  return (
    <div className="tab-panel">
      {error && (
        <Alert
          className="tab-alert"
          type="error"
          showIcon
          message={error}
          closable
          onClose={() => setError('')}
        />
      )}

      <div className="limit-meta config-meta">
        <span className="limit-meta-item">
          <span className="limit-meta-label">日期</span>
          <b>{data ? formatDate(data.date) : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">配置版本</span>
          <b>{data ? data.config_version : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">题材 / 停用</span>
          <b>{data ? `${data.counts.themes} / ${data.counts.disabled || 0}` : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">手工映射</span>
          <b>{data ? data.counts.manual : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">排除配置</span>
          <b>{data ? data.counts.exclude : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">根配置</span>
          <b className={data?.root_differs ? 'is-warn' : undefined}>
            {rootText}
            {data ? (data.root_differs ? '（与生效版本不同）' : '（一致）') : ''}
          </b>
        </span>
      </div>

      {data && (
        <Alert
          className="tab-alert"
          type={data.editable === false ? 'warning' : 'info'}
          showIcon
          message={
            data.editable === false
              ? `历史配置只读：当前查看 ${data.date === data.config_version ? data.date : `${data.date} → ${data.config_version}`}；仅可修改最新交易日 ${formatDate(data.editable_date)} 的配置。`
              : `当前为最新交易日 ${formatDate(data.editable_date)} 的配置，可编辑；写入会同步根配置。停用只影响排名/洞察等统计页面，本页仍可查看并重新启用。`
          }
        />
      )}

      <Card
        className="section-card"
        size="small"
        title={
          <span className="section-title">
            配置版本
            <small>共 {data ? (data.snapshots || []).length : 0} 个快照</small>
          </span>
        }
        extra={
          <Space wrap>
            <span className="admin-hint">查看版本</span>
            <Select
              style={{ minWidth: 360 }}
              value={versionValue}
              options={versionOptions}
              loading={loading}
              disabled={loading || !data || !versionOptions.length}
              onChange={(value) => {
                if (value && value !== 'root') void loadConfig(value);
              }}
            />
            <Button
              icon={<ReloadOutlined />}
              loading={loading}
              onClick={() =>
                void loadConfig(
                  data && data.config_version !== 'root' ? data.config_version : undefined,
                )
              }
            >
              刷新配置
            </Button>
            {showOfficialSync && (
              <>
                <Button
                  loading={syncing === 'sync'}
                  disabled={!canEdit || busy || Boolean(syncing)}
                  onClick={openPullModal}
                >
                  同步官方题材配置
                </Button>
                <Popconfirm
                  title="应用到最新交易日？"
                  description="将用根配置完整覆盖最新交易日版本，历史版本保持不变；排名即时生效，洞察页需重新计算。"
                  okText="应用"
                  cancelText="取消"
                  onConfirm={() => void applyRoot()}
                >
                  <Button
                    type={data?.root_differs ? 'primary' : 'default'}
                    loading={syncing === 'apply'}
                    disabled={!canEdit || busy || Boolean(syncing) || !data?.editable}
                  >
                    应用到最新交易日
                  </Button>
                </Popconfirm>
                <Button
                  danger
                  loading={syncing === 'clear'}
                  disabled={!canEdit || busy || Boolean(syncing)}
                  onClick={() => {
                    if (!canEdit || busy) return;
                    setClearOpen(true);
                    setClearToken(false);
                  }}
                >
                  清除官方配置
                </Button>
              </>
            )}
          </Space>
        }
      />

      <Card
        className="section-card"
        size="small"
        title={
          <span className="section-title">
            题材与别名
            <small>共 {themeRows.length} 个题材</small>
          </span>
        }
        extra={
          <Space>
            <Button
              type="primary"
              ghost
              icon={<PlusOutlined />}
              disabled={actionDisabled}
              onClick={() => {
                setAddOpen((previous) => !previous);
                setError('');
              }}
            >
              新增题材
            </Button>
          </Space>
        }
      >
        <div className="section-note">
          {readonly
            ? `历史配置只读：仅可修改最新交易日 ${data ? formatDate(data.editable_date) : '—'} 的配置。`
            : `写入最新交易日 ${data ? formatDate(data.editable_date) : '—'} 的配置版本，并同步根配置。`}
        </div>

        {addOpen && !readonly && (
          <div className="add-theme-box">
            <Row gutter={[12, 10]} align="bottom">
              <Col xs={24} md={6}>
                <label className="field">
                  <span className="field-label">题材名</span>
                  <Input
                    value={newName}
                    placeholder="新增题材名称"
                    onChange={(event) => setNewName(event.target.value)}
                    onPressEnter={() => void addTheme()}
                  />
                </label>
              </Col>
              <Col xs={24} md={5}>
                <label className="field">
                  <span className="field-label">父题材</span>
                  <Select
                    style={{ width: '100%' }}
                    value={newParent}
                    options={addParentOptions}
                    onChange={setNewParent}
                  />
                </label>
              </Col>
              <Col xs={24} md={7}>
                <label className="field">
                  <span className="field-label">别名</span>
                  <Input
                    value={newAliases}
                    placeholder="逗号分隔，可留空"
                    onChange={(event) => setNewAliases(event.target.value)}
                    onPressEnter={() => void addTheme()}
                  />
                </label>
              </Col>
              <Col xs={24} md={6}>
                <Checkbox
                  checked={autoDiscover}
                  onChange={(event) => setAutoDiscover(event.target.checked)}
                >
                  自动从东财补充相关标签
                </Checkbox>
              </Col>
            </Row>
            <Space className="add-theme-actions">
              <Button type="primary" loading={busy} onClick={() => void addTheme()}>
                创建题材
              </Button>
              <Button disabled={busy} onClick={() => setAddOpen(false)}>
                取消
              </Button>
            </Space>
          </div>
        )}

        <Table<ThemeRow>
          rowKey="key"
          size="middle"
          loading={loading}
          pagination={false}
          dataSource={themeRows}
          columns={themeColumns}
          scroll={{ x: 900 }}
          locale={{ emptyText: '当前版本没有配置题材。' }}
        />
      </Card>

      <Row gutter={[16, 16]} className="map-row">
        <Col xs={24} xl={12}>
          <Card
            className="section-card"
            size="small"
            title={
              <span className="section-title">
                手工映射
                <small>共 {data ? data.counts.manual : 0} 只</small>
              </span>
            }
          >
            <Table<MapRow>
              rowKey="stock"
              size="small"
              pagination={false}
              dataSource={manualRows}
              columns={mapColumns}
              locale={{ emptyText: '暂无手工映射' }}
            />
          </Card>
        </Col>
        <Col xs={24} xl={12}>
          <Card
            className="section-card"
            size="small"
            title={
              <span className="section-title">
                排除配置
                <small>共 {data ? data.counts.exclude : 0} 只</small>
              </span>
            }
          >
            <Table<MapRow>
              rowKey="stock"
              size="small"
              pagination={false}
              dataSource={excludeRows}
              columns={mapColumns}
              locale={{ emptyText: '暂无排除配置' }}
            />
          </Card>
        </Col>
      </Row>

      <Modal
        title="同步官方题材配置"
        open={pullOpen}
        onCancel={() => {
          if (!syncing) setPullOpen(false);
        }}
        footer={null}
        width={480}
      >
        {pullLoading ? (
          <div style={{ padding: '24px 0', textAlign: 'center' }}>
            <Spin />
          </div>
        ) : pullStatus ? (
          <div>
            {pullError && (
              <Alert
                type="error"
                showIcon
                message={pullError}
                style={{ marginBottom: 12 }}
              />
            )}
            {pullStatus.source === 'env' ? (
              <Alert
                type="info"
                showIcon
                message="已通过服务器环境变量配置拉取令牌，直接同步即可。"
                style={{ marginBottom: 12 }}
              />
            ) : pullStatus.source === 'stored' && !pullReissue ? (
              <Alert
                type="success"
                showIcon
                message={`已申请拉取令牌${pullStatus.phone_masked ? `（${pullStatus.phone_masked}）` : ''}`}
                description={
                  pullStatus.created_at ? `申请时间：${pullStatus.created_at}` : undefined
                }
                style={{ marginBottom: 12 }}
              />
            ) : (
              <>
                <div style={{ color: 'rgba(0, 0, 0, 0.65)', marginBottom: 12 }}>
                  填写手机号向官方申请配置同步授权。每个手机号对应一个令牌，仅用于配置同步。
                </div>
                <Input
                  value={pullPhone}
                  onChange={(event) => setPullPhone(event.target.value.trim())}
                  placeholder="请输入 11 位手机号"
                  maxLength={11}
                  inputMode="numeric"
                  autoComplete="tel"
                  disabled={Boolean(syncing)}
                />
                <Checkbox
                  checked={pullConsent}
                  onChange={(event) => setPullConsent(event.target.checked)}
                  disabled={Boolean(syncing)}
                  style={{ marginTop: 12 }}
                >
                  同意将手机号发送至官方，仅用于配置同步授权
                </Checkbox>
              </>
            )}
            <div
              style={{
                marginTop: 16,
                display: 'flex',
                justifyContent: 'flex-end',
                gap: 8,
              }}
            >
              {pullStatus.source === 'stored' && !pullReissue && (
                <Button
                  disabled={Boolean(syncing)}
                  onClick={() => {
                    setPullReissue(true);
                    setPullError('');
                  }}
                >
                  重新申请
                </Button>
              )}
              <Button disabled={Boolean(syncing)} onClick={() => setPullOpen(false)}>
                取消
              </Button>
              <Button
                type="primary"
                loading={syncing === 'sync'}
                disabled={!canEdit || busy || Boolean(syncing)}
                onClick={() => {
                  if (needsPullToken) void applyTokenAndSync();
                  else void syncFromModal();
                }}
              >
                {needsPullToken ? '申请并同步' : '同步'}
              </Button>
            </div>
          </div>
        ) : (
          <div>
            <Alert
              type="error"
              showIcon
              message={pullError || '读取拉取令牌状态失败'}
              style={{ marginBottom: 12 }}
            />
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button onClick={() => setPullOpen(false)}>取消</Button>
              <Button type="primary" onClick={() => void loadPullStatus()}>
                重试
              </Button>
            </div>
          </div>
        )}
      </Modal>

      <Modal
        title="清除官方配置"
        open={clearOpen}
        onCancel={() => {
          if (!syncing) setClearOpen(false);
        }}
        footer={[
          <Button key="cancel" disabled={Boolean(syncing)} onClick={() => setClearOpen(false)}>
            取消
          </Button>,
          <Button
            key="clear"
            danger
            type="primary"
            loading={syncing === 'clear'}
            disabled={Boolean(syncing)}
            onClick={() => void clearOfficial()}
          >
            清除
          </Button>,
        ]}
        width={480}
      >
        <Alert
          type="warning"
          showIcon
          message="该操作不可自动撤销"
          description="将删除根配置（题材 / 别名 / 手工映射 / 排除 / 停用）以及同步时生成的最新交易日配置副本；更早的历史版本保持不变，该日期会回退到上一个本地快照（没有则为空）。需重新同步官方配置恢复。"
          style={{ marginBottom: 12 }}
        />
        <Checkbox checked={clearToken} onChange={(event) => setClearToken(event.target.checked)}>
          同时删除本机拉取令牌（之后需重新按手机号申请）
        </Checkbox>
      </Modal>

      <ThemeAliasModal
        open={Boolean(editingTheme)}
        theme={editingTheme}
        data={data}
        apiBase={apiBase}
        markRecompute={markRecompute}
        onClose={() => setEditingTheme(null)}
        onSaved={(date) => void loadConfig(date)}
      />
      <ThemeParentModal
        open={Boolean(parentTheme)}
        theme={parentTheme}
        data={data}
        apiBase={apiBase}
        markRecompute={markRecompute}
        onClose={() => setParentTheme(null)}
        onSaved={(date) => void loadConfig(date)}
      />
    </div>
  );
}
