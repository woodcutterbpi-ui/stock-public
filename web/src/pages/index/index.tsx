import { useCallback, useEffect, useRef, useState } from 'react'
import Taro from '@tarojs/taro'
import { View, Text, Button } from '@tarojs/components'
import './index.css'
import type { CalendarResponse } from '../../types/calendar'
import type { InsightResponse } from '../../types/insight'
import { fetchCalendar, fetchDisplayMode, fetchInsight } from '../../services/api'
import CalendarCard from '../../calendar/CalendarCard'
import BoardLadder from '../../insight/BoardLadder'
import MarketCard from '../../insight/MarketCard'

const POLICE = (process.env.TARO_APP_POLICE || '').trim()

export default function Index() {
  const [modeError, setModeError] = useState('')
  const [calData, setCalData] = useState<CalendarResponse | null>(null)
  const [calLoading, setCalLoading] = useState(true)
  const [calError, setCalError] = useState('')
  const [insight, setInsight] = useState<InsightResponse | null>(null)
  const [insightLoading, setInsightLoading] = useState(false)
  const requestSeq = useRef(0)

  const loadCalendar = useCallback(async () => {
    const seq = requestSeq.current + 1
    requestSeq.current = seq
    setCalError('')
    setCalLoading(true)
    setInsightLoading(true)

    const [calendarResult, insightResult] = await Promise.allSettled([
      fetchCalendar(),
      fetchInsight('latest')
    ])
    if (seq !== requestSeq.current) return

    if (calendarResult.status === 'fulfilled') {
      setCalData(calendarResult.value)
    } else {
      setCalError(
        calendarResult.reason instanceof Error
          ? calendarResult.reason.message
          : String(calendarResult.reason)
      )
    }
    setInsight(insightResult.status === 'fulfilled' ? insightResult.value : null)
    setCalLoading(false)
    setInsightLoading(false)
  }, [])

  const bootstrap = useCallback(async () => {
    const seq = requestSeq.current + 1
    requestSeq.current = seq
    setModeError('')

    try {
      const nextMode = await fetchDisplayMode()
      if (seq !== requestSeq.current) return
      if (nextMode === 'insight') {
        Taro.redirectTo({ url: '/pages/insight/insight' }).catch((err) => {
          if (seq === requestSeq.current) {
            setModeError(err instanceof Error ? err.message : String(err))
          }
        })
        return
      }
      await loadCalendar()
    } catch (err) {
      if (seq !== requestSeq.current) return
      setModeError(err instanceof Error ? err.message : String(err))
    }
  }, [loadCalendar])

  useEffect(() => {
    bootstrap()
    return () => {
      requestSeq.current += 1
    }
  }, [bootstrap])

  const handleCalendarRefresh = () => {
    if (calLoading) return
    bootstrap()
  }

  const calendarHint = calData
    ? `${calData.gregorian.text} · ${calData.lunar.text}`
    : modeError
      ? '读取展示模式失败'
      : '加载中…'

  return (
    <View className='page'>
      <View className='page-inner'>
        <View className='hero'>
          <View className='hero-head'>
            <View className='brand'>
              <View className='brand-mark'>历</View>
              <View>
                <Text className='hero-title'>今日历</Text>
                <Text className='hero-subtitle'>公历 · 农历 · 节气 · 干支 · 建除十二神</Text>
              </View>
            </View>
            <View className='hero-actions'>
              <Text className='hero-chip'>{calData ? calData.date : '加载中'}</Text>
            </View>
          </View>

          <View className='toolbar'>
            <View className='date-field'>
              <Text className='field-label'>今日</Text>
              <Text className='cal-hero-date'>{calendarHint}</Text>
            </View>
            <Button
              className={`refresh-btn${calLoading ? ' is-loading' : ''}`}
              onClick={handleCalendarRefresh}
            >
              {calLoading ? '更新中…' : '刷新'}
            </Button>
          </View>
        </View>

        {modeError ? (
          <View className='board-card'>
            <View className='state state--error'>
              <Text className='state-title'>展示模式加载失败</Text>
              <Text className='state-detail'>{modeError}</Text>
              <Text className='state-hint'>重试将重新读取展示模式；展示模式正常后即可加载今日历。</Text>
              <Button className='retry-btn' onClick={bootstrap}>
                重试
              </Button>
            </View>
          </View>
        ) : (
          <>
            <CalendarCard
              data={calData}
              loading={calLoading}
              error={calError}
              onRetry={bootstrap}
            />
            <View className='cal-board'>
              <View className='cal-board-col'>
                <MarketCard market={insight?.market ?? null} loading={insightLoading} />
              </View>
              <View className='cal-board-col'>
                <BoardLadder data={insight?.boards ?? null} loading={insightLoading} />
              </View>
            </View>
          </>
        )}

        <View className='page-foot'>
          <Text>数据接口：/api/calendar · /api/insight · 建除十二神按月建推算</Text>
          {POLICE ? (
            <Text
              className='page-foot-icp'
              onClick={() => window.open('https://beian.mps.gov.cn/', '_blank')}
            >
              {POLICE}
            </Text>
          ) : null}
        </View>
      </View>
    </View>
  )
}
