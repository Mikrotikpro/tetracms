"""The age v1 file format with a passphrase (https://c2sp.org/age), written as a stream and read with seek(), so that nothing
in clear touches the disk. `age -d` opens such a file without this program."""
import base64
import binascii
import hmac
import io
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

CHUNK, TAG = 64 * 1024, 16
LOG_N = 17  # scrypt takes 128 MB
# A hostile header must not ask for more memory than the operator has (768 MB): 2^19 is 512 MB, and the age tool writes 2^18 by default.
LOG_N_MOST = 19
LOG_N_LEAST = 10
VERSION_LINE = b"age-encryption.org/v1\n"
NOT_OPENED = "the file does not open: wrong password, or damaged, or not a backup"


class BadFile(Exception):
    pass


def _b64(data):
    return base64.b64encode(data).rstrip(b"=")


def _unb64(text, length):
    """Only the one way of writing that age allows, and only of the expected length."""
    try:
        data = base64.b64decode(text + b"=" * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise BadFile(NOT_OPENED) from None
    if len(data) != length or _b64(data) != text:
        raise BadFile(NOT_OPENED)
    return data


def _hkdf(key, salt, info):
    return HKDF(SHA256(), 32, salt, info).derive(key)


def _wrap(password, salt, log_n):
    kdf = Scrypt(b"age-encryption.org/v1/scrypt" + salt, 32, 2 ** log_n, 8, 1)
    return ChaCha20Poly1305(kdf.derive(password.encode()))


def _nonce(i, last):
    return i.to_bytes(11, "big") + bytes([last])


def header(key, password, log_n=LOG_N):
    salt = os.urandom(16)
    head = (VERSION_LINE + b"-> scrypt " + _b64(salt) + b" %d\n" % log_n
            + _b64(_wrap(password, salt, log_n).encrypt(bytes(12), key, None)) + b"\n---")
    return head + b" " + _b64(hmac.digest(_hkdf(key, b"", b"header"), head, "sha256")) + b"\n"


def rewrap(file, old, out, new, log_n=LOG_N):
    """The same backup for another password: a new header, the body is copied as it is."""
    reader = Reader(file, old)
    out.write(header(reader.key, new, log_n))
    file.seek(reader.start - 16)  # the 16 bytes before the first chunk are part of the body
    while piece := file.read(1 << 20):
        out.write(piece)


class Writer(io.RawIOBase):
    """finish() marks the end. Without it the file does not open, so a half-written file is never taken for a backup.

    close() alone does not finish: it is also called when something went wrong inside a `with` block.
    """

    def __init__(self, out, password, log_n=LOG_N):
        key, nonce = os.urandom(16), os.urandom(16)
        out.write(header(key, password, log_n) + nonce)
        self.out, self.box, self.i, self.rest = out, ChaCha20Poly1305(_hkdf(key, nonce, b"payload")), 0, bytearray()
        self.finished = False

    def writable(self):
        return True

    def write(self, data):
        if self.finished or self.closed:
            raise ValueError("the end of the file is written already")
        self.rest += data
        done = 0
        while len(self.rest) - done > CHUNK:  # the last chunk stays: only finish() knows that it is the last
            self._put(bytes(self.rest[done:done + CHUNK]), False)
            done += CHUNK
        del self.rest[:done]
        return len(data)

    def _put(self, data, last):
        self.out.write(self.box.encrypt(_nonce(self.i, last), data, None))
        self.i += 1

    def finish(self):
        if not self.finished:
            self._put(bytes(self.rest), True)
            self.finished = True


class Reader(io.RawIOBase):
    """Opens only a file whose header and end are right. Every chunk is checked before a byte of it is handed out."""

    def __init__(self, file, password, max_log_n=LOG_N_MOST):
        file.seek(0)
        if file.readline(len(VERSION_LINE)) != VERSION_LINE:
            raise BadFile(NOT_OPENED)
        lines = [VERSION_LINE, *(file.readline(200) for _ in range(3))]
        part = lines[1].rstrip(b"\n").split(b" ")
        if len(part) != 4 or part[:2] != [b"->", b"scrypt"] or not all(line.endswith(b"\n") for line in lines) \
                or not lines[3].startswith(b"--- ") or not (part[3].isdigit() and len(part[3]) <= 2 and part[3][:1] != b"0"):
            raise BadFile(NOT_OPENED)
        log_n = int(part[3])
        if not LOG_N_LEAST <= log_n <= max_log_n:
            raise BadFile("this file asks for more memory to open than this program gives")
        salt, sealed = _unb64(part[2], 16), _unb64(lines[2][:-1], 32)
        try:
            key = _wrap(password, salt, log_n).decrypt(bytes(12), sealed, None)
        except InvalidTag:
            raise BadFile(NOT_OPENED) from None
        mac = hmac.digest(_hkdf(key, b"", b"header"), b"".join(lines[:3]) + b"---", "sha256")
        if not hmac.compare_digest(mac, _unb64(lines[3][4:-1], 32)):
            raise BadFile(NOT_OPENED)
        nonce = file.read(16)
        if len(nonce) != 16:
            raise BadFile(NOT_OPENED)
        self.box = ChaCha20Poly1305(_hkdf(key, nonce, b"payload"))
        self.key = key
        self.file, self.start, self.pos, self.cache = file, file.tell(), 0, (None, b"")
        body = file.seek(0, 2) - self.start
        self.count = -(-body // (CHUNK + TAG))
        last = body - (self.count - 1) * (CHUNK + TAG)
        # A last chunk is never empty, except in a file that holds nothing at all.
        if self.count < 1 or last < TAG or (last == TAG and self.count > 1):
            raise BadFile(NOT_OPENED)
        self.size = body - self.count * TAG
        self._chunk(self.count - 1)  # proves that the end is there

    def _chunk(self, i):
        if self.cache[0] != i:
            self.file.seek(self.start + i * (CHUNK + TAG))
            try:
                self.cache = i, self.box.decrypt(_nonce(i, i == self.count - 1), self.file.read(CHUNK + TAG), None)
            except InvalidTag:
                raise BadFile(NOT_OPENED) from None
        return self.cache[1]

    def check_all(self):
        """Every chunk once, before anything is done with the content."""
        for i in range(self.count):
            self._chunk(i)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = max(0, offset + (0, self.pos, self.size)[whence])
        return self.pos

    def readinto(self, buffer):
        if self.pos >= self.size:
            return 0
        piece = self._chunk(self.pos // CHUNK)[self.pos % CHUNK:][:len(buffer)]
        buffer[:len(piece)] = piece
        self.pos += len(piece)
        return len(piece)
