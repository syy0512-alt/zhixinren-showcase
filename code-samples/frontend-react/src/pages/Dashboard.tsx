import { useEffect, useRef, useState } from 'react'
import { Card, Col, Row, Statistic, Spin, Typography, Tag, Modal, Table, Space, Radio, message } from 'antd'
import {
  UserOutlined,
  MessageOutlined,
  FileTextOutlined,
  AlertOutlined,
  TeamOutlined,
  CommentOutlined,
} from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import * as echarts from 'echarts'
import { getDashboardStats, getEmotionDistributionSemantic, type DashboardStats } from '@/api/platform'

const { Title, Text } = Typography

// base64 图片源：后端返回纯 base64 时补 data URI 前缀，已带 data: 前缀则直接使用
// 读取 CSS 变量值（ECharts 需要 JS 值，不能用 CSS var()）
function getCssVar(name: string, fallback: string): string {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
    return v || fallback
  } catch {
    return fallback
  }
}

function toImgSrc(b64: string): string {
  return b64.startsWith('data:') ? b64 : `data:image/png;base64,${b64}`
}

// 优化1：统计卡片点击跳转目标页
const CARD_ROUTES: Record<string, string> = {
  注册用户: '/admin/users',
  咨询会话: '/chat',
  对话消息: '/chat',
  知识文档: '/knowledge',
  危机事件: '/admin/crisis',
  活跃用户: '/admin/users',
}

// 优化2：风险等级 A-D 配色
const GRADE_COLORS: Record<string, string> = {
  A: '#f5222d',
  B: '#fa8c16',
  C: '#fadb14',
  D: '#52c41a',
}

