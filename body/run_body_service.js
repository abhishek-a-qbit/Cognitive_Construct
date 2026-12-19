/**
 * Supervisor for body_service.js.
 *
 * Mineflayer bodies are memory-heavy. If the worker exhausts its heap or is
 * killed, this small parent process brings it back instead of letting the
 * whole embodied world silently end.
 */

const { spawn } = require('child_process')
const path = require('path')

const workerPath = path.join(__dirname, 'body_service.js')
let child = null
let stopping = false
let restarts = 0

function startWorker() {
  child = spawn(process.execPath, [workerPath], {
    stdio: 'inherit',
    env: process.env,
  })

  child.on('exit', (code, signal) => {
    if (stopping) process.exit(code || 0)
    restarts += 1
    const delay = Math.min(10000, 1500 * restarts)
    console.error(`[body-supervisor] worker exited (code ${code}, signal ${signal}); restarting in ${delay}ms`)
    setTimeout(startWorker, delay)
  })
}

function stop() {
  stopping = true
  if (child && !child.killed) child.kill()
  setTimeout(() => process.exit(0), 1000).unref()
}

process.on('SIGINT', stop)
process.on('SIGTERM', stop)

startWorker()
