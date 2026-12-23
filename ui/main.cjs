// Electron shell: one window onto the local backend. No Node access in the page.
const { app, BrowserWindow, session, shell } = require('electron')
const fs = require('fs')
const path = require('path')

function backendUrl() {
  if (process.env.JARVIS_URL) return process.env.JARVIS_URL
  const data = path.join(__dirname, '..', 'data')
  const token = fs.readFileSync(path.join(data, 'ui_token'), 'utf8').trim()
  let port = 8765
  try {
    port = JSON.parse(fs.readFileSync(path.join(data, 'config.json'), 'utf8')).ui.port
  } catch {}
  return `http://127.0.0.1:${port}/#token=${token}`
}

app.commandLine.appendSwitch('force_high_performance_gpu') // laptops start on the slower chip otherwise
if (!app.requestSingleInstanceLock()) app.quit()

app.whenReady().then(() => {
  const url = backendUrl()
  const origin = new URL(url).origin
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, done) => done(false))
  const win = new BrowserWindow({
    width: 1500,
    height: 920,
    minWidth: 1000,
    minHeight: 680,
    backgroundColor: '#02060c',
    autoHideMenuBar: true,
    title: 'JARVIS HUD',
    webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false },
  })
  win.webContents.setWindowOpenHandler(({ url: target }) => {
    if (target.startsWith('https://')) shell.openExternal(target)
    return { action: 'deny' }
  })
  win.webContents.on('will-navigate', (event, target) => {
    if (new URL(target).origin !== origin) event.preventDefault()
  })
  win.loadURL(url)
})

app.on('window-all-closed', () => app.quit())
