"""Local Sign in with ChatGPT authorization for one Holocron owner account."""

import argparse
import base64
import hashlib
import json
import os
import secrets
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _save(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(descriptor, 0o600)
    try:
        with os.fdopen(descriptor, "w") as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _load(path):
    if not path.exists():
        return {}
    if path.stat().st_mode & 0o077:
        raise ValueError("ChatGPT credential file must be owner-only (chmod 600).")
    return json.loads(path.read_text())


def _post_token(fields):
    request = Request(f"{ISSUER}/api/accounts/oauth/token", data=urlencode(fields).encode(),
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def _validate_id_token(token, client_id, nonce=None):
    """Verify OpenAI's RS256 signature and the identity claims before saving credentials."""
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives import hashes

    header_part, payload_part, signature_part = token.split(".")
    header = json.loads(_unb64url(header_part))
    if header.get("alg") != "RS256" or not header.get("kid"):
        raise ValueError("Unsupported ID token signature.")
    with urlopen(f"{ISSUER}/.well-known/jwks.json", timeout=10) as response:
        keys = json.load(response)["keys"]
    jwk = next((key for key in keys if key.get("kid") == header["kid"] and key.get("kty") == "RSA"), None)
    if jwk is None:
        raise ValueError("ID token signing key was not found.")
    public_key = rsa.RSAPublicNumbers(int.from_bytes(_unb64url(jwk["e"]), "big"),
                                      int.from_bytes(_unb64url(jwk["n"]), "big")).public_key()
    public_key.verify(_unb64url(signature_part), f"{header_part}.{payload_part}".encode(),
                      padding.PKCS1v15(), hashes.SHA256())
    claims = json.loads(_unb64url(payload_part))
    audience = claims.get("aud")
    if (claims.get("iss") != ISSUER or client_id not in ([audience] if isinstance(audience, str) else audience or [])
            or claims.get("exp", 0) <= time.time() or not claims.get("sub")
            or (nonce is not None and claims.get("nonce") != nonce)):
        raise ValueError("ID token identity claims did not match this sign-in.")
    return claims


def _store_tokens(path, previous, client_id, tokens, nonce=None):
    scopes = set(tokens.get("scope", "").split())
    if "chatgpt.tokens.use.direct" not in scopes:
        raise ValueError("ChatGPT plan usage was not granted; enable it during sign-in.")
    claims = _validate_id_token(tokens["id_token"], client_id, nonce)
    if previous.get("subject") and previous["subject"] != claims["sub"]:
        raise ValueError("The signed-in ChatGPT account changed; credentials were not replaced.")
    record = {**previous, "client_id": client_id, "subject": claims["sub"],
              "email": claims.get("email", ""), "issuer": ISSUER,
              "access_token": tokens["access_token"], "refresh_token": tokens["refresh_token"],
              "id_token": tokens["id_token"], "scopes": sorted(scopes),
              "expires_at": time.time() + int(tokens["expires_in"])}
    _save(path, record)
    return record


def sign_in(path):
    """Open owner browser consent, receive loopback callback, and save validated tokens."""
    record = _load(path)
    if not record.get("ext_agent_host_id"):
        record["ext_agent_host_id"] = f"urn:uuid:{uuid.uuid4()}"
        _save(path, record)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    callback = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            if urlsplit(self.path).path != "/auth/callback":
                self.send_error(404)
                return
            callback.update({key: values[0] for key, values in parse_qs(urlsplit(self.path).query).items()})
            body = b"Holocron received the sign-in result. Return to the terminal."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 180
        redirect_uri = f"http://127.0.0.1:{server.server_port}/auth/callback"
        client_id = record.get("client_id", "dynamic_agent_client")
        parameters = {"client_id": client_id, "ext_agent_host_id": record["ext_agent_host_id"],
                      "response_type": "code", "redirect_uri": redirect_uri, "scope": SCOPES,
                      "resource": RESOURCE, "state": state, "nonce": nonce,
                      "code_challenge_method": "S256", "code_challenge": challenge}
        if client_id == "dynamic_agent_client":
            parameters["agent_name_hint"] = "Holocron"
        authorization_url = f"{ISSUER}/api/accounts/authorize?{urlencode(parameters)}"
        print("Opening Continue with ChatGPT in your browser. Complete sign-in and plan-usage consent.", flush=True)
        if not webbrowser.open(authorization_url):
            print("Open the authorization URL in a browser on this machine:", flush=True)
            print(authorization_url, flush=True)
        server.handle_request()
    if not callback or not secrets.compare_digest(callback.get("state", ""), state):
        raise ValueError("Sign-in timed out or callback state did not match.")
    if callback.get("error"):
        raise ValueError("ChatGPT sign-in was declined or failed.")
    issued = callback.get("client_id") or record.get("client_id")
    if not issued or (record.get("client_id") and issued != record["client_id"]):
        raise ValueError("Issued ChatGPT client ID is missing or changed.")
    tokens = _post_token({"grant_type": "authorization_code", "client_id": issued,
                          "code": callback["code"], "code_verifier": verifier,
                          "redirect_uri": redirect_uri, "resource": RESOURCE})
    saved = _store_tokens(path, record, issued, tokens, nonce)
    print(f"Signed in with ChatGPT as {saved['email'] or saved['subject']}; plan usage enabled.", flush=True)


def access_token(path):
    """Return a validated, fresh OAuth token; refresh rotating credentials when needed."""
    record = _load(path)
    if not record.get("client_id") or "chatgpt.tokens.use.direct" not in record.get("scopes", []):
        raise ValueError("Run python3 -m holocron.chatgpt_auth sign-in before processing.")
    if record.get("expires_at", 0) > time.time() + 120:
        return record["access_token"]
    import fcntl
    lock_path = path.with_name(path.name + ".lock")
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = _load(path)
        if record.get("expires_at", 0) <= time.time() + 120:
            tokens = _post_token({"grant_type": "refresh_token", "client_id": record["client_id"],
                                  "refresh_token": record["refresh_token"], "resource": RESOURCE})
            record = _store_tokens(path, record, record["client_id"], tokens)
    return record["access_token"]


def available_models(credentials):
    """List only models visible to this ChatGPT plan."""
    request = Request(f"{RESOURCE}/models")
    request.add_unredirected_header("Authorization", f"Bearer {access_token(credentials)}")
    with urlopen(request, timeout=20) as response:
        catalog = json.loads(response.read(1024 * 1024))
    if not isinstance(catalog, dict) or not isinstance(catalog.get("models"), list):
        raise ValueError("Invalid ChatGPT model catalog.")
    return [model for model in catalog["models"] if isinstance(model, dict)
            and model.get("visibility") == "list" and isinstance(model.get("slug"), str)]


def main():
    parser = argparse.ArgumentParser(description="Connect Holocron to a ChatGPT plan")
    parser.add_argument("action", choices=["sign-in", "models"])
    parser.add_argument("--credentials", type=Path, default=Path("data/chatgpt-auth.json"))
    args = parser.parse_args()
    if args.action == "sign-in":
        sign_in(args.credentials)
    else:
        for model in available_models(args.credentials):
            print(f"{model['slug']}\t{model.get('display_name', '')}")


if __name__ == "__main__":
    main()
