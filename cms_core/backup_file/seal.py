"""How web hands a password to the operator: sealed with the operator's public key (state/operator.pub) and bound to one request.

Web writes what it seals into the request and forgets it. Only the operator can open it, and only for the same id, kind and target.
"""
import base64
import json

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class BadSeal(Exception):
    pass


def _cipher(shared, ephemeral, public):
    return ChaCha20Poly1305(HKDF(SHA256(), 32, ephemeral + public, b"cms.operator.seal").derive(shared))


def _bound(request_id, kind, target, what):
    return "|".join((request_id, kind, target, what)).encode()


def seal(public, value, request_id, kind, target, what="proof"):
    """public: the 32 bytes of operator.pub. value: anything that becomes JSON."""
    mine = X25519PrivateKey.generate()
    ephemeral = mine.public_key().public_bytes_raw()
    cipher = _cipher(mine.exchange(X25519PublicKey.from_public_bytes(public)), ephemeral, public)
    # A key that is used once: the nonce may stay the same.
    sealed = cipher.encrypt(bytes(12), json.dumps(value).encode(), _bound(request_id, kind, target, what))
    return base64.b64encode(ephemeral + sealed).decode()


def unseal(private, token, request_id, kind, target, what="proof"):
    """private: an X25519PrivateKey."""
    try:
        data = base64.b64decode(token.encode("ascii"), validate=True)
        ephemeral, sealed = data[:32], data[32:]
        cipher = _cipher(private.exchange(X25519PublicKey.from_public_bytes(ephemeral)), ephemeral, private.public_key().public_bytes_raw())
        return json.loads(cipher.decrypt(bytes(12), sealed, _bound(request_id, kind, target, what)))
    except (InvalidTag, ValueError, TypeError, AttributeError):
        raise BadSeal("the sealed value does not open for this request") from None
