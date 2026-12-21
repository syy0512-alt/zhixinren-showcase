import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Button,
  Dropdown,
  Input,
  List,
  Modal,
  Select,
  Space,
  Switch,
  Tabs,
  Tag,
  Typography,
  message,
  Popconfirm,
  Empty,
} from 'antd'
import {
  PlusOutlined,
  SendOutlined,
  RobotOutlined,
  UserOutlined,
  DeleteOutlined,
  ReloadOutlined,
  EditOutlined,
  MoreOutlined,
  CheckOutlined,
} from '@ant-design/icons'
import ReactMarkdown from 'react-markdown'
import { useSelector } from 'react-redux'
import type { RootState } from '@/store'
import {
  listSessions,
  createSession,
  listMessages,
  deleteSingleSession,
  renameSession,
  listCounselors,
  sendMessage,
  acceptSession,
  setCounselorOnline,
  confirmEscrow,
  endSession,
  type ChatSession,
  type ChatMessage,
  type Counselor,
} from '@/api/chat'
import { updateMessage, deleteMessage, getEntitlementSummary } from '@/api/platform'
import { postSse } from '@/utils/sse'

const { Text } = Typography

interface DisplayMessage {
  id: number | string
  role: string
  content: string
  risk_level?: string | null
  streaming?: boolean
  /** 本地临时消息（尚未从后端加载真实 mid，不可编辑/删除） */
  local?: boolean
}

const RISK_COLORS: Record<string, string> = {
  NONE: 'default',
  LOW: 'green',
  MEDIUM: 'gold',
  HIGH: 'orange',
  CRITICAL: 'red',
}

const RISK_LABELS: Record<string, string> = {
  NONE: '无风险',
  LOW: '轻度',
  MEDIUM: '中度',
  HIGH: '高度',
  CRITICAL: '极高危',
}

// bug2c：人工咨询接单状态（咨询师在线需手动接单，离线降级 AI 托管）
const ACCEPT_STATUS: Record<string, { label: string; color: string; hint: string }> = {
  PENDING: { label: '等待接单', color: 'orange', hint: '咨询师在线，已发出咨询申请，等待其确认接单' },
  ACCEPTED: { label: '已接单', color: 'green', hint: '咨询师已接单，消息将由真人咨询师回复' },
  AI_ESCROW: { label: 'AI 托管中', color: 'purple', hint: '咨询师当前离线，AI 已托管自动回复；咨询师上线后可接管' },
}

