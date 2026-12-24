"""A fake Postgres that misbehaves on request, for the tests/wire_*.ultra files.

The database name in the login picks the behaviour. Also watches the client:
sending anything before login completes is recorded as a violation, and so is
showing the password or using the same random value for two logins.

usage: wire_server.py <port-file>   (writes its port there, stops on SIGTERM)
"""
import base64, hashlib, hmac, random, signal, socket, struct, sys, threading, time

violations = []


def msg(tag, body=b""):
    return tag.encode() + struct.pack("!I", len(body) + 4) + body


def row(*cells):
    out = struct.pack("!H", len(cells))
    for c in cells:
        out += struct.pack("!i", -1) if c is None else struct.pack("!I", len(c)) + c
    return msg("D", out)


def err(text, code=b"XX000", sev=b"ERROR"):
    return msg("E", b"S" + sev + b"\0C" + code + b"\0M" + text + b"\0\0")


AUTH_OK = msg("R", struct.pack("!I", 0))
READY = msg("Z", b"I")
HELLO = AUTH_OK + msg("S", b"server_version\x0018\0") + msg("K", b"\0" * 8) + READY
START = msg("1") + msg("2")
GOOD = START + row(b"7", b"hello") + msg("C", b"SELECT 1\0") + READY

LOGIN = {
    "auth_clear": msg("R", struct.pack("!I", 3)),
    "auth_md5": msg("R", struct.pack("!I", 5) + b"salt"),
    "auth_sasl": msg("R", struct.pack("!I", 10) + b"SCRAM-SHA-256\0\0"),
    "auth_from_nowhere": msg("R", struct.pack("!I", 11) + b"r=x,s=QUJD,i=4096"),
    "auth_gss": msg("R", struct.pack("!I", 7)),
    "login_eof": b"",
    "login_http": b"HTTP/1.1 400 Bad Request\r\n\r\n",
    "login_error": err(b"no such role", b"28000", b"FATAL"),
    "login_huge": b"R\xff\xff\xff\xff",
    "login_short": b"R\0\0\0\3",
    "login_cut": AUTH_OK[:6],
    "login_no_auth": READY,
    "login_early_rows": AUTH_OK + row(b"1") + READY,
    "login_in_tx": AUTH_OK + msg("Z", b"T"),
    "login_bad_error": msg("E", b"Mno terminator"),
}
# what is sent back for a query, then whether the connection is closed
QUERY = {
    "ok": (GOOD, False),
    "drop": (b"", True),
    "drop_mid_row": (START + row(b"7", b"hello")[:9], True),
    "drop_before_ready": (START + row(b"7", b"hello") + msg("C", b"SELECT 1\0"), True),
    "cell_too_long": (START + msg("D", struct.pack("!HI", 1, 500) + b"abc") + GOOD, False),
    "cell_negative": (START + msg("D", struct.pack("!Hi", 1, -2) + b"abc") + GOOD, False),
    "row_trailing": (START + msg("D", struct.pack("!HI", 1, 1) + b"abc") + GOOD, False),
    "row_no_cells": (START + msg("D", struct.pack("!H", 65535)) + GOOD, False),
    "row_widths": (START + row(b"1") + row(b"1", b"2") + msg("C", b"SELECT 2\0") + READY, False),
    "huge": (START + b"D\x7f\xff\xff\xff" + b"x" * 1000, False),
    "over_limit": (START + b"D\x01\0\0\1", False),
    "short_length": (START + b"D\0\0\0\1", False),
    "garbage": (bytes(range(1, 256)) * 4, False),
    "no_result": (START + READY, False),
    "bad_status": (START + msg("C", b"SELECT 0\0") + msg("Z", b"X"), False),
    "bad_ready": (START + msg("C", b"SELECT 0\0") + msg("Z", b""), False),
    "bad_tag_text": (START + msg("C", b"SELECT 0") + READY, False),
    "two_results": (START + msg("C", b"SELECT 0\0") * 2 + READY, False),
    "row_after_error": (START + err(b"x") + row(b"1") + READY, False),
    "bad_error": (START + msg("E", b"Mno terminator") + READY, False),
    "copy": (START + msg("G", b"\0\0\0"), False),
    "null": (START + row(b"7", None) + msg("C", b"SELECT 1\0") + READY, False),
    "notices": (msg("N", b"SNOTICE\0Mhi\0\0") + START + msg("S", b"a\0b\0") + row(b"7", b"hello")
                + msg("A", b"\0\0\0\1c\0p\0") + msg("C", b"SELECT 1\0") + READY + msg("N", b"Mlate\0\0"), False),
    "fatal": (err(b"terminating connection", b"57P01", b"FATAL"), True),
    "closes_after": (GOOD, True),
    "goodbye": (GOOD + err(b"terminating connection", b"57P01", b"FATAL"), True),
    # A second, different answer nobody asked for. It must never be believed.
    "extra_answer": (GOOD + START + row(b"666", b"stolen") + msg("C", b"SELECT 1\0") + READY, False),
}


# ---- Password logins ----
PASSWORD = b"not-a-real-password"
SALT = b"0123456789abcdef"
nonces = set()


