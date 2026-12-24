# Contributing

Thanks for your interest in prime. It is maintained by [Clifton Cunningham](https://github.com/cliftonc), who reviews every contribution.

- [Submitting a bug report](#submitting-a-bug-report)
- [Submitting a feature request](#submitting-a-feature-request)
- [Setup](#setup)
- [What a change must include](#what-a-change-must-include)
- [Commit messages](#commit-messages)
- [Pull requests](#pull-requests)

## Submitting a bug report

Open an [issue](https://github.com/cliftonc/prime/issues/new) with a title starting "Bug: ". Include the code or command you ran, its output, your UltraLang commit and your Postgres version.

If the bug could be exploited, don't put the details in a public issue. Open one that only asks for a private way to report it.

## Submitting a feature request

Open an [issue](https://github.com/cliftonc/prime/issues/new) with a title starting "Feature Request: ". Check the limits in the [README](README.md#limits) first: some come from UltraLang, not prime.

## Setup

You need macOS on Apple silicon, Postgres 18's command-line tools, Python 3, Node 22 or later, Google Chrome, and the [GitHub CLI](https://cli.github.com) signed in.

prime needs a newer UltraLang than its current release. This fetches the project's own CI build. GitHub deletes these builds after a while, so a later one may be needed.

```sh
commit=19559b0f96921229f348d043393ee83daedf3597
dest=$HOME/.local/share/ultralang/latest
work=$(mktemp -d)

gh run download 51456070010 -R leostera/ultralang -n pure-ultra-macos-arm64-$commit -D "$work/build"
git clone -q https://github.com/leostera/ultralang "$work/src"
mkdir -p "$dest/bin"
cp "$work/build/proof/current-s3/native-cli/ultra-S3" "$dest/bin/ultra"
chmod +x "$dest/bin/ultra"
git -C "$work/src" archive $commit lib | tar -x -C "$dest"
```

Then check that everything passes before you change anything:

```sh
git clone https://github.com/cliftonc/prime.git && cd prime
scripts/verify.sh
```

It starts its own temporary Postgres and stops it afterwards.

## What a change must include

1. **A passing `scripts/verify.sh`**. If you change which names `primegen` rejects, run `scripts/verify.sh --names` too.
2. **Tests** for any change in behaviour. The checker can't see inside I/O code, so a proof doesn't replace them.
3. **A broken copy for any new rule**. Add the mistake it should catch to `tests/broken/mutations.txt`. A rule that never fails proves nothing.
4. **Regenerated files**, never edited by hand:

   | File | Comes from |
   |---|---|
   | `lib/prime/pool.ultra` | `tests/pool.template`, through `tests/pool_gen.py` |
   | `examples/tracker/schema/*.ultra` and `schema.sql` | `tables.prime`, through `primegen` |
   | `tests/gen/expected` | `sh tests/gen/run.sh --update`; read the diff before you keep it |

5. **Documentation** that matches: the README, and the pages in `site`.

Some things to keep true:

- Only `lib/prime/wire.ultra` touches sockets, and it asks the checked rules before it sends anything.
- Values never go into SQL text. They are always sent as parameters.
- If the checker reports `exhaustive:false`, it isn't a proof. Make the model smaller instead of describing it as one.
- UltraLang's repository has no license, so don't copy its code into this one.

## Commit messages

The subject is imperative, under 72 characters, with no trailing period. After a blank line, the body says why, and what a reader should know:

```
Close the connection when a reply is malformed

A bad length left unread bytes on the socket, so the next query could
read them as its own result.
```

## Pull requests

1. Title: `[<area>] <subject>`. The area is `core`, `primegen`, `tracker`, `site`, `docs` or `tests`.
2. Say what changed, why, and how you verified it.
3. One concern per pull request. Keep a rename or refactor apart from a change in behaviour.
