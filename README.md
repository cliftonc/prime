# prime

A Postgres library for [UltraLang](https://ultra.leostera.dev). Rows are structs you load, change and save, and filters are named after your columns.

```
use prime as p
use ./schema/store as store
use ./schema/issues as issues

db = store.open "127.0.0.1" 5432 "me" "tracker"
i:issues.Issue = issues.find db 1
i.status = 2
issues.save db i
urgent:vec = issues.all db (p.both (issues.status_is 1) (issues.priority_over 2))
```

[Read the docs](https://prime.infinitesoftwarefactory.com) or [try the tracker in your browser](https://prime.infinitesoftwarefactory.com/tracker/), where prime runs as WebAssembly against [PGlite](https://pglite.dev).

prime is independent and not an official UltraLang project.

## What is checked

`ultra check` proves the connection rules for all 8 pooled connections:

1. No query before login completes.
2. A connection never returns to the pool with a transaction open.
3. One caller at a time, and each result goes to the query that asked.
4. A closed connection is never reused.

The library asks those same rules for permission before it sends anything. `primegen` has its own proven rules for changing tables: with a lock, in order, never twice, and nothing after a failure. The checker can't see inside I/O code, so SQL, the wire protocol and the code generator are tested instead, against a real Postgres.

```
scripts/verify.sh          # everything, under a minute
scripts/verify.sh --names  # also every reserved name, about 4 minutes
```

You need Postgres 18's command-line tools, Python 3, Node 22 or later, and Google Chrome.

## Toolchain

prime needs a newer UltraLang than the current release, v0.83.0, which is also what the official installer gives you. It was built with the project's own CI build of `main` at `19559b0f`. `scripts/get-ultra.sh` installs that build. The scripts look for it at `~/.local/share/ultralang/latest`, or wherever `ULTRA` points.

## Limits

prime suits local tools and experiments, not production services.

- No encryption. Passwords work (SCRAM-SHA-256), but keep Postgres on the same machine or a network you trust.
- `primegen` writes most table changes for you, but not type changes, and there is no undo command.
- No joins or grouping. Related rows load in a second query.
- Queries stop after 30 seconds unless you change the limit. Reaching a host that never answers can still hang.
- UltraLang doesn't free returned memory, so long-running apps grow. Loading 20 issues keeps about 6 KB.
- If Postgres hangs up during a write, macOS can kill the program. Start it with `trap '' PIPE`, as `examples/tracker/start.sh` does.
- Tested on macOS arm64, and as WebAssembly in Chrome.

## Layout

| Folder | What's in it |
|---|---|
| `lib/prime` | The library. Copy it into your app's `lib/`. |
| `tools/primegen` | Turns `schema/tables.prime` into Ultra modules, and applies changes to your tables |
| `examples/tracker` | An issue tracker built with prime |
| `examples/tracker-web` | The same tracker, built for the browser |
| `site` | The documentation site. `scripts/build-site.sh` adds the browser tracker to it. |
| `tests`, `scripts` | The checks above |

## License

MIT, see [LICENSE](LICENSE). The fonts in `site/assets/fonts` have their own licenses, included beside them.
