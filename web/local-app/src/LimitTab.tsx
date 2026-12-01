import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Button, Input, Select, Space, Table, Tag, Tooltip, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons';
import { formatDate, requestJson } from './api';
import StockEditModal from './StockEditModal';
import type { LimitUpData, LimitUpStock } from './types';

const ASSIGNED_NONE = '__none__';

interface Props {
  apiBase: string;
  canEdit: boolean;
  markRecompute: (dates: string[]) => void;
}

function ChangeText({ value }: { value: number }) {
  const change = Number(value) || 0;
  const tone = change > 0 ? 'up' : change < 0 ? 'down' : 'flat';
  return (
    <span className={`change-text change-text--${tone}`}>
      {change > 0 ? '+' : ''}
      {change.toFixed(2)}%
    </span>
  );
}

function TagList({
  values,
  tone,
  weak,
  ths,
}: {
  values: string[];
  tone: 'assigned' | 'manual' | 'exclude';
  weak?: string[];
  ths?: string[];
}) {
  if (!values || !values.length) return <span className="tag-empty">—</span>;
  const weakSet = new Set(weak || []);
  const thsSet = new Set(ths || []);
  return (
    <span className="tag-line">
      {values.map((value) => (
        <Tag key={value} className={`config-tag config-tag--${tone}`}>
          {value}
          {tone === 'assigned' && weakSet.has(value) && <em className="config-tag-weak">弱</em>}
          {tone === 'assigned' && thsSet.has(value) && (
            <em className="config-tag-ths">同花顺</em>
          )}
        </Tag>
      ))}
    </span>
  );
}

