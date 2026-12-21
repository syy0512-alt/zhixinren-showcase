export interface PostSseCallbacks {
  onChunk?: (data: any) => void
  onDone?: (meta?: any) => void
  onError?: (error: any) => void
}

export interface PostSseReturn {
  cancel: () => void
}

const decoder = new TextDecoder('utf-8')

/**
 * POST + JSON body 的 SSE 流式请求（AI 咨询流式回复）。
 * 每行 "data: {...}" 被解析后交给 onChunk；type=done 的 payload 携带 meta 传给 onDone。
 */
export function postSse(
  url: string,
  body: any,
  token: string,
  callbacks: PostSseCallbacks
): PostSseReturn {
  const controller = new AbortController()
  let buffer = ''
  let lastMeta: any = undefined
  let cancelled = false

  const { onChunk, onDone, onError } = callbacks

  async function run() {
    try {
      const resp = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(body),
        signal: controller.signal,
      })

      if (!resp.ok || !resp.body) {
        const msg = await resp.text().catch(() => '')
        throw new Error(`HTTP ${resp.status}${msg ? ': ' + msg.slice(0, 200) : ''}`)
      }

      const reader = resp.body.getReader()
      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        const text = decoder.decode(value, { stream: true })
        buffer += text

        let idx: number
        while ((idx = buffer.indexOf('\n')) !== -1) {
          const rawLine = buffer.slice(0, idx)
          buffer = buffer.slice(idx + 1)
          const line = rawLine.replace(/\r$/, '')
          if (!line) continue

          if (line.startsWith('data:')) {
            const payload = line.slice(5).trimStart()
            if (!payload || payload === '[DONE]') continue
            try {
              const parsed = JSON.parse(payload)
              if (parsed && typeof parsed === 'object' && parsed.type === 'done') {
                lastMeta = parsed
              } else if (parsed && typeof parsed === 'object' && parsed.__meta) {
                lastMeta = parsed.__meta
              } else {
                onChunk?.(parsed)
              }
            } catch {
              onChunk?.(payload)
            }
          }
        }
      }

      if (!cancelled) onDone?.(lastMeta)
    } catch (e: any) {
      if (cancelled || e?.name === 'AbortError') {
        // silent
      } else {
        onError?.(e)
      }
    }
  }

  run()

  return {
    cancel: () => {
      cancelled = true
      try {
        controller.abort()
      } catch (_e) {
        // ignore
      }
    },
  }
}
