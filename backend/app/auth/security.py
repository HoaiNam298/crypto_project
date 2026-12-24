import hashlib
import hmac
import secrets


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _derive(password, salt):
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024 * 1024, dklen=32
    )


def hash_password(password):
    if not 12 <= len(password) <= 128:
        raise ValueError("PASSWORD_MUST_HAVE_12_TO_128_CHARACTERS")
    salt = secrets.token_bytes(16)
    return f"scrypt-v1${salt.hex()}${_derive(password, salt).hex()}"


def verify_password(password, encoded):
    try:
        version, salt, expected = encoded.split("$")
        if version != "scrypt-v1" or len(password) > 128 or len(salt) != 32 or len(expected) != 64:
            return False
        return hmac.compare_digest(_derive(password, bytes.fromhex(salt)).hex(), expected)
    except (ValueError, TypeError):
        return False


# Unknown accounts incur the same KDF work; no user secret is loaded on import.
DUMMY_HASH = hash_password(secrets.token_urlsafe(24))
