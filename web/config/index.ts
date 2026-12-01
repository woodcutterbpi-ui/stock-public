import { defineConfig, type UserConfigExport } from '@tarojs/cli'
import TsconfigPathsPlugin from 'tsconfig-paths-webpack-plugin'
import devConfig from './dev'
import prodConfig from './prod'

// H5 默认使用相对路径 /api/...，由 devServer 代理或生产反向代理处理。
// 生产环境可用 TARO_APP_API_BASE 在构建时覆盖 API 源，例如：
//   TARO_APP_API_BASE=https://api.example.com npm run build:h5
const DEFAULT_API_BASE = ''
const APP_API_BASE = (process.env.TARO_APP_API_BASE || DEFAULT_API_BASE).trim()

// 公安备案信息通过构建期注入，源码不留真实备案号（public 快照无需改动）。
// 今日历 / 数据观察两个 H5 页脚共用。
//   TARO_APP_POLICE=沪公网安备00000000000号 npm run build:h5
const APP_POLICE = (process.env.TARO_APP_POLICE || '').trim()

// https://taro-docs.jd.com/docs/next/config#defineconfig-辅助函数
export default defineConfig<'webpack5'>(async (merge) => {
  const baseConfig: UserConfigExport<'webpack5'> = {
    projectName: 'web',
    date: '2026-10-25',
    designWidth: 750,
    deviceRatio: {
      640: 2.34 / 2,
      750: 1,
      375: 2,
      828: 1.81 / 2
    },
    sourceRoot: 'src',
    outputRoot: 'dist/h5',
    plugins: [
      "@tarojs/plugin-generator"
    ],
    defineConstants: {
      'process.env.TARO_APP_API_BASE': JSON.stringify(APP_API_BASE),
      'process.env.TARO_APP_POLICE': JSON.stringify(APP_POLICE)
    },
    copy: {
      patterns: [
      ],
      options: {
      }
    },
    framework: 'react',
    compiler: 'webpack5',
    cache: {
      enable: false // Webpack 持久化缓存配置，建议开启。默认配置请参考：https://docs.taro.zone/docs/config-detail#cache
    },
    h5: {
      publicPath: '/',
      staticDirectory: 'static',
      output: {
        filename: 'js/[name].[hash:8].js',
        chunkFilename: 'js/[name].[chunkhash:8].js'
      },
      miniCssExtractPluginOption: {
        ignoreOrder: true,
        filename: 'css/[name].[hash].css',
        chunkFilename: 'css/[name].[chunkhash].css'
      },
      postcss: {
        pxtransform: {
          enable: false // 数据看板使用固定 px，避免 H5 rem 缩放导致桌面端字号失真
        },
        autoprefixer: {
          enable: true,
          config: {}
        },
        cssModules: {
          enable: false, // 默认为 false，如需使用 css modules 功能，则设为 true
          config: {
            namingPattern: 'module', // 转换模式，取值为 global/module
            generateScopedName: '[name]__[local]___[hash:base64:5]'
          }
        }
      },
      devServer: {
        host: '0.0.0.0',
        port: 10086,
        allowedHosts: 'all',
        proxy: {
          '/api': {
            // 开发代理走本机后端
            target: 'http://127.0.0.1:8000',
            changeOrigin: true
          }
        }
      },
      webpackChain(chain) {
        chain.resolve.plugin('tsconfig-paths').use(TsconfigPathsPlugin)
      }
    },
  }


  if (process.env.NODE_ENV === 'development') {
    // 本地开发构建配置（不混淆压缩）
    return merge({}, baseConfig, devConfig)
  }
  // 生产构建配置（默认开启压缩混淆等）
  return merge({}, baseConfig, prodConfig)
})
