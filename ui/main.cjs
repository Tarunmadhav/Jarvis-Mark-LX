// Electron shell: one window onto the local backend. No Node access in the page.
const { app, BrowserWindow, session, shell } = require('electron')
const fs = require('fs')
const path = require('path')

const data = path.join(__dirname, '..', 'data')
const TOKEN = path.join(data, 'ui_token')

function backendUrl(again) {
  if (process.env.JARVIS_URL && !again) return process.env.JARVIS_URL
  const token = fs.readFileSync(TOKEN, 'utf8').trim()
  let port = 8765
  try {
    port = JSON.parse(fs.readFileSync(path.join(data, 'config.json'), 'utf8')).ui.port
  } catch {}
  return `http://127.0.0.1:${port}/#token=${token}`
}

app.commandLine.appendSwitch('force_high_performance_gpu') // laptops start on the slower chip otherwise
const first = app.requestSingleInstanceLock()
if (!first) app.exit() // quit() can get lost this early, and the copy then stays for ever
let win
app.on('second-instance', () => { // "open the screen" while it is already open
  if (!win) return
  if (win.isMinimized()) win.restore()
  win.show()
  win.focus()
})

app.whenReady().then(() => {
  if (!first) return
  const url = backendUrl()
  const origin = new URL(url).origin
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, done) => done(false))
  win = new BrowserWindow({
    icon: path.join(__dirname, '..', 'scripts', 'launcher', 'jarvis.ico'),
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
  fs.watchFile(TOKEN, { interval: 1000 }, (now) => { // written when JARVIS starts, removed when it ends
    if (!now.mtimeMs) return app.quit()
    setTimeout(() => win.isDestroyed() || win.loadURL(backendUrl(true)), 300) // it was restarted, so the old token is worthless
  })
})

app.on('window-all-closed', () => app.quit())
