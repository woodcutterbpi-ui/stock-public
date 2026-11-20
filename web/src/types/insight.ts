import type { CalendarResponse } from './calendar'

export interface SentimentComponents {
  涨停数: number | null
  跌停数: number | null
  炸板数: number | null
  炸板率: number | null
  昨日涨停数: number | null
  晋级数: number | null
  晋级率: number | null
  昨日涨停溢价: number | null
  正收益占比: number | null
}

export interface SentimentPoint extends SentimentComponents {
  date: string
  score: number | null
  level: string | null
}

export interface MarketInsight {
  date: string
  score: number | null
  level: string | null
  components: SentimentComponents
  series: SentimentPoint[]
}

export interface ThemeHistoryPoint {
  date: string
  强度: number | null
  评分: number | null
}

export interface ThemeMetric {
  题材: string
  排名: number
  涨停数: number
  最高板: number
  连板高度和: number
  评分: number | null
  强度: number | null
  动能: number | null
  加速度: number | null
  持续力: number | null
  样本天数: number
  history: ThemeHistoryPoint[]
  其它?: boolean
}

export interface BoardStock {
  name: string
  stat: string
}

export interface BoardLevel {
  board: number
  count: number
  stocks: BoardStock[]
}

export interface BoardLadderData {
  total: number
  max_board: number
  max_count: number
  levels: BoardLevel[]
}

export interface InsightResponse {
  date: string
  config_version: string
  dates: string[]
  calendar: CalendarResponse | null
  calendar_error: string | null
  market: MarketInsight | null
  boards: BoardLadderData
  themes: ThemeMetric[]
  other_count: number
}

export type ThemeSortKey = '强度' | '动能' | '加速度' | '持续力'
