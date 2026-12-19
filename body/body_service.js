/**
 * Body service — the sensory/motor layer between Minecraft and the minds.
 *
 * One node process owns all the bodies (mineflayer bots). The Python
 * cognitive layer connects over a websocket and receives:
 *   - "digest"         periodic perception summaries (what the body senses)
 *   - "event"          discrete happenings (chat, damage, death, weather...)
 *   - "action_result"  outcome of a commanded action
 * and sends:
 *   - "spawn"      {name} — create a body
 *   - "command"    {bot, id, action:{type, ...}} — do something
 *
 * The body is deliberately dumb. It does not decide anything; it senses
 * and it moves. Everything interesting happens in the minds.
 */

const mineflayer = require('mineflayer')
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder')
const collectBlockPlugin = require('mineflayer-collectblock').plugin
const pvpPlugin = require('mineflayer-pvp').plugin
const { WebSocketServer } = require('ws')

const MC_HOST = process.env.MC_HOST || '127.0.0.1'
const MC_PORT = parseInt(process.env.MC_PORT || '25565')
const MC_VERSION = process.env.MC_VERSION || '1.21.4'
const WS_PORT = parseInt(process.env.BODY_WS_PORT || '8765')
const WS_HOST = process.env.BODY_WS_HOST || '127.0.0.1'
const DIGEST_INTERVAL = 2500
const VIEWER_BASE_PORT = process.env.VIEWER_BASE_PORT ? parseInt(process.env.VIEWER_BASE_PORT) : 3001
const MEMORY_LIMIT_MB = parseInt(process.env.BODY_MEMORY_LIMIT_MB || '3000')

setInterval(() => {
  const heapMb = process.memoryUsage().heapUsed / (1024 * 1024)
  if (heapMb > MEMORY_LIMIT_MB) {
    console.error(`[body] memory limit reached (${Math.round(heapMb)}MB); yielding to supervisor restart`)
    for (const body of bodies.values()) {
      try { body.bot.quit() } catch {}
    }
    setTimeout(() => process.exit(42), 1000)
  }
}, 30000).unref()

const wss = new WebSocketServer({ host: WS_HOST, port: WS_PORT })
const souls = new Set()  // python-side connections
const bodies = new Map() // name -> body record
const viewerIndexes = new Map() // name -> stable viewer index across re-embodiments

function viewerIndexFor(name) {
  if (!viewerIndexes.has(name)) viewerIndexes.set(name, viewerIndexes.size)
  return viewerIndexes.get(name)
}

function send(msg) {
  const s = JSON.stringify(msg)
  for (const ws of souls) {
    if (ws.readyState === 1) ws.send(s)
  }
}

wss.on('connection', (ws) => {
  souls.add(ws)
  console.log('[body] mind layer connected')
  ws.send(JSON.stringify({ type: 'hello', bodies: [...bodies.keys()] }))
  ws.on('close', () => souls.delete(ws))
  ws.on('message', async (raw) => {
    let msg
    try { msg = JSON.parse(raw) } catch { return }
    try {
      if (msg.type === 'spawn') {
        spawnBody(msg.name, msg.options || {})
      } else if (msg.type === 'command') {
        const body = bodies.get(msg.bot)
        if (!body) {
          send({ type: 'action_result', id: msg.id, bot: msg.bot, ok: false, detail: 'no such body' })
        } else {
          runAction(body, msg.id, msg.action || {})
        }
      }
    } catch (err) {
      console.error('[body] message handling error:', err.message)
    }
  })
})

// ---------------------------------------------------------------- bodies

