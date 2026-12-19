"""Provision the optional catalog cache without rotating installation credentials."""
import hashlib
import os
from pathlib import Path
import re
import runpy
import secrets

certificate = runpy.run_path(str(Path(__file__).with_name("notifications_config.py")))["certificate"]
PASSWORD = "CATALOG_CACHE_PASSWORD"


def redis_acl(password):
    digest = hashlib.sha256(password.encode()).hexdigest()
    return (
        "user default off\n"
        f"user core on #{digest} ~catalog:taxonomy:version ~catalog:taxonomy:snapshot "
        "resetchannels +get +mget +set +del +eval +ping\n"
    )


def initialize(env, state, run):
    password = env.get(PASSWORD) or secrets.token_urlsafe(36)
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", password):
        raise RuntimeError(f"{PASSWORD} must be a private URL-safe token of at least 32 characters")
    certificate(state, run, "catalog-cache", ())
    acl = state / "catalog-cache.acl"
    content = redis_acl(password)
    if not acl.is_file() or acl.read_text() != content:
        # Preserve the inode used by existing read-only bind mounts.
        acl.write_text(content)
    acl.chmod(0o644)

    path = state / "environment.env"
    values = dict(line.split("=", 1) for line in path.read_text().splitlines())
    if values.get(PASSWORD) != password:
        values[PASSWORD] = password
        temporary = path.with_suffix(".catalog-cache.tmp")
        temporary.write_text("".join(f"{key}={value}\n" for key, value in sorted(values.items())))
        temporary.chmod(0o600)
        os.replace(temporary, path)
    env[PASSWORD] = password
    return env
