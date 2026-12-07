import { useCallback, useEffect, useRef, useState } from 'react'
import Taro from '@tarojs/taro'
import { View, Text, Button, Image } from '@tarojs/components'
import './insight.css'
import qrImage from '../../assets/miniapp-qr.jpg'
import BoardLadder from '../../insight/BoardLadder'
import MarketCard from '../../insight/MarketCard'
import ThemeCompare from '../../insight/ThemeCompare'
import { fetchDisplayMode, fetchInsight } from '../../services/api'
import { useDataSourceLimits } from '../../hooks/useDataSource'
import type { InsightResponse } from '../../types/insight'

const POLICE = (process.env.TARO_APP_POLICE || '').trim()
const REPO_URL = 'https://github.com/woodcutterbpi-ui/stock-public'

function formatDate(value?: string | null): string {
  if (!value || !/^\d{8}$/.test(value)) return '—'
  return `${value.slice(0, 4)}-${value.slice(4, 6)}-${value.slice(6, 8)}`
}

export default function InsightPage() {
  const [data, setData] = useState<InsightResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [modeAllowed, setModeAllowed] = useState(false)
  const requestId = useRef(0)
  const { page_refresh_ms, batch_interval_seconds } = useDataSourceLimits()

  useEffect(() => {
    let cancelled = false
    fetchDisplayMode()
      .then((nextMode) => {
        if (cancelled) return
        if (nextMode === 'insight') {
          setModeAllowed(true)
        } else {
          Taro.redirectTo({ url: '/pages/index/index' })
        }
      })
      .catch(() => {
        if (!cancelled) setModeAllowed(true)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const load = useCallback(async (silent = false) => {
    const id = ++requestId.current
    if (!silent) {
      setLoading(true)
      setError('')
    }
    try {
      const result = await fetchInsight('latest')
      if (id === requestId.current) {
        setData(result)
        setError('')
      }
    } catch (err) {
      if (id === requestId.current && !silent) {
        setError(err instanceof Error ? err.message : String(err))
      }
    } finally {
      if (id === requestId.current && !silent) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (modeAllowed) load()
  }, [load, modeAllowed])

  useEffect(() => {
    if (!modeAllowed) return
    const tick = () => {
      if (document.visibilityState === 'visible') load(true)
    }
    const timer = window.setInterval(tick, page_refresh_ms)
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [load, modeAllowed, page_refresh_ms])

  const initialLoading = loading && !data

  if (!modeAllowed) {
    return (
      <View className='ins-page'>
        <View className='ins-inner' />
      </View>
    )
  }

  return (
    <View className='ins-page'>
      <View className='ins-inner'>
        <View className='ins-hero'>
          <View className='ins-hero-top'>
            <View />
            <View className='ins-hero-actions'>
              <a className='ins-admin-link' href='/local-app/login.html'>本地页面登录 ›</a>
              <Text className='ins-date'>{formatDate(data?.date)}</Text>
            </View>
          </View>
          <View className='ins-hero-head'>
            <View className='ins-brand'>
              <View className='ins-brand-mark'>观</View>
              <View>
                <Text className='ins-title'>今日历 · 数据观察</Text>
                <Text className='ins-subtitle'>市场活跃度 · 题材统计</Text>
                <Text className='ins-subtitle'>
                  页面每 {Math.max(1, Math.round(page_refresh_ms / 1000))} 秒刷新 · 后台批次每{' '}
                  {Math.round(batch_interval_seconds)} 秒更新（交易时段）
                </Text>
              </View>
            </View>
            <View className='ins-hero-foot'>
              <View className='ins-repo'>
                <Text>开源地址：</Text>
                <a href={REPO_URL} target='_blank' rel='noreferrer'>
                  {REPO_URL}
                </a>
              </View>
              <Image className='ins-qr' src={qrImage} mode='aspectFit' />
            </View>
          </View>
        </View>

        <View className='ins-disclaimer'>
          <Text>
            本页仅对公开市场数据进行统计整理与可视化，所有指标均为历史数据的派生统计，不构成任何证券或金融产品的投资建议、推荐或收益承诺。数据可能延迟或存在误差，过往表现不代表未来收益。市场有风险，投资需谨慎。
          </Text>
        </View>

        {error && (
          <View className='ins-state'>
            <Text className='ins-state-title'>{data ? '刷新失败' : '观察数据加载失败'}</Text>
            <Text className='ins-state-detail'>{error}</Text>
            <Button className='ins-state-btn' onClick={() => load()}>
              重试
            </Button>
          </View>
        )}

        {data && (
          <>
            <View className='ins-top'>
              <View className='ins-col'>
                <MarketCard market={data.market} loading={initialLoading} />
              </View>
              <View className='ins-col ins-col--board'>
                <BoardLadder data={data.boards} loading={initialLoading} />
              </View>
            </View>
            <ThemeCompare
              themes={data.themes}
              dates={data.dates}
              loading={initialLoading}
              otherCount={data.other_count}
            />
            <Text className='ins-foot'>
              数据日期 {formatDate(data.date)} · 配置版本 {data.config_version} · 接口 /api/insight
            </Text>
            {POLICE ? (
              <Text
                className='ins-foot ins-foot-icp'
                onClick={() => window.open('https://beian.mps.gov.cn/', '_blank')}
              >
                {POLICE}
              </Text>
            ) : null}
          </>
        )}

        {!data && initialLoading && (
          <>
            <View className='ins-top'>
              <View className='ins-col'>
                <MarketCard market={null} loading />
              </View>
              <View className='ins-col ins-col--board'>
                <BoardLadder data={null} loading />
              </View>
            </View>
            <ThemeCompare themes={[]} dates={[]} loading otherCount={0} />
          </>
        )}
      </View>
    </View>
  )
}