function spawnBody(name, options) {
  if (bodies.has(name)) {
    send({ type: 'event', bot: name, event: { type: 'spawned', note: 'already exists' } })
    return
  }
  const bot = mineflayer.createBot({
    host: MC_HOST,
    port: MC_PORT,
    username: name,
    version: MC_VERSION,
    auth: 'offline',
  })
  bot.loadPlugin(pathfinder)
  bot.loadPlugin(collectBlockPlugin)
  bot.loadPlugin(pvpPlugin)

  const body = {
    viewerIndex: viewerIndexFor(name),
    name,
    bot,
    mcData: null,
    movements: null,
    currentAction: null,   // {id, type, action}
    spawned: false,
    digestTimer: null,
    reembodying: false,
  }
  bodies.set(name, body)

  bot.once('spawn', () => {
    body.mcData = require('minecraft-data')(bot.version)
    body.movements = new Movements(bot)
    body.movements.allowSprinting = true
    body.movements.canDig = true
    bot.pathfinder.setMovements(body.movements)
    body.spawned = true
    if (VIEWER_BASE_PORT) {
      try {
        const { mineflayer: viewer } = require('prismarine-viewer')
        const port = VIEWER_BASE_PORT + body.viewerIndex
        viewer(bot, { port, firstPerson: false, viewDistance: 4 })
        console.log(`[body] ${name} viewable at http://127.0.0.1:${port}`)
      } catch (err) {
        console.log(`[body] viewer unavailable for ${name}:`, err.message)
      }
    }
    console.log(`[body] ${name} has a body`)
    send({ type: 'event', bot: name, event: { type: 'spawned' } })
    startDigest(body)
  })

  bot.on('chat', (username, message) => {
    if (username === name) return  // own speech is not perception
    send({ type: 'event', bot: name, event: { type: 'chat', from: username, text: message } })
  })
  bot.on('whisper', (username, message) => {
    send({ type: 'event', bot: name, event: { type: 'whisper', from: username, text: message } })
  })
  bot.on('death', () => {
    send({ type: 'event', bot: name, event: { type: 'death' } })
    setTimeout(() => { try { bot.respawn() } catch {} }, 2000)
  })
  const reembody = (why) => {
    if (body.reembodying || bodies.get(name) !== body) return
    body.reembodying = true
    console.log(`[body] ${name} lost its body (${why}) — re-embodying in 5s`)
    stopDigest(body)
    body.spawned = false
    try { bot.quit() } catch {}
    bodies.delete(name)
    send({ type: 'event', bot: name, event: { type: 'disconnected', note: why } })
    setTimeout(() => { if (!bodies.has(name)) spawnBody(name, options) }, 5000)
  }
  bot.once('end', () => reembody('end'))
  bot.once('kicked', (reason) => {
    console.log(`[body] ${name} kicked:`, reason)
    send({ type: 'event', bot: name, event: { type: 'kicked', reason: String(reason).slice(0, 200) } })
    reembody('kicked')
  })
  bot.on('error', (err) => console.log(`[body] ${name} error:`, err.message))
  bot.on('respawn', () => {
    send({ type: 'event', bot: name, event: { type: 'respawned' } })
  })
  bot.on('entityHurt', (entity) => {
    if (entity === bot.entity) {
      send({ type: 'event', bot: name, event: { type: 'hurt', health: bot.health } })
    }
  })
  bot.on('rain', () => {
    send({ type: 'event', bot: name, event: { type: 'weather', raining: bot.isRaining, thunder: bot.thunderState > 0 } })
  })
  bot.on('wake', () => {
    send({ type: 'event', bot: name, event: { type: 'woke' } })
  })
}

// ---------------------------------------------------------------- perception

function stopDigest(body) {
  if (body.digestTimer) {
    clearInterval(body.digestTimer)
    body.digestTimer = null
  }
}

function startDigest(body) {
  stopDigest(body)
  body.digestTimer = setInterval(() => {
    if (!body.spawned) return
    try {
      send({ type: 'digest', bot: body.name, data: digest(body) })
    } catch (err) {
      // transient read errors mid-chunk-load are normal; skip the tick
    }
  }, DIGEST_INTERVAL)
}

function digest(body) {
  const bot = body.bot
  const pos = bot.entity.position
  const entities = []
  for (const id in bot.entities) {
    const e = bot.entities[id]
    if (!e || e === bot.entity) continue
    const d = e.position.distanceTo(pos)
    if (d > 24) continue
    entities.push({
      name: e.username || e.name || e.displayName || 'unknown',
      kind: e.type === 'player' ? 'player' : (e.kind || 'other'),
      type: e.type,
      distance: Math.round(d * 10) / 10,
    })
  }
  entities.sort((a, b) => a.distance - b.distance)

  const inv = {}
  for (const item of bot.inventory.items()) {
    inv[item.name] = (inv[item.name] || 0) + item.count
  }

  let lightLevel = null
  let blockBelow = null
  try {
    const here = bot.blockAt(pos)
    lightLevel = here ? here.light : null
    const below = bot.blockAt(pos.offset(0, -1, 0))
    blockBelow = below ? below.name : null
  } catch {}

  return {
    pos: { x: Math.round(pos.x * 10) / 10, y: Math.round(pos.y * 10) / 10, z: Math.round(pos.z * 10) / 10 },
    health: bot.health,
    food: bot.food,
    timeOfDay: bot.time ? bot.time.timeOfDay : null,
    day: bot.time ? bot.time.day : null,
    isDay: bot.time ? bot.time.isDay : null,
    raining: !!bot.isRaining,
    light: lightLevel,
    standingOn: blockBelow,
    inWater: !!bot.entity.isInWater,
    inventory: inv,
    nearbyEntities: entities.slice(0, 12),
    action: body.currentAction ? body.currentAction.type : null,
  }
}

