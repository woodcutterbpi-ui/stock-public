import { useState } from 'react';
import {
  Alert,
  App as AntdApp,
  Button,
  Checkbox,
  Input,
  Modal,
  Segmented,
  Spin,
} from 'antd';
import { formatDate, requestJson } from './api';

interface Props {
  apiBase: string;
  markRecompute: (dates: string[]) => void;
  onChanged: () => void;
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
  counts?: {
    themes?: number;
    manual?: number;
    exclude?: number;
    disabled?: number;
    excluded_concepts?: number | null;
  };
  applied_date?: string | null;
  recompute_dates?: string[];
}

interface ClearOfficialResult {
  ok: boolean;
  root_cleared: boolean;
  deleted_version: string | null;
  token_cleared: boolean;
  excluded_reset?: boolean;
  recompute_dates: string[];
}

export default function OfficialSyncControls({ apiBase, markRecompute, onChanged }: Props) {
  const { message } = AntdApp.useApp();
  const [syncing, setSyncing] = useState<'sync' | 'token' | 'clear' | null>(null);
  const [pullOpen, setPullOpen] = useState(false);
  const [pullStatus, setPullStatus] = useState<PullTokenStatus | null>(null);
  const [pullLoading, setPullLoading] = useState(false);
  const [pullPhone, setPullPhone] = useState('');
  const [pullTokenInput, setPullTokenInput] = useState('');
  const [pullMode, setPullMode] = useState<'token' | 'phone'>('token');
  const [qrError, setQrError] = useState(false);
  const [pullConsent, setPullConsent] = useState(false);
  const [pullReissue, setPullReissue] = useState(false);
  const [pullError, setPullError] = useState('');
  const [clearOpen, setClearOpen] = useState(false);
  const [clearToken, setClearToken] = useState(false);

  const needsPullToken =
    pullStatus?.source === 'none' ||
    (pullStatus?.source === 'stored' && pullReissue);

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
      `已把官方题材配置写入根配置${applied}：题材 ${counts.themes ?? 0}、手工 ${counts.manual ?? 0}、排除 ${counts.exclude ?? 0}` +
        (counts.excluded_concepts != null ? `、别名排除 ${counts.excluded_concepts}` : '') +
        '。',
      8,
    );
    onChanged();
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
    if (syncing) return;
    setPullOpen(true);
    setPullStatus(null);
    setPullPhone('');
    setPullTokenInput('');
    setPullMode('token');
    setQrError(false);
    setPullConsent(false);
    setPullReissue(false);
    setPullError('');
    void loadPullStatus();
  };

  const syncFromModal = async () => {
    if (syncing) return;
    setSyncing('sync');
    setPullError('');
    try {
      await runSync();
      setPullOpen(false);
    } catch (err) {
      setPullError(
        `同步官方配置失败：${err instanceof Error ? err.message : String(err)}`,
      );
    } finally {
      setSyncing(null);
    }
  };

  const applyTokenAndSync = async () => {
    if (syncing) return;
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

  const saveTokenAndSync = async () => {
    if (syncing) return;
    const token = pullTokenInput.trim();
    if (token.length < 16) {
      setPullError('请输入从官方微信小程序获取的 TOKEN');
      return;
    }
    setSyncing('token');
    setPullError('');
    try {
      const status = await requestJson<PullTokenStatus>(
        apiBase,
        '/api/theme-config/pull-token',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ token }),
        },
      );
      setPullStatus(status);
      setPullTokenInput('');
      await runSync();
      setPullOpen(false);
    } catch (err) {
      setPullError(
        `使用 TOKEN 失败：${err instanceof Error ? err.message : String(err)}`,
      );
    } finally {
      setSyncing(null);
    }
  };

  const clearOfficial = async () => {
    if (syncing) return;
    setSyncing('clear');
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
          (result.excluded_reset ? '，别名排除已恢复默认' : '') +
          `。排名实时生效（无更早快照时个股归入「其它」），洞察页已按当前生效配置入队重算（若未自动刷新，可手动点「重新计算」）。`,
        8,
      );
      onChanged();
    } catch (err) {
      setClearOpen(false);
      message.error(`清除官方配置失败：${err instanceof Error ? err.message : String(err)}`, 8);
    } finally {
      setSyncing(null);
    }
  };

  return (
    <>
      <Button loading={syncing === 'sync'} disabled={Boolean(syncing)} onClick={openPullModal}>
        同步官方配置
      </Button>
      <Button
        danger
        loading={syncing === 'clear'}
        disabled={Boolean(syncing)}
        onClick={() => {
          setClearOpen(true);
          setClearToken(false);
        }}
      >
        清除官方配置
      </Button>

      <Modal
        title="同步官方配置"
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
                message={`已保存拉取令牌${pullStatus.phone_masked ? `（${pullStatus.phone_masked}）` : ''}`}
                description={
                  pullStatus.created_at ? `申请时间：${pullStatus.created_at}` : undefined
                }
                style={{ marginBottom: 12 }}
              />
            ) : (
              <>
                <Segmented
                  block
                  value={pullMode}
                  disabled={Boolean(syncing)}
                  onChange={(value) => {
                    setPullMode(value as 'token' | 'phone');
                    setPullError('');
                  }}
                  options={[
                    { label: '粘贴 TOKEN', value: 'token' },
                    { label: '手机号申请', value: 'phone' },
                  ]}
                  style={{ marginBottom: 16 }}
                />
                {pullMode === 'token' ? (
                  <>
                    <div style={{ color: 'rgba(0, 0, 0, 0.65)', marginBottom: 12 }}>
                      用微信扫描官方小程序码进入小程序，点击「我的TOKEN」复制令牌后粘贴到这里。
                    </div>
                    {qrError ? (
                      <div
                        style={{
                          marginBottom: 12,
                          padding: '16px 0',
                          textAlign: 'center',
                          color: 'rgba(0, 0, 0, 0.45)',
                          border: '1px dashed #d9d9d9',
                          borderRadius: 8,
                        }}
                      >
                        小程序码未配置
                      </div>
                    ) : (
                      <div style={{ textAlign: 'center', marginBottom: 12 }}>
                        <img
                          src="./miniapp-qr.jpg"
                          alt="官方微信小程序码"
                          width={180}
                          height={180}
                          onError={() => setQrError(true)}
                          style={{ borderRadius: 8, border: '1px solid #f0f0f0' }}
                        />
                      </div>
                    )}
                    <Input.Password
                      value={pullTokenInput}
                      onChange={(event) => setPullTokenInput(event.target.value.trim())}
                      placeholder="粘贴 TOKEN"
                      disabled={Boolean(syncing)}
                    />
                  </>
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
                  更换令牌
                </Button>
              )}
              <Button disabled={Boolean(syncing)} onClick={() => setPullOpen(false)}>
                取消
              </Button>
              <Button
                type="primary"
                loading={syncing === 'sync' || syncing === 'token'}
                disabled={Boolean(syncing)}
                onClick={() => {
                  if (!needsPullToken) void syncFromModal();
                  else if (pullMode === 'token') void saveTokenAndSync();
                  else void applyTokenAndSync();
                }}
              >
                {needsPullToken
                  ? pullMode === 'token'
                    ? '使用 TOKEN 并同步'
                    : '手机号申请并同步'
                  : '同步'}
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
          description="将删除根配置（题材 / 别名 / 手工映射 / 排除 / 停用）、别名排除关键词（恢复默认 次新股 / ST股）以及同步时生成的最新交易日配置副本；更早的历史版本保持不变，该日期会回退到上一个本地快照（没有则为空）。需重新同步官方配置恢复。"
          style={{ marginBottom: 12 }}
        />
        <Checkbox checked={clearToken} onChange={(event) => setClearToken(event.target.checked)}>
          同时删除本机拉取令牌（之后需重新填写 TOKEN 或按手机号申请）
        </Checkbox>
      </Modal>
    </>
  );
}
