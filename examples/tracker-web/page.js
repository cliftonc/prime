// The page around the tracker. It takes clicks and submitted forms from the
// frame, has worker.js answer them, and shows the HTML that comes back.
//
// The address after # is the tracker's own, such as #/projects/1?status=2, so
// reloading, bookmarks, back and forward work on any static host.

const $ = id => document.getElementById(id)
const frame = $('app')
const DATABASE = '/pglite/prime-tracker'   // where PGlite keeps idb://prime-tracker
const page = location.href.split('#')[0]
let worker, waiting = new Map(), count = 0

// ---- Starting ----

const mb = n => (n / 1e6).toFixed(1)

function progress({ step, got, total }) {
  if (step === 'download') {
    $('bar').value = got / total
    $('detail').textContent = `Downloading Postgres, ${mb(got)} of ${mb(total)} MB. Your browser may keep it for next time.`
  } else {
    $('bar').removeAttribute('value')
    $('detail').textContent = step === 'create' ? 'Setting up a new database. This takes a few seconds.' : 'Opening your database.'
  }
}

function failed(heading, detail) {
  worker?.terminate()   // or it would go on reporting its other downloads
  $('start').hidden = false
  frame.hidden = true
  $('bar').hidden = true
  $('heading').textContent = heading
  $('detail').textContent = detail
  $('detail').setAttribute('role', 'alert')
  $('again').hidden = false
}

function start() {
  worker = new Worker('worker.js', { type: 'module' })
  worker.onerror = e => {
    e.preventDefault()
    failed('The tracker didn’t start', 'Its files could not be loaded. Check your connection, then try again.')
  }
  worker.onmessage = async ({ data }) => {
    if (data.step) return progress(data)
    if (data.failed === 'download') return failed('The download didn’t finish', `${data.why}. Nothing was changed. Check your connection, then try again.`)
    if (data.failed === 'update') {
      $('reset').hidden = false
      return failed('Your saved issues couldn’t be updated', `This is a newer version of the tracker, and changing your database to match didn’t work: ${data.why}. Your issues are still stored. Try again, or use Start over to delete them and begin with the samples.`)
    }
    if (data.failed) {
      $('reset').hidden = false
      return failed('The database didn’t start', `${data.why}. Try again, or use Start over to replace it with a new one.`)
    }
    if (data.ready) {
      kept(data.keeps)
      $('reset').hidden = false
      return visit(address(location.hash.slice(1)))
    }
    waiting.get(data.id)(data)
    waiting.delete(data.id)
  }
}

function kept(yes) {
  $('kept').textContent = yes ? 'Your changes are kept in this browser.' : 'Your changes last until you close or reload this page.'
}

// Two tabs writing one stored database would ruin it, so only one may open it.
function begin() {
  if (!navigator.locks) return start()
  const hold = () => { start(); return new Promise(() => {}) }
  navigator.locks.request('prime-tracker', { ifAvailable: true }, lock => {
    if (lock) return hold()
    $('heading').textContent = 'Already open in another tab'
    $('detail').textContent = 'Only one tab can use the database at a time. Close the other one and this one will carry on.'
    $('bar').hidden = true
    navigator.locks.request('prime-tracker', () => {
      $('heading').textContent = 'Starting the tracker'
      $('bar').hidden = false
      return hold()
    })
  })
}

$('again').onclick = () => location.reload()

$('reset').onclick = () => {
  if (!confirm('Start over? This deletes every project and issue here and brings back the samples.')) return
  worker.terminate()
  const gone = indexedDB.deleteDatabase(DATABASE)
  gone.onsuccess = () => {
    history.replaceState(null, '', page + '#/')
    location.reload()
  }
  gone.onerror = gone.onblocked = () => failed('The old database is still there', 'Your browser would not delete it. Close any other tabs with this page, then try again.')
}

// ---- Asking the tracker ----

// Always one of the tracker's own addresses, written the way a browser sends it.
function address(text) {
  try {
    const u = new URL(text || '/', location.origin)
    if (u.origin === location.origin) return u.pathname + u.search
  } catch {}
  return '/'
}

function ask(method, path, body) {
  const from = frame.contentWindow.origin
  const id = ++count
  return new Promise(done => {
    waiting.set(id, done)
    // What a browser would say about this request, taken from the page it came from.
    worker.postMessage({ id, method, path, body, host: location.host, origin: from,
      site: from === location.origin ? 'same-origin' : 'cross-site' })
  })
}

// One thing at a time, in the order asked.
let turn = Promise.resolve()
const next = job => (turn = turn.then(job, job))

const visit = (path, y = 0) => next(async () => show(await ask('GET', path), y))

function open(path) {
  history.replaceState({ y: frame.contentWindow.scrollY }, '')
  history.pushState(null, '', page + '#' + path)
}

let sending = false
async function submit(path, body) {
  if (sending) return
  sending = true
  await next(async () => {
    const answer = await ask('POST', path, body)
    if (answer.saved === false) kept(false)
    if (answer.status === 303) {
      const to = address(answer.location)
      open(to)
      show(await ask('GET', to))
    } else {
      // Reloading goes back to the page the form was on, and so does Back.
      open(address(location.hash.slice(1)))
      show(answer)
    }
  })
  sending = false
}

addEventListener('popstate', e => visit(address(location.hash.slice(1)), e.state?.y))

// ---- Showing the answer ----

// frame.html allows no scripts, and neither does this parser run any. So if the
// tracker ever failed to escape something, it still could not do anything.
function show(answer, y = 0) {
  if (answer.broken) {
    // Whatever is on screen no longer matches the database.
    return failed('The tracker stopped', 'That request didn’t finish. The reason is in the browser’s console.')
  }
  const doc = frame.contentDocument
  const came = new DOMParser().parseFromString(answer.html, 'text/html')
  for (const a of came.querySelectorAll('a[href^="/"]')) a.href = page + '#' + a.getAttribute('href')
  for (const img of came.querySelectorAll('img[src^="/assets/"]')) img.setAttribute('src', img.getAttribute('src').slice(1))
  doc.body.replaceWith(doc.adoptNode(came.body))
  document.title = came.title
  const first = frame.hidden
  $('start').hidden = true
  frame.hidden = false
  frame.contentWindow.scrollTo(0, y)
  const main = doc.getElementById('main')
  main.tabIndex = -1
  if (!first) main.focus({ preventScroll: true })
}

function listen() {
  const doc = frame.contentDocument
  const click = e => {
    const a = e.target.closest?.('a')
    if (!a || e.button > 1) return
    e.preventDefault()
    const to = a.getAttribute('href') ?? ''
    if (to.startsWith('#')) {
      doc.getElementById(to.slice(1))?.scrollIntoView()
      doc.getElementById(to.slice(1))?.focus()
    } else if (to.startsWith(page + '#')) {
      const path = address(to.slice(page.length + 1))
      open(path)
      visit(path)
    }
  }
  doc.addEventListener('click', click)
  doc.addEventListener('auxclick', click)   // a new tab could not open the database
  doc.addEventListener('submit', e => {
    e.preventDefault()
    submit(address(e.target.getAttribute('action')), new URLSearchParams(new FormData(e.target)).toString())
  })
}

if (frame.contentDocument?.readyState === 'complete' && frame.contentDocument.URL.endsWith('frame.html')) { listen(); begin() }
else frame.addEventListener('load', () => { listen(); begin() }, { once: true })
