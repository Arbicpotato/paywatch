"""Firebase sign-in (phone OTP, email link): verifies the Firebase ID token the browser gets after the user proves
their phone or email. No Admin SDK and no service-account key: Firebase signs tokens with Google's public keys, so we
check the signature (RS256, cached keys), audience (= project ID), issuer, expiry and subject.
Phone-only accounts have no email, so they get a stable placeholder address built from the phone number.
"""
import logging
import re
from typing import Callable, Optional

import jwt
from jwt import PyJWKClient

log = logging.getLogger("paywatch.firebase")
JWKS_URL = "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"

_client: Optional[PyJWKClient] = None


class FirebaseAuthError(Exception):
    pass


def _signing_key(token: str):
    global _client
    if _client is None:
        _client = PyJWKClient(JWKS_URL, cache_keys=True, lifespan=3600, timeout=8)
    return _client.get_signing_key_from_jwt(token).key


def verify_id_token(token: str, project_id: str, key_resolver: Optional[Callable[[str], object]] = None) -> dict:
    """Returns {email, name, provider, uid}. Raises FirebaseAuthError with a short reason."""
    if not project_id:
        raise FirebaseAuthError("Firebase sign-in is not configured")
    try:
        key = (key_resolver or _signing_key)(token)
        c = jwt.decode(token, key, algorithms=["RS256"], audience=project_id,
                       issuer=f"https://securetoken.google.com/{project_id}",
                       options={"require": ["exp", "iat", "aud", "iss", "sub"]}, leeway=30)
    except Exception as e:  # bad signature, wrong project, expired, keys unreachable, malformed
        raise FirebaseAuthError(f"token rejected: {type(e).__name__}: {e}"[:200]) from e
    if not c.get("sub"):
        raise FirebaseAuthError("no subject")
    provider = str((c.get("firebase") or {}).get("sign_in_provider", ""))
    email = str(c.get("email", "")).strip().lower()
    phone = str(c.get("phone_number", "")).strip()
    if email:
        if c.get("email_verified") is not True:
            raise FirebaseAuthError("email not verified")
        name = str(c.get("name") or email.split("@")[0])[:120]
    elif phone and re.fullmatch(r"\+\d{7,15}", phone):
        email = f"{phone}@phone.paywatch.local"
        name = phone
    else:
        raise FirebaseAuthError("token has no verified email or phone")
    return {"email": email, "name": name, "provider": provider, "uid": c["sub"]}