// ---------------------------------------------------------------- actions

function interruptCurrent(body) {
  if (!body.currentAction) return
  try { body.bot.pathfinder.stop() } catch {}
  try { if (body.bot.collectBlock.cancelTask) body.bot.collectBlock.cancelTask() } catch {}
  try { body.bot.pvp.stop() } catch {}
  body.currentAction = null
}

function finishAction(body, id, type, ok, detail) {
  if (body.currentAction && body.currentAction.id === id) body.currentAction = null
  send({ type: 'action_result', id, bot: body.name, action: type, ok, detail: String(detail || '').slice(0, 300) })
}

function nearestEntity(body, name) {
  if (!name) return null
  const want = String(name).toLowerCase()
  let best = null
  let bestD = Infinity
  for (const id in body.bot.entities) {
    const e = body.bot.entities[id]
    if (!e || e === body.bot.entity) continue
    const en = (e.username || e.name || '').toLowerCase()
    if (en !== want && !en.includes(want)) continue
    const d = e.position.distanceTo(body.bot.entity.position)
    if (d < bestD) { best = e; bestD = d }
  }
  return best
}

function scanSurroundings(body, radius) {
  const bot = body.bot
  const center = bot.entity.position.floored()
  const notable = {}
  const boring = new Set(['air', 'cave_air', 'void_air', 'grass_block', 'dirt', 'stone', 'sand', 'water', 'snow', 'ice', 'gravel', 'short_grass', 'tall_grass', 'bedrock'])
  for (let dx = -radius; dx <= radius; dx += 2) {
    for (let dz = -radius; dz <= radius; dz += 2) {
      for (let dy = -3; dy <= 4; dy += 1) {
        const b = bot.blockAt(center.offset(dx, dy, dz))
        if (!b || boring.has(b.name)) continue
        if (!notable[b.name]) notable[b.name] = { x: b.position.x, y: b.position.y, z: b.position.z, count: 0 }
        notable[b.name].count++
      }
    }
  }
  return Object.entries(notable)
    .sort((a, b) => b[1].count - a[1].count)
    .slice(0, 15)
    .map(([name, info]) => ({ block: name, count: info.count, x: info.x, y: info.y, z: info.z }))
}

function withTimeout(promise, ms) {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error('could not complete — timed out or unreachable')), ms)),
  ])
}