function useChart<T extends echarts.EChartsOption>(init: () => T, deps: any[] = []) {
  const ref = useRef<HTMLDivElement>(null)
  const chartRef = useRef<echarts.ECharts | null>(null)

  useEffect(() => {
    if (!ref.current) return
    chartRef.current = echarts.init(ref.current)
    chartRef.current.setOption(init())
    const onResize = () => chartRef.current?.resize()
    window.addEventListener('resize', onResize)
    return () => {
      window.removeEventListener('resize', onResize)
      chartRef.current?.dispose()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)

  return { ref, chartRef }
}

export default function Dashboard() {
  const navigate = useNavigate()
  const [theme] = useState(() => localStorage.getItem('zxr-theme') || 'soft-blue')
  const [stats, setStats] = useState<DashboardStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [drillCategory, setDrillCategory] = useState<string | null>(null)

  const trendChart = useChart(() => ({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis' },
    grid: { left: 50, right: 24, top: 40, bottom: 32 },
    xAxis: { type: 'category', data: [] as string[], axisLabel: { color: 'var(--screen-muted, #8f8abb)' } },
    yAxis: { type: 'value', axisLabel: { color: 'var(--screen-muted, #8f8abb)' }, splitLine: { lineStyle: { color: 'rgba(143,138,187,0.15)' } } },
    series: [
      {
        name: '会话数',
        type: 'line',
        smooth: true,
        data: [] as number[],
        lineStyle: { color: 'var(--screen-icon, #9d7bff)', width: 3 },
        itemStyle: { color: 'var(--screen-icon, #9d7bff)' },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: 'rgba(157,123,255,0.35)' },
            { offset: 1, color: 'rgba(157,123,255,0.02)' },
          ]),
        },
      },
    ],
  }))

  const moodChart = useChart(() => ({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'item' },
    legend: { orient: 'vertical', right: 16, top: 'center', textStyle: { color: 'var(--screen-muted, #8f8abb)' } },
    series: [
      {
        name: '情绪分布',
        type: 'pie',
        radius: ['42%', '68%'],
        center: ['38%', '50%'],
        data: [
          { name: '焦虑', value: 0 },
          { name: '狂躁', value: 0 },
          { name: '麻木', value: 0 },
          { name: '敏感', value: 0 },
          { name: '紧张', value: 0 },
          { name: '恐慌', value: 0 },
        ],
        label: { color: '#b9b2e0' },
        emphasis: {
          itemStyle: { shadowBlur: 16, shadowColor: 'rgba(157,123,255,0.4)' },
        },
      },
    ],
  }))

  useEffect(() => {
    getDashboardStats()
      .then((data) => {
        setStats(data)
        // 趋势图
        const recent = (data.recent_stats || []) as any[]
        if (recent.length > 0 && trendChart.chartRef.current) {
          const days = recent.map((r) => r.date || r.day || '')
          const counts = recent.map((r) => r.count ?? r.sessions ?? r.value ?? 0)
          trendChart.chartRef.current.setOption({
            xAxis: { data: days },
            series: [{ data: counts }],
          })
        }
        // 情绪分布：映射到固定的6种情绪
        const moods = (data.mood_distribution || []) as any[]
        const moodMap: Record<string, number> = {
          '焦虑': 0,
          '狂躁': 0,
          '麻木': 0,
          '敏感': 0,
          '紧张': 0,
          '恐慌': 0,
        }
        // 从后端数据映射到固定情绪分类
        moods.forEach((m) => {
          const name = m.name || m.label || m.mood || ''
          const value = m.value ?? m.count ?? 0
          // 尝试匹配到固定分类
          if (name.includes('焦虑')) moodMap['焦虑'] += value
          else if (name.includes('狂躁') || name.includes('躁')) moodMap['狂躁'] += value
          else if (name.includes('麻木') || name.includes('漠')) moodMap['麻木'] += value
          else if (name.includes('敏感')) moodMap['敏感'] += value
          else if (name.includes('紧张')) moodMap['紧张'] += value
          else if (name.includes('恐慌') || name.includes('恐惧') || name.includes('害怕')) moodMap['恐慌'] += value
        })
        if (moodChart.chartRef.current) {
          moodChart.chartRef.current.setOption({
            series: [
              {
                data: Object.entries(moodMap).map(([name, value]) => ({ name, value })),
              },
            ],
          })
        }
      })
      .finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // V9.0 情绪分布模式切换:keyword(关键词统计) / semantic(Milvus 语义检索)
  const [emotionMode, setEmotionMode] = useState<'keyword' | 'semantic'>('keyword')

  const loadEmotion = async (mode: 'keyword' | 'semantic') => {
    setEmotionMode(mode)
    if (mode === 'semantic') {
      try {
        const res = await getEmotionDistributionSemantic()
        const items = res.items || []
        if (moodChart.chartRef.current) {
          moodChart.chartRef.current.setOption({
            series: [{ data: items.map((i) => ({ name: i.name, value: i.value })) }],
          })
        }
        if (res._source === 'keyword_fallback') {
          message.info('Milvus 语义数据不足,已降级为关键词统计')
        }
      } catch {
        message.error('语义情绪分布加载失败')
      }
    } else {
      // 关键词模式:重新加载 dashboard stats 的 mood_distribution
      try {
        const data = await getDashboardStats()
        const moods = (data.mood_distribution || []) as any[]
        const moodMap: Record<string, number> = {
          '焦虑': 0, '狂躁': 0, '麻木': 0, '敏感': 0, '紧张': 0, '恐慌': 0,
        }
        moods.forEach((m) => {
          const name = m.name || m.label || m.mood || ''
          const value = m.value ?? m.count ?? 0
          if (name.includes('焦虑')) moodMap['焦虑'] += value
          else if (name.includes('狂躁') || name.includes('躁')) moodMap['狂躁'] += value
          else if (name.includes('麻木') || name.includes('漠')) moodMap['麻木'] += value
          else if (name.includes('敏感')) moodMap['敏感'] += value
          else if (name.includes('紧张')) moodMap['紧张'] += value
          else if (name.includes('恐慌') || name.includes('恐惧') || name.includes('害怕')) moodMap['恐慌'] += value
        })
        if (moodChart.chartRef.current) {
          moodChart.chartRef.current.setOption({
            series: [{ data: Object.entries(moodMap).map(([name, value]) => ({ name, value })) }],
          })
        }
      } catch {
        message.error('关键词情绪分布加载失败')
      }
    }
  }

  const cardStyle = {
    background: 'var(--screen-card-bg, rgba(255,255,255,0.06))',
    borderColor: 'var(--screen-card-border, rgba(157,123,255,0.18))',
    borderRadius: 16,
  }

  // 优化2：查询喜好下钻数据（点击分类查看高频查询词）
  const drillWords = (() => {
    const detail = (stats as any)?.query_interests_detail || {}
    return (detail[drillCategory || ''] || []) as { word: string; count: number }[]
  })()

  // 优化2：风险等级分布数据
  const gradeDist = ((stats as any)?.risk_grade_distribution || []) as {
    grade: string
    count: number
    desc: string
  }[]

  return (
    <Spin spinning={loading} tip="加载真实数据中...">
      <div className="screen-dark" style={{ borderRadius: 20, padding: '28px 28px 36px', width: '100%', maxWidth: 1920, margin: '0 auto', boxSizing: 'border-box', overflow: 'visible' }}>
        <div style={{ textAlign: 'center', marginBottom: 28 }}>
          <Title level={3} style={{ color: 'var(--screen-text, #e8e3ff)', marginBottom: 4 }}>
            智心人心理健康服务数据大屏
          </Title>
          <span style={{ color: 'var(--screen-muted, #8f8abb)', fontSize: 13 }}>
            全民心理健康普惠平台 · 实时数据一览（仅超级管理员可见）
          </span>
        </div>

        {/* 优化1：统计卡片可点击跳转对应功能页 */}
        <Row gutter={[20, 20]}>
          {[
            { title: '注册用户', value: stats?.total_users, icon: <TeamOutlined /> },
            { title: '咨询会话', value: stats?.total_sessions, icon: <MessageOutlined /> },
            { title: '对话消息', value: stats?.total_messages, icon: <CommentOutlined /> },
            { title: '知识文档', value: stats?.total_kb_docs, icon: <FileTextOutlined /> },
            { title: '危机事件', value: stats?.crisis_events, icon: <AlertOutlined /> },
            { title: '活跃用户', value: stats?.active_users, icon: <UserOutlined /> },
          ].map((item) => (
            <Col xs={12} sm={8} lg={4} key={item.title}>
              <Card
                hoverable
                style={cardStyle}
                styles={{ body: { padding: 20 } }}
                onClick={() => navigate(CARD_ROUTES[item.title] || '/dashboard')}
              >
                <Statistic
                  title={<span style={{ color: 'var(--screen-muted, #8f8abb)' }}>{item.title}（点击查看）</span>}
                  value={item.value ?? 0}
                  prefix={<span style={{ color: 'var(--screen-icon, #9d7bff)', marginRight: 8 }}>{item.icon}</span>}
                  valueStyle={{ color: 'var(--screen-text, #e8e3ff)', fontWeight: 'bold' }}
                />
              </Card>
            </Col>
          ))}
        </Row>

        <Row gutter={[20, 20]} style={{ marginTop: 20 }}>
          <Col xs={24} lg={14}>
            <Card
              title={<span style={{ color: 'var(--screen-card-title, #c9c1f2)' }}>近 14 天咨询趋势</span>}
              style={cardStyle}
              styles={{ body: { padding: 16, height: 320 } }}
            >
              <div ref={trendChart.ref} style={{ width: '100%', height: '100%' }} />
            </Card>
          </Col>
          <Col xs={24} lg={10}>
            <Card
              title={
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ color: 'var(--screen-card-title, #c9c1f2)' }}>用户情绪分布</span>
                  <Radio.Group
                    size="small"
                    value={emotionMode}
                    onChange={(e) => loadEmotion(e.target.value)}
                    optionType="button"
                    buttonStyle="solid"
                  >
                    <Radio.Button value="keyword">关键词</Radio.Button>
                    <Radio.Button value="semantic">语义</Radio.Button>
                  </Radio.Group>
                </div>
              }
              style={cardStyle}
              styles={{ body: { padding: 16, height: 320 } }}
            >
              <div ref={moodChart.ref} style={{ width: '100%', height: '100%' }} />
            </Card>
          </Col>
        </Row>

        {/* 用户群体 K-means 聚类图（风险关注群按档案审查 A-D 级细分）+ 用户查询喜好图（可下钻） */}
        <Row gutter={[20, 20]} style={{ marginTop: 20 }}>
          <Col xs={24} lg={14}>
            <Card
              title={<span style={{ color: 'var(--screen-card-title, #c9c1f2)' }}>用户群体分类（K-means 聚类 · 风险群按档案审查 A-D 级细分）</span>}
              style={cardStyle}
              styles={{ body: { padding: 16 } }}
            >
              {stats?.user_groups_b64 ? (
                <img
                  src={toImgSrc(stats.user_groups_b64)}
                  style={{ width: '100%', height: 'auto', objectFit: 'contain', display: 'block' }}
                  alt="用户群体分类（K-means 聚类）"
                />
              ) : (
                <div style={{ color: 'var(--screen-muted, #8f8abb)', textAlign: 'center', padding: '48px 0' }}>暂无数据</div>
              )}
              {/* 优化2：风险等级 A-D 分布标签（依据档案审查结论动态更新） */}
              {gradeDist.length > 0 && (
                <div style={{ marginTop: 12 }}>
                  <Text style={{ color: 'var(--screen-card-title, #c9c1f2)' }}>风险关注群分级（依据档案审查结论）：</Text>
                  <Space wrap size={8} style={{ marginTop: 8 }}>
                    {gradeDist.map((g) => (
                      <Tag key={g.grade} color={GRADE_COLORS[g.grade] || '#9d7bff'} style={{ fontSize: 13 }}>
                        {g.grade} 级 · {g.desc} · {g.count} 人
                      </Tag>
                    ))}
                  </Space>
                </div>
              )}
            </Card>
          </Col>
          <Col xs={24} lg={10}>
            <Card
              title={<span style={{ color: 'var(--screen-card-title, #c9c1f2)' }}>用户热点关注（点击分类下钻）</span>}
              style={cardStyle}
              styles={{ body: { padding: 16 } }}
            >
              {stats?.query_interests_b64 ? (
                <img
                  src={toImgSrc(stats.query_interests_b64)}
                  style={{ width: '100%', height: 'auto', objectFit: 'contain', display: 'block' }}
                  alt="用户热点关注"
                />
              ) : (
                <div style={{ color: 'var(--screen-muted, #8f8abb)', textAlign: 'center', padding: '48px 0' }}>暂无数据</div>
              )}
              {/* 优化2：分类下钻入口 - 固定4个热点分类 */}
              <div style={{ marginTop: 12 }}>
                <Text style={{ color: 'var(--screen-card-title, #c9c1f2)' }}>选择分类查看高频查询词：</Text>
                <Space wrap size={8} style={{ marginTop: 8 }}>
                  {['家庭矛盾', '交际困难', '工作强度', '学习压力'].map((cat) => (
                    <Tag.CheckableTag
                      key={cat}
                      checked={drillCategory === cat}
                      onChange={() => setDrillCategory(cat)}
                      style={{ fontSize: 13 }}
                    >
                      {cat}
                    </Tag.CheckableTag>
                  ))}
                </Space>
              </div>
            </Card>
          </Col>
        </Row>
      </div>

      {/* 优化2：查询喜好下钻 Modal */}
      <Modal
        title={`「${drillCategory}」分类 · 高频查询词（近 30 天）`}
        open={!!drillCategory}
        onCancel={() => setDrillCategory(null)}
        footer={null}
        width={520}
      >
        {drillWords.length === 0 ? (
          <Text type="secondary">该分类暂无命中数据</Text>
        ) : (
          <Table
            size="small"
            rowKey="word"
            dataSource={drillWords}
            pagination={false}
            columns={[
              { title: '关键词', dataIndex: 'word', key: 'word' },
              { title: '命中条数', dataIndex: 'count', key: 'count', sorter: (a: any, b: any) => a.count - b.count },
            ]}
          />
        )}
      </Modal>
    </Spin>
  )
}