export default function Chat() {
  const token = useSelector((s: RootState) => s.user.token)
  const role = useSelector((s: RootState) => s.user.role)
  const myId = useSelector((s: RootState) => s.user.id)
  const [sessions, setSessions] = useState<ChatSession[]>([])
  const [archivedSessions, setArchivedSessions] = useState<ChatSession[]>([])
  const [activeSession, setActiveSession] = useState<ChatSession | null>(null)
  const [messages, setMessages] = useState<DisplayMessage[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [loadingMsgs, setLoadingMsgs] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [sessionType, setSessionType] = useState<'AI' | 'HUMAN'>('AI')
  const [counselors, setCounselors] = useState<Counselor[]>([])
  const [counselorId, setCounselorId] = useState<number | undefined>()
  // bug2c：咨询师本人在线状态（从咨询师列表同步初始值）
  const [counselorOnline, setCounselorOnlineState] = useState(false)
  const [accepting, setAccepting] = useState(false)
  const [newTitle, setNewTitle] = useState('')
  const [showHistory, setShowHistory] = useState(false)
  const [editingSession, setEditingSession] = useState<ChatSession | null>(null)
  const [editTitle, setEditTitle] = useState('')
  const [savingEditTitle, setSavingEditTitle] = useState(false)
  // 单条消息编辑/删除状态
  const [editTarget, setEditTarget] = useState<DisplayMessage | null>(null)
  const [editText, setEditText] = useState('')
  const [savingEdit, setSavingEdit] = useState(false)
  const [deleteMid, setDeleteMid] = useState<number | string | null>(null)
  const [deletePopOpen, setDeletePopOpen] = useState(false)
  // t12: 咨询师 Token 余额
  const [tokenBalance, setTokenBalance] = useState<number>(0)
  // n3: 人工咨询实时计费
  const [billingDuration, setBillingDuration] = useState(0) // 秒
  const [billingFee, setBillingFee] = useState(0) // 元
  const billingTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const bottomRef = useRef<HTMLDivElement>(null)
  const sseRef = useRef<{ cancel: () => void } | null>(null)

  // n3: 人工咨询实时计费轮询
  useEffect(() => {
    if (billingTimerRef.current) {
      clearInterval(billingTimerRef.current)
      billingTimerRef.current = null
    }
    const isHumanAccepted = activeSession?.session_type === 'HUMAN' && activeSession?.accept_status === 'ACCEPTED'
    if (!isHumanAccepted || !activeSession) {
      setBillingDuration(0)
      setBillingFee(0)
      return
    }
    // 每秒轮询一次后端计费接口
    const poll = async () => {
      try {
        const resp = await fetch(`/api/v1/chat/${activeSession.id}/billing`, {
          headers: { Authorization: `Bearer ${token}` },
        })
        const json = await resp.json()
        const data = json?.data || json
        if (data?.is_billing) {
          setBillingDuration(Math.floor(data.duration_minutes * 60))
          setBillingFee(data.current_fee || 0)
        }
      } catch {
        // 静默
      }
    }
    poll()
    billingTimerRef.current = setInterval(poll, 1000)
    return () => {
      if (billingTimerRef.current) clearInterval(billingTimerRef.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSession?.id, activeSession?.accept_status, activeSession?.session_type])

  const loadSessions = useCallback(async () => {
    const data = await listSessions({ page_size: 100 })
    const list = data || []
    setSessions(list)
    // 刷新后同步当前会话的接单状态（如咨询师已接单 / 已接管）
    setActiveSession((prev) => {
      if (!prev) return prev
      return list.find((x) => x.id === prev.id) || prev
    })
  }, [])

  const loadArchivedSessions = useCallback(async () => {
    const data = await listSessions({ page_size: 100, include_archived: true })
    const list = (data || []).filter((s) => s.status === 'ARCHIVED')
    setArchivedSessions(list)
  }, [])

  useEffect(() => {
    loadSessions()
    listCounselors()
      .then((list) => {
        setCounselors(list || [])
        // 咨询师本人：从列表同步初始在线状态
        if (role === 'COUNSELOR') {
          const me = (list || []).find((c) => c.id === myId)
          if (me) setCounselorOnlineState(!!me.is_online)
        }
      })
      .catch(() => {})
    // t12: 咨询师加载 Token 余额
    if (role === 'COUNSELOR') {
      getEntitlementSummary()
        .then((summary) => {
          setTokenBalance(summary.tokens.balance)
        })
        .catch(() => {})
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadSessions])

  const loadMessages = useCallback(async (sid: number) => {
    setLoadingMsgs(true)
    try {
      const data = await listMessages(sid, { page_size: 100 })
      setMessages(
        (data || []).map((m) => ({
          id: m.id ?? Math.random(),
          role: m.role,
          content: m.content,
          risk_level: m.risk_level,
        }))
      )
    } finally {
      setLoadingMsgs(false)
    }
  }, [])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const handleNewSession = async () => {
    try {
      const s = await createSession({
        title: newTitle || (sessionType === 'AI' ? 'AI 智能咨询' : '人工心理咨询'),
        session_type: sessionType,
        counselor_id: sessionType === 'HUMAN' ? counselorId : undefined,
      })
      message.success('会话已创建')
      setModalOpen(false)
      setNewTitle('')
      setCounselorId(undefined)
      await loadSessions()
      setActiveSession(s)
      setMessages([])
    } catch (e: any) {
      // 拦截器已提示
    }
  }

  const handleSend = async () => {
    const text = input.trim()
    if (!text || !activeSession || sending) return
    // bug2c 修复：人工咨询会话实际发送消息（原先被硬拦截无法发送）
    // - ACCEPTED：用户消息直存，等待咨询师本人回复
    // - PENDING：消息直存，咨询师接单后回复
    // - AI_ESCROW：后端降级 AI 托管自动代答，返回后刷新展示 AI 回复
    if (activeSession.session_type === 'HUMAN') {
      setInput('')
      setSending(true)
      try {
        await sendMessage(activeSession.id, { content: text })
        await loadMessages(activeSession.id)
      } catch (e: any) {
        // 拦截器已提示
      } finally {
        setSending(false)
      }
      return
    }
    setInput('')
    setSending(true)

    const userMsg: DisplayMessage = { id: Date.now(), role: 'USER', content: text, local: true }
    const aiMsg: DisplayMessage = {
      id: Date.now() + 1,
      role: 'ASSISTANT',
      content: '',
      streaming: true,
      local: true,
    }
    setMessages((prev) => [...prev, userMsg, aiMsg])

    sseRef.current = postSse(
      `/api/v1/chat/${activeSession.id}/message`,
      { content: text, stream: true },
      token,
      {
        onChunk: (chunk: any) => {
          if (chunk?.type === 'token' && chunk.content) {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aiMsg.id ? { ...m, content: m.content + chunk.content } : m
              )
            )
          } else if (chunk?.type === 'error') {
            message.error(chunk.content || 'AI 调用失败')
          }
        },
        onDone: (meta: any) => {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === aiMsg.id
                ? {
                    ...m,
                    streaming: false,
                    risk_level: meta?.risk_level,
                  }
                : m
            )
          )
          setSending(false)
        },
        onError: (e: any) => {
          setMessages((prev) =>
            prev.map((m) => (m.id === aiMsg.id ? { ...m, streaming: false } : m))
          )
          setSending(false)
          message.error('AI 连接中断，请重试')
        },
      }
    )
  }

  // bug2c：咨询师确认接单（PENDING / AI_ESCROW → ACCEPTED）
  const handleAccept = async (sid: number) => {
    setAccepting(true)
    try {
      await acceptSession(sid)
      message.success('已接单，开始为来访者提供人工咨询')
      await loadSessions() // loadSessions 会同步 activeSession 的接单状态
    } catch (e: any) {
      // 拦截器已提示
    } finally {
      setAccepting(false)
    }
  }

  // bug2c：咨询师上/下线开关
  const handleToggleOnline = async (online: boolean) => {
    try {
      await setCounselorOnline(online)
      setCounselorOnlineState(online)
      message.success(online ? '已上线：新的咨询申请需手动确认接单' : '已离线：新申请将降级为 AI 托管自动回复')
    } catch (e: any) {
      // 拦截器已提示（开关状态由受控组件回退）
    }
  }

  // 需求3.2：用户确认 AI 托管降级
  const [confirmingEscrow, setConfirmingEscrow] = useState(false)
  const handleConfirmEscrow = async (sid: number) => {
    setConfirmingEscrow(true)
    try {
      await confirmEscrow(sid)
      message.success('已确认使用 AI 帮助')
      await loadSessions()
      if (activeSession?.id === sid) {
        await loadMessages(sid)
      }
    } catch (e: any) {
      // 拦截器已提示
    } finally {
      setConfirmingEscrow(false)
    }
  }

  // o1: 结束会话
  const [endingSession, setEndingSession] = useState(false)
  const handleEndSession = async (sid: number) => {
    setEndingSession(true)
    try {
      await endSession(sid)
      message.success('会话已结束，档案已生成')
      await loadSessions()
      if (activeSession?.id === sid) {
        setActiveSession(null)
        setMessages([])
      }
    } catch (e: any) {
      // 拦截器已提示
    } finally {
      setEndingSession(false)
    }
  }

  const handleDeleteSession = async (sid: number) => {
    await deleteSingleSession(sid)
    message.success('会话已删除')
    if (activeSession?.id === sid) {
      setActiveSession(null)
      setMessages([])
    }
    loadSessions()
    loadArchivedSessions()
  }

  // n4: 重命名历史会话
  const handleRenameSession = async () => {
    if (!editingSession) return
    const title = editTitle.trim()
    if (!title) {
      message.warning('标题不能为空')
      return
    }
    setSavingEditTitle(true)
    try {
      await renameSession(editingSession.id, title)
      message.success('会话已重命名')
      setEditingSession(null)
      setEditTitle('')
      loadArchivedSessions()
      // 如果当前正在查看该会话，同步更新标题
      if (activeSession?.id === editingSession.id) {
        setActiveSession((prev) => prev ? { ...prev, title } : prev)
      }
    } catch (e: any) {
      // 拦截器已提示
    } finally {
      setSavingEditTitle(false)
    }
  }

  // 确认编辑单条消息：调 PATCH 后用返回的 MessageBrief 更新本地 state
  const confirmEditMsg = async () => {
    if (!editTarget) return
    const content = editText.trim()
    if (!content) {
      message.warning('消息内容不能为空')
      return
    }
    setSavingEdit(true)
    try {
      const brief = await updateMessage(editTarget.id, content)
      setMessages((prev) =>
        prev.map((m) =>
          m.id === editTarget.id
            ? {
                ...m,
                role: brief.role || m.role,
                content: brief.content ?? content,
                risk_level: brief.risk_level ?? m.risk_level,
              }
            : m
        )
      )
      message.success('消息已更新')
      setEditTarget(null)
    } catch (e: any) {
      // 拦截器已提示
    } finally {
      setSavingEdit(false)
    }
  }

  // 确认删除单条消息：调 DELETE 后从本地 state 移除
  const confirmDeleteMsg = async () => {
    if (deleteMid == null) return
    const mid = deleteMid
    setDeletePopOpen(false)
    try {
      await deleteMessage(mid)
      setMessages((prev) => prev.filter((m) => m.id !== mid))
      message.success('消息已删除')
    } catch (e: any) {
      // 拦截器已提示
    } finally {
      setDeleteMid(null)
    }
  }

  // 消息气泡旁的操作按钮（Dropdown：编辑/删除；仅对已落库的后端消息可用）
  const renderMsgActions = (m: DisplayMessage) => {
    if (m.local || m.streaming) return null
    return (
      <Popconfirm
        title="确定删除该消息？"
        open={deletePopOpen && deleteMid === m.id}
        onConfirm={confirmDeleteMsg}
        onCancel={() => {
          setDeletePopOpen(false)
          setDeleteMid(null)
        }}
      >
        <Dropdown
          trigger={['click']}
          menu={{
            items: [
              { key: 'edit', icon: <EditOutlined />, label: '编辑' },
              { key: 'delete', icon: <DeleteOutlined />, label: '删除', danger: true },
            ],
            onClick: ({ key }) => {
              if (key === 'edit') {
                setEditTarget(m)
                setEditText(m.content)
              } else if (key === 'delete') {
                setDeleteMid(m.id)
                setDeletePopOpen(true)
              }
            },
          }}
        >
          <Button
            type="text"
            size="small"
            icon={<MoreOutlined />}
            style={{ opacity: 0.4, marginTop: 4 }}
          />
        </Dropdown>
      </Popconfirm>
    )
  }

  // ===== V9.0 引用来源可追溯：解析参考文献 + 渲染可点击编号 =====
  const [refDetail, setRefDetail] = useState<{ title: string; source: string; excerpt: string } | null>(null)

  // 从 AI 回复文本中解析参考文献条目：[N] 《标题》 来源: xxx > 原文：xxx
  const parseReferences = (text: string): Record<number, { title: string; source: string; excerpt: string }> => {
    const refs: Record<number, { title: string; source: string; excerpt: string }> = {}
    if (!text) return refs
    const lines = text.split('\n')
    let currentIdx = 0
    for (const line of lines) {
      const m = line.match(/^\[(\d+)\]\s*《(.+?)》(.*)/)
      if (m) {
        currentIdx = parseInt(m[1], 10)
        const rest = m[3] || ''
        const sourceMatch = rest.match(/来源:\s*([^\s]+)/)
        refs[currentIdx] = {
          title: m[2],
          source: sourceMatch ? sourceMatch[1] : '',
          excerpt: '',
        }
      } else if (currentIdx > 0) {
        const excerptMatch = line.match(/^>\s*原文：(.*)/)
        if (excerptMatch && refs[currentIdx]) {
          refs[currentIdx].excerpt = excerptMatch[1]
        }
      }
    }
    return refs
  }

  // 把正文中的 [1]~[9] 替换为 markdown 链接 [1](#ref-1)，供自定义 a 组件拦截
  const renderContentWithRefs = (text: string): string => {
    if (!text) return ''
    const idx = text.indexOf('**参考文献**')
    if (idx < 0) return text.replace(/\[(\d)\]/g, '[$1](#ref-$1)')
    const body = text.slice(0, idx)
    const tail = text.slice(idx)
    return body.replace(/\[(\d)\]/g, '[$1](#ref-$1)') + tail
  }

  return (
    <div style={{ display: 'flex', gap: 20, height: 'calc(100vh - 112px)' }}>
      {/* 会话列表 */}
      <div
        className="zxr-card"
        style={{ width: 280, display: 'flex', flexDirection: 'column', padding: 16 }}
      >
        <Button
          type="primary"
          icon={<PlusOutlined />}
          block
          size="large"
          onClick={() => setModalOpen(true)}
          style={{ marginBottom: 14, height: 44 }}
        >
          新建咨询会话
        </Button>
        <Tabs
          activeKey={showHistory ? 'archived' : 'active'}
          onChange={(key) => {
            setShowHistory(key === 'archived')
            if (key === 'archived') {
              loadArchivedSessions()
            }
          }}
          items={[
            {
              key: 'active',
              label: '会话',
              children: (
                <div style={{ flex: 1, overflowY: 'auto' }}>
                  {sessions.length === 0 ? (
                    <Empty description="暂无会话" image={Empty.PRESENTED_IMAGE_SIMPLE} />
                  ) : (
                    <List
                      dataSource={sessions}
                      renderItem={(s) => (
                        <List.Item
                          style={{
                            cursor: 'pointer',
                            padding: '10px 8px',
                            borderRadius: 10,
                            background: activeSession?.id === s.id ? '#f1ecff' : 'transparent',
                            marginBottom: 4,
                          }}
                          onClick={() => {
                            setActiveSession(s)
                            loadMessages(s.id)
                          }}
                          actions={[
                            <Popconfirm
                              title="确定删除该会话？"
                              onConfirm={(e) => {
                                e?.stopPropagation()
                                handleDeleteSession(s.id)
                              }}
                              onCancel={(e) => e?.stopPropagation()}
                            >
                              <Button
                                type="text"
                                size="small"
                                danger
                                icon={<DeleteOutlined />}
                                onClick={(e) => e.stopPropagation()}
                              />
                            </Popconfirm>,
                          ]}
                        >
                          <List.Item.Meta
                            avatar={
                              s.session_type === 'HUMAN' ? (
                                <UserOutlined style={{ fontSize: 20, color: '#ff9c6e' }} />
                              ) : (
                                <RobotOutlined style={{ fontSize: 20, color: '#7c5cff' }} />
                              )
                            }
                            title={<Text ellipsis style={{ maxWidth: 130 }}>{s.title}</Text>}
                            description={
                              <Space size={4} wrap>
                                <Tag color={s.session_type === 'HUMAN' ? 'orange' : 'purple'}>
                                  {s.session_type === 'HUMAN' ? '人工咨询' : 'AI 咨询'}
                                </Tag>
                                {s.session_type === 'HUMAN' && s.accept_status && s.accept_status !== 'ACCEPTED' && (
                                  <Tag color={ACCEPT_STATUS[s.accept_status]?.color}>
                                    {ACCEPT_STATUS[s.accept_status]?.label}
                                  </Tag>
                                )}
                              </Space>
                            }
                          />
                        </List.Item>
                      )}
                    />
                  )}
                </div>
              ),
            },
            {
              key: 'archived',
              label: '历史会话',
              children: (
                <div style={{ flex: 1, overflowY: 'auto' }}>
                  {archivedSessions.length === 0 ? (
                    <Empty description="暂无历史会话" image={Empty.PRESENTED_IMAGE_SIMPLE} />
                  ) : (
                    <List
                      dataSource={archivedSessions}
                      renderItem={(s) => (
                        <List.Item
                          style={{
                            cursor: 'pointer',
                            padding: '10px 8px',
                            borderRadius: 10,
                            background: activeSession?.id === s.id ? '#f5f5f5' : 'transparent',
                            marginBottom: 4,
                            opacity: 0.7,
                          }}
                          onClick={() => {
                            setActiveSession(s)
                            loadMessages(s.id)
                          }}
                          actions={[
                            <Dropdown
                              trigger={['click']}
                              menu={{
                                items: [
                                  { key: 'rename', icon: <EditOutlined />, label: '重命名' },
                                  { key: 'delete', icon: <DeleteOutlined />, label: '删除', danger: true },
                                ],
                                onClick: ({ key, domEvent }) => {
                                  domEvent.stopPropagation()
                                  if (key === 'rename') {
                                    setEditingSession(s)
                                    setEditTitle(s.title)
                                  } else if (key === 'delete') {
                                    handleDeleteSession(s.id)
                                  }
                                },
                              }}
                            >
                              <Button
                                type="text"
                                size="small"
                                icon={<MoreOutlined />}
                                onClick={(e) => e.stopPropagation()}
                              />
                            </Dropdown>,
                          ]}
                        >
                          <List.Item.Meta
                            avatar={
                              s.session_type === 'HUMAN' ? (
                                <UserOutlined style={{ fontSize: 20, color: '#999' }} />
                              ) : (
                                <RobotOutlined style={{ fontSize: 20, color: '#999' }} />
                              )
                            }
                            title={
                              <Space size={4}>
                                <Text ellipsis style={{ maxWidth: 100, color: '#666' }}>
                                  {s.title}
                                </Text>
                                <Tag color="default" style={{ fontSize: 10, lineHeight: '16px', padding: '0 4px' }}>
                                  已结束
                                </Tag>
                              </Space>
                            }
                            description={
                              <Space size={4} wrap>
                                <Tag color="default">
                                  {s.session_type === 'HUMAN' ? '人工咨询' : 'AI 咨询'}
                                </Tag>
                              </Space>
                            }
                          />
                        </List.Item>
                      )}
                    />
                  )}
                </div>
              ),
            },
          ]}
        />
      </div>

      {/* 聊天区域 */}
      <div
        className="zxr-card"
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          padding: 0,
          overflow: 'hidden',
        }}
      >
        {activeSession ? (
          <>
            <div
              style={{
                padding: '14px 24px',
                borderBottom: '1px solid #f0ecff',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 12,
                flexWrap: 'wrap',
              }}
            >
              <Space size={10} wrap>
                <Text strong style={{ fontSize: 16 }}>
                  {activeSession.title}
                </Text>
                {activeSession.session_type === 'HUMAN' &&
                  activeSession.accept_status &&
                  activeSession.accept_status !== 'ACCEPTED' && (
                    <Tag color={ACCEPT_STATUS[activeSession.accept_status]?.color}>
                      {ACCEPT_STATUS[activeSession.accept_status]?.label}
                    </Tag>
                  )}
                {activeSession.session_type === 'HUMAN' &&
                  activeSession.accept_status === 'AI_ESCROW' && (
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      咨询师离线，AI 托管自动回复中
                    </Text>
                  )}
                {/* bug2c：咨询师查看待接单会话时显示接单按钮 */}
                {role === 'COUNSELOR' &&
                  activeSession.session_type === 'HUMAN' &&
                  activeSession.counselor_id === myId &&
                  activeSession.accept_status !== 'ACCEPTED' && (
                    <Button
                      type="primary"
                      size="small"
                      loading={accepting}
                      onClick={() => handleAccept(activeSession.id)}
                    >
                      确认接单
                    </Button>
                  )}
              </Space>
              <Space size={14}>
                {/* n3: 人工咨询实时计费显示 */}
                {activeSession.session_type === 'HUMAN' && activeSession.accept_status === 'ACCEPTED' && billingDuration > 0 && (
                  <Space size={6}>
                    <Text type="secondary" style={{ fontSize: 13 }}>
                      咨询时长
                    </Text>
                    <Tag color="green" style={{ fontSize: 13, padding: '2px 10px' }}>
                      {Math.floor(billingDuration / 3600).toString().padStart(2, '0')}:{Math.floor((billingDuration % 3600) / 60).toString().padStart(2, '0')}:{(billingDuration % 60).toString().padStart(2, '0')}
                    </Tag>
                    <Text type="secondary" style={{ fontSize: 13 }}>
                      费用
                    </Text>
                    <Tag color="orange" style={{ fontSize: 13, padding: '2px 10px' }}>
                      ¥{billingFee.toFixed(2)}
                    </Tag>
                  </Space>
                )}
                {/* t12: 咨询师 Token 余额框 */}
                {role === 'COUNSELOR' && activeSession.session_type === 'HUMAN' && (
                  <Space size={6}>
                    <Text type="secondary" style={{ fontSize: 13 }}>
                      Token 余额
                    </Text>
                    <Tag color="blue" style={{ fontSize: 13, padding: '2px 10px' }}>
                      {tokenBalance}
                    </Tag>
                  </Space>
                )}
                {/* bug2c：咨询师在线/离线开关（在线需手动接单，离线降级 AI 托管） */}
                {role === 'COUNSELOR' && (
                  <Space size={6}>
                    <Text type="secondary" style={{ fontSize: 13 }}>
                      接单状态
                    </Text>
                    <Switch
                      size="small"
                      checked={counselorOnline}
                      checkedChildren="在线"
                      unCheckedChildren="离线"
                      onChange={handleToggleOnline}
                    />
                  </Space>
                )}
                <Button
                  icon={<ReloadOutlined />}
                  size="small"
                  onClick={() => {
                    loadSessions()
                    if (activeSession) loadMessages(activeSession.id)
                  }}
                >
                  刷新
                </Button>
                {activeSession?.status !== 'ARCHIVED' && (
                  <Popconfirm
                    title="确定结束该会话？"
                    description="结束后将生成档案审查报告"
                    onConfirm={() => activeSession && handleEndSession(activeSession.id)}
                    okText="确定结束"
                    cancelText="取消"
                  >
                    <Button
                      icon={<CheckOutlined />}
                      size="small"
                      loading={endingSession}
                    >
                      结束会话
                    </Button>
                  </Popconfirm>
                )}
                {activeSession?.status === 'ARCHIVED' && (
                  <Tag color="default">已结束</Tag>
                )}
              </Space>
            </div>

            <div
              style={{
                flex: 1,
                overflowY: 'auto',
                padding: '20px 24px',
                display: 'flex',
                flexDirection: 'column',
                gap: 18,
              }}
            >
              {loadingMsgs ? (
                <Text type="secondary">加载历史消息...</Text>
              ) : (
                messages.map((m) => {
                  // 需求3.2：检测 __ESCROW_NOTICE__ 标记，渲染为居中确认卡片
                  const isEscrowNotice = m.content && m.content.includes('__ESCROW_NOTICE__')
                  if (isEscrowNotice) {
                    const noticeText = m.content.replace('__ESCROW_NOTICE__', '').trim()
                    return (
                      <div key={m.id} style={{ display: 'flex', justifyContent: 'center', padding: '12px 0' }}>
                        <div style={{
                          background: 'linear-gradient(135deg, #f5f3ff 0%, #ede9fe 100%)',
                          border: '1px solid #ddd6fe',
                          borderRadius: 16,
                          padding: '20px 28px',
                          maxWidth: 420,
                          textAlign: 'center',
                          boxShadow: '0 2px 12px rgba(124,92,255,0.08)',
                        }}>
                          <div style={{ fontSize: 14, color: '#4c1d95', lineHeight: 1.8, whiteSpace: 'pre-line', marginBottom: 16 }}>
                            {noticeText}
                          </div>
                          {activeSession && activeSession.accept_status === 'AI_ESCROW' && (
                            <Button
                              type="primary"
                              loading={confirmingEscrow}
                              onClick={() => handleConfirmEscrow(activeSession.id)}
                              style={{ borderRadius: 20, background: '#7c5cff', border: 'none' }}
                            >
                              确认使用 AI 帮助
                            </Button>
                          )}
                        </div>
                      </div>
                    )
                  }
                  // 消息布局：当前用户发送的消息在右侧，接收的消息在左侧
                  // 后端存储规则：当前用户消息 role=USER，对方消息(AI/咨询师) role=ASSISTANT
                  // t13: 咨询师查看人工会话时，用户消息在左，咨询师消息在右
                  const isCounselorViewingHuman = role === 'COUNSELOR' && activeSession?.session_type === 'HUMAN'
                  const isMyMessage = isCounselorViewingHuman ? m.role === 'ASSISTANT' : m.role === 'USER'
                  
                  return (
                  <div
                    key={m.id}
                    style={{
                      display: 'flex',
                      justifyContent: isMyMessage ? 'flex-end' : 'flex-start',
                      alignItems: 'flex-start',
                      gap: 6,
                    }}
                  >
                    {isMyMessage && renderMsgActions(m)}
                    <div
                      className={`chat-bubble ${
                        isMyMessage ? 'chat-bubble-user' : 'chat-bubble-ai'
                      }`}
                    >
                      {m.streaming && !m.content ? (
                        <span>
                          <span className="typing-dot" />
                          <span className="typing-dot" />
                          <span className="typing-dot" />
                        </span>
                      ) : isMyMessage ? (
                        m.content
                      ) : (
                        <>
                          <ReactMarkdown
                            components={{
                              a: ({ href, children }) => {
                                // 引用编号 [1]~[9] 渲染为可点击标签
                                if (href && href.startsWith('#ref-')) {
                                  const idx = parseInt(href.replace('#ref-', ''), 10)
                                  const ref = parseReferences(m.content)[idx]
                                  return (
                                    <span
                                      style={{
                                        display: 'inline-block',
                                        padding: '0 4px',
                                        margin: '0 1px',
                                        background: 'rgba(157,123,255,0.12)',
                                        color: '#7c4dff',
                                        borderRadius: 4,
                                        fontSize: 12,
                                        cursor: 'pointer',
                                        fontWeight: 600,
                                      }}
                                      onClick={() => ref && setRefDetail(ref)}
                                    >
                                      {children}
                                    </span>
                                  )
                                }
                                return <a href={href} target="_blank" rel="noreferrer">{children}</a>
                              },
                            }}
                          >
                            {renderContentWithRefs(m.content)}
                          </ReactMarkdown>
                          {m.risk_level && m.risk_level !== 'NONE' && (
                            <Tag
                              color={RISK_COLORS[m.risk_level] || 'default'}
                              style={{ marginTop: 8 }}
                            >
                              情绪风险：{RISK_LABELS[m.risk_level] || m.risk_level}
                            </Tag>
                          )}
                        </>
                      )}
                    </div>
                    {!isMyMessage && renderMsgActions(m)}
                  </div>
                  )
                })
              )}
              <div ref={bottomRef} />
            </div>

            <div
              style={{
                padding: '16px 24px',
                borderTop: '1px solid #f0ecff',
                display: 'flex',
                gap: 12,
              }}
            >
              <Input.TextArea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onPressEnter={(e) => {
                  if (!e.shiftKey) {
                    e.preventDefault()
                    handleSend()
                  }
                }}
                placeholder={
                  activeSession.status === 'ARCHIVED'
                    ? '该会话已结束，无法发送消息'
                    : activeSession.session_type === 'HUMAN'
                    ? activeSession.accept_status === 'AI_ESCROW'
                      ? '咨询师离线中，AI 托管自动回复...'
                      : activeSession.accept_status === 'PENDING'
                        ? '等待咨询师确认接单，消息已实时送达...'
                        : '人工咨询会话：发送后由咨询师本人回复'
                    : '输入您的困扰，AI 咨询师随时倾听...（Enter 发送 / Shift+Enter 换行）'
                }
                autoSize={{ minRows: 1, maxRows: 4 }}
                disabled={activeSession.status === 'ARCHIVED' || (activeSession.session_type === 'HUMAN' ? false : sending)}
                style={{ borderRadius: 12, padding: '10px 14px' }}
              />
              <Button
                type="primary"
                icon={<SendOutlined />}
                size="large"
                loading={sending}
                onClick={handleSend}
                disabled={!input.trim() || activeSession.status === 'ARCHIVED'}
                style={{ height: 46, width: 52, borderRadius: 12 }}
              />
            </div>
          </>
        ) : (
          <div
            style={{
              flex: 1,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 16,
            }}
          >
            <RobotOutlined style={{ fontSize: 56, color: '#c9b8ff' }} />
            <Text type="secondary" style={{ fontSize: 16 }}>
              选择左侧会话，或点击「新建咨询会话」开始倾诉
            </Text>
            <Space size={24}>
              <Button size="large" onClick={() => setModalOpen(true)}>
                <RobotOutlined /> AI 智能咨询
              </Button>
              <Button size="large" onClick={() => setModalOpen(true)}>
                <UserOutlined /> 人工咨询
              </Button>
            </Space>
          </div>
        )}
      </div>

      {/* 新建会话弹窗 */}
      <Modal
        title="新建咨询会话"
        open={modalOpen}
        onOk={handleNewSession}
        onCancel={() => setModalOpen(false)}
        okText="创建"
        cancelText="取消"
        okButtonProps={{ disabled: sessionType === 'HUMAN' && !counselorId }}
      >
        <Space direction="vertical" size={16} style={{ width: '100%', marginTop: 12 }}>
          <Select
            value={sessionType}
            onChange={setSessionType}
            style={{ width: '100%' }}
            size="large"
            options={[
              { value: 'AI', label: '🤖 AI 智能咨询（每周 50 次免费）' },
              { value: 'HUMAN', label: '👨‍⚕️ 人工心理咨询（50元/小时）' },
            ]}
          />
          {sessionType === 'HUMAN' && (
            <>
              <Select
                value={counselorId}
                onChange={setCounselorId}
                style={{ width: '100%' }}
                size="large"
                placeholder="选择心理咨询师"
                options={counselors.map((c) => ({
                  value: c.id,
                  label: c.is_online
                    ? `${c.nickname}（在线 · 需确认接单）`
                    : `${c.nickname}（离线 · AI 托管代答）`,
                }))}
              />
              <Text type="secondary" style={{ fontSize: 12 }}>
                咨询师在线时，咨询申请需其手动确认接单后开始；离线时由 AI 托管自动回复，咨询师上线后可随时接管。
              </Text>
            </>
          )}
          <Input
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            placeholder="会话标题（选填）"
            size="large"
          />
        </Space>
      </Modal>

      {/* 编辑消息弹窗 */}
      <Modal
        title="编辑消息"
        open={!!editTarget}
        onOk={confirmEditMsg}
        onCancel={() => setEditTarget(null)}
        okText="保存"
        cancelText="取消"
        confirmLoading={savingEdit}
      >
        <Input.TextArea
          value={editText}
          onChange={(e) => setEditText(e.target.value)}
          autoSize={{ minRows: 4, maxRows: 12 }}
          style={{ marginTop: 12 }}
          placeholder="修改消息内容"
        />
      </Modal>

      {/* 重命名会话弹窗 */}
      <Modal
        title="重命名会话"
        open={!!editingSession}
        onOk={handleRenameSession}
        onCancel={() => {
          setEditingSession(null)
          setEditTitle('')
        }}
        okText="保存"
        cancelText="取消"
        confirmLoading={savingEditTitle}
      >
        <Input
          value={editTitle}
          onChange={(e) => setEditTitle(e.target.value)}
          placeholder="输入新标题"
          size="large"
          style={{ marginTop: 12 }}
        />
      </Modal>

      {/* V9.0 引用详情弹窗 */}
      <Modal
        title={refDetail ? `引用来源：${refDetail.title}` : '引用来源'}
        open={!!refDetail}
        onCancel={() => setRefDetail(null)}
        footer={null}
        width={640}
      >
        {refDetail && (
          <div style={{ lineHeight: 1.8 }}>
            {refDetail.source && (
              <p style={{ margin: '8px 0', color: '#666' }}>
                <strong>来源：</strong>{refDetail.source}
              </p>
            )}
            <div style={{
              background: '#f9f7ff',
              padding: 16,
              borderRadius: 8,
              borderLeft: '3px solid #7c4dff',
              marginTop: 12,
            }}>
              <p style={{ margin: 0, color: '#333', whiteSpace: 'pre-wrap' }}>
                {refDetail.excerpt || '暂无原文摘要'}
              </p>
            </div>
            <p style={{ marginTop: 12, fontSize: 12, color: '#999' }}>
              * 本摘要来自知识库检索结果，AI 回复中标注的引用编号对应此条资料
            </p>
          </div>
        )}
      </Modal>
    </div>
  )
}
