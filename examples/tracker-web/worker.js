// Postgres (PGlite) and the tracker, both WebAssembly, away from the page so
// that it stays responsive.
import { run } from './wasi.js'

let db, tracker, keeps = false
let where = 'download'   // how far starting has got, for saying what failed
const text = new TextEncoder()

// ---- Starting ----

// The large files are stored compressed, so the download is the size we say it
// is whatever the web server does. Some servers unpack .gz files on the way;
// those arrive ready to use.
async function download(files) {
  const total = Object.values(files).reduce((a, b) => a + b, 0)
  let got = 0
  const one = async ([name, size]) => {
    const r = await fetch(name)
    if (!r.ok) throw new Error(`${name} answered ${r.status}`)
    const parts = []
    let mine = 0
    for (const reader = r.body.getReader(); ;) {
      const { done, value } = await reader.read()
      if (done) break
      parts.push(value)
      const more = Math.min(value.length, size - mine)
      mine += more
      got += more
      postMessage({ step: 'download', got, total })
    }
    const blob = new Blob(parts)
    const head = new Uint8Array(await blob.slice(0, 2).arrayBuffer())
    return head[0] === 0x1f && head[1] === 0x8b
      ? new Response(blob.stream().pipeThrough(new DecompressionStream('gzip'))).blob()
      : blob
  }
  return Promise.all(Object.entries(files).map(one))
}

// Private windows in some browsers have no usable IndexedDB.
const canKeep = () => new Promise(done => {
  try {
    const r = indexedDB.open('prime-tracker-test')
    r.onerror = () => done(false)
    r.onsuccess = () => { r.result.close(); indexedDB.deleteDatabase('prime-tracker-test'); done(true) }
  } catch { done(false) }
})

// Bring the tables up to date by running the change files that primegen wrote and
// this database hasn't had, in order. Each runs in one transaction with the note
// that it ran, so one that fails leaves nothing behind.
async function update(changes, sample) {
  const { rows: [had] } = await db.query(`select to_regclass('issues') is not null as tables, to_regclass('changes_ran') is not null as notes`)
  const ran = name => `insert into changes_ran (name) values ('${name}');`
  const run = ({ name, sql }) => `begin;\n${sql}\n${ran(name)}\ncommit;\n`
  const notes = 'create table changes_ran (name text primary key);'
  // One exec, so what is stored never has the tables without the samples.
  if (!had.tables) return db.exec(notes + changes.map(run).join('') + sample)
  where = 'update'
  // Before there were notes, the first file was all there was.
  if (!had.notes) await db.exec(`begin; ${notes} ${ran(changes[0].name)} commit;`)
  const { rows } = await db.query('select name from changes_ran')
  const done = new Set(rows.map(r => r.name))
  if ([...done].some(name => !changes.some(c => c.name === name))) throw new Error('it was last used by a newer version of this page')
  for (const c of changes) if (!done.has(c.name)) await db.exec(run(c))
}

async function start() {
  try {
    const [{ PGlite }, files, changes, sample] = await Promise.all([
      import('./pglite/index.js'),
      ...['files.json', 'changes.json', 'sample.sql'].map(async f => {
        const r = await fetch(f)
        if (!r.ok) throw new Error(`${f} answered ${r.status}`)
        return f.endsWith('.json') ? r.json() : r.text()
      })])
    const [postgres, initdb, data, app] = await download(files)
    where = 'database'
    const compile = async b => WebAssembly.compile(await b.arrayBuffer())
    let pgliteWasmModule, initdbWasmModule
    ;[pgliteWasmModule, initdbWasmModule, tracker] = await Promise.all([postgres, initdb, app].map(compile))
    // Without locks two tabs could open the same database, so keep nothing.
    keeps = !!navigator.locks && await canKeep()
    const known = keeps && (await indexedDB.databases()).some(d => d.name === '/pglite/prime-tracker')
    postMessage({ step: known ? 'open' : 'create' })
    db = await PGlite.create(keeps ? 'idb://prime-tracker' : 'memory://', { pgliteWasmModule, initdbWasmModule, fsBundle: data })
    await update(changes, sample)
    postMessage({ ready: true, keeps })
  } catch (e) {
    console.info(e)
    postMessage({ failed: where, why: String(e.message ?? e).replace(/\.$/, '') })
  }
}

// ---- One request ----

// The tracker is told its own address by this worker, and what the request says
// by the page, so its Host and Origin checks compare two separate things.
function answer({ method, path, body = '', host, origin, site }) {
  const sent = text.encode(body)
  const head = [`${method} ${path} HTTP/1.1`, `Host: ${host}`, `Sec-Fetch-Site: ${site}`]
  if (method === 'POST') head.push(`Origin: ${origin}`, 'Content-Type: application/x-www-form-urlencoded', `Content-Length: ${sent.length}`)
  if (head.some(line => /[\r\n]/.test(line))) throw new Error('a line break in a request')
  const top = text.encode(head.join('\r\n') + '\r\n\r\n')
  const request = new Uint8Array(top.length + sent.length)
  request.set(top)
  request.set(sent, top.length)
  const out = run(tracker, request, db, {
    TRACKER_HOME: self.location.origin,
    PGHOST: 'fd:10', PGUSER: 'postgres', PGDATABASE: 'postgres',
  })
  const all = new TextDecoder().decode(out)
  const cut = all.indexOf('\r\n\r\n')
  const lines = all.slice(0, cut).split('\r\n')
  const status = Number(/^HTTP\/1\.1 (\d{3}) /.exec(lines[0])?.[1])
  if (cut < 0 || !status) throw new Error('the tracker gave no answer')
  const location = lines.find(l => l.startsWith('Location: '))?.slice(10)
  return { status, location, html: all.slice(cut + 4) }
}

let turn = start()
onmessage = ({ data }) => {
  turn = turn.then(async () => {
    try {
      const a = answer(data)
      if (data.method === 'POST' && keeps) {
        try { await db.syncToFs() } catch (e) { console.info(e); a.saved = keeps = false }
      }
      postMessage({ id: data.id, ...a })
    } catch (e) {
      console.info(e)
      postMessage({ id: data.id, broken: true })
    }
  })
}
