import axios from 'axios'
import { message } from 'antd'

// 循环依赖规避：request.ts 不直接 import store，通过延迟读取 localStorage + 自定义事件
const request = axios.create({
  baseURL: '/api/v1',
  timeout: 120000,
})

request.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('zxr-token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
	 if (config.data instanceof FormData) {
      delete config.headers['Content-Type']
    } else if (!config.headers['Content-Type']) {
      config.headers['Content-Type'] = 'application/json'
    }
    return config
  },
  (error) => Promise.reject(error)
)

function forceLogout(msg: string) {
  localStorage.removeItem('zxr-token')
  localStorage.removeItem('zxr-refresh')
  message.error(msg || '登录已过期，请重新登录')
  if (!window.location.pathname.includes('/login')) {
    window.location.href = '/login'
  }
}

request.interceptors.response.use(
  (response) => {
    const data = response.data
    if (response.config.responseType === 'blob' || typeof data === 'string') {
      return data
    }
    if (data && typeof data === 'object' && 'code' in data) {
      if (data.code === 0 || data.code === 200) {
        return data.data !== undefined ? data.data : data
      }
      if (data.code === 40101 || data.code === 40102 || data.code === 401) {
        forceLogout(data.message)
        return Promise.reject(new Error(data.message || 'Unauthorized'))
      }
      message.error(data.message || '请求失败')
      return Promise.reject(new Error(data.message || 'Request failed'))
    }
    return data
  },
  (error) => {
    const status = error.response?.status
    const data = error.response?.data
    const code = data?.code
    const isAuthReq =
      error.config?.url?.includes('/auth/login') || error.config?.url?.includes('/auth/refresh-token')
    if (!isAuthReq && (code === 40101 || code === 40102 || status === 401)) {
      forceLogout(data?.message || data?.detail || '登录已过期，请重新登录')
    } else {
      message.error(data?.message || data?.detail || error.message || '网络错误')
    }
    return Promise.reject(error)
  }
)

export default request
