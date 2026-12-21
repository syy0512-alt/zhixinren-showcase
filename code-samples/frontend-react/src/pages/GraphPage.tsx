import { useEffect, useRef, useState } from 'react'
import { Button, Card, Empty, Select, Space, Spin, Typography } from 'antd'
import { NodeIndexOutlined, ExpandOutlined } from '@ant-design/icons'
import * as echarts from 'echarts'
import { getGraphData } from '@/api/platform'

const { Title, Text } = Typography

// 实体类型 → 中文图例名 / 颜色（药物=暖橙 疾病=玫红 疗法=青绿 症状=蓝紫）
const TYPE_META: Record<string, { name: string; color: string }> = {
  drug: { name: '药物', color: '#ffa940' },
  disease: { name: '疾病', color: '#eb2f96' },
  therapy: { name: '疗法', color: '#36cfc9' },
  symptom: { name: '症状', color: '#597ef7' },
}

// 已知类型固定顺序，未知类型追加在后（MySQL 降级数据可能是中文分类名）
const TYPE_ORDER = ['drug', 'disease', 'therapy', 'symptom']

export default function GraphPage() {
  const chartRef = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)
  const [loading, setLoading] = useState(true)
  const [raw, setRaw] = useState<any>(null)
  const [empty, setEmpty] = useState(false)
  const [filterType, setFilterType] = useState<string | undefined>()
  const [types, setTypes] = useState<string[]>([])
  const [fitView, setFitView] = useState(true)

  useEffect(() => {
    getGraphData()
      .then((data: any) => {
        setRaw(data)
        render(data)
        // n2: 渲染完成后自动适配视图，确保所有节点可见
        setTimeout(() => {
          chart.current?.dispatchAction({ type: 'restore' })
          chart.current?.resize()
          // 强制重新布局，确保节点分布均匀
          if (chart.current) {
            const option = chart.current.getOption()
            if (option.series && option.series[0]) {
              option.series[0].force = {
                repulsion: 2000,
                edgeLength: [200, 400],
                gravity: 0.01,
                layoutAnimation: true,
                friction: 0.6,
              }
              chart.current.setOption(option)
            }
          }
        }, 800)
      })
      .catch(() => setEmpty(true))
      .finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const onResize = () => chart.current?.resize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  // n3: 用 ResizeObserver 监听容器尺寸变化，解决 Spin 包裹导致 ECharts 高度只渲染 100px 的问题
  useEffect(() => {
	const el = chartRef.current?.parentElement
    if (!el) return
	let raf = 0
    const ro = new ResizeObserver(() => {
	  cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => chart.current?.resize())
    })
    ro.observe(el)
    return () => {
      cancelAnimationFrame(raf)
      ro.disconnect()
	}
  }, [])
  const typeName = (t: string) => TYPE_META[t]?.name || t

  const render = (data: any, filter?: string) => {
    if (!chartRef.current) return
    const nodesRaw: any[] = data?.nodes || []
    const edgesRaw: any[] = data?.edges || []
    if (!nodesRaw.length) {
      setEmpty(true)
      chart.current?.clear()
      return
    }
    setEmpty(false)
    if (!chart.current) {
      chart.current = echarts.init(chartRef.current)
    }

    // 图例顺序：已知类型在前（仅保留数据中出现的），未知类型追加
    const present = TYPE_ORDER.filter((t) => nodesRaw.some((n) => n.category === t))
    const extra = Array.from(
      new Set(nodesRaw.map((n) => n.category as string).filter((c) => !TYPE_META[c]))
    )
    const allTypes = [...present, ...extra]
    setTypes(allTypes)
    const indexOf = (t: string) => allTypes.indexOf(t)
    const colors = allTypes.map((t) => TYPE_META[t]?.color || '#8c8c8c')

    // 节点：id/名称/分类下标，symbolSize 25~55 随度数（size）增长
    let nodes = nodesRaw.map((n: any) => ({
      id: String(n.id ?? n.label),
      name: String(n.label ?? n.id),
      category: indexOf(n.category),
      symbolSize: 25 + Math.min(30, Math.max(0, (Number(n.size) || 1) - 1) * 6),
      value: `${typeName(n.category)} · ${Number(n.size) || 0} 条关联`,
    }))
    let links = edgesRaw.map((e: any) => ({
      source: String(e.source),
      target: String(e.target),
      label: e.label || '',
      value: e.label || '',
    }))

    // 分类过滤：保留该类型节点及其一跳邻居
    if (filter) {
      const fi = indexOf(filter)
      const keep = new Set(nodes.filter((n: any) => n.category === fi).map((n: any) => n.id))
      links.forEach((l: any) => {
        if (keep.has(l.source)) keep.add(l.target)
        if (keep.has(l.target)) keep.add(l.source)
      })
      nodes = nodes.filter((n: any) => keep.has(n.id))
      const ids = new Set(nodes.map((n: any) => n.id))
      links = links.filter((l: any) => ids.has(l.source) && ids.has(l.target))
    }

    chart.current.setOption(
      {
        backgroundColor: 'transparent',
        color: colors,
        tooltip: {
          formatter: (p: any) => {
            if (p.dataType === 'edge') {
              return `${p.data.source} <b>${p.data.label}</b> ${p.data.target}`
            }
            return `<b>${p.name}</b><br/>${p.value || ''}`
          },
        },
        legend: {
          data: allTypes.map((t) => typeName(t)),
          textStyle: { color: '#888' },
          top: 8,
        },
        series: [
          {
            type: 'graph',
            layout: 'force',
            roam: true,
            draggable: true,
            data: nodes,
            links,
            categories: allTypes.map((t) => ({ name: typeName(t) })),
            label: { show: true, position: 'right', color: '#555', fontSize: 11 },
            edgeLabel: {
              show: true,
              fontSize: 10,
              color: '#999',
              formatter: (p: any) => p.data?.label || '',
            },
            edgeSymbol: ['none', 'arrow'],
            lineStyle: { color: '#c9c1f2', curveness: 0.15, width: 1.2 },
            emphasis: {
              focus: 'adjacency',
              lineStyle: { width: 3, color: '#7c5cff' },
            },
            force: {
              repulsion: fitView ? 5000 : 1500,
              edgeLength: fitView ? [250, 600] : [100, 220],
              gravity: fitView ? 0.005 : 0.03,
              layoutAnimation: true,
              friction: 0.4,
            },
          },
        ],
      },
      true
    )
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 20 }}>
        <Title level={4} style={{ margin: 0 }}>
          <NodeIndexOutlined /> 心理健康知识图谱
        </Title>
        <Space>
