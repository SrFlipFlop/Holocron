"""Isolated Google Antigravity (agy) profile sign-in and status CLI."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from . import agy_provider

_ALLOWED_AUTH_ENV_VARS = (
    "PATH",
    "TERM",
    "LANG",
    "LC_ALL",
    "USER",
    "LOGNAME",
    "TZ",
    "TMPDIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "BROWSER",
)


def _isolated_auth_env(agy_home: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in _ALLOWED_AUTH_ENV_VARS if key in os.environ}
    env["HOME"] = str(agy_home)
    return env


def _set_private_umask() -> None:
    os.umask(0o077)


def _prepare_profile_dirs(agy_home: Path) -> None:
    for directory in (
        agy_home,
        agy_home / ".gemini",
        agy_home / ".gemini" / "antigravity-cli",
        agy_home / ".gemini" / "config",
    ):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o700)


def sign_in(agy_home: Path, *, no_browser: bool = False) -> int:
    """Authenticate an isolated agy profile without touching host ~/.gemini or keyring."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        print("Error: Antigravity CLI (agy) is not installed.", file=sys.stderr)
        return 1
    agy_home = Path(agy_home).resolve()
    _prepare_profile_dirs(agy_home)
    cmd = [agy_bin, "login"] + (["--no-browser"] if no_browser else [])
    result = subprocess.run(cmd, env=_isolated_auth_env(agy_home), preexec_fn=_set_private_umask)
    tok = agy_provider.token_path(agy_home)
    if tok.exists() and not tok.is_symlink():
        tok.chmod(0o600)
    return result.returncode


def logout(agy_home: Path) -> int:
    """Remove saved credentials from the isolated agy profile."""
    agy_home = Path(agy_home).resolve()
    tok = agy_provider.token_path(agy_home)
    if tok.exists() or tok.is_symlink():
        tok.unlink()
    print(f"Cleared isolated Antigravity credentials at {agy_home}.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Manage isolated Google Antigravity credentials for Holocron")
    sub = parser.add_subparsers(dest="command", required=True)

    p_in = sub.add_parser("sign-in", help="Sign in to an isolated agy profile")
    p_in.add_argument("--agy-home", type=Path, default=agy_provider.DEFAULT_AGY_HOME)
    p_in.add_argument("--no-browser", action="store_true")

    p_status = sub.add_parser("status", help="Check CLI, isolation, and sign-in status")
    p_status.add_argument("--agy-home", type=Path, default=agy_provider.DEFAULT_AGY_HOME)

    p_models = sub.add_parser("models", help="List available models using the isolated profile")
    p_models.add_argument("--agy-home", type=Path, default=agy_provider.DEFAULT_AGY_HOME)

    p_out = sub.add_parser("logout", help="Clear saved isolated agy credentials")
    p_out.add_argument("--agy-home", type=Path, default=agy_provider.DEFAULT_AGY_HOME)

    args = parser.parse_args(argv)
    cfg = agy_provider.AgyConfig(agy_home=args.agy_home)
    if args.command == "sign-in":
        return sign_in(args.agy_home, no_browser=args.no_browser)
    if args.command == "status":
        status = agy_provider.probe_status(cfg)
        print(f"CLI installed: {status.cli_installed}" + (f" ({status.cli_version})" if status.cli_version else ""))
        print(f"Isolation available: {status.isolation_available}" + (f" ({status.isolation_error})" if status.isolation_error else ""))
        print(f"Authentication: {status.auth_label}")
        if status.auth_error:
            print(f"Note: {status.auth_error}")
        return 0 if status.ready else 1
    if args.command == "models":
        try:
            models = agy_provider.discover_models(cfg)
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        for slug in models:
            print(slug)
        return 0
    if args.command == "logout":
        return logout(args.agy_home)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
