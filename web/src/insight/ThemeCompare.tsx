import { useMemo, useState } from 'react'
import { View, Text } from '@tarojs/components'
import './theme-compare.css'
import type { ThemeMetric, ThemeSortKey } from '../types/insight'

interface ThemeCompareProps {
  themes: ThemeMetric[]
  dates: string[]
  loading: boolean
  otherCount: number
}

const SORT_LABELS: Record<ThemeSortKey, string> = {
  强度: '相对强度',
  动能: '日变化',
  加速度: '变化差',
  持续力: '昨表现',
}

function fmt(value: number | null | undefined, digits = 1): string {
  return value == null ? '—' : value.toFixed(digits)
}

function fmtSigned(value: number | null | undefined): string {
  if (value == null) return '—'
  return value > 0 ? `+${value.toFixed(1)}` : value.toFixed(1)
}

function toneClass(value: number | null | undefined): string {
  if (value == null || value === 0) return ''
  return value > 0 ? 'cmp-up' : 'cmp-down'
}

function persistClass(value: number | null | undefined): string {
  if (value == null) return ''
  if (value >= 60) return 'cmp-up'
  if (value <= 30) return 'cmp-down'
  return ''
}

function strengthWidth(value: number | null | undefined): number {
  if (value == null) return 0
  return Math.max(0, Math.min(100, value))
}

function heatBucket(value: number | null | undefined): string {
  if (value == null) return 'none'
  if (value >= 80) return 'l4'
  if (value >= 60) return 'l3'
  if (value >= 40) return 'l2'
  if (value >= 20) return 'l1'
  return 'l0'
}

function dateLabel(value: string): string {
  return `${value.slice(4, 6)}-${value.slice(6, 8)}`
}

function sortThemes(themes: ThemeMetric[], key: ThemeSortKey): ThemeMetric[] {
  return [...themes].sort((left, right) => {
    const a = left[key]
    const b = right[key]
    if (a == null && b == null) return left.排名 - right.排名
    if (a == null) return 1
    if (b == null) return -1
    if (b !== a) return b - a
    return left.排名 - right.排名
  })
}

function Skeleton() {
  return (
    <View className='cmp-card'>
      <View className='cmp-head'>
        <View className='cmp-sk cmp-sk-title' />
      </View>
      {[0, 1, 2, 3, 4].map((index) => (
        <View className='cmp-skeleton-row' key={index}>
          <View className='cmp-sk cmp-sk-name' />
          <View className='cmp-sk cmp-sk-bar' />
          <View className='cmp-sk cmp-sk-metric' />
          <View className='cmp-sk cmp-sk-metric' />
          <View className='cmp-sk cmp-sk-metric' />
        </View>
      ))}
    </View>
  )
}

