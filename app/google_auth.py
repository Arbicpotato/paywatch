"""Google sign-in: verifies the ID token the browser gets from Google Identity Services.

Nothing secret is involved. Google signs the token with its private key; we check the signature against Google's
public keys (cached), then check the audience (our client ID), issuer, expiry and that the email is verified.
The client ID is public by design. It is read from GOOGLE_CLIENT_ID; with it unset, Google sign-in is simply off.
"""
import logging
from typing import Callable, Optional

import jwt
from jwt import PyJWKClient

log = logging.getLogger("paywatch.google")
CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")

_client: Optional[PyJWKClient] = None


class GoogleAuthError(Exception):
    pass


def _signing_key(token: str):
    global _client
    if _client is None:
        _client = PyJWKClient(CERTS_URL, cache_keys=True, lifespan=3600, timeout=8)
    return _client.get_signing_key_from_jwt(token).key


def verify_id_token(token: str, client_id: str, allowed_domain: str = "",
                    key_resolver: Optional[Callable[[str], object]] = None) -> dict:
    """Returns {email, name, sub, picture}. Raises GoogleAuthError for anything wrong, with a short reason for the log."""
    if not client_id:
        raise GoogleAuthError("Google sign-in is not configured")
    try:
        key = (key_resolver or _signing_key)(token)
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=client_id,
                            options={"require": ["exp", "iat", "aud", "iss", "sub"]}, leeway=30)
    except Exception as e:  # bad signature, wrong audience, expired, keys unreachable, malformed
        raise GoogleAuthError(f"token rejected: {type(e).__name__}") from e
    if claims.get("iss") not in ISSUERS:
        raise GoogleAuthError("wrong issuer")
    email = str(claims.get("email", "")).strip().lower()
    if not email or claims.get("email_verified") is not True:
        raise GoogleAuthError("email missing or not verified by Google")
    if allowed_domain and str(claims.get("hd", "")).lower() != allowed_domain.lower():
        raise GoogleAuthError("account is outside the allowed domain")
    return {"email": email, "name": str(claims.get("name") or email.split("@")[0])[:120],
            "sub": claims["sub"], "picture": claims.get("picture", "")}
