export type DisplayMode = 'calendar' | 'insight'

export interface DisplayModeResponse {
  mode: DisplayMode
}

export interface SolarTerm {
  name: string
  date: string
}

export interface CalendarResponse {
  date: string
  gregorian: {
    text: string
    weekday: string
  }
  lunar: {
    text: string
    month: string
    day: string
    leap: boolean
  }
  ganzhi: {
    year: string
    month: string
    day: string
    text: string
  }
  solar_term: {
    current: SolarTerm
    next: SolarTerm
  }
  zhi_shen: {
    current: string
    text: string
    index: number
    advice: string
    all: string[]
  }
}
