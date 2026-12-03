type WebView = {
  postMessage: (value: string) => void
  addEventListener: (type: 'message', listener: (event: MessageEvent) => void) => void
  removeEventListener: (type: 'message', listener: (event: MessageEvent) => void) => void
}

function desktopWebView() {
  return (window as Window & { chrome?: { webview?: WebView } }).chrome?.webview
}

export function canBrowseFolders() {
  return Boolean(desktopWebView())
}

export async function browsePdmsFolder(): Promise<string> {
  const webview = desktopWebView()
  if (!webview) return ''
  const id = crypto.randomUUID()
  const prefix = `pdms-folder:${id}:`
  return new Promise((resolve, reject) => {
    const onMessage = (event: MessageEvent) => {
      if (typeof event.data !== 'string' || !event.data.startsWith(prefix)) return
      webview.removeEventListener('message', onMessage)
      resolve(event.data.slice(prefix.length))
    }
    webview.addEventListener('message', onMessage)
    try {
      webview.postMessage(`pick-pdms-folder:${id}`)
    } catch (error) {
      webview.removeEventListener('message', onMessage)
      reject(error)
    }
  })
}