def auth(kind, data=b""):
    return msg("R", struct.pack("!I", kind) + data)


def read_answer(s):
    """The body of the client's next password message."""
    tag, n = struct.unpack("!cI", read_exact(s, 5))
    body = read_exact(s, n - 4)
    if tag != b"p":
        violations.append(f"expected a password message, got {tag!r}")
    if PASSWORD in body or base64.b64encode(PASSWORD) in body:
        violations.append("the client sent its password")
    return body


def quiet(s, why):
    """The client must have nothing more to say, except goodbye."""
    s.settimeout(0.2)
    try:
        got = s.recv(100)
        if got:
            violations.append(f"{why}: client sent {got[:20]!r}")
    except socket.timeout:
        pass


def scram(s, how):
    """Log the client in. Returns False if the login was spoiled on purpose."""
    methods = {"plus_only": b"SCRAM-SHA-256-PLUS\0\0", "no_methods": b"\0", "odd_methods": b"SCRAM-SHA-256"}
    s.sendall(auth(10, methods.get(how, b"SCRAM-SHA-256-PLUS\0SCRAM-SHA-256\0\0")))
    if how in methods:
        return quiet(s, how)
    name, _, rest = read_answer(s).partition(b"\0")
    first = rest[4:]
    if name != b"SCRAM-SHA-256" or struct.unpack("!I", rest[:4])[0] != len(first) or not first.startswith(b"n,,n=,r="):
        violations.append(f"bad first message {first!r}")
    bare = first[3:]
    nonce = bare[5:]
    if len(nonce) != 24 or nonce in nonces:
        violations.append(f"random value reused or short: {nonce!r}")
    nonces.add(nonce)
    if how == "skip_all":
        s.sendall(HELLO)
        return quiet(s, how)
    if how == "sign_first":
        s.sendall(auth(12, b"v=" + base64.b64encode(b"x" * 32)))
        return quiet(s, how)
    if how == "ask_again":
        s.sendall(auth(10, b"SCRAM-SHA-256\0\0"))
        return quiet(s, how)
    if how == "then_clear":
        s.sendall(auth(3))
        return quiet(s, how)
    rounds = {"huge": 2147483647, "zero": 0, "many": 1000000}.get(how, 4096)
    theirs = {"other_nonce": b"A" * 40, "same_nonce": nonce}.get(how, nonce + b"server+part")
    challenge = b"r=%s,s=%s,i=%d" % (theirs, base64.b64encode(SALT), rounds)
    s.sendall(auth(11, challenge))
    if how in ("huge", "zero", "other_nonce", "same_nonce"):
        return quiet(s, how)

    final = read_answer(s)
    without, _, proof = final.rpartition(b",p=")
    if without != b"c=biws,r=" + theirs:
        violations.append(f"bad final message {final!r}")
    sign = lambda key, text: hmac.new(key, text, hashlib.sha256).digest()
    salted = hashlib.pbkdf2_hmac("sha256", PASSWORD, SALT, rounds)
    signed = b",".join([bare, challenge, without])
    stored = hashlib.sha256(sign(salted, b"Client Key")).digest()
    key = bytes(a ^ b for a, b in zip(base64.b64decode(proof), sign(stored, signed)))
    if hashlib.sha256(key).digest() != stored:
        s.sendall(err(b"password authentication failed", b"28P01", b"FATAL"))
        return False
    mine = base64.b64encode(sign(sign(salted, b"Server Key"), signed))
    if how == "bad_sign":
        mine = base64.b64encode(sign(b"a guess", signed))
    if how == "skip_final":
        s.sendall(HELLO)
        return quiet(s, how)
    if how == "server_error":
        s.sendall(auth(12, b"e=other-error") + HELLO)
        return quiet(s, how)
    if how == "no_ok":
        s.sendall(auth(12, b"v=" + mine) + READY)
        return quiet(s, how)
    s.sendall(auth(12, b"v=" + mine) + HELLO)
    if how == "bad_sign":
        return quiet(s, how)
    return True


def damaged_scram(s, rng):
    """A login with one of the server's three messages damaged."""
    s.settimeout(0.1)  # a message cut short would leave both sides waiting
    step = rng.randrange(3)
    offer = auth(10, b"SCRAM-SHA-256\0\0")
    s.sendall(mutate(offer, rng) if step == 0 else offer)
    nonce = read_answer(s).rpartition(b"r=")[2]
    challenge = auth(11, b"r=%sabc,s=%s,i=4096" % (nonce, base64.b64encode(SALT)))
    s.sendall(mutate(challenge, rng) if step == 1 else challenge)
    read_answer(s)
    s.sendall(mutate(auth(12, b"v=" + base64.b64encode(b"x" * 32)) + HELLO, rng))


# ---- Time limits ----
NOTICE = msg("N", b"SNOTICE\0Mstill here\0\0")


