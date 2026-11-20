import { View, Text, Button } from '@tarojs/components'
import './calendar.css'
import type { CalendarResponse } from '../types/calendar'

interface CalendarCardProps {
  data: CalendarResponse | null
  loading: boolean
  error: string
  onRetry: () => void
}

function formatTermDate(value: string): string {
  if (!/^\d{8}$/.test(value)) return value || '—'
  return `${value.slice(0, 4)}-${value.slice(4, 6)}-${value.slice(6, 8)}`
}

function CalendarSkeleton() {
  return (
    <View className='cal-skeleton'>
      <View className='cal-sk cal-sk-date' />
      <View className='cal-sk cal-sk-lunar' />
      <View className='cal-sk-row'>
        <View className='cal-sk cal-sk-chip' />
        <View className='cal-sk cal-sk-chip' />
        <View className='cal-sk cal-sk-chip' />
      </View>
      <View className='cal-sk-row'>
        <View className='cal-sk cal-sk-term' />
        <View className='cal-sk cal-sk-term' />
      </View>
      <View className='cal-sk cal-sk-block' />
      <View className='cal-sk-row'>
        {[0, 1, 2, 3, 4, 5].map((index) => (
          <View className='cal-sk cal-sk-zhi' key={index} />
        ))}
      </View>
    </View>
  )
}

export default function CalendarCard({ data, loading, error, onRetry }: CalendarCardProps) {
  if (error) {
    return (
      <View className='cal-card'>
        <View className='cal-state'>
          <Text className='cal-state-title'>日历数据加载失败</Text>
          <Text className='cal-state-detail'>{error}</Text>
          <Text className='cal-state-hint'>请确认 FastAPI 服务运行正常，且已安装 lunar_python 依赖。</Text>
          <Button className='cal-retry-btn' onClick={onRetry}>
            重试
          </Button>
        </View>
      </View>
    )
  }

  if (loading || !data) {
    return (
      <View className='cal-card'>
        <CalendarSkeleton />
      </View>
    )
  }

  const current = data.solar_term.current
  const next = data.solar_term.next

  return (
    <View className='cal-card'>
      <View className='cal-head'>
        <View className='cal-head-main'>
          <Text className='cal-date'>{data.gregorian.text}</Text>
          <Text className='cal-weekday'>{data.gregorian.weekday}</Text>
        </View>
        <View className='cal-lunar'>
          <Text className='cal-lunar-label'>农历</Text>
          <Text className='cal-lunar-value'>{data.lunar.text}</Text>
        </View>
      </View>

      <View className='cal-ganzhi'>
        <View className='cal-ganzhi-item'>
          <Text className='cal-ganzhi-label'>年</Text>
          <Text className='cal-ganzhi-value'>{data.ganzhi.year}</Text>
        </View>
        <View className='cal-ganzhi-item'>
          <Text className='cal-ganzhi-label'>月</Text>
          <Text className='cal-ganzhi-value'>{data.ganzhi.month}</Text>
        </View>
        <View className='cal-ganzhi-item'>
          <Text className='cal-ganzhi-label'>日</Text>
          <Text className='cal-ganzhi-value'>{data.ganzhi.day}</Text>
        </View>
      </View>

      <View className='cal-section'>
        <Text className='cal-section-title'>二十四节气</Text>
        <View className='cal-terms'>
          <View className='cal-term'>
            <Text className='cal-term-label'>当前</Text>
            <Text className='cal-term-name'>{current.name}</Text>
            <Text className='cal-term-date'>{formatTermDate(current.date)}</Text>
          </View>
          <Text className='cal-term-arrow'>→</Text>
          <View className='cal-term cal-term--next'>
            <Text className='cal-term-label'>下一节气</Text>
            <Text className='cal-term-name'>{next.name}</Text>
            <Text className='cal-term-date'>{formatTermDate(next.date)}</Text>
          </View>
        </View>
      </View>

      <View className='cal-zhi'>
        <View className='cal-zhi-head'>
          <Text className='cal-zhi-label'>今日轮值神煞</Text>
          <Text className='cal-zhi-name'>【{data.zhi_shen.text}】</Text>
        </View>
        {!!data.zhi_shen.advice && <Text className='cal-zhi-advice'>{data.zhi_shen.advice}</Text>}
      </View>

      <View className='cal-section'>
        <Text className='cal-section-title'>建除十二神煞</Text>
        <View className='cal-zhi-list'>
          {data.zhi_shen.all.map((name) => {
            const active = name === data.zhi_shen.current
            return (
              <View className={`cal-zhi-chip${active ? ' cal-zhi-chip--active' : ''}`} key={name}>
                <Text className='cal-zhi-char'>{name}</Text>
                {active && <Text className='cal-zhi-today'>今日</Text>}
              </View>
            )
          })}
        </View>
      </View>
    </View>
  )
}
