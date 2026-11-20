import { useCallback, useEffect, useState } from 'react';
import {
  App as AntdApp,
  Button,
  Card,
  Form,
  Input,
  Modal,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import { requestJson } from './api';
import type { SessionUser } from './hooks';

interface UserRow {
  id: number;
  username: string;
  is_admin: boolean;
  is_active: boolean;
  role?: string;
  created_at?: string;
  last_login_at?: string | null;
}

interface Props {
  apiBase: string;
  currentUserId?: number;
  onSelfUpdated: (user: SessionUser) => void;
}

type EditorMode = 'create' | 'rename' | 'password';

interface EditorState {
  mode: EditorMode;
  user?: UserRow;
}

export default function UserPage({ apiBase, currentUserId, onSelfUpdated }: Props) {
  const { message, modal } = AntdApp.useApp();
  const [form] = Form.useForm();
  const [users, setUsers] = useState<UserRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [editor, setEditor] = useState<EditorState | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const payload = await requestJson<{ users: UserRow[] }>(apiBase, '/api/users');
      setUsers(payload.users || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [apiBase]);

  useEffect(() => {
    void load();
  }, [load]);

  const openCreate = () => {
    form.resetFields();
    setEditor({ mode: 'create' });
  };

  const openRename = (user: UserRow) => {
    form.setFieldsValue({ username: user.username });
    setEditor({ mode: 'rename', user });
  };

  const openPassword = (user: UserRow) => {
    form.resetFields();
    setEditor({ mode: 'password', user });
  };

  const submitEditor = async () => {
    if (!editor) return;
    let values: { username?: string; password?: string; is_admin?: boolean };
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    setBusy(true);
    try {
      if (editor.mode === 'create') {
        await requestJson(apiBase, '/api/users', {
          method: 'POST',
          body: JSON.stringify({
            username: values.username,
            password: values.password,
            is_admin: Boolean(values.is_admin),
          }),
        });
        message.success('已创建用户');
      } else if (editor.user) {
        const user = editor.user;
        if (editor.mode === 'rename') {
          const result = await requestJson<{ user: UserRow }>(
            apiBase,
            `/api/users/${user.id}/username`,
            { method: 'PUT', body: JSON.stringify({ username: values.username }) },
          );
          if (user.id === currentUserId) onSelfUpdated(result.user as SessionUser);
          message.success('已修改用户名');
        } else {
          await requestJson(apiBase, `/api/users/${user.id}/password`, {
            method: 'PUT',
            body: JSON.stringify({ password: values.password }),
          });
          if (user.id === currentUserId) {
            message.success('密码已更新，请重新登录');
            window.location.href = 'login.html';
            return;
          }
          message.success('已重置密码，该用户需重新登录');
        }
      }
      setEditor(null);
      await load();
    } catch (err) {
      message.error(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const applyUser = async (user: UserRow, isSelf: boolean) => {
    if (isSelf) onSelfUpdated(user as SessionUser);
    await load();
  };

  const toggleAdmin = async (user: UserRow) => {
    setBusy(true);
    try {
      const result = await requestJson<{ user: UserRow }>(
        apiBase,
        `/api/users/${user.id}/admin`,
        { method: 'PUT', body: JSON.stringify({ is_admin: !user.is_admin }) },
      );
      message.success(result.user.is_admin ? '已设为管理员' : '已取消管理员');
      await applyUser(result.user, user.id === currentUserId);
    } catch (err) {
      message.error(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const toggleActive = async (user: UserRow) => {
    setBusy(true);
    try {
      const result = await requestJson<{ user: UserRow }>(
        apiBase,
        `/api/users/${user.id}/state`,
        { method: 'PUT', body: JSON.stringify({ is_active: !user.is_active }) },
      );
      message.success(result.user.is_active ? '已启用该用户' : '已停用该用户');
      if (user.id === currentUserId) {
        window.location.href = 'login.html';
        return;
      }
      await load();
    } catch (err) {
      message.error(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const removeUser = (user: UserRow) => {
    modal.confirm({
      title: `删除用户「${user.username}」？`,
      content: '该用户的全部登录会话会立即失效，此操作不可撤销。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await requestJson(apiBase, `/api/users/${user.id}`, { method: 'DELETE' });
          message.success('已删除用户');
          if (user.id === currentUserId) {
            window.location.href = 'login.html';
            return;
          }
          await load();
        } catch (err) {
          message.error(err instanceof Error ? err.message : String(err));
        }
      },
    });
  };

  const columns: ColumnsType<UserRow> = [
    {
      title: '用户名',
      dataIndex: 'username',
      render: (value: string, row) => (
        <Space size={6}>
          <span>{value}</span>
          {row.id === currentUserId && <Tag bordered={false}>本人</Tag>}
        </Space>
      ),
    },
    {
      title: '角色',
      dataIndex: 'is_admin',
      width: 110,
      render: (value: boolean) =>
        value ? <Tag color='gold'>管理员</Tag> : <Tag>普通账号</Tag>,
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      width: 90,
      render: (value: boolean) =>
        value ? <Tag color='green'>启用</Tag> : <Tag color='red'>停用</Tag>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      width: 170,
      render: (value: string | null | undefined) => value || '—',
    },
    {
      title: '最近登录',
      dataIndex: 'last_login_at',
      width: 170,
      render: (value: string | null | undefined) => value || '—',
    },
    {
      title: '操作',
      key: 'actions',
      width: 360,
      render: (_value, row) => (
        <Space size={4} wrap>
          <Button size='small' type='link' onClick={() => openRename(row)}>
            重命名
          </Button>
          <Button size='small' type='link' onClick={() => openPassword(row)}>
            重置密码
          </Button>
          <Button
            size='small'
            type='link'
            disabled={busy}
            onClick={() => void toggleAdmin(row)}
          >
            {row.is_admin ? '取消管理员' : '设为管理员'}
          </Button>
          <Button
            size='small'
            type='link'
            disabled={busy}
            onClick={() => void toggleActive(row)}
          >
            {row.is_active ? '停用' : '启用'}
          </Button>
          <Button size='small' type='link' danger onClick={() => removeUser(row)}>
            删除
          </Button>
        </Space>
      ),
    },
  ];

  const title =
    editor?.mode === 'create'
      ? '新建用户'
      : editor?.mode === 'rename'
        ? `重命名「${editor?.user?.username || ''}」`
        : `重置「${editor?.user?.username || ''}」的密码`;

  return (
    <section className='users-page'>
      <header className='admin-hero'>
        <div className='admin-hero-head'>
          <div className='admin-brand'>
            <span className='admin-brand-mark'>用</span>
            <div>
              <span className='admin-hero-title'>用户管理</span>
              <span className='admin-hero-sub'>
                账号、角色与登录状态 · 仅管理员可见
              </span>
            </div>
          </div>
          <div className='admin-hero-actions'>
            <Button
              icon={<ReloadOutlined />}
              onClick={() => void load()}
              disabled={loading}
            >
              刷新
            </Button>
            <Button type='primary' icon={<PlusOutlined />} onClick={openCreate}>
              新建用户
            </Button>
          </div>
        </div>
      </header>

      {error && (
        <Typography.Paragraph type='danger'>{error}</Typography.Paragraph>
      )}

      <Card size='small' className='admin-toolbar'>
        <Table
          rowKey='id'
          size='middle'
          loading={loading}
          columns={columns}
          dataSource={users}
          pagination={false}
          scroll={{ x: 980 }}
        />
      </Card>

      <Modal
        open={Boolean(editor)}
        title={title}
        okText={editor?.mode === 'create' ? '创建' : '保存'}
        cancelText='取消'
        confirmLoading={busy}
        onOk={() => void submitEditor()}
        onCancel={() => setEditor(null)}
        destroyOnClose
      >
        <Form form={form} layout='vertical' preserve={false}>
          {editor?.mode !== 'password' && (
            <Form.Item
              label='用户名'
              name='username'
              rules={[
                { required: true, message: '请输入用户名' },
                { min: 2, max: 64, message: '用户名长度需为 2–64 个字符' },
              ]}
            >
              <Input autoComplete='off' maxLength={64} />
            </Form.Item>
          )}
          {editor?.mode !== 'rename' && (
            <Form.Item
              label='密码'
              name='password'
              rules={[
                { required: true, message: '请输入密码' },
                { min: 8, max: 128, message: '密码长度需为 8–128 个字符' },
              ]}
            >
              <Input.Password autoComplete='new-password' maxLength={128} />
            </Form.Item>
          )}
          {editor?.mode === 'create' && (
            <Form.Item
              label='管理员'
              name='is_admin'
              valuePropName='checked'
              initialValue={false}
            >
              <Switch />
            </Form.Item>
          )}
        </Form>
      </Modal>
    </section>
  );
}