def dawdle(s, db):
    """Never finish answering. Returns once the client has gone."""
    if db == "stall_after_error":
        s.sendall(err(b"it broke"))
    if db in ("drip", "drip_rows"):
        s.sendall(START)
        while True:
            s.sendall(NOTICE if db == "drip" else row(b"7", b"hello"))
            time.sleep(0.05)
    while db == "flood":
        s.sendall(NOTICE * 1000)
    s.settimeout(60)
    while s.recv(65536):
        pass


def read_exact(s, n):
    out = b""
    while len(out) < n:
        part = s.recv(min(65536, n - len(out)))
        if not part:
            raise EOFError
        out += part
    return out


def read_until_sync(s, slow=False):
    """Returns the Bind message's body, or a whole script."""
    bind = b""
    while True:
        tag = read_exact(s, 1)
        n = struct.unpack("!I", read_exact(s, 4))[0] - 4
        if slow and tag == b"B":
            time.sleep(0.3)
        body = read_exact(s, n)
        if tag == b"X":
            raise EOFError
        if tag == b"B":
            bind = body
        if tag == b"S":
            return bind
        if tag == b"Q":
            if not body.endswith(b"\0") or b"\0" in body[:-1]:
                violations.append(f"bad script {body[:40]!r}")
            return body


def mutate(data, rng):
    data = bytearray(data)
    kind = rng.randrange(4)
    if kind == 0:
        for _ in range(rng.randint(1, 6)):
            data[rng.randrange(len(data))] = rng.randrange(256)
    elif kind == 1:
        del data[rng.randrange(len(data)):]
    elif kind == 2:
        i = rng.randrange(len(data))
        data[i:i] = rng.randbytes(rng.randint(1, 20))
    else:
        i = rng.randrange(len(data))
        del data[i:i + rng.randint(1, 8)]
    return bytes(data)


def serve(s):
    try:
        n = struct.unpack("!I", read_exact(s, 4))[0]
        parts = read_exact(s, n - 4)[4:].split(b"\0")
        settings = dict(zip(parts[::2], parts[1::2]))
        db = settings[b"database"].decode()
        rng = random.Random(db)
        if db.startswith("fuzzlogin"):
            s.sendall(mutate(HELLO, rng))
            return
        if db == "login_drip":
            while True:
                s.sendall(NOTICE)
                time.sleep(0.1)
        if db == "login_silent":
            time.sleep(12)
            return
        if db in LOGIN:
            s.sendall(LOGIN[db])
            s.settimeout(0.2)
            try:
                got = s.recv(100)
                if got:
                    violations.append(f"{db}: client sent {got[:20]!r} before login finished")
            except socket.timeout:
                pass
            return
        if db == "slow_login":
            for b in HELLO[:-1]:
                s.sendall(bytes([b]))
            s.settimeout(0.3)
            try:
                violations.append(f"slow_login: client sent {s.recv(100)[:20]!r} before login finished")
            except socket.timeout:
                pass
            s.settimeout(None)
            s.sendall(HELLO[-1:])
        elif db.startswith("fuzzscram"):
            damaged_scram(s, rng)
            return
        elif db.startswith("scram_"):
            if not scram(s, db[6:]):
                return
            db = "closes_after" if db == "scram_closes" else "ok"
        else:
            s.sendall(HELLO)
        if db == "stall_write":
            time.sleep(6)
            return
        if db == "reset_mid_send":
            read_exact(s, 100000)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            return
        while True:
            bind = read_until_sync(s, slow=db == "slow_read")
            if db in ("stall", "stall_after_error", "drip", "drip_rows", "flood"):
                return dawdle(s, db)
            if db == "tx_stall":
                s.sendall(START + msg("C", b"BEGIN\0") + msg("Z", b"T"))
                db = "stall"
            elif db == "settings" or db == "slow":
                time.sleep(3 if db == "slow" else 0)
                s.sendall(START + row(settings.get(b"statement_timeout", b"none")) + msg("C", b"SELECT 1\0") + READY)
            elif db == "split" or db == "slow_login":
                for b in GOOD:
                    s.sendall(bytes([b]))
            elif db == "slow_read":
                size = str(len(bind)).encode()
                s.sendall(START + row(size) + msg("C", b"SELECT 1\0") + READY)
            elif db.startswith("fuzz"):
                many = START + b"".join(row(str(i).encode(), rng.randbytes(9)) for i in range(5))
                s.sendall(mutate(many + msg("C", b"SELECT 5\0") + READY, rng))
                return
            elif db.startswith("tx_drop"):
                body, db = START + msg("C", b"BEGIN\0") + msg("Z", b"T"), "drop"
                s.sendall(body)
            else:
                body, close = QUERY[db]
                s.sendall(body)
                if close:
                    return
    except (EOFError, ConnectionError, socket.timeout):
        pass
    finally:
        s.close()


def main():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(64)

    def stop(*_):
        for v in violations:
            print("VIOLATION", v, flush=True)
        sys.exit(1 if violations else 0)

    signal.signal(signal.SIGTERM, stop)
    with open(sys.argv[1], "w") as f:
        f.write(str(srv.getsockname()[1]))
    while True:
        s, _ = srv.accept()
        threading.Thread(target=serve, args=(s,), daemon=True).start()


main()
