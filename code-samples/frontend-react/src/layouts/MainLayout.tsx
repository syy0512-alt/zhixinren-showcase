import { useMemo, useState, useEffect } from 'react'
import { Layout, Menu, Dropdown, Avatar, Badge, Space, Typography, Select, Popover, List, Tag, Button } from 'antd'
import {
  DashboardOutlined,
  MessageOutlined,
  ExperimentOutlined,
  BookOutlined,
  NodeIndexOutlined,
  UserOutlined,
  TeamOutlined,
  LineChartOutlined,
  AlertOutlined,
  FileSearchOutlined,
  LogoutOutlined,
  HeartOutlined,
  HomeOutlined,
  BellOutlined,
  SkinOutlined,
  FileAddOutlined,
} from '@ant-design/icons'
import { Outlet, useNavigate, useLocation } from 'react-router-dom'
import { useDispatch, useSelector } from 'react-redux'
import type { RootState, AppDispatch } from '@/store'
import { logout } from '@/store/userSlice'

const { Sider, Header, Content } = Layout
const { Text } = Typography

// 主题配置 —— 完整颜色变量，切换时全局生效
const THEMES = {
  'white-cyan': {
    label: '白-浅蓝渐变',
    bg: 'linear-gradient(180deg, #ffffff 0%, #e0f2fe 100%)',
    primaryColor: '#3b82f6',
    primaryGradient: 'linear-gradient(135deg, #3b82f6 0%, #60a5fa 100%)',
    cardBg: 'rgba(255, 255, 255, 0.95)',
    cardShadow: '0 2px 12px rgba(59,130,246,0.06)',
    cardBorder: '#e2e8f0',
    headerBg: 'rgba(255,255,255,0.92)',
    borderColor: '#e2e8f0',
    bgLight: '#f8fafc',
    bgCode: '#f1f5f9',
    typingDotBg: '#93c5fd',
    scrollbarThumb: '#cbd5e1',
    scrollbarThumbHover: '#94a3b8',
    headerBorder: '#e2e8f0',
    headerText: '#334155',
    siderGradient: 'linear-gradient(180deg, #ffffff 0%, #e0f2fe 100%)',
    siderLogo: '#3b82f6',
    siderText: '#475569',
    siderTextSelected: '#ffffff',
    siderSelectedBg: '#3b82f6',
    siderSelectedRadius: 8,
    siderGlow: 'none',
    blockQuoteBorder: '#3b82f6',
    tableBorder: '#e2e8f0',
    textColor: '#334155',
    isDark: false,
    screenBg: 'linear-gradient(180deg, #f0f9ff 0%, #e0f2fe 100%)',
    screenText: '#0c4a6e',
    screenCardBg: 'rgba(255, 255, 255, 0.95)',
    screenCardBorder: 'rgba(6, 182, 212, 0.2)',
    screenCardShadow: '0 2px 12px rgba(6,182,212,0.06)',
    screenCardTitle: '#0c4a6e',
    screenStatValue: '#0c4a6e',
    screenStatTitle: '#64748b',
    screenMuted: '#64748b',
    screenIcon: '#06b6d4',
    chartAxisLabel: '#64748b',
    chartSplitLine: '#e2e8f0',
    chartLineColor: '#06b6d4',
    chartAreaColor: 'rgba(6,182,212,0.15)',
  },
  'soft-blue': {
    label: '柔蓝',
    bg: '#f0f7ff',
    primaryColor: '#1e3a8a',
    primaryGradient: 'linear-gradient(135deg, #1e3a8a 0%, #2c5282 100%)',
    cardBg: '#ffffff',
    cardShadow: '0 2px 12px rgba(30,58,138,0.06)',
    cardBorder: '#e0f2fe',
    headerBg: 'rgba(255,255,255,0.95)',
    borderColor: '#e0f2fe',
    bgLight: '#f0f7ff',
    bgCode: '#e8f0fe',
    typingDotBg: '#93b8e8',
    scrollbarThumb: '#c0d8ed',
    scrollbarThumbHover: '#8bb8e8',
    headerBorder: '#dbeafe',
    headerText: '#1e3a8a',
    siderGradient: 'linear-gradient(180deg, #1e3a8a 0%, #2c5282 100%)',
    siderLogo: '#93c5fd',
    siderText: '#cbd5e1',
    siderTextSelected: '#ffffff',
    siderSelectedBg: 'rgba(255,255,255,0.15)',
    siderSelectedRadius: 8,
    siderGlow: 'none',
    blockQuoteBorder: '#1e3a8a',
    tableBorder: '#dbeafe',
    textColor: '#334155',
    isDark: false,
    screenBg: '#f1f5f9',
    screenText: '#1e3a8a',
    screenCardBg: '#ffffff',
    screenCardBorder: '#e0f2fe',
    screenCardShadow: '0 2px 12px rgba(30,58,138,0.06)',
    screenCardTitle: '#1e3a8a',
    screenStatValue: '#1e3a8a',
    screenStatTitle: '#64748b',
    screenMuted: '#64748b',
    screenIcon: '#3b82f6',
    chartAxisLabel: '#64748b',
    chartSplitLine: '#e2e8f0',
    chartLineColor: '#3b82f6',
    chartAreaColor: 'rgba(59,130,246,0.12)',
  },
  'cyan-blue': {
    label: '赛博朋克',
    bg: '#0a0f1c',
    primaryColor: '#06b6d4',
    primaryGradient: 'linear-gradient(90deg, #7c3aed 0%, #06b6d4 100%)',
    cardBg: 'rgba(20, 30, 50, 0.8)',
    cardShadow: '0 0 20px rgba(6,182,212,0.1)',
    cardBorder: 'rgba(6,182,212,0.3)',
    headerBg: 'rgba(10,15,28,0.95)',
    borderColor: 'rgba(6,182,212,0.2)',
    bgLight: '#0d1424',
    bgCode: '#111827',
    typingDotBg: '#06b6d4',
    scrollbarThumb: '#1e293b',
    scrollbarThumbHover: '#06b6d4',
    headerBorder: 'rgba(6,182,212,0.2)',
    headerText: '#e2e8f0',
    siderGradient: 'linear-gradient(180deg, #0d1424 0%, #0a0f1c 100%)',
    siderLogo: '#06b6d4',
    siderText: '#94a3b8',
    siderTextSelected: '#ffffff',
    siderSelectedBg: 'linear-gradient(90deg, #7c3aed 0%, #06b6d4 100%)',
    siderSelectedRadius: 8,
    siderGlow: '0 0 10px rgba(124,58,237,0.5)',
    blockQuoteBorder: '#06b6d4',
    tableBorder: 'rgba(6,182,212,0.2)',
    textColor: '#e2e8f0',
    isDark: true,
    screenBg: 'radial-gradient(ellipse at top, #1a1440 0%, #0d0a24 60%, #070518 100%)',
    screenText: '#e8e3ff',
    screenCardBg: 'rgba(20, 30, 50, 0.8)',
    screenCardBorder: 'rgba(6, 182, 212, 0.3)',
    screenCardShadow: '0 0 20px rgba(6,182,212,0.1)',
    screenCardTitle: '#c9c1f2',
    screenStatValue: '#e8e3ff',
    screenStatTitle: '#8f8abb',
    screenMuted: '#8f8abb',
    screenIcon: '#9d7bff',
    chartAxisLabel: '#8f8abb',
    chartSplitLine: 'rgba(143,138,187,0.15)',
    chartLineColor: '#9d7bff',
    chartAreaColor: 'rgba(157,123,255,0.25)',
  },
}

