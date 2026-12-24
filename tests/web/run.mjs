// The browser tracker, built and used the way a visitor would.
//
// usage: node run.mjs [folder for screenshots]      about 20 seconds
//
// Builds the static folder, serves it from a subfolder of a plain web server,
// and drives it with real clicks and keys in its own headless Chrome with a
// temporary profile. Needs Node 22 and Chrome; CHROME names another binary. Also
// builds the first published version from git, to test bringing its data along.
import { execFile, spawn } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { dirname, extname, join, normalize } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { promisify } from 'node:util'
import { gunzipSync } from 'node:zlib'

const root = join(dirname(fileURLToPath(import.meta.url)), '../..')
const chrome = process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const shots = process.argv[2]
const tmp = mkdtempSync(join(tmpdir(), 'prime-web.'))
const site = join(tmp, 'site')
let passed = 0, failed = 0
const ok = (what, good, detail = '') => {
  good ? passed++ : failed++
  console.log(good ? 'ok  ' : 'FAIL', what, good ? '' : '| ' + JSON.stringify(detail)?.slice(0, 500))
}
const nap = ms => new Promise(r => setTimeout(r, ms))

// ---- A plain static server ----
// `odd` lets a test stand in for a slow or broken host, and `folder` for one
// that publishes another version at the same address.
const kinds = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.sql': 'text/plain', '.gz': 'application/gzip' }
function serve(odd = () => {}) {
  const seen = [], host = { folder: site, seen }
  const server = createServer((q, a) => {
    const path = new URL(q.url, 'http://x').pathname
    const name = normalize(path.replace(/^\/demo\//, '') || 'index.html')
    const file = join(host.folder, name)
    seen.push(`${q.method} ${path}`)
    if (odd(name, a, file)) return
    if (!path.startsWith('/demo/') || name.startsWith('..') || !existsSync(file) || !statSync(file).isFile()) {
      seen.push(`404 ${path}`)
      return a.writeHead(404).end('no')
    }
    a.writeHead(200, { 'Content-Type': kinds[extname(name)] ?? 'text/plain' }).end(readFileSync(file))
  })
  return new Promise(r => server.listen(0, '127.0.0.1', () => r(Object.assign(host, { server, url: `http://127.0.0.1:${server.address().port}/demo/` }))))
}

// ---- Chrome ----
let browser, socket
const calls = new Map(), asked = [], trouble = []
let n = 0
function cdp(method, params = {}, sessionId) {
  return new Promise((yes, no) => {
    calls.set(++n, [yes, no])
    socket.send(JSON.stringify({ id: n, method, params, sessionId }))
  })
}
async function startChrome() {
  browser = spawn(chrome, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${join(tmp, 'profile')}`, '--no-first-run',
    '--no-default-browser-check', '--disable-extensions', '--host-resolver-rules=MAP evil.example 127.0.0.1', '--disable-background-networking', '--disable-component-update', '--disable-sync', 'about:blank'], { stdio: 'ignore' })
  const file = join(tmp, 'profile/DevToolsActivePort')
  for (let i = 0; !existsSync(file) || !readFileSync(file, 'utf8').includes('\n'); i++) {
    if (i > 200) throw new Error('Chrome did not start')
    await nap(50)
  }
  const [port, path] = readFileSync(file, 'utf8').split('\n')
  socket = new WebSocket(`ws://127.0.0.1:${port}${path}`)
  await new Promise((yes, no) => { socket.onopen = yes; socket.onerror = no })
  socket.onmessage = ({ data }) => {
    const m = JSON.parse(data)
    if (m.id) {
      const [yes, no] = calls.get(m.id)
      calls.delete(m.id)
      m.error ? no(new Error(m.error.message)) : yes(m.result)
    } else if (m.method === 'Target.attachedToTarget') {
      // Workers too, or their requests and messages would go unseen.
      const s = m.params.sessionId
      if (m.params.targetInfo.type !== 'page') watch(s).then(() => cdp('Runtime.runIfWaitingForDebugger', {}, s)).catch(() => {})
    } else if (m.method === 'Network.requestWillBeSent') asked.push(m.params.request.url)
    else if (m.method === 'Runtime.exceptionThrown') trouble.push(m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text)
    else if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning', 'assert'].includes(m.params.type)) trouble.push(m.params.args.map(a => a.value ?? a.description).join(' '))
    else if (m.method === 'Log.entryAdded' && ['error', 'warning'].includes(m.params.entry.level)) trouble.push(`${m.params.entry.text} ${m.params.entry.url ?? ''}`)
    else if (m.method === 'Page.javascriptDialogOpening') cdp('Page.handleJavaScriptDialog', { accept: true }, m.sessionId)
  }
}
async function watch(s) {
  await Promise.all([cdp('Runtime.enable', {}, s), cdp('Network.enable', {}, s), cdp('Log.enable', {}, s).catch(() => {}),
    cdp('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: true, flatten: true }, s).catch(() => {})])
}

class Tab {
  static async open(url, width = 1440, height = 900) {
    const t = new Tab()
    const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' })
    t.target = targetId
    t.s = (await cdp('Target.attachToTarget', { targetId, flatten: true })).sessionId
    await watch(t.s)
    await cdp('Page.enable', {}, t.s)
    await t.size(width, height)
    if (url) await cdp('Page.navigate', { url }, t.s)
    return t
  }
  size(width, height) { return cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 600 }, this.s) }
  close() { return cdp('Target.closeTarget', { targetId: this.target }) }
  async run(code) {
    const r = await cdp('Runtime.evaluate', { expression: `(() => { const doc = document.getElementById('app')?.contentDocument; ${code} })()`, returnByValue: true, awaitPromise: true, userGesture: true }, this.s)
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text)
    return r.result.value
  }
  async until(what, code, ms = 20000) {
    for (const end = Date.now() + ms; Date.now() < end; await nap(15)) if (await this.run(code).catch(() => false)) return true
    ok(`waited for: ${what}`, false, await this.run(`return document.body.innerText + ' / ' + doc?.body?.innerText`).catch(String))
    throw new Error('gave up waiting for ' + what)
  }
  ready() { return this.until('the tracker', `return !document.getElementById('app').hidden && !!doc.querySelector('main')`) }
  text() { return this.run(`return doc.body.innerText`) }
  titles() { return this.run(`return [...doc.querySelectorAll('.what > a')].map(a => a.textContent)`) }
  // A real click in the middle of the element, in the frame or the page around it.
  async click(find, how = {}) {
    const [x, y] = await this.run(`
      const inside = ${find}, e = inside; if (!e) throw new Error('nothing to click: ' + ${JSON.stringify(find)});
      e.scrollIntoView({ block: 'center' });
      const r = e.getClientRects()[0], f = e.ownerDocument === document ? { x: 0, y: 0 } : document.getElementById('app').getBoundingClientRect();
      return [f.x + r.x + r.width / 2, f.y + r.y + r.height / 2]`)
    for (const type of ['mousePressed', 'mouseReleased']) await cdp('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1, ...how }, this.s)
  }
  async type(selector, text) {
    await this.run(`const e = doc.querySelector(${JSON.stringify(selector)}); e.focus(); e.select()`)
    await cdp('Input.insertText', { text }, this.s)
  }
  async key(key, code = key, keyCode = 0, text) {
    await cdp('Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode: keyCode, text }, this.s)
    await cdp('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode: keyCode }, this.s)
  }
  async shot(name) {
    if (!shots) return
    const { data } = await cdp('Page.captureScreenshot', { format: 'png' }, this.s)
    writeFileSync(join(shots, name + '.png'), Buffer.from(data, 'base64'))
  }
}
const link = word => `[...doc.querySelectorAll('a')].find(a => a.textContent.trim() === ${JSON.stringify(word)})`
const move = (title, word) => `[...doc.querySelectorAll('.issue')].find(i => i.querySelector('a').textContent === ${JSON.stringify(title)})?.querySelector('.moves button${word ? '' : ':last-child'}')`

// ---- The tests ----

async function everyday(host) {
  const began = Date.now()
  const t = await Tab.open(host.url)
  await t.until('a loading message', `return document.getElementById('detail').textContent.length > 0`)
  await t.ready()
  console.log(`     first start ${Date.now() - began} ms`)
  ok('first visit shows the sample projects', (await t.text()).includes('Village hall bookings'))
  ok('the top bar links back to the site above it', await t.run(`const a = document.querySelector('.strip a'); return a.textContent.includes('prime docs') && a.href === new URL('..', location.href.split('#')[0]).href && a.checkVisibility()`))
  ok('the page says where everything runs and what is kept', /all runs in your browser.*Nothing you type is sent to a server.*kept in this browser/s.test(await t.run(`return document.querySelector('.strip').innerText`)))
  ok('no cross-origin isolation is needed', await t.run(`return !crossOriginIsolated`))
  await t.shot('projects-1440')

  await t.click(link('Garden irrigation controller'))
  await t.until('the project', `return doc.querySelector('h1').textContent === 'Garden irrigation controller'`)
  ok('a link opens a page with its own address and title', await t.run(`return location.hash === '#/projects/1' && document.title === 'Garden irrigation controller · Tracker'`), await t.run('return [location.hash, document.title]'))
  ok('most urgent first, as on the server', (await t.titles())[0] === 'Valve 3 stays open after a power cut')
  await t.shot('issues-1440')

  await t.type('input[name=title]', 'Check the pump')
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the new issue', `return doc.body.innerText.includes('Issue added.')`)
  ok('add an issue', (await t.titles()).includes('Check the pump') && (await t.run('return location.hash')) === '#/projects/1?note=2')

  await t.click(link('Check the pump'))
  await t.until('the edit page', `return doc.querySelector('h1').textContent === 'Edit issue'`)
  await t.type('input[name=title]', 'Check both pumps')
  await t.run(`doc.querySelector('select').value = '4'`)
  await t.shot('edit-1440')
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the saved issue', `return doc.body.innerText.includes('Issue saved.')`)
  ok('edit its title and priority', await t.run(`return [...doc.querySelectorAll('.issue')].find(i => i.innerText.includes('Check both pumps')).querySelector('.p4') !== null`))

  await t.click(move('Check both pumps'))
  await t.until('the move', `return doc.body.innerText.includes('Issue moved.')`)
  const status = title => t.run(`return [...doc.querySelectorAll('.issue')].find(i => i.querySelector('a').textContent === ${JSON.stringify(title)}).querySelectorAll('.tag')[1].textContent`)
  ok('move it from open to doing', await status('Check both pumps') === 'Doing')

  // No button skips a step, so change one by hand, as someone could.
  await t.run(`const f = [...doc.querySelectorAll('.issue')].find(i => i.innerText.includes('Skip watering')).querySelector('.moves form'); f.elements.to.value = '3'`)
  await t.click(move('Skip watering when rain is forecast'))
  await t.until('the refusal', `return doc.body.innerText.includes('one step at a time')`)
  ok('open to done is refused by the rules', await t.run(`return doc.querySelector('.panel .tag').textContent`) === 'Open')
  await t.run('history.back()')
  await t.until('the list again', `return doc.querySelectorAll('.issue').length > 0`)
  ok('back goes to the page the form was on, unchanged', await status('Skip watering when rain is forecast') === 'Open')

  await t.click(link('Doing'))
  await t.until('the filter', `return location.hash === '#/projects/1?status=2' && doc.querySelector('[aria-current]').textContent === 'Doing'`)
  ok('filter by status', (await t.titles()).sort().join() === 'Check both pumps,Close every valve when power returns,Show last watering time on the display,Valve 3 stays open after a power cut', await t.titles())
  await t.click(link('Urgent'))
  await t.until('both filters', `return location.hash === '#/projects/1?status=2&priority=4' && doc.querySelectorAll('[aria-current]')[1].textContent === 'Urgent'`)
  ok('and by priority too', (await t.titles()).sort().join() === 'Check both pumps,Close every valve when power returns,Valve 3 stays open after a power cut', await t.titles())
  await t.run('history.back()')
  await t.until('back', `return location.hash === '#/projects/1?status=2' && doc.querySelectorAll('.issue').length === 4`)
  await t.run('history.forward()')
  await t.until('forward', `return location.hash.endsWith('priority=4') && doc.querySelectorAll('.issue').length === 3`)
  ok('back and forward through the filters', true)

  await t.click(link('Check both pumps'))
  await t.until('the edit page', `return doc.querySelector('summary')`)
  await t.click(`doc.querySelector('summary')`)
  await t.click(`doc.querySelector('.danger')`)
  await t.until('the removal', `return doc.body.innerText.includes('Issue removed.')`)
  ok('remove it, and keep the filters', !(await t.titles()).includes('Check both pumps') && (await t.run('return location.hash')).includes('status=2&priority=4'))
  return t
}

async function datesAndSubtasks(t) {
  const go = async (hash, heading) => {
    await t.run(`location.hash = '${hash}'`)
    await t.until(heading, `return location.hash === '${hash}' && doc.querySelector('h1').textContent === '${heading}'`)
  }
  const row = title => `[...doc.querySelectorAll('.issue')].find(i => i.querySelector('a').textContent === ${JSON.stringify(title)})`
  const under = title => t.run(`return (${row(title)}).querySelector('.meta')?.innerText.replace(/\\s+/g, ' ')`)
  const valve = 'Valve 3 stays open after a power cut'
  await go('#/projects/1', 'Garden irrigation controller')
  ok('the samples have an overdue issue, said in words', /^Overdue: \d+ \w{3} \d{4} 1 of 3 done$/.test(await under(valve)), await under(valve))
  ok('and one due soon', /^Due \d+ \w{3} \d{4}$/.test(await under('Skip watering when rain is forecast')), await under('Skip watering when rain is forecast'))
  ok('sub-tasks sit beneath their parent', (await t.run(`return [...(${row(valve)}).parentElement.querySelectorAll('.subs .what > a')].map(a => a.textContent)`)).length === 3)
  await t.click(link('Open'))
  await t.until('the filter', `return location.hash === '#/projects/1?status=1' && doc.querySelector('[aria-current]').textContent === 'Open'`)
  ok('a sub-task found without its parent names it', (await under('Test with the pump running')).startsWith('Part of ' + valve), await under('Test with the pump running'))

  await t.click(link(valve))
  await t.until('the parent', `return doc.querySelector('#subtasks')`)
  const nasty = `<script>top.hit=8</script><b onclick="top.hit=9">`
  const form = `doc.querySelector('form[action$="/subtasks"]')`
  await t.run(`${form}.elements.title.focus()`)
  await cdp('Input.insertText', { text: nasty }, t.s)
  await t.run(`${form}.elements.due.value = '2028-02-29'`)
  await t.click(`${form}.querySelector('button')`)
  await t.until('the sub-task', `return doc.body.innerText.includes('Sub-task added.')`)
  ok('add a sub-task due on a leap day, with its title as text', await under(nasty) === 'Due 29 Feb 2028' && await t.run(`return !doc.querySelector('script, [onclick]') && window.hit === undefined`), await under(nasty))
  ok('an issue with sub-tasks has no button to remove it', await t.run(`return !doc.querySelector('.danger') && doc.body.innerText.includes('Remove its sub-tasks first.')`))
  await t.shot('issue-with-subtasks-1440')
  await t.run(`const f = doc.querySelector('form[action="/issues/1"]'); f.setAttribute('action', '/issues/1/remove')`)
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the refusal', `return doc.body.innerText.includes('Remove them first')`)
  ok('and asking anyway is refused', true)

  await t.run(`const e = ${form}.elements; e.title.value = 'Bad day'; e.due.type = 'text'; e.due.value = '2027-02-29'`)
  await t.click(`${form}.querySelector('button')`)
  await t.until('the refusal', `return doc.body.innerText.includes('real day, such as 2027-03-01')`)
  ok('a day that does not exist is refused, keeping the title', await t.run(`return ${form}.elements.title.value`) === 'Bad day')

  await t.click(`(${row(nasty)}).querySelector('a')`)
  await t.until('the sub-task', `return doc.querySelector('h1').textContent === 'Edit sub-task'`)
  ok('a sub-task links to its parent and cannot have its own', await t.run(`return doc.querySelector('.meta a').textContent`) === valve && await t.run(`return !${form}`))
  await t.run(`doc.querySelector('input[name=due]').value = ''`)
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the saved sub-task', `return doc.body.innerText.includes('Issue saved.')`)
  await go('#/projects/1', 'Garden irrigation controller')
  ok('clear its due date', await under(nasty) === undefined && (await under(valve)).endsWith('1 of 4 done'), await under(valve))
  await t.click(`(${row(nasty)}).querySelector('a')`)
  await t.until('the sub-task', `return doc.querySelector('summary')`)
  await t.click(`doc.querySelector('summary')`)
  await t.click(`doc.querySelector('.danger')`)
  await t.until('the removal', `return doc.body.innerText.includes('Issue removed.')`)
  ok('and remove it', (await under(valve)).endsWith('1 of 3 done'))
}

// Someone who used the demo before due dates and sub-tasks comes back.
async function comingBackFromBefore(old) {
  await old
  let more = 'select 1/0;'
  const host = await serve((name, a, file) => name === 'changes.json' && more && (a.writeHead(200).end(altered(file, more)), true))
  host.folder = join(tmp, 'old/built')
  const t = await Tab.open(host.url)
  await t.ready()
  await t.click(link('Bread club website'))
  await t.until('the project', `return doc.querySelector('.box .primary')?.textContent === 'Add issue'`)
  ok('the first version has no due dates', await t.run(`return !doc.querySelector('input[name=due]')`))
  await t.type('input[name=title]', 'Mine, from before')
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the issue', `return doc.body.innerText.includes('Issue added.')`)
  await t.click(move('Mine, from before'))
  await t.until('the move', `return doc.body.innerText.includes('Issue moved.')`)

  host.folder = site
  const again = async () => { await t.run(`document.getElementById('app').id = 'gone'`); await cdp('Page.reload', {}, t.s) }
  await again()
  await t.until('the explanation', `return document.getElementById('heading').textContent.includes('couldn’t be updated')`)
  ok('a change that fails says so, and offers to start over', await t.run(`return !document.getElementById('reset').hidden && document.getElementById('detail').textContent.includes('division by zero')`), await t.run('return document.body.innerText'))
  await t.shot('update-failed-1440')
  more = ''
  await again()
  await t.ready()
  const mine = `[...doc.querySelectorAll('.issue')].find(i => i.querySelector('a').textContent === 'Mine, from before')`
  ok('nothing was lost, and the next try brings it up to date', await t.run(`return ${mine}?.querySelectorAll('.tag')[1].textContent === 'Doing' && doc.querySelectorAll('.issue').length === 2 && !!doc.querySelector('input[name=due]')`), await t.text())
  await t.click(`(${mine}).querySelector('a')`)
  await t.until('the issue', `return doc.querySelector('#subtasks')`)
  await t.type('form[action$="/subtasks"] input[name=title]', 'New kind')
  await t.run(`doc.querySelector('form[action$="/subtasks"] input[name=due]').value = '2027-03-01'`)
  await t.click(`doc.querySelector('form[action$="/subtasks"] button')`)
  await t.until('the sub-task', `return doc.body.innerText.includes('Sub-task added.')`)
  await again()
  await t.ready()
  ok('it takes sub-tasks and dates, and is not changed again on the next visit', (await t.text()).includes('Due 1 Mar 2027'))
  await t.close()
  host.server.close()
}

async function hostile(t, host) {
  const nasty = `<script>top.hit=1</script><img src=x onerror="top.hit=2">'"&`
  await t.run(`location.hash = '#/'`)
  await t.until('projects', `return doc.querySelector('h1').textContent === 'Projects'`)
  await t.type('input[name=name]', nasty)
  await t.type('textarea', `${nasty}\nsecond & last`)
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the project', `return doc.body.innerText.includes('Project added.')`)
  ok('script tags and handlers come back as plain text', await t.run(`return doc.querySelector('h1').textContent`) === nasty && (await t.titles()).sort().join('|') === [nasty, 'second & last'].sort().join('|'), await t.titles())
  ok('also in the title of the tab', await t.run('return document.title') === nasty + ' · Tracker')
  await t.click(`[...doc.querySelectorAll('.what > a')].find(a => a.textContent.includes('script'))`)
  await t.until('its edit page', `return doc.querySelector('h1').textContent === 'Edit issue'`)
  ok('and in a form field', await t.run(`return doc.querySelector('input[name=title]').value`) === nasty)
  ok('no element was made from it and nothing ran', await t.run(`return !doc.querySelector('script, main img, [onerror]') && window.hit === undefined`))
  await t.shot('script-as-text-1440')

  // Suppose escaping failed one day. Put live markup straight in the frame.
  const before = trouble.length, sent = asked.length, served = host.seen.length
  const evil = await stranger()
  await plant(t, evil.url)
  ok('live markup in the frame still could not run a script', await t.run('return window.hit === undefined'), await t.run('return window.hit'))
  ok('or reach another server', evil.seen.length === 0, evil.seen)
  ok('Chrome reports blocking it', trouble.slice(before).some(x => /Content Security Policy/.test(x)), trouble.slice(before))

  // The same without the frame's policy, to show that the test can fail.
  const open = await serve((name, a, file) => name === 'frame.html' &&
    (a.writeHead(200, { 'Content-Type': 'text/html' }).end(readFileSync(file, 'utf8').replace(/<meta http-equiv[^>]*>/, '')), true))
  const u = await Tab.open(open.url)
  await u.ready()
  await plant(u, evil.url)
  ok('without its policy, both would have happened', await u.run('return window.hit !== undefined') && evil.seen.length > 0, evil.seen)
  await u.close()
  open.server.close()
  evil.server.close()
  trouble.length = before
  asked.length = sent
  host.seen.length = served   // the picture that isn't there
}

// Another site, which Chrome is told is on this computer.
async function stranger() {
  const s = await serve((name, a) => (a.writeHead(200).end(), true))
  return { ...s, url: s.url.replace('127.0.0.1', 'evil.example') }
}

async function plant(t, evil) {
  await t.run(`
    const d = doc.createElement('div')
    d.id = 'planted'
    d.innerHTML = '<img src="assets/none.svg" onerror="top.hit=3"><a href="javascript:top.hit=4">x</a><iframe srcdoc="<script>top.hit=5</scr' + 'ipt>"></iframe><img src="${evil}leak"><form action="${evil}form"><button>y</button></form><button onclick="top.hit=7">z</button>'
    doc.querySelector('main').prepend(d)
    const s = doc.createElement('script'); s.textContent = 'top.hit=6'; d.append(s)`)
  for (const what of ['a', 'form button', 'button[onclick]']) if (await t.run(`return !!doc.querySelector('#planted')`)) await t.click(`doc.querySelector('#planted ${what}')`)
  await nap(300)
}

async function comingBack(t, host) {
  await t.run('location.hash = "#/projects/1"')
  await t.until('the project', `return doc.querySelector('h1').textContent === 'Garden irrigation controller'`)
  const began = Date.now()
  await cdp('Page.reload', {}, t.s)
  await nap(100)
  await t.ready()
  console.log(`     coming back ${Date.now() - began} ms`)
  ok('a reload returns to the same page', await t.run(`return doc.querySelector('h1').textContent`) === 'Garden irrigation controller')
  await t.run(`location.hash = '#/'`)
  await t.until('projects', `return doc.querySelector('h1').textContent === 'Projects'`)
  ok('and what was added is still there', (await t.text()).includes('top.hit=1'))

  const other = await Tab.open(host.url)
  await other.until('the other tab to wait', `return document.getElementById('heading').textContent === 'Already open in another tab'`)
  ok('a second tab waits instead of sharing the database', true)
  await t.close()
  await other.ready()
  ok('and carries on when the first one closes, with everything saved', (await other.text()).includes('top.hit=1'))
  return other
}

async function keyboardAndPhone(t) {
  await t.size(390, 844)
  const wide = () => t.run(`return [document.documentElement.scrollWidth, doc.documentElement.scrollWidth, innerWidth]`)
  const fits = async () => { const [a, b, w] = await wide(); return a <= w && b <= w }
  ok('projects fit a phone', await fits(), await wide())
  await t.shot('projects-390')
  // From the top of the page: Start over, skip link, mark, first project.
  await t.run(`document.activeElement.blur(); doc.activeElement?.blur(); getSelection().removeAllRanges(); document.getElementById('reset').focus()`)
  const where = () => t.run(`const a = document.activeElement; const e = a.id === 'app' ? doc.activeElement : a; return e.textContent.trim()`)
  const path = []
  for (let i = 0; i < 6; i++) {
    path.push(await where())
    if (path.at(-1) === 'Bread club website') break
    await t.key('Tab', 'Tab', 9)
  }
  ok('Tab goes from the strip into the tracker', path.join('|') === 'Start over|Skip to content|Tracker|<script>top.hit=1</script><img src=x onerror="top.hit=2">\'"&|Bread club website', path)
  await t.key('Enter', 'Enter', 13, '\r')
  await t.until('the project', `return doc.querySelector('h1').textContent === 'Bread club website'`)
  ok('Enter follows a link and focus moves to the new page', await t.run(`return document.activeElement.id === 'app' && doc.activeElement.id === 'main'`))
  await t.run(`doc.querySelector('input[name=title]').focus()`)
  await cdp('Input.insertText', { text: 'Typed on a phone' }, t.s)
  await t.key('Enter', 'Enter', 13, '\r')
  await t.until('the issue', `return doc.body.innerText.includes('Issue added.')`)
  ok('Enter submits a form', (await t.titles()).includes('Typed on a phone'))
  ok('issues fit a phone', await fits(), await wide())
  await t.run(`location.hash = '#/issues/1'`)
  await t.until('an issue with sub-tasks', `return doc.querySelector('#subtasks')`)
  ok('so does one with sub-tasks', await fits(), await wide())
  await t.shot('issue-with-subtasks-390')
  await t.run(`doc.querySelector('form[action$="/subtasks"] input[name=title]').focus()`)
  const fields = []
  for (let i = 0; i < 8 && fields.at(-1) !== 'Add sub-task'; i++) {
    const at = await t.run(`const e = doc.activeElement; return e.name || e.textContent`)
    if (at !== fields.at(-1)) fields.push(at)
    await t.key('Tab', 'Tab', 9)
  }
  ok('Tab goes through the title, priority and date to the button', fields.join() === 'title,level,due,Add sub-task', fields)
  await t.run(`location.hash = '#/projects/1'`)
  await t.until('the issues', `return doc.querySelector('.subs')`)
  ok('and so do lists of them', await fits(), await wide())
  await t.shot('subtasks-390')
  await t.run(`location.hash = '#/projects/3?note=2'`)
  await t.until('the project', `return doc.querySelector('h1').textContent === 'Bread club website'`)
  await t.shot('issues-390')
  await t.run(`doc.querySelector('input[name=title]').value = ''`)
  await t.click(`doc.querySelector('.box .primary')`)
  await nap(100)
  ok('the browser still checks required fields', await t.run(`return doc.querySelector('input[name=title]:invalid') !== null && location.hash.endsWith('note=2')`))
  await t.size(1440, 900)
}

async function startingOver(t) {
  await t.click(`document.getElementById('reset')`)
  await t.until('the old page to go', `return !doc?.querySelector('main')`, 5000)
  await t.ready()
  const text = await t.text()
  ok('start over brings back only the samples', !text.includes('top.hit') && text.includes('Bread club website') && await t.run(`return doc.querySelectorAll('.projects li').length`) === 3)
  await t.close()
}

// A trigger makes one insert fail, part way through adding a project.
const altered = (file, more) => {
  const changes = JSON.parse(readFileSync(file, 'utf8'))
  changes.at(-1).sql += more
  return JSON.stringify(changes)
}
async function rollback() {
  const boom = `create function boom() returns trigger language plpgsql as $$ begin if new.title = 'boom' then raise exception 'boom from a trigger'; end if; return new; end $$; create trigger boom before insert or update on issues for each row execute function boom();`
  const host = await serve((name, a, file) => name === 'changes.json' && (a.writeHead(200).end(altered(file, boom)), true))
  const t = await Tab.open(host.url)
  await t.ready()
  await t.type('input[name=name]', 'Half made')
  await t.type('textarea', 'one\ntwo\nboom\nfour')
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the failure', `return doc.body.innerText.includes('The project wasn’t added')`)
  ok('a failure part way is explained without its cause', !(await t.text()).includes('boom'))
  await t.click(link('Go to projects'))
  await t.until('projects', `return doc.querySelector('h1').textContent === 'Projects'`)
  ok('and adds neither the project nor its first issues', !(await t.text()).includes('Half made'))
  await t.type('input[name=name]', 'Whole')
  await t.type('textarea', 'one')
  await t.click(`doc.querySelector('.box .primary')`)
  await t.until('the project', `return doc.body.innerText.includes('Project added.')`)
  ok('the next one works', (await t.titles()).join() === 'one')
  await t.close()
  host.server.close()
}

// Browsers that can't store anything, or stop being able to.
async function storageTrouble() {
  const change = async (from, to) => {
    const host = await serve((name, a, file) => {
      if (name !== 'worker.js') return
      const code = readFileSync(file, 'utf8')
      if (!code.includes(from)) throw new Error('worker.js changed: ' + from)
      a.writeHead(200, { 'Content-Type': 'text/javascript' }).end(code.replace(from, to))
      return true
    })
    const t = await Tab.open(host.url)
    await t.ready()
    return { t, host, kept: () => t.run(`return document.getElementById('kept').textContent`) }
  }
  const none = await change(`indexedDB.open('prime-tracker-test')`, `null.open()`)
  ok('with no storage it still runs, and says changes will not last', (await none.t.text()).includes('Village hall bookings') && (await none.kept()).includes('last until you close or reload'), await none.kept())
  const full = await change('await db.syncToFs()', `throw new Error('full')`)
  const at_first = await full.kept()
  await full.t.type('input[name=name]', 'Too much')
  await full.t.click(`doc.querySelector('.box .primary')`)
  await full.t.until('the project', `return doc.body.innerText.includes('Project added.')`)
  ok('if storage fills up, the page stops promising to keep changes', at_first.includes('are kept') && (await full.kept()).includes('last until'), await full.kept())
  for (const x of [none, full]) { await x.t.close(); x.host.server.close() }
}

async function badDownload() {
  const before = trouble.length
  const missing = await serve((name, a) => name.endsWith('pglite.data.gz') && (a.writeHead(503).end(), true))
  const t = await Tab.open(missing.url)
  await t.until('an error', `return document.getElementById('heading').textContent === 'The download didn’t finish'`)
  ok('a failed download says so and offers another try', await t.run(`return !document.getElementById('again').hidden && document.getElementById('detail').textContent.includes('503')`), await t.run(`return document.body.innerText`))
  await t.shot('download-failed-1440')
  await t.close()
  missing.server.close()

  let hold
  const slow = await serve((name, a, file) => {
    if (!name.endsWith('pglite.wasm.gz')) return
    const all = readFileSync(file)
    a.writeHead(200)
    a.write(all.subarray(0, all.length >> 1))
    hold = () => a.end(all.subarray(all.length >> 1))
    return true
  })
  const s = await Tab.open(slow.url, 390, 844)
  await s.until('progress', `return document.getElementById('bar').value > .5`)
  ok('a slow one shows how far it has got', /Downloading Postgres, 3\.\d of 5\.\d MB/.test(await s.run(`return document.getElementById('detail').textContent`)), await s.run(`return document.getElementById('detail').textContent`))
  await s.shot('loading-390')
  await s.size(1440, 900)
  await s.shot('loading-1440')
  hold()
  await s.ready()
  await s.close()
  slow.server.close()
  trouble.length = before   // Chrome logs the 503 we sent
}

// Without a browser: the same WebAssembly, asked things a page would not.
async function straightToTheTracker() {
  const unzip = f => gunzipSync(readFileSync(join(site, f)))
  const at = f => pathToFileURL(join(site, f)).href
  const [{ PGlite }, { run }] = await Promise.all([import(at('pglite/index.js')), import(at('wasi.js'))])
  const compile = f => WebAssembly.compile(unzip(f))
  const db = await PGlite.create({ pgliteWasmModule: await compile('pglite/pglite.wasm.gz'), initdbWasmModule: await compile('pglite/initdb.wasm.gz'), fsBundle: new Blob([unzip('pglite/pglite.data.gz')]) })
  for (const { sql } of JSON.parse(readFileSync(join(site, 'changes.json'), 'utf8'))) await db.exec(sql)
  const tracker = await compile('tracker.wasm.gz')
  const settings = { TRACKER_HOME: 'https://demo.example', PGHOST: 'fd:10', PGUSER: 'postgres', PGDATABASE: 'postgres' }
  const quiet = console.info
  console.info = () => {}
  const ask = (head, body = '', on = db) => {
    const request = Buffer.from([...head, ...(body ? [`Content-Length: ${body.length}`] : [])].join('\r\n') + '\r\n\r\n' + body)
    return Buffer.from(run(tracker, request, on, settings)).toString()
  }
  const add = (name, ...headers) => ask(['POST /projects HTTP/1.1', 'Host: demo.example', ...headers], `name=${name}&issues=a%0Ab`).slice(9, 12)
  const count = async () => (await db.query('select count(*)::int as n from projects')).rows[0].n
  const got = [
    ask(['GET / HTTP/1.1', 'Host: evil.example']).slice(9, 12),
    add('x', 'Origin: https://evil.example'), add('x', 'Origin: null'), add('x', 'Origin: http://demo.example'), add('x'),
    add('x', 'Origin: https://demo.example', 'Sec-Fetch-Site: cross-site')]
  ok('another Host or Origin is refused in WebAssembly too', got.join() === '421,403,403,403,403,403' && await count() === 0, got)
  ok('its own is accepted', add('Fine', 'Origin: https://demo.example') === '303' && await count() === 1)

  // The program dies between begin and commit. The database lives on.
  let sent = 0
  const dying = { execProtocolRawSync(m) {
    if (Buffer.from(m).includes('insert into "issues"') && ++sent === 2) throw new Error('stopped here')
    return db.execProtocolRawSync(m)
  } }
  let died
  try { ask(['POST /projects HTTP/1.1', 'Host: demo.example', 'Origin: https://demo.example'], 'name=Cut&issues=a%0Ab', dying) } catch (e) { died = e.message }
  ok('stopping mid-transaction undoes it', died === 'stopped here' && await count() === 1, [died, sent, await count()])
  ok('and the next request works', add('After', 'Origin: https://demo.example') === '303' && await count() === 2)
  console.info = quiet
  await db.close()
}

const began = Date.now()
let host
try {
  const run = promisify(execFile)
  const built = await run(join(root, 'examples/tracker-web/build.sh'), [site])
  ok('the folder builds', true)
  const before = join(tmp, 'old'), cache = 'examples/tracker-web/build'
  const old = (async () => {
    mkdirSync(join(before, cache), { recursive: true })
    await run('sh', ['-c', 'git -C "$1" archive e849025 examples lib site/assets/fonts LICENSE | tar -x -C "$2"', '-', root, before])
    copyFileSync(join(root, cache, 'pglite-0.6.4.tgz'), join(before, cache, 'pglite-0.6.4.tgz'))
    await run(join(before, 'examples/tracker-web/build.sh'), [join(before, 'built')])
  })()
  old.catch(() => {})   // reported where it is awaited
  console.log('    ', built.stdout.split('\n').find(l => l.endsWith(' total')).trim())
  await straightToTheTracker()
  host = await serve()
  await startChrome()
  const t = await everyday(host)
  await datesAndSubtasks(t)
  await hostile(t, host)
  const second = await comingBack(t, host)
  await keyboardAndPhone(second)
  await startingOver(second)
  await rollback()
  await comingBackFromBefore(old)
  await storageTrouble()
  await badDownload()
  ok('every request went to the static server', asked.length > 20 && asked.every(u => /^(http:\/\/127\.0\.0\.1:\d+\/demo\/|blob:|data:|about:)/.test(u)), asked.filter(u => !u.startsWith('http://127.0.0.1')))
  ok('nothing was posted and nothing was missing', host.seen.every(x => x.startsWith('GET ') && !x.includes('favicon')), host.seen.filter(x => !x.startsWith('GET ')))
  ok('no errors or warnings in the console', trouble.length === 0, trouble)
} catch (e) {
  failed++
  console.log('FAIL', e.stack)
} finally {
  host?.server.closeAllConnections()
  host?.server.close()
  if (browser) {
    const gone = new Promise(r => browser.once('exit', r))
    browser.kill()
    await gone
  }
  rmSync(tmp, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
}
console.log(`${passed} passed, ${failed} failed in ${Math.round((Date.now() - began) / 1000)}s`)
process.exit(failed ? 1 : 0)