export default function LimitTab({ apiBase, canEdit, markRecompute }: Props) {
  const [data, setData] = useState<LimitUpData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [dateInput, setDateInput] = useState('');
  const [filter, setFilter] = useState('');
  const [assigned, setAssigned] = useState('');
  const [editing, setEditing] = useState<LimitUpStock | null>(null);
  const seqRef = useRef(0);

  const load = useCallback(
    async (date: string) => {
      const seq = ++seqRef.current;
      setLoading(true);
      setError('');
      try {
        const result = await requestJson<LimitUpData>(
          apiBase,
          `/api/limit-up?date=${encodeURIComponent(date || 'latest')}`,
        );
        if (seq !== seqRef.current) return;
        setData(result);
        setDateInput(result.date);
      } catch (err) {
        if (seq !== seqRef.current) return;
        setData(null);
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (seq === seqRef.current) setLoading(false);
      }
    },
    [apiBase],
  );

  useEffect(() => {
    void load('latest');
  }, [load]);

  useEffect(() => {
    if (!data) return;
    if (assigned && assigned !== ASSIGNED_NONE && !data.themes.includes(assigned)) {
      setAssigned('');
    }
  }, [data, assigned]);

  const assignedOptions = useMemo(() => {
    if (!data) return [{ value: '', label: '全部题材' }];
    const counts = new Map<string, number>();
    let noneCount = 0;
    data.stocks.forEach((stock) => {
      const list = stock.assigned || [];
      if (!list.length) {
        noneCount += 1;
        return;
      }
      list.forEach((theme) => counts.set(theme, (counts.get(theme) || 0) + 1));
    });
    const sorted = data.themes
      .slice()
      .sort((a, b) => (counts.get(b) || 0) - (counts.get(a) || 0));
    return [
      { value: '', label: `全部题材（${data.stocks.length}）` },
      ...sorted.map((theme) => ({
        value: theme,
        label: `${theme}（${counts.get(theme) || 0}）`,
      })),
      { value: ASSIGNED_NONE, label: `未归属（${noneCount}）` },
    ];
  }, [data]);

  const rows = useMemo(() => {
    if (!data) return [];
    const keyword = filter.trim().toLowerCase();
    return data.stocks.filter((stock) => {
      if (assigned === ASSIGNED_NONE) {
        if (stock.assigned && stock.assigned.length) return false;
      } else if (assigned && !(stock.assigned || []).includes(assigned)) {
        return false;
      }
      if (!keyword) return true;
      const haystack = [
        stock.code,
        stock.name,
        stock.industry || '',
        ...(stock.concepts || []).map((item) => item.name),
        ...(stock.assigned || []),
        ...(stock.manual || []),
        ...(stock.exclude || []),
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(keyword);
    });
  }, [data, filter, assigned]);

  const columns: ColumnsType<LimitUpStock> = [
    {
      title: '股票',
      key: 'stock',
      width: 210,
      render: (_, stock) => (
        <div className="stock-cell">
          <span className="board-badge">{stock.board}板</span>
          <div className="stock-id-text">
            <span className="stock-name">{stock.name}</span>
            <span className="stock-sub">
              {stock.code} · {stock.industry || '—'}
            </span>
          </div>
        </div>
      ),
    },
    {
      title: '涨幅',
      key: 'change',
      width: 90,
      align: 'right',
      render: (_, stock) => <ChangeText value={stock.change} />,
    },
    {
      title: '概念热度',
      key: 'concepts',
      width: 330,
      render: (_, stock) => {
        const concepts = (stock.concepts || []).slice(0, 6);
        const extra = (stock.concepts || []).length - concepts.length;
        return (
          <span className="tag-line">
            {concepts.map((item) => (
              <Tag key={item.name} className="concept-tag">
                {item.name}
                <em>{item.heat}</em>
              </Tag>
            ))}
            {extra > 0 && <Tag className="concept-more">+{extra}</Tag>}
          </span>
        );
      },
    },
    {
      title: '配置信息',
      key: 'config',
      width: 340,
      render: (_, stock) => (
        <div className="config-lines">
          <div className="config-line">
            <span className="config-label">归属</span>
            <TagList
              values={stock.assigned}
              tone="assigned"
              weak={stock.assigned_weak}
              ths={stock.assigned_ths}
            />
          </div>
          <div className="config-line">
            <span className="config-label">所属</span>
            <TagList values={stock.manual} tone="manual" />
          </div>
          <div className="config-line">
            <span className="config-label">排除</span>
            <TagList values={stock.exclude} tone="exclude" />
          </div>
        </div>
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 90,
      align: 'center',
      render: (_, stock) =>
        !canEdit || (data && !data.editable) ? (
          <Tooltip title={canEdit ? '历史交易日只读' : '需要管理员权限'}>
            <Button size="small" disabled>
              编辑
            </Button>
          </Tooltip>
        ) : (
          <Button size="small" onClick={() => setEditing(stock)}>
            编辑
          </Button>
        ),
    },
  ];

  return (
    <div className="tab-panel">
      <div className="tab-toolbar">
        <Space wrap size={12} align="end">
          <label className="field">
            <span className="field-label">交易日</span>
            <Input
              className="date-input"
              value={dateInput}
              maxLength={8}
              placeholder="自动加载最新交易日"
              autoComplete="off"
              onChange={(event) =>
                setDateInput(event.target.value.replace(/\D/g, '').slice(0, 8))
              }
              onPressEnter={() => void load(dateInput.trim() || 'latest')}
            />
          </label>
          <Button
            icon={<ReloadOutlined />}
            loading={loading}
            onClick={() => void load(dateInput.trim() || 'latest')}
          >
            刷新列表
          </Button>
          <label className="field field--grow">
            <span className="field-label">搜索</span>
            <Input
              allowClear
              prefix={<SearchOutlined />}
              value={filter}
              placeholder="代码 / 名称 / 行业 / 题材"
              onChange={(event) => setFilter(event.target.value)}
            />
          </label>
          <label className="field">
            <span className="field-label">题材归属</span>
            <Select
              style={{ width: 230 }}
              value={assigned}
              options={assignedOptions}
              onChange={setAssigned}
              showSearch
              optionFilterProp="label"
            />
          </label>
          <span className="admin-hint tab-toolbar-hint">
            输入 8 位日期可查看历史交易日；历史配置只读，修改仅作用于最新交易日。
          </span>
        </Space>
      </div>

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

      {data && !data.editable && (
        <Alert
          className="tab-alert"
          type="warning"
          showIcon
          message={`历史交易日只读：仅可修改最新交易日 ${formatDate(data.editable_date)} 的配置。`}
        />
      )}
      {data && data.editable && data.root_differs && (
        <Alert
          className="tab-alert"
          type="info"
          showIcon
          message="工作副本与当前版本存在其它差异；本次保存只改目标股票。"
        />
      )}

      <div className="limit-meta">
        <span className="limit-meta-item">
          <span className="limit-meta-label">交易日</span>
          <b>{data ? formatDate(data.date) : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">版本</span>
          <b>{data ? data.config_version : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">涨停股</span>
          <b>{data ? data.stock_count : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">当前可见</span>
          <b>{data ? rows.length : '—'}</b>
        </span>
        <span className="limit-meta-item">
          <span className="limit-meta-label">状态</span>
          <Typography.Text strong={data?.editable} type={data && !data.editable ? 'warning' : undefined}>
            {loading ? '加载中…' : data ? (data.editable ? '可编辑' : '只读') : '加载失败'}
          </Typography.Text>
        </span>
      </div>

      <Table<LimitUpStock>
        className="limit-table"
        rowKey="code"
        size="middle"
        loading={loading}
        dataSource={rows}
        columns={columns}
        pagination={false}
        scroll={{ x: 1120 }}
        locale={{ emptyText: data ? '没有匹配的股票' : loading ? '加载中…' : '暂无数据' }}
      />

      <StockEditModal
        open={Boolean(editing)}
        stock={editing}
        data={data}
        apiBase={apiBase}
        onClose={() => setEditing(null)}
        onSaved={(date) => void load(date)}
        markRecompute={markRecompute}
      />
    </div>
  );
}