type ThemeKey = keyof typeof THEMES

export default function MainLayout() {
  const navigate = useNavigate()
  const location = useLocation()
  const dispatch = useDispatch<AppDispatch>()
  const { role, nickname, username, avatar } = useSelector((s: RootState) => s.user)
  const [theme, setTheme] = useState<ThemeKey>(() => {
    const saved = localStorage.getItem('zxr-theme') as ThemeKey
    return saved && THEMES[saved] ? saved : 'soft-blue'
  })
  const [unreadCount, setUnreadCount] = useState(0)
  const [notifications, setNotifications] = useState<any[]>([])
  const [notifOpen, setNotifOpen] = useState(false)

  // 应用主题到 body 和全部 CSS 变量（确保全局颜色真正切换）
  useEffect(() => {
    const tc = THEMES[theme]
    const root = document.documentElement
    document.body.style.background = tc.bg
    root.style.setProperty('--primary-color', tc.primaryColor)
    root.style.setProperty('--primary-gradient', tc.primaryGradient)
    root.style.setProperty('--card-bg', tc.cardBg)
    root.style.setProperty('--card-shadow', tc.cardShadow)
    root.style.setProperty('--card-border', tc.cardBorder)
    root.style.setProperty('--border-color', tc.borderColor)
    root.style.setProperty('--bg-light', tc.bgLight)
    root.style.setProperty('--bg-code', tc.bgCode)
    root.style.setProperty('--typing-dot-bg', tc.typingDotBg)
    root.style.setProperty('--scrollbar-thumb', tc.scrollbarThumb)
    root.style.setProperty('--scrollbar-thumb-hover', tc.scrollbarThumbHover)
    root.style.setProperty('--header-border', tc.headerBorder)
    root.style.setProperty('--header-text', tc.headerText)
    root.style.setProperty('--sider-gradient', tc.siderGradient)
    root.style.setProperty('--sider-logo', tc.siderLogo)
    root.style.setProperty('--sider-text', tc.siderText)
    root.style.setProperty('--sider-text-selected', tc.siderTextSelected)
    root.style.setProperty('--sider-selected-bg', tc.siderSelectedBg)
    root.style.setProperty('--sider-selected-radius', String(tc.siderSelectedRadius))
    root.style.setProperty('--sider-glow', tc.siderGlow || 'none')
    root.style.setProperty('--block-quote-border', tc.blockQuoteBorder)
    root.style.setProperty('--table-border', tc.tableBorder)
    root.style.setProperty('--text-color', tc.textColor)
    root.style.setProperty('--is-dark', tc.isDark ? '1' : '0')
    root.style.setProperty('--screen-bg', tc.screenBg)
    root.style.setProperty('--screen-text', tc.screenText)
    root.style.setProperty('--screen-card-bg', tc.screenCardBg)
    root.style.setProperty('--screen-card-border', tc.screenCardBorder)
    root.style.setProperty('--screen-card-shadow', tc.screenCardShadow)
    root.style.setProperty('--screen-card-title', tc.screenCardTitle)
    root.style.setProperty('--screen-stat-value', tc.screenStatValue)
    root.style.setProperty('--screen-stat-title', tc.screenStatTitle)
    root.style.setProperty('--screen-muted', tc.screenMuted)
    root.style.setProperty('--screen-icon', tc.screenIcon)
    root.style.setProperty('--chart-axis-label', tc.chartAxisLabel)
    root.style.setProperty('--chart-split-line', tc.chartSplitLine)
    root.style.setProperty('--chart-line-color', tc.chartLineColor)
    root.style.setProperty('--chart-area-color', tc.chartAreaColor)
    localStorage.setItem('zxr-theme', theme)
  }, [theme])

  // n1: 获取真实通知消息 —— 根据角色过滤通知类型
  useEffect(() => {
    const fetchNotifications = async () => {
      try {
        const token = localStorage.getItem('zxr-token')
        const resp = await fetch('/api/v1/notifications?unread_only=false&page_size=50', {
          headers: { Authorization: `Bearer ${token}` },
        })
        const json = await resp.json()
        const items = json?.data?.items || []
        // n1: 触发条件过滤——只有真实创建的通知才显示
        // 普通用户：只显示 WELCOME + CONSULT_ACCEPTED
        // 超管/咨询师：显示全部（含 CRISIS、CONSULT_REQUEST、ARCHIVE）
        const allowedTypes = role === 'USER'
          ? ['WELCOME', 'CONSULT_ACCEPTED']
          : ['WELCOME', 'CRISIS', 'CONSULT_REQUEST', 'CONSULT_ACCEPTED', 'ARCHIVE']
        const filtered = items.filter((n: any) => allowedTypes.includes(n.type))
        setNotifications(filtered.map((n: any) => ({
          id: n.id,
          type: n.type,
          title: n.title,
          content: n.content,
          time: n.created_at ? new Date(n.created_at).toLocaleString('zh-CN') : '',
          read: n.is_read,
          link: n.link,
        })))
        setUnreadCount(filtered.filter((n: any) => !n.is_read).length)
      } catch (error) {
        console.error('Failed to fetch notifications:', error)
      }
    }
    fetchNotifications()
  }, [nickname, username, role])

  const handleMarkAllRead = async () => {
    try {
      const token = localStorage.getItem('zxr-token')
      await fetch('/api/v1/notifications/read-all', {
        method: 'PUT',
        headers: { Authorization: `Bearer ${token}` },
      })
      setNotifications(notifications.map(n => ({ ...n, read: true })))
      setUnreadCount(0)
    } catch (error) {
      console.error('Failed to mark all read:', error)
    }
  }

  const handleClearAll = () => {
    setNotifications([])
    setUnreadCount(0)
  }

  const menus = useMemo(() => {
    const items: any[] = [
      ...(role === 'SUPER_ADMIN'
        ? [{ key: '/dashboard', icon: <DashboardOutlined />, label: '数据大屏' }]
        : []),
      { key: '/', icon: <HomeOutlined />, label: '系统首页' },
      { key: '/chat', icon: <MessageOutlined />, label: '心理咨询' },
      { key: '/assessment', icon: <ExperimentOutlined />, label: '心理测评' },
      { key: '/diary', icon: <BookOutlined />, label: '情绪日记' },
      { key: '/knowledge', icon: <FileSearchOutlined />, label: '知识科普' },
      { key: '/graph', icon: <NodeIndexOutlined />, label: '心理图谱' },
      { key: '/profile', icon: <UserOutlined />, label: '个人中心' },
    ]
    if (role === 'SUPER_ADMIN' || role === 'COUNSELOR') {
      items.push({ key: '/archives', icon: <HeartOutlined />, label: '档案审查' })
      items.push({ key: '/archive-generate', icon: <FileAddOutlined />, label: '档案生成' })
      items.push({ key: '/admin/crisis', icon: <AlertOutlined />, label: '危机干预' })
    }
    if (role === 'SUPER_ADMIN') {
      items.push({ key: '/admin/monitoring', icon: <LineChartOutlined />, label: '系统监控' })
      items.push({ key: '/admin/users', icon: <TeamOutlined />, label: '用户管理' })
    }
    return items
  }, [role])

  const selectedKey = location.pathname === '/' ? '/' : '/' + location.pathname.split('/')[1]

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider
        width={216}
        style={{
          background: THEMES[theme].siderGradient,
          boxShadow: THEMES[theme].isDark ? '4px 0 16px rgba(0,0,0,0.3)' : '4px 0 16px rgba(0,0,0,0.08)',
          borderRight: THEMES[theme].isDark ? '1px solid rgba(6,182,212,0.2)' : 'none',
        }}
      >
        <div
          style={{
            height: 64,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 10,
          }}
        >
          <HeartOutlined style={{ fontSize: 24, color: THEMES[theme].siderLogo }} />
          <span style={{
            color: THEMES[theme].isDark ? '#e2e8f0' : '#fff',
            fontSize: 20,
            fontWeight: 'bold',
            letterSpacing: 2,
          }}>
            智心人
          </span>
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={menus}
          onClick={({ key }) => navigate(key)}
          style={{
            background: 'transparent',
            borderRight: 'none',
            paddingTop: 8,
          }}
        />
      </Sider>
      <Layout>
        <Header
          style={{
            background: THEMES[theme].headerBg,
            backdropFilter: 'blur(12px)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0 32px',
            borderBottom: `1px solid ${THEMES[theme].headerBorder}`,
            position: 'sticky',
            top: 0,
            zIndex: 100,
          }}
        >
          <Text strong style={{ fontSize: 15, color: THEMES[theme].headerText }}>
            PsyCareAI 全民心理健康服务平台
          </Text>
          <Space size={16}>
            <Select
              value={theme}
              onChange={setTheme}
              style={{ width: 120 }}
              size="small"
              suffixIcon={<SkinOutlined />}
              options={Object.entries(THEMES).map(([key, val]) => ({
                value: key,
                label: val.label,
              }))}
            />
            <Popover
              open={notifOpen}
              onOpenChange={setNotifOpen}
              trigger="click"
              placement="bottomRight"
              content={
                <div style={{ width: 320 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
                    <Text strong style={{ fontSize: 14 }}>消息通知</Text>
                    <Space size={8}>
                      <Button type="link" size="small" onClick={handleMarkAllRead} disabled={unreadCount === 0}>
                        全部已读
                      </Button>
                      <Button type="link" size="small" danger onClick={handleClearAll} disabled={notifications.length === 0}>
                        清空
                      </Button>
                    </Space>
                  </div>
                  {notifications.length === 0 ? (
                    <div style={{ textAlign: 'center', padding: '24px 0', color: '#999' }}>
                      暂无通知
                    </div>
                  ) : (
                    <List
                      size="small"
                      dataSource={notifications}
                      renderItem={(item) => (
                        <List.Item
                          style={{
                            padding: '12px 8px',
                            background: item.read ? 'transparent' : '#f6f8ff',
                            borderRadius: 6,
                            marginBottom: 4,
                          }}
                        >
                          <List.Item.Meta
                            avatar={
                              <div style={{
                                width: 32,
                                height: 32,
                                borderRadius: '50%',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                background: item.type === 'welcome' ? '#52c41a' : item.type === 'crisis' ? '#ff4d4f' : '#1890ff',
                                color: '#fff',
                                fontSize: 16,
                              }}>
                                {item.type === 'welcome' ? '🎉' : item.type === 'crisis' ? '⚠️' : '💬'}
                              </div>
                            }
                            title={
                              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                <Text strong style={{ fontSize: 13 }}>{item.title}</Text>
                                {!item.read && <Tag color="red" style={{ marginRight: 0 }}>未读</Tag>}
                              </div>
                            }
                            description={
                              <div>
                                <div style={{ fontSize: 12, color: '#666', marginBottom: 4 }}>{item.content}</div>
                                <Text type="secondary" style={{ fontSize: 11 }}>{item.time}</Text>
                              </div>
                            }
                          />
                        </List.Item>
                      )}
                    />
                  )}
                </div>
              }
            >
              <Badge count={unreadCount} size="small" offset={[-2, 2]}>
                <BellOutlined style={{ fontSize: 20, color: THEMES[theme].primaryColor, cursor: 'pointer' }} />
              </Badge>
            </Popover>
            <Dropdown
              menu={{
                items: [
                  {
                    key: 'logout',
                    icon: <LogoutOutlined />,
                    label: '退出登录',
                    onClick: () => {
                      dispatch(logout())
                      navigate('/login')
                    },
                  },
                ],
              }}
            >
              <Space style={{ cursor: 'pointer' }} size={12}>
                <Avatar
                  size={36}
                  src={avatar || undefined}
                  icon={!avatar && <UserOutlined />}
                  style={{ background: THEMES[theme].primaryColor }}
                />
                <Text style={{ fontSize: 14 }}>
                  {nickname || username || '智心人用户'}
                </Text>
              </Space>
            </Dropdown>
          </Space>
        </Header>
        <Content className="page-content">
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  )
}
