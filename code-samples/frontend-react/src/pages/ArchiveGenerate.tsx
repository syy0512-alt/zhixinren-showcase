import { useEffect, useRef, useState } from 'react'
import {
  Button,
  Card,
  List,
  Modal,
  Progress,
  Space,
  Steps,
  Tag,
  Typography,
  message,
} from 'antd'
import {
  FileAddOutlined,
  UserOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons'
import request from '@/api/request'
import { formatUserId } from '@/utils/userIdFormatter'

const { Title, Text, Paragraph } = Typography

interface StageInfo {
  stage: number
  name: string
  status: 'pending' | 'running' | 'completed' | 'failed'
  detail?: string
}

interface ProgressPayload {
  type: 'progress'
  stages: StageInfo[]
}

interface CompletePayload {
  type: 'complete'
  archive_id: number
  user_id: number
  risk_grade: string
  modules: Record<string, any>
  rendered_markdown: string
  disease_analysis: Record<string, any>
}

interface ErrorPayload {
  type: 'error'
  message: string
}

type SsePayload = ProgressPayload | CompletePayload | ErrorPayload

interface UserInfo {
  id: number
  name?: string
  nickname?: string
  email?: string
  phone?: string
  [k: string]: any
}

const STAGE_NAMES = ['数据收集', '信息整合', '档案生成', '风险评级', '疾病预判']

const RISK_GRADES: Record<string, { label: string; color: string; desc: string }> = {
  A: { label: 'A级 · 高风险重点干预', color: 'red', desc: '存在明确高危信号，需重点干预与持续跟进' },
  B: { label: 'B级 · 中风险持续关注', color: 'orange', desc: '存在中度风险信号，需持续关注' },
  C: { label: 'C级 · 低风险常规关注', color: 'gold', desc: '存在轻度波动，纳入常规关注' },
  D: { label: 'D级 · 普通关注', color: 'green', desc: '状态平稳，按普通用户常规关注' },
}

/** 隐藏 markdown 中的 "#" 符号 */
function stripHeadingHashes(md: string): string {
  return md.replace(/^#{1,6}\s*/gm, '')
}

export default function ArchiveGenerate() {
  const [users, setUsers] = useState<UserInfo[]>([])
  const [loading, setLoading] = useState(false)

  // 当前正在生成的用户
  const [generatingUserId, setGeneratingUserId] = useState<number | null>(null)
  const [stages, setStages] = useState<StageInfo[]>([])
  const [errorMsg, setErrorMsg] = useState('')

  // 完成结果
  const [resultVisible, setResultVisible] = useState(false)
  const [result, setResult] = useState<CompletePayload | null>(null)

  const abortRef = useRef<AbortController | null>(null)

  const fetchUsers = async () => {
    setLoading(true)
    try {
      const data: any = await request.get('/archive/users')
      setUsers(Array.isArray(data) ? data : data?.items || data?.list || [])
    } catch {
      // 拦截器已提示
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    fetchUsers()
    return () => {
      abortRef.current?.abort()
      // t8: 组件卸载时清理轮询定时器
      if (pollTimerRef.current) {
        clearTimeout(pollTimerRef.current as unknown as number)
        pollTimerRef.current = null
      }
    }
  }, [])

  // t8: 轮询定时器引用
  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const taskIdRef = useRef<string | null>(null)

  const startGenerate = async (userId: number) => {
    if (generatingUserId !== null) {
      message.warning('当前有档案正在生成中，请等待完成')
      return
    }

    setGeneratingUserId(userId)
    setStages([])
    setErrorMsg('')
    setResult(null)
    setResultVisible(false)

    try {
      // t8: 调用异步 API，立即返回任务 ID
      const resp: any = await request.post('/archive/generate-async', { user_id: userId })
      const taskId = resp?.task_id
      if (!taskId) {
        throw new Error('未获取到任务ID')
      }
      taskIdRef.current = taskId
      message.info('档案生成任务已启动，您可以切换其他页面，进度将实时更新')

      // t8: 启动轮询查询进度(setTimeout 链式 + 指数退避,避免海量重复请求)
      // 退避序列:2s/3s/4s/6s/8s,封顶 8s;后端返回 next_poll_interval_ms 时优先使用
      const BACKOFF_SEQ = [2000, 3000, 4000, 6000, 8000]
      let pollIdx = 0

      const scheduleNext = (overrideMs?: number) => {
        const wait = typeof overrideMs === 'number' && overrideMs > 0
          ? overrideMs
          : BACKOFF_SEQ[Math.min(pollIdx, BACKOFF_SEQ.length - 1)]
        pollIdx += 1
        pollTimerRef.current = setTimeout(() => {
          pollOnce()
        }, wait) as unknown as ReturnType<typeof setInterval>
      }

      const pollOnce = async () => {
        try {
          const taskData: any = await request.get(`/archive/task/${taskId}`)
          if (!taskData) {
            scheduleNext()
            return
          }

          // 防御性访问:stages 必须是数组才更新,避免 zrx-card 状态绑定报错
          if (Array.isArray(taskData.stages)) {
            setStages(taskData.stages)
          }

          // 检查任务状态
          if (taskData.status === 'completed') {
            pollTimerRef.current = null
            if (taskData.result) {
              const r = taskData.result
              setResult({
                type: 'complete',
                archive_id: r.archive_id,
                user_id: r.user_id,
                risk_grade: r.risk_grade || 'D',
                modules: r.modules || {},
                rendered_markdown: r.rendered_markdown || '',
                disease_analysis: r.disease_analysis || {},
              })
              setResultVisible(true)
              // 后端记录了 Dify 调用错误时,显示警告但档案仍可用(本地规则兜底)
              if (taskData.error) {
                message.warning(`档案已生成,但部分模块使用本地规则兜底:${taskData.error}`)
              } else {
                message.success('档案生成完成')
              }
            } else {
              message.success('档案生成完成')
            }
            setGeneratingUserId(null)
            taskIdRef.current = null
            return // 不再调度下次轮询
          } else if (taskData.status === 'failed') {
            pollTimerRef.current = null
            const errMsg = taskData.error || '档案生成失败'
            setErrorMsg(errMsg)
            message.error(errMsg)
            setGeneratingUserId(null)
            taskIdRef.current = null
            return // 不再调度下次轮询
          }
          // status === 'running' 继续轮询
          scheduleNext(taskData.next_poll_interval_ms)
        } catch (e: any) {
          console.error('轮询进度失败:', e)
          scheduleNext() // 出错也继续轮询,但用退避间隔
        }
      }

      scheduleNext()
    } catch (e: any) {
      const msg = e?.message || '档案生成失败'
      setErrorMsg(msg)
      message.error(msg)
      setGeneratingUserId(null)
    }
  }

  const cancelGenerate = () => {
    // t8: 停止轮询(clearTimeout 兼容 setTimeout 链式调用)
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current as unknown as number)
      pollTimerRef.current = null
    }
    taskIdRef.current = null
    setGeneratingUserId(null)
    setErrorMsg('已取消')
  }

  const getOverallProgress = (): number => {
    if (stages.length === 0) return 0
    const completed = stages.filter((s) => s.status === 'completed').length
    const running = stages.find((s) => s.status === 'running')
    return Math.round(((completed + (running ? 0.5 : 0)) / STAGE_NAMES.length) * 100)
  }

  const getStepStatus = (stageIdx: number): 'wait' | 'process' | 'finish' | 'error' => {
    const stage = stages.find((s) => s.stage === stageIdx + 1)
    if (!stage) return 'wait'
    if (stage.status === 'completed') return 'finish'
    if (stage.status === 'running') return 'process'
    if (stage.status === 'failed') return 'error'
    return 'wait'
  }

  const isGenerating = generatingUserId !== null

  return (
    <div>
      <Title level={4} style={{ marginBottom: 20 }}>
        <FileAddOutlined /> 档案生成
      </Title>

      <Card className="zxr-card">
        <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>
          选择用户并生成心理档案。生成过程包含数据收集、信息整合、档案生成、风险评级、疾病预判五个阶段，请耐心等候。
        </Text>

        <List
          loading={loading}
          dataSource={users}
          locale={{ emptyText: '暂无可生成档案的用户' }}
          renderItem={(user) => {
            const isCurrentGenerating = isGenerating && generatingUserId === user.id
            const isOtherGenerating = isGenerating && generatingUserId !== user.id
            const displayName = user.name || user.nickname || formatUserId(user.role || 'USER', user.id)

            return (
              <List.Item
                actions={[
                  <Button
                    key="gen"
                    type="primary"
                    icon={isCurrentGenerating ? <LoadingOutlined /> : <FileAddOutlined />}
                    loading={isCurrentGenerating}
                    disabled={isOtherGenerating}
                    onClick={() => startGenerate(user.id)}
                  >
                    {isCurrentGenerating ? '生成中...' : '生成档案'}
                  </Button>,
                ]}
              >
                <List.Item.Meta
                  avatar={<UserOutlined style={{ fontSize: 24, color: '#7c5cff' }} />}
                  title={displayName}
                  description={
                    <Space size={4}>
                      {user.email && <Text type="secondary">{user.email}</Text>}
                      {user.phone && <Text type="secondary">· {user.phone}</Text>}
                    </Space>
                  }
                />
              </List.Item>
            )
          }}
        />
      </Card>

      {/* 生成进度 */}
      {isGenerating && (
        <Card
          className="zxr-card"
          style={{ marginTop: 16 }}
          title={
            <Space>
              <LoadingOutlined style={{ color: '#7c5cff' }} />
              <span>档案生成进度</span>
            </Space>
          }
          extra={
            <Button size="small" danger onClick={cancelGenerate}>
              取消
            </Button>
          }
        >
          <Progress
            percent={getOverallProgress()}
            status={errorMsg ? 'exception' : 'active'}
            strokeColor={{ from: '#7c5cff', to: '#b794f6' }}
            style={{ marginBottom: 20 }}
          />

          <Steps
            direction="horizontal"
            current={(stages.find((s) => s.status === 'running')?.stage ?? 1) - 1}
            items={STAGE_NAMES.map((name, idx) => ({
              title: name,
              status: getStepStatus(idx),
              description: stages.find((s) => s.stage === idx + 1)?.detail,
              icon:
                getStepStatus(idx) === 'process' ? (
                  <LoadingOutlined />
                ) : getStepStatus(idx) === 'finish' ? (
                  <CheckCircleOutlined />
                ) : getStepStatus(idx) === 'error' ? (
                  <CloseCircleOutlined />
                ) : undefined,
            }))}
            style={{ marginBottom: 16 }}
          />

          {errorMsg && (
            <Paragraph type="danger">
              <CloseCircleOutlined style={{ marginRight: 8 }} />
              {errorMsg}
            </Paragraph>
          )}
        </Card>
      )}

      {/* 生成完成结果 */}
      <Modal
        title={
          <Space>
            <SafetyCertificateOutlined style={{ color: '#7c5cff' }} />
            <span>档案生成结果</span>
          </Space>
        }
        open={resultVisible}
        onCancel={() => setResultVisible(false)}
        width={800}
        footer={[
          <Button key="close" type="primary" onClick={() => setResultVisible(false)}>
            关闭
          </Button>,
        ]}
      >
        {result && (
          <div>
            {/* 风险等级 */}
            <div style={{ marginBottom: 16 }}>
              <Space>
                <Text strong>风险等级：</Text>
                {(() => {
                  const cfg = RISK_GRADES[result.risk_grade]
                  return cfg ? (
                    <Tag color={cfg.color} style={{ fontSize: 14, padding: '2px 12px' }}>
                      {cfg.label}
                    </Tag>
                  ) : (
                    <Tag>{result.risk_grade}</Tag>
                  )
                })()}
              </Space>
            </div>

            {/* 疾病预判 */}
            {result.disease_analysis && Object.keys(result.disease_analysis).length > 0 && (
              <Card
                size="small"
                title="疾病预判分析"
                style={{ marginBottom: 16, background: '#faf9ff', borderRadius: 12 }}
              >
                <pre style={{ whiteSpace: 'pre-wrap', margin: 0, fontSize: 13 }}>
                  {JSON.stringify(result.disease_analysis, null, 2)}
                </pre>
              </Card>
            )}

            {/* 档案内容 */}
            <Paragraph
              style={{
                background: '#faf9ff',
                padding: 20,
                borderRadius: 12,
                lineHeight: 2,
                whiteSpace: 'pre-wrap',
                maxHeight: 480,
                overflowY: 'auto',
              }}
            >
              {stripHeadingHashes(result.rendered_markdown || '（暂无档案内容）')}
            </Paragraph>
          </div>
        )}
      </Modal>
    </div>
  )
}