async function runAction(body, id, action) {
  const bot = body.bot
  const type = action.type || 'none'
  if (!body.spawned) {
    return finishAction(body, id, type, false, 'body not spawned yet')
  }

  // speech and stillness do not interrupt physical activity; everything else does
  if (type !== 'say' && type !== 'none' && type !== 'ponder') {
    interruptCurrent(body)
    body.currentAction = { id, type, action }
  }

  const done = (ok, detail) => finishAction(body, id, type, ok, detail)

  try {
    switch (type) {
      case 'say':
        bot.chat(String(action.text || '').slice(0, 240))
        return done(true, 'spoken')
      case 'none':
      case 'ponder':
        return done(true, 'stillness')
      case 'stop':
        interruptCurrent(body)
        return done(true, 'stopped')

      case 'goto': {
        let goal
        if (action.target) {
          const target = nearestEntity(body, action.target)
          if (!target) return done(false, `cannot see ${action.target}`)
          goal = new goals.GoalNear(target.position.x, target.position.y, target.position.z, 2)
        } else {
          goal = new goals.GoalNear(Number(action.x), Number(action.y), Number(action.z), action.range || 1)
        }
        withTimeout(bot.pathfinder.goto(goal), 90000)
          .then(() => done(true, 'arrived'))
          .catch((err) => done(false, err.message))
        return
      }

      case 'follow': {
        const target = nearestEntity(body, action.name)
        if (!target) return done(false, `cannot see ${action.name}`)
        bot.pathfinder.setGoal(new goals.GoalFollow(target, 2), true)
        return done(true, `following ${action.name} — continues until you stop or act otherwise`)
      }

      case 'wander': {
        const pos = bot.entity.position
        const r = action.radius || 12
        const dx = Math.floor(Math.random() * r * 2) - r
        const dz = Math.floor(Math.random() * r * 2) - r
        const goal = new goals.GoalNear(pos.x + dx, pos.y, pos.z + dz, 2)
        withTimeout(bot.pathfinder.goto(goal), 45000)
          .then(() => done(true, 'arrived'))
          .catch((err) => done(false, err.message))
        return
      }

      case 'collect': {
        const blockName = String(action.block || '')
        const count = Math.min(8, Math.max(1, parseInt(action.count || 1)))
        const blockType = body.mcData.blocksByName[blockName]
        if (!blockType) return done(false, `no such block: ${blockName}`)
        const found = bot.findBlocks({ matching: blockType.id, maxDistance: 24, count })
        if (!found.length) return done(false, `no ${blockName} anywhere near`)
        const targets = found.map((p) => bot.blockAt(p)).filter(Boolean)
        withTimeout(bot.collectBlock.collect(targets, { ignoreNoPath: true }), 90000)
          .then(() => done(true, `collected ${blockName}`))
          .catch((err) => done(false, err.message))
        return
      }

      case 'craft': {
        const itemName = String(action.item || '')
        const count = Math.min(4, Math.max(1, parseInt(action.count || 1)))
        const itemType = body.mcData.itemsByName[itemName]
        if (!itemType) return done(false, `no such item: ${itemName}`)
        const tablePos = bot.findBlock({
          matching: body.mcData.blocksByName.crafting_table.id,
          maxDistance: 24,
        })
        const tableBlock = tablePos ? bot.blockAt(tablePos) : null
        const recipes = bot.recipesFor(itemType.id, null, count, tableBlock)
        if (!recipes.length) {
          const possible = bot.recipesFor(itemType.id, null, count, null).length > 0
          return done(false, possible ? 'needs a crafting table nearby' : 'missing ingredients or no such recipe')
        }
        withTimeout(bot.craft(recipes[0], count, tableBlock), 30000)
          .then(() => done(true, `crafted ${count}x ${itemName}`))
          .catch((err) => done(false, err.message))
        return
      }

      case 'give': {
        const target = nearestEntity(body, action.player)
        if (!target) return done(false, `cannot see ${action.player}`)
        const itemName = String(action.item || '')
        const count = Math.max(1, parseInt(action.count || 1))
        const held = bot.inventory.items().find((i) => i.name === itemName)
        if (!held) return done(false, `you don't have any ${itemName}`)
        withTimeout((async () => {
          const dist = target.position.distanceTo(bot.entity.position)
          if (dist > 4) {
            await bot.pathfinder.goto(new goals.GoalNear(target.position.x, target.position.y, target.position.z, 2))
          }
          await bot.lookAt(target.position.offset(0, 1, 0))
          const itemType = body.mcData.itemsByName[itemName]
          await bot.toss(itemType.id, null, Math.min(count, held.count))
        })(), 40000)
          .then(() => done(true, `gave ${itemName} to ${action.player}`))
          .catch((err) => done(false, err.message))
        return
      }

      case 'equip': {
        const itemName = String(action.item || '')
        const held = bot.inventory.items().find((i) => i.name === itemName)
        if (!held) return done(false, `you don't have any ${itemName}`)
        bot.equip(held, 'hand')
          .then(() => done(true, `holding ${itemName}`))
          .catch((err) => done(false, err.message))
        return
      }

      case 'eat': {
        const foodNames = body.mcData.foodsByName ? Object.keys(body.mcData.foodsByName) : []
        const foodItem = bot.inventory.items().find((i) => foodNames.includes(i.name))
        if (!foodItem) return done(false, 'no food in inventory')
        withTimeout((async () => {
          await bot.equip(foodItem, 'hand')
          await bot.consume()
        })(), 15000)
          .then(() => done(true, `ate ${foodItem.name}`))
          .catch((err) => done(false, err.message))
        return
      }

      case 'attack': {
        const target = nearestEntity(body, action.name)
        if (!target) return done(false, `cannot see ${action.name}`)
        bot.pvp.attack(target)
        setTimeout(() => done(true, `fighting ${action.name}`), 500)
        return
      }

      case 'sleep': {
        const bedBlock = bot.findBlock({
          matching: (b) => b && b.name && b.name.endsWith('_bed'),
          maxDistance: 24,
        })
        if (!bedBlock) return done(false, 'no bed nearby')
        const bedPos = bedBlock.position
        withTimeout((async () => {
          if (bot.entity.position.distanceTo(bedPos) > 3) {
            await bot.pathfinder.goto(new goals.GoalNear(bedPos.x, bedPos.y, bedPos.z, 2))
          }
          const freshBed = bot.blockAt(bedPos)
          if (!freshBed || !freshBed.name || !freshBed.name.endsWith('_bed')) {
            throw new Error('bed is no longer there')
          }
          await bot.sleep(freshBed)
        })(), 30000)
          .then(() => done(true, 'fell asleep'))
          .catch((err) => done(false, err.message))
        return
      }

      case 'place': {
        const blockName = String(action.block || '')
        const held = bot.inventory.items().find((i) => i.name === blockName)
        if (!held) return done(false, `you don't have any ${blockName}`)
        withTimeout((async () => {
          await bot.equip(held, 'hand')
          const pos = bot.entity.position
          const yaw = bot.entity.yaw
          const Vec3 = require('vec3').Vec3
          const feetY = Math.floor(pos.y)
          // scan candidate columns around the bot, preferring where it faces.
          // for each column find the highest solid block whose top is free —
          // that is a placeable surface. grass and plants do not count as solid,
          // and a target spot occupied by grass counts as free (it is replaced).
          const replaceable = (b) => !b || b.name === 'air' || b.boundingBox === 'empty'
          const solid = (b) => b && b.boundingBox === 'block'
          const fx = -Math.sin(yaw), fz = Math.cos(yaw)
          const candidates = []
          for (const dist of [1, 2]) {
            candidates.push([Math.round(pos.x + fx * dist), Math.round(pos.z + fz * dist)]) // facing first
          }
          for (let dx = -1; dx <= 1; dx++) {
            for (let dz = -1; dz <= 1; dz++) {
              candidates.push([Math.round(pos.x) + dx, Math.round(pos.z) + dz])
            }
          }
          let placed = false
          for (const [cx, cz] of candidates) {
            for (let y = feetY + 1; y >= feetY - 3; y--) {
              const base = bot.blockAt(new Vec3(cx, y, cz))
              const above = bot.blockAt(new Vec3(cx, y + 1, cz))
              if (!solid(base)) continue
              if (!replaceable(above)) continue
              // do not bury ourselves: never place exactly where we stand
              if (cx === Math.round(pos.x) && cz === Math.round(pos.z) && y + 1 >= feetY) continue
              try {
                await bot.placeBlock(base, new Vec3(0, 1, 0))
                placed = true
                break
              } catch (_) { /* try the next candidate */ }
            }
            if (placed) break
          }
          if (!placed) throw new Error('no placeable surface within reach — move to flatter open ground')
        })(), 15000)
          .then(() => done(true, `placed ${blockName}`))
          .catch((err) => done(false, err.message))
        return
      }

      case 'examine': {
        const notable = scanSurroundings(body, 10)
        send({ type: 'event', bot: body.name, event: { type: 'examine_result', detail: notable } })
        return done(true, 'looked carefully around')
      }

      case 'lookAt': {
        const target = nearestEntity(body, action.name)
        if (!target) return done(false, `cannot see ${action.name}`)
        bot.lookAt(target.position.offset(0, 1.6, 0))
          .then(() => done(true, `looking at ${action.name}`))
          .catch((err) => done(false, err.message))
        return
      }

      case 'drop': {
        const itemName = String(action.item || '')
        const count = Math.max(1, parseInt(action.count || 1))
        const itemType = body.mcData.itemsByName[itemName]
        if (!itemType) return done(false, `no such item: ${itemName}`)
        withTimeout(bot.toss(itemType.id, null, count), 10000)
          .then(() => done(true, `dropped ${count}x ${itemName}`))
          .catch((err) => done(false, err.message))
        return
      }

      default:
        return done(false, `unknown action type: ${type}`)
    }
  } catch (err) {
    return done(false, err.message)
  }
}

console.log(`[body] body service listening on ws://${WS_HOST}:${WS_PORT}, minecraft at ${MC_HOST}:${MC_PORT} (${MC_VERSION})`)