<Button
            icon={<ExpandOutlined />}
            type={fitView ? 'primary' : 'default'}
            onClick={() => {
              setFitView(!fitView)
              if (raw) render(raw, filterType)
            }}
          >
            {fitView ? '聚合布局' : '显示全貌'}
          </Button>
          <Select
            allowClear
            placeholder="按类型过滤"
            style={{ width: 180 }}
            value={filterType}
            onChange={(v) => {
              setFilterType(v)
              if (raw) render(raw, v)
            }}
            options={types.map((t) => ({ value: t, label: typeName(t) }))}
          />
        </Space>
      </div>
            <Card
        className="zxr-card"
        styles={{ body: { padding: 0, height: 800, position: 'relative' } }}
      >
        {empty && !loading ? (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%' }}>
            <Empty description="暂无图谱数据，请先运行图谱构建脚本" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          </div>
        ) : (
          <div ref={chartRef} style={{ width: '100%', height: '100%' }} />
        )}
        {loading && (
          <div
            style={{
              position: 'absolute',
              inset: 0,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              background: 'rgba(255,255,255,0.6)',
              zIndex: 10,
            }}
          >
            <Spin tip="图谱加载中..." />
          </div>
        )}
      </Card>
      <Text type="secondary" style={{ fontSize: 12, marginTop: 8, display: 'block' }}>
        拖拽节点可调整布局 · 滚轮缩放 · 悬停查看实体类型与关系 · 点击图例可筛选类型 · 点击“显示全貌”展开全部节点
      </Text>
    </div>
  )
}
