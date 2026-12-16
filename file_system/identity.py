"""Server-side identity binding for the HTTP reference service."""
import hashlib
import hmac
import json
from .policy import Principal, Invalid, Denied

class TokenDirectory:
    def __init__(self, mapping):
        if not isinstance(mapping, dict) or not mapping:
            raise Invalid("non-empty identity mapping required")
        self.entries = []
        for token_hash, identity in mapping.items():
            if not isinstance(token_hash, str) or len(token_hash) != 64:
                raise Invalid("expected SHA-256 token digest")
            try:
                raw = bytes.fromhex(token_hash)
                principal = Principal(**identity)
            except (TypeError, ValueError) as exc:
                raise Invalid("invalid identity") from exc
            if len(raw) != 32:
                raise Invalid("invalid token digest")
            self.entries.append((raw, principal))

    @classmethod
    def load(cls, filename):
        with open(filename, encoding="utf-8") as file:
            return cls(json.load(file))

    def authenticate(self, authorization):
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            raise Denied("authentication required")
        token = authorization[7:]
        if len(token) < 32 or len(token) > 512:
            raise Denied("invalid credentials")
        actual = hashlib.sha256(token.encode()).digest()
        match = None
        for expected, principal in self.entries:
            if hmac.compare_digest(expected, actual):
                match = principal
        if match is None:
            raise Denied("invalid credentials")
        return match
