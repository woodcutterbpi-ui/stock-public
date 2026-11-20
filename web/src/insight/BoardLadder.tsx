import { View, Text } from '@tarojs/components'
import './board.css'
import type { BoardLadderData } from '../types/insight'

interface BoardLadderProps {
  data: BoardLadderData | null
  loading: boolean
}

const CN_NUMBERS = ['零', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十']

function cnNumber(value: number): string {
  return value >= 0 && value <= 10 ? CN_NUMBERS[value] : String(value)
}

interface LadderRow {
  label: string
  count: number
}

function ladderRows(data: BoardLadderData): LadderRow[] {
  const counts = new Map(data.levels.map((level) => [level.board, level.count]))
  const rows: LadderRow[] = []
  for (let board = data.max_board + 1; board >= 2; board -= 1) {
    rows.push({
      label: `${cnNumber(board - 1)}进${cnNumber(board)}`,
      count: counts.get(board) ?? 0,
    })
  }
  rows.push({ label: '首板', count: counts.get(1) ?? 0 })
  return rows
}

function Skeleton() {
  return (
    <View className='brd-card'>
      <View className='brd-sk brd-sk-title' />
      <View className='brd-sk brd-sk-hero' />
      {[0, 1, 2, 3, 4].map((index) => (
        <View className='brd-sk-row' key={index}>
          <View className='brd-sk brd-sk-label' />
          <View className='brd-sk brd-sk-bar' />
        </View>
      ))}
    </View>
  )
}

export default function BoardLadder({ data, loading }: BoardLadderProps) {
  if (loading) return <Skeleton />

  if (!data || data.total === 0) {
    return (
      <View className='brd-card'>
        <View className='brd-head'>
          <Text className='brd-title'>涨停分布</Text>
          <Text className='brd-sub'>暂无连板数据</Text>
        </View>
        <View className='brd-empty'>
          <Text className='brd-empty-title'>暂无可统计的涨停股</Text>
          <Text className='brd-empty-text'>请先运行 strongest_theme.py 生成当日涨停数据。</Text>
        </View>
      </View>
    )
  }

  const rows = ladderRows(data)
  const scale = Math.max(...rows.map((row) => row.count), 1)

  return (
    <View className='brd-card'>
      <View className='brd-head'>
        <View className='brd-title-box'>
          <Text className='brd-title'>涨停分布</Text>
          <Text className='brd-sub'>今日涨停 {data.total} 只</Text>
        </View>
        <Text className='brd-sub'>按连板高度统计</Text>
      </View>

      <View className='brd-top'>
        <View className='brd-top-num'>
          {data.max_board}
          <Text className='brd-top-unit'>板</Text>
        </View>
        <View className='brd-top-main'>
          <Text className='brd-top-label'>最高板 · {data.max_count} 只</Text>
        </View>
      </View>

      <View className='brd-ladder'>
        {rows.map((row) => (
          <View className='brd-row' key={row.label}>
            <Text className='brd-label'>{row.label}</Text>
            <View className='brd-track'>
              <View
                className='brd-fill'
                style={{ width: `${(row.count / scale) * 100}%` }}
              />
            </View>
            <Text className='brd-count'>{row.count}</Text>
          </View>
        ))}
      </View>

      <Text className='brd-note'>
        首板 = 今日首次涨停；N进M = 今日连板数达到 M 的个股数。以上均为历史数据统计，不构成投资建议。
      </Text>
    </View>
  )
}
