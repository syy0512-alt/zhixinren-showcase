import { useState } from 'react'
import { Card, Tabs, Form, Input, Button, Typography, message, Space, Radio, Select } from 'antd'
import { UserOutlined, LockOutlined, HeartOutlined, MailOutlined, IdcardOutlined } from '@ant-design/icons'
import { useNavigate, useLocation } from 'react-router-dom'
import { useDispatch } from 'react-redux'
import type { AppDispatch } from '@/store'
import { login, register } from '@/store/userSlice'
import { forgotPassword } from '@/api/auth'

const { Title, Text } = Typography

const ORG_TYPE_OPTIONS = [
  { value: 'ENTERPRISE', label: '企业' },
  { value: 'SCHOOL', label: '学校' },
  { value: 'SOCIAL_WORK', label: '社工' },
  { value: 'CHARITY', label: '公益' },
]

// item1: 注册角色选择（仅允许普通用户/心理咨询师自助注册；超管由系统初始化）
const ROLE_OPTIONS = [
  { value: 'USER', label: '普通用户' },
  { value: 'COUNSELOR', label: '心理咨询师' },
]

export default function Login() {
  const navigate = useNavigate()
  const location = useLocation() as any
  const dispatch = useDispatch<AppDispatch>()
  const [loading, setLoading] = useState(false)
  const [orgMode, setOrgMode] = useState<'direct' | 'org'>('direct')
  // item1: 找回密码表单
  const [forgotLoading, setForgotLoading] = useState(false)

  const onLogin = async (values: { username: string; password: string }) => {
    setLoading(true)
    try {
      await dispatch(login(values)).unwrap()
      message.success('欢迎回来！')
      navigate(location.state?.from || '/', { replace: true })
    } catch (e: any) {
      // 错误已在 request 拦截器中提示
    } finally {
      setLoading(false)
    }
  }

  const onRegister = async (values: any) => {
    setLoading(true)
    try {
      const base =
        orgMode === 'org'
          ? values
          : {
              username: values.username,
              password: values.password,
              nickname: values.nickname,
              email: values.email,
              // item1: 自助注册携带角色（仅 USER / COUNSELOR；超管由系统初始化）
              role: values.role || 'USER',
            }
      await dispatch(register(base)).unwrap()
      message.success('注册成功，已赠送 2500 Token，请登录')
    } catch (e: any) {
      // 错误已在 request 拦截器中提示
    } finally {
      setLoading(false)
    }
  }

  // item1: 找回密码提交
  const onForgot = async (values: { username: string; email: string; new_password: string }) => {
    setForgotLoading(true)
    try {
      await forgotPassword(values)
      message.success('密码已重置，请使用新密码登录')
    } catch (e: any) {
      // 错误已在 request 拦截器中提示
    } finally {
      setForgotLoading(false)
    }
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'linear-gradient(135deg, #ede9ff 0%, #f8f2ff 45%, #fff4ec 100%)',
        padding: 24,
      }}
    >
      <Card
        style={{ width: 460, borderRadius: 20, boxShadow: '0 12px 48px rgba(124,92,255,0.16)' }}
        styles={{ body: { padding: '36px 36px 24px' } }}
      >
        <div style={{ textAlign: 'center', marginBottom: 24 }}>
          <HeartOutlined style={{ fontSize: 42, color: '#7c5cff', marginBottom: 12 }} />
          <Title level={3} style={{ marginBottom: 4 }}>
            智心人 PsyCareAI
          </Title>
          <Text type="secondary">全民心理健康服务平台 · 温暖每一颗心</Text>
        </div>

        <Tabs
          centered
          items={[
            {
              key: 'login',
              label: '登录',
              children: (
                <Form name="login" onFinish={onLogin} size="large" autoComplete="off">
                  <Form.Item name="username" rules={[{ required: true, message: '请输入用户名' }]}>
                    <Input prefix={<UserOutlined />} placeholder="用户名" />
                  </Form.Item>
                  <Form.Item name="password" rules={[{ required: true, message: '请输入密码' }]}>
                    <Input.Password prefix={<LockOutlined />} placeholder="密码" />
                  </Form.Item>
                  <Button type="primary" htmlType="submit" block loading={loading} style={{ height: 44 }}>
                    登 录
                  </Button>
                </Form>
              ),
            },
            {
              key: 'register',
              label: '注册',
              children: (
                <Form
                  name="register"
                  onFinish={onRegister}
                  size="large"
                  autoComplete="off"
                  initialValues={{ role: 'USER' }}
                >
                  <Form.Item>
                    <Radio.Group
                      value={orgMode}
                      onChange={(e) => setOrgMode(e.target.value)}
                      optionType="button"
                      buttonStyle="solid"
                      style={{ display: 'flex', width: '100%' }}
                    >
                      <Radio.Button value="direct" style={{ flex: 1, textAlign: 'center' }}>
                        直接注册
                      </Radio.Button>
                      <Radio.Button value="org" style={{ flex: 1, textAlign: 'center' }}>
                        通过机构注册
                      </Radio.Button>
                    </Radio.Group>
                  </Form.Item>
                  <Form.Item name="username" rules={[{ required: true, message: '请输入用户名' }]}>
                    <Input prefix={<UserOutlined />} placeholder="用户名" />
                  </Form.Item>
                  <Form.Item
                    name="password"
                    rules={[
                      { required: true, message: '请输入密码' },
                      { min: 6, message: '密码至少 6 位' },
                    ]}
                  >
                    <Input.Password prefix={<LockOutlined />} placeholder="密码（至少 6 位）" />
                  </Form.Item>
                  <Form.Item name="nickname">
                    <Input prefix={<HeartOutlined />} placeholder="昵称（选填）" />
                  </Form.Item>
                  <Form.Item
                    name="email"
                    rules={[{ type: 'email', message: '邮箱格式不正确' }]}
                  >
                    <Input prefix={<MailOutlined />} placeholder="邮箱（选填）" />
                  </Form.Item>

                  {/* item1: 直接注册时让用户选择角色（普通用户 / 心理咨询师） */}
                  {orgMode === 'direct' && (
                    <Form.Item
                      name="role"
                      label="注册身份"
                      rules={[{ required: true, message: '请选择注册身份' }]}
                    >
                      <Select placeholder="请选择注册身份" options={ROLE_OPTIONS} />
                    </Form.Item>
                  )}

                  {/* item1: 机构注册时附机构类型 + 机构名称，默认角色普通用户 */}
                  {orgMode === 'org' && (
                    <>
                      <Form.Item
                        name="org_type"
                        initialValue="ENTERPRISE"
                        rules={[{ required: true, message: '请选择机构类型' }]}
                      >
                        <Select placeholder="机构类型" options={ORG_TYPE_OPTIONS} />
                      </Form.Item>
                      <Form.Item
                        name="org_name"
                        rules={[
                          { required: true, message: '请输入机构名称' },
                          { max: 128, message: '机构名称不能超过 128 字' },
                        ]}
                      >
                        <Input prefix={<IdcardOutlined />} placeholder="机构名称" />
                      </Form.Item>
                    </>
                  )}
                  <Button type="primary" htmlType="submit" block loading={loading} style={{ height: 44 }}>
                    注册并领取 2500 Token
                  </Button>
                </Form>
              ),
            },
            // item1: 找回密码 Tab
            {
              key: 'forgot',
              label: '找回密码',
              children: (
                <Form
                  name="forgot"
                  onFinish={onForgot}
                  size="large"
                  autoComplete="off"
                >
                  <Form.Item name="username" rules={[{ required: true, message: '请输入用户名' }]}>
                    <Input prefix={<UserOutlined />} placeholder="用户名" />
                  </Form.Item>
                  <Form.Item
                    name="email"
                    rules={[
                      { required: true, message: '请输入邮箱' },
                      { type: 'email', message: '邮箱格式不正确' },
                    ]}
                  >
                    <Input prefix={<MailOutlined />} placeholder="注册时填写的邮箱" />
                  </Form.Item>
                  <Form.Item
                    name="new_password"
                    rules={[
                      { required: true, message: '请输入新密码' },
                      { min: 6, message: '密码至少 6 位' },
                    ]}
                  >
                    <Input.Password prefix={<LockOutlined />} placeholder="新密码（至少 6 位）" />
                  </Form.Item>
                  <Button
                    type="primary"
                    htmlType="submit"
                    block
                    loading={forgotLoading}
                    style={{ height: 44 }}
                  >
                    重置密码
                  </Button>
                  <Text type="secondary" style={{ display: 'block', marginTop: 12, fontSize: 12, textAlign: 'center' }}>
                    用户名与邮箱匹配后方可重置，重置成功后请使用新密码登录。
                  </Text>
                </Form>
              ),
            },
          ]}
        />

        <Space direction="vertical" style={{ width: '100%', marginTop: 8 }}>
          <Text type="secondary" style={{ fontSize: 12, textAlign: 'center', display: 'block' }}>
            默认管理员：admin / <ADMIN_PASSWORD>　咨询师：psychologist / <COUNSELOR_PASSWORD>
          </Text>
          <Text type="secondary" style={{ fontSize: 12, textAlign: 'center', display: 'block' }}>
            每周 50 次 AI 咨询永久免费 · 新用户赠送 2500 Token
          </Text>
        </Space>
      </Card>
    </div>
  )
}