export default function ThemeCompare({ themes, dates, loading, otherCount }: ThemeCompareProps) {
  const [sortKey, setSortKey] = useState<ThemeSortKey>('强度')
  const sorted = useMemo(() => sortThemes(themes, sortKey), [themes, sortKey])
  const ranked = useMemo(
    () => [...themes].sort((left, right) => left.排名 - right.排名),
    [themes],
  )

  if (loading) return <Skeleton />

  if (!themes.length) {
    return (
      <View className='cmp-card'>
        <View className='cmp-head'>
          <View>
            <Text className='cmp-title'>题材统计对比</Text>
          </View>
        </View>
        <View className='cmp-empty'>
          <Text className='cmp-empty-title'>暂无题材数据</Text>
          <Text className='cmp-empty-text'>请先在管理端配置题材，或刷新当日数据。</Text>
        </View>
      </View>
    )
  }

  // 后端在没有任何可见题材时只返回一条「其它」行，此时不展示强度走势。
  if (themes.every((theme) => theme.其它)) {
    const other = themes[0]
    return (
      <View className='cmp-card'>
        <View className='cmp-head'>
          <View className='cmp-title-box'>
            <Text className='cmp-title'>题材统计对比</Text>
          </View>
        </View>
        <View className='cmp-table'>
          <View className='cmp-row cmp-row--head'>
            <View className='cmp-theme'>
              <Text className='cmp-head-label'>题材</Text>
            </View>
            <View className='cmp-strength'>
              <Text className='cmp-head-label'>{SORT_LABELS['强度']}</Text>
            </View>
            <Text className='cmp-metric'>{SORT_LABELS['动能']}</Text>
            <Text className='cmp-metric'>{SORT_LABELS['加速度']}</Text>
            <Text className='cmp-metric'>{SORT_LABELS['持续力']}</Text>
          </View>
          <View className='cmp-item'>
            <View className='cmp-row'>
              <View className='cmp-theme'>
                <Text className='cmp-name'>其它</Text>
              </View>
              <View className='cmp-strength'>
                <View className='cmp-bar-track' />
                <Text className='cmp-value'>—</Text>
              </View>
              <Text className='cmp-metric'>—</Text>
              <Text className='cmp-metric'>—</Text>
              <Text className='cmp-metric'>—</Text>
            </View>
            <Text className='cmp-meta'>
              涨停 {other.涨停数} · 最高 {other.最高板}板 · 高度和 {other.连板高度和}
            </Text>
          </View>
        </View>
        <Text className='cmp-other'>未配置题材，全部涨停股归入其它，不计入强度排名</Text>
      </View>
    )
  }

  return (
    <>
      <View className='cmp-card'>
        <View className='heat heat--card'>
          <Text className='heat-title'>近 {dates.length} 日相对强度走势</Text>
          <View className='heat-row heat-row--head'>
            <Text className='heat-theme'>题材</Text>
            {dates.map((date, index) => (
              <Text
                className={`heat-date${index === dates.length - 1 ? ' heat-date--today' : ''}`}
                key={date}
              >
                {dateLabel(date)}
              </Text>
            ))}
          </View>
          {ranked.map((theme) => (
            <View className='heat-row' key={theme.题材}>
              <Text className='heat-theme'>{theme.题材}</Text>
              {dates.map((date, index) => {
                const point = theme.history.find((item) => item.date === date)
                const value = point?.强度 ?? null
                const today = index === dates.length - 1
                return (
                  <View
                    className={`heat-cell heat-cell--${heatBucket(value)}${
                      today ? ' heat-cell--today' : ''
                    }`}
                    key={date}
                  >
                    <Text className='heat-value'>{value == null ? '—' : Math.round(value)}</Text>
                  </View>
                )
              })}
            </View>
          ))}
          <Text className='heat-note'>
            相对强度 = 100 × 题材评分 ÷ 当日最大题材评分（每日最强题材 = 100）；题材评分 =
            3×涨停数 + 5×最高板（封顶 3 板）+ 1×连板高度和 + 0.01×合计热度，与题材排名评分同口径。日变化 =
            近两日相对强度环比均值；变化差 = 日变化之差；昨表现 = 昨日涨停股今日表现综合值。— 表示当日样本不足。以上均为历史数据统计，不构成投资建议或收益预测。
          </Text>
        </View>
      </View>

      <View className='cmp-card'>
        <View className='cmp-head'>
          <View className='cmp-title-box'>
            <Text className='cmp-title'>题材统计对比</Text>
          </View>
        </View>

        <View className='cmp-table'>
          <View className='cmp-row cmp-row--head'>
            <View className='cmp-theme'>
              <Text className='cmp-head-label'>题材</Text>
            </View>
            <View className='cmp-strength'>
              <Text
                className={`cmp-head-label cmp-sort${
                  sortKey === '强度' ? ' cmp-sort--active' : ''
                }`}
                onClick={() => setSortKey('强度')}
              >
                {SORT_LABELS['强度']}
              </Text>
            </View>
            <Text
              className={`cmp-metric cmp-sort${sortKey === '动能' ? ' cmp-sort--active' : ''}`}
              onClick={() => setSortKey('动能')}
            >
              {SORT_LABELS['动能']}
            </Text>
            <Text
              className={`cmp-metric cmp-sort${sortKey === '加速度' ? ' cmp-sort--active' : ''}`}
              onClick={() => setSortKey('加速度')}
            >
              {SORT_LABELS['加速度']}
            </Text>
            <Text
              className={`cmp-metric cmp-sort${sortKey === '持续力' ? ' cmp-sort--active' : ''}`}
              onClick={() => setSortKey('持续力')}
            >
              {SORT_LABELS['持续力']}
            </Text>
          </View>

          {sorted.map((theme) => (
            <View className='cmp-item' key={theme.题材}>
              <View className='cmp-row'>
                <View className='cmp-theme'>
                  <Text className='cmp-name'>{theme.题材}</Text>
                </View>
                <View className='cmp-strength'>
                  <View className='cmp-bar-track'>
                    <View
                      className='cmp-bar'
                      style={{ width: `${strengthWidth(theme.强度)}%` }}
                    />
                  </View>
                  <Text className='cmp-value'>{fmt(theme.强度)}</Text>
                </View>
                <Text className={`cmp-metric ${toneClass(theme.动能)}`}>
                  {fmtSigned(theme.动能)}
                </Text>
                <Text className={`cmp-metric ${toneClass(theme.加速度)}`}>
                  {fmtSigned(theme.加速度)}
                </Text>
                <Text className={`cmp-metric ${persistClass(theme.持续力)}`}>
                  {fmt(theme.持续力)}
                </Text>
              </View>
              <Text className='cmp-meta'>
                涨停 {theme.涨停数} · 最高 {theme.最高板}板 · 高度和 {theme.连板高度和} · 样本{' '}
                {theme.样本天数}/{dates.length}
              </Text>
            </View>
          ))}
        </View>

        {otherCount > 0 && (
          <Text className='cmp-other'>其它未归类 {otherCount} 只，不计入强度排名</Text>
        )}
      </View>
    </>
  )
}
