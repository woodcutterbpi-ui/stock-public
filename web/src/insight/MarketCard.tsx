import { View, Text } from '@tarojs/components'
import './market.css'
import type { MarketInsight } from '../types/insight'

interface MarketCardProps {
  market: MarketInsight | null
  loading: boolean
}

function fmt(value: number | null | undefined, digits = 1): string {
  return value == null ? '—' : value.toFixed(digits)
}

function fmtSigned(value: number | null | undefined): string {
  if (value == null) return '—'
  return value > 0 ? `+${value.toFixed(2)}` : value.toFixed(2)
}

function dateLabel(value: string): string {
  return `${value.slice(4, 6)}-${value.slice(6, 8)}`
}

const LEVEL_LABELS: Record<string, string> = {
  亢奋: '高活跃',
  偏强: '较高',
  中性: '中性',
  偏弱: '较低',
  冰点: '低活跃',
}

function levelLabel(level: string | null | undefined): string {
  return level ? LEVEL_LABELS[level] || level : '—'
}

function levelClass(level: string | null | undefined): string {
  switch (level) {
    case '亢奋':
      return 'hot'
    case '偏强':
      return 'warm'
    case '中性':
      return 'neutral'
    case '偏弱':
      return 'weak'
    case '冰点':
      return 'cold'
    default:
      return 'none'
  }
}

function Skeleton() {
  return (
    <View className='mkt-card'>
      <View className='mkt-head'>
        <View>
          <View className='mkt-sk mkt-sk-title' />
          <View className='mkt-sk mkt-sk-sub' />
        </View>
        <View className='mkt-sk mkt-sk-score' />
      </View>
      <View className='mkt-chart'>
        {[0, 1, 2, 3, 4, 5, 6].map((index) => (
          <View className='mkt-col' key={index}>
            <View className='mkt-sk mkt-sk-label' />
            <View className='mkt-sk mkt-sk-bar' />
            <View className='mkt-sk mkt-sk-date' />
          </View>
        ))}
      </View>
      <View className='mkt-chips'>
        {[0, 1, 2, 3, 4].map((index) => (
          <View className='mkt-sk mkt-sk-chip' key={index} />
        ))}
      </View>
    </View>
  )
}

export default function MarketCard({ market, loading }: MarketCardProps) {
  if (loading) return <Skeleton />

  if (!market) {
    return (
      <View className='mkt-card'>
        <View className='mkt-head'>
          <View>
            <Text className='mkt-title'>市场活跃度</Text>
            <Text className='mkt-sub'>自定义统计 · 最近 7 个交易日</Text>
          </View>
        </View>
        <View className='mkt-empty'>
          <Text className='mkt-empty-title'>活跃度数据暂缺</Text>
          <Text className='mkt-empty-text'>
            请在后端运行 python3 sentiment.py --date YYYYMMDD --days 7
          </Text>
        </View>
      </View>
    )
  }

  const score = market.score
  const series = market.series
  const components = market.components

  return (
    <View className='mkt-card'>
      <View className='mkt-head'>
        <View>
          <Text className='mkt-title'>市场活跃度</Text>
          <Text className='mkt-sub'>
            自定义统计 · 最近 {series.length || 7} 个交易日
          </Text>
        </View>
        <View className='mkt-score-box'>
          <Text className='mkt-score'>{fmt(score)}</Text>
          <Text className={`mkt-level mkt-level--${levelClass(market.level)}`}>
            {levelLabel(market.level)}
          </Text>
        </View>
      </View>

      {series.length > 0 ? (
        <View className='mkt-chart'>
          {series.map((point, index) => {
            const height = point.score == null ? 4 : Math.round(8 + (point.score / 100) * 56)
            const today = index === series.length - 1
            return (
              <View className='mkt-col' key={point.date}>
                <Text className='mkt-point'>{fmt(point.score)}</Text>
                <View className='mkt-bar-wrap'>
                  <View
                    className={`mkt-bar mkt-bar--${levelClass(point.level)}`}
                    style={{ height: `${height}px` }}
                  />
                </View>
                <Text className={`mkt-date${today ? ' mkt-date--today' : ''}`}>
                  {dateLabel(point.date)}
                </Text>
              </View>
            )
          })}
        </View>
      ) : (
        <View className='mkt-empty'>
          <Text className='mkt-empty-title'>暂无历史活跃度序列</Text>
          <Text className='mkt-empty-text'>请先运行 sentiment.py 回填最近七个交易日</Text>
        </View>
      )}

      <View className='mkt-chips'>
        <View className='mkt-chip'>
          <Text className='mkt-chip-label'>涨停</Text>
          <Text className='mkt-chip-value'>{components.涨停数 ?? '—'}</Text>
        </View>
        <View className='mkt-chip'>
          <Text className='mkt-chip-label'>跌停</Text>
          <Text className='mkt-chip-value'>{components.跌停数 ?? '—'}</Text>
        </View>
        <View className='mkt-chip'>
          <Text className='mkt-chip-label'>炸板率</Text>
          <Text className='mkt-chip-value'>
            {components.炸板率 == null ? '—' : `${fmt(components.炸板率)}%`}
          </Text>
        </View>
        <View className='mkt-chip'>
          <Text className='mkt-chip-label'>昨涨停溢价</Text>
          <Text
            className={`mkt-chip-value ${
              components.昨日涨停溢价 == null
                ? ''
                : components.昨日涨停溢价 > 0
                  ? 'mkt-up'
                  : components.昨日涨停溢价 < 0
                    ? 'mkt-down'
                    : ''
            }`}
          >
            {fmtSigned(components.昨日涨停溢价)}%
          </Text>
        </View>
        <View className='mkt-chip'>
          <Text className='mkt-chip-label'>晋级率</Text>
          <Text className='mkt-chip-value'>
            {components.晋级率 == null ? '—' : `${fmt(components.晋级率)}%`}
          </Text>
        </View>
      </View>

      <Text className='mkt-note'>
        活跃度 = 涨停 25% + 跌停 15% + 封板质量 15% + 昨涨停溢价 25% + 晋级率 20%，0–100。仅为历史数据的派生统计，不构成投资建议或预测。
      </Text>
    </View>
  )
}
