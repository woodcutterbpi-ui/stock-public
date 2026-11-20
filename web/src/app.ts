import { PropsWithChildren } from 'react'
import { useLaunch } from '@tarojs/taro'

// H5 基础样式（html/body/* 等 DOM 选择器）。
require('./app.css')

function App({ children }: PropsWithChildren<any>) {
  useLaunch(() => {
    console.log('App launched.')
  })

  // children 是将要会渲染的页面
  return children
}
  


export default App
