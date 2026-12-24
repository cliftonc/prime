// A WebAssembly program usually has no random numbers. prime must then refuse to
// log in with a password.
//
// usage: node wire_wasi.mjs <wire_wasi.ultra built for wasi>
import { readFileSync } from 'node:fs'
import { run } from '../examples/tracker-web/wasi.js'

const program = new WebAssembly.Module(readFileSync(process.argv[2]))
const sasl = Buffer.from('SCRAM-SHA-256\0\0')
const offer = Buffer.concat([Buffer.from([82, 0, 0, 0, 8 + sasl.length, 0, 0, 0, 10]), sasl])
const sent = []
const server = { execProtocolRawSync: m => (sent.push(Buffer.from(m)), sent.length === 1 ? offer : new Uint8Array(0)) }
const said = Buffer.from(run(program, new Uint8Array(0), server, {})).toString()

const good = said.startsWith('no source of random numbers here') && sent.length === 1
  && !sent.some(m => m.includes('not-a-real-password'))
console.log(good ? 'PASS' : 'FAIL', 'no_random_numbers_no_password_login', good ? '' : JSON.stringify([said, sent.length]))
process.exit(good ? 0 : 1)
