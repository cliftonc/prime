// Runs a WebAssembly program once: `input` is its standard input, the bytes it
// writes to standard output are returned, and descriptor 10 is Postgres.
//
// This is the part of WASI the tracker uses. Anything else answers "not
// supported", and there are no files.
const OK = 0, BAD_DESCRIPTOR = 8, NOT_SUPPORTED = 52
const POSTGRES = 10
const text = new TextEncoder()
const IDLE = 'I'.charCodeAt(0), READY = 'Z'.charCodeAt(0)

export function run(module, input, db, settings) {
  let memory
  const view = () => new DataView(memory.buffer)
  const bytes = () => new Uint8Array(memory.buffer)
  const put = (at, n) => (view().setUint32(at, n, true), OK)

  // ---- The connection to Postgres ----
  // What the tracker writes is held until it waits for an answer. Postgres then
  // answers all of it before returning, so an empty inbox means end of file.
  let asked = [], inbox = new Uint8Array(0), state = IDLE

  function ask(message) {
    const a = db.execProtocolRawSync(message)
    if (a.at(-6) === READY) state = a.at(-1)
    return a
  }

  // A closed connection undoes an open transaction. This database outlives the
  // program, so it has to be told.
  function hangUp() {
    if (state !== IDLE) ask(Uint8Array.of(0x51, 0, 0, 0, 13, ...text.encode('rollback'), 0))
    if (state !== IDLE) throw new Error('Postgres could not end the transaction')
  }

  // ---- Descriptors ----
  const out = [], log = []

  function write(fd, message) {
    if (fd === 1) out.push(message)
    else if (fd === 2) log.push(message)
    else if (fd === POSTGRES) asked.push(message)
    else return false
    return true
  }

  function read(fd, most) {
    if (fd === 0) {
      const part = input.subarray(0, most)
      input = input.subarray(part.length)
      return part
    }
    if (asked.length) {
      const message = join(asked)
      asked = []
      inbox = join([inbox, ask(message)])
    }
    const part = inbox.subarray(0, most)
    inbox = inbox.subarray(part.length)
    return part
  }

  const spans = (at, n) => Array.from({ length: n }, (_, i) =>
    [view().getUint32(at + i * 8, true), view().getUint32(at + i * 8 + 4, true)])

  const env = Object.entries(settings).map(([k, v]) => text.encode(`${k}=${v}\0`))

  class Exit { constructor(code) { this.code = code } }

  const wasi = {
    fd_write(fd, at, n, done) {
      const message = join(spans(at, n).map(([p, size]) => bytes().slice(p, p + size)))
      return write(fd, message) ? put(done, message.length) : BAD_DESCRIPTOR
    },
    fd_read(fd, at, n, done) {
      if (fd !== 0 && fd !== POSTGRES) return BAD_DESCRIPTOR
      let total = 0
      for (const [p, size] of spans(at, n)) {
        const part = read(fd, size)
        bytes().set(part, p)
        total += part.length
        if (part.length < size) break
      }
      return put(done, total)
    },
    fd_close: () => OK,
    fd_prestat_get: () => BAD_DESCRIPTOR,
    args_sizes_get: (n, size) => put(n, 0) || put(size, 0),
    args_get: () => OK,
    environ_sizes_get: (n, size) => put(n, env.length) || put(size, join(env).length),
    environ_get(list, at) {
      for (const item of env) {
        put(list, at)
        bytes().set(item, at)
        list += 4
        at += item.length
      }
      return OK
    },
    clock_time_get: (_id, _precision, at) => (view().setBigUint64(at, BigInt(Math.round(performance.now() * 1e6)), true), OK),
    proc_exit(code) { throw new Exit(code) },
  }
  const imports = {}
  for (const { name } of WebAssembly.Module.imports(module)) imports[name] = wasi[name] ?? (() => NOT_SUPPORTED)

  try {
    const program = new WebAssembly.Instance(module, { wasi_snapshot_preview1: imports })
    memory = program.exports.memory
    program.exports._start()
  } catch (e) {
    if (!(e instanceof Exit)) throw e
    if (e.code !== 0) throw new Error(`the tracker stopped with code ${e.code}`)
  } finally {
    if (log.length) console.info(new TextDecoder().decode(join(log)).trimEnd())
    hangUp()
  }
  return join(out)
}

function join(parts) {
  if (parts.length === 1) return parts[0]
  const all = new Uint8Array(parts.reduce((n, p) => n + p.length, 0))
  let at = 0
  for (const p of parts) { all.set(p, at); at += p.length }
  return all
}
