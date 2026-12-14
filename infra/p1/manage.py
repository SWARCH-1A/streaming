"""Own persistent academic Compose project. Generated secrets never go to stdout.

Python 3.12+, OpenSSL and Docker Compose >=2.24.4 on macOS/Linux (Windows: WSL).
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import ipaddress
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import ssl
import time
import urllib.request
import urllib.error

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PROFILES = {
    "default": (".state", "streaming-p1", "3443", "11936", ".manage.lock"),
    "load": (".state-load", "streaming-p1-load", "3444", "11937", ".manage-load.lock"),
    "local": (".state-local", "streaming-local", "3445", "11938", ".manage-local.lock"),
}
PROFILE = os.environ.get("P1_PROFILE", "default")
if PROFILE not in PROFILES: raise RuntimeError("P1_PROFILE must be default, load or local")
STATE_NAME, PROJECT, HTTPS_PORT, RTMPS_PORT, LOCK_NAME = PROFILES[PROFILE]
# The mobile entry of the integrated local profile (ADR-040) listens on its own WAF port.
MOBILE_HTTPS_PORT = "3446"
STATE = HERE / STATE_NAME


def run(args, **kwargs):
    # Capture certificate/build diagnostics: command lines may contain configuration secrets.
    result = subprocess.run(args, text=True, capture_output=True, **kwargs)
    if result.returncode:
        if STATE.exists():
            diagnostic = STATE / "diagnostics.log"
            with open(diagnostic, "a") as out: out.write(result.stdout + result.stderr)
            os.chmod(diagnostic, 0o600)
        raise RuntimeError(f"{Path(args[0]).name} {args[1]} failed (exit {result.returncode}); inspect configuration locally")
    return result.stdout


def render_proxy(gateway_replicas=2, *, legacy_local=False):
    # Secure Channel (P3): the public origin is HTTPS-only and HSTS tells browsers never to fall back to HTTP.
    # Short default max-age because the local origin is localhost; a real domain would use 31536000.
    # The value is written into the generated Caddyfile, so the Caddy containers need no extra environment.
    hsts_max_age = os.environ.get("HSTS_MAX_AGE", "300")
    if not hsts_max_age.isdigit():
        raise RuntimeError("HSTS_MAX_AGE must be a whole number of seconds")
    if PROFILE == "local" and not legacy_local:
        upstreams = ["https://gateway:8097"]
        if gateway_replicas == 2:
            upstreams.append("https://gateway-2:8097")
        template = (ROOT / "infra/local/Caddyfile").read_text()
        return template.replace("@GATEWAY_UPSTREAMS@", " ".join(upstreams)).replace("@HSTS_MAX_AGE@", str(int(hsts_max_age)))
    source = (ROOT / "infra/reverse-proxy/Caddyfile").read_text()
    if source.count(":3000 {") != 1 or source.count("      import proxy_headers") != 11:
        raise RuntimeError("Review P1 TLS renderer after reverse-proxy structure changes")
    source = source.replace(":3000 {", "https://localhost:3443 {\n  tls /run/secrets/web.crt /run/secrets/web.key\n"
                            f"  header Strict-Transport-Security \"max-age={int(hsts_max_age)}\"")
    source = source.replace("      transport http {\n        response_header_timeout 10s\n      }\n", "")
    for name in ("CORE", "STREAMING", "CHAT", "HLS", "NOTIFICATIONS", "VOD", "GATEWAY", "WEB"):
        source = source.replace("{$" + name + "_UPSTREAM:http:" , "{$" + name + "_UPSTREAM:https:")
    source = source.replace("      import proxy_headers", """      import proxy_headers
      transport http {
        tls_trust_pool file /run/secrets/ca.crt
        response_header_timeout 10s
      }""")
    if PROFILE == "local":
        # The same TLS entry serves the Mac and LAN clients. Only configured names are accepted;
        # aliases redirect to the canonical origin used by cookies, CSRF, WS and media URLs.
        source = source.replace("https://localhost:3443 {", "https://:3443 {")
        # The WAF (ADR-031) is the public entry: Caddy takes the client address from its X-Forwarded-For
        # and from no other source, and forwards that address to the services that trust Caddy.
        source = source.replace("  auto_https off\n", """  auto_https off
  servers {
    trusted_proxies static {$LOCAL_WAF_IP}
    trusted_proxies_strict
    client_ip_headers X-Forwarded-For
  }
""", 1)
        source = source.replace("header_up X-Forwarded-For {remote_host}", "header_up X-Forwarded-For {client_ip}")
        source = source.replace("header_up X-Real-IP {remote_host}", "header_up X-Real-IP {client_ip}")
        source = source.replace("  route {", """  route {
    @foreignHost {
      # Keep aliases separate: the canonical host and LAN IP may coincide with a default or each other.
      not host localhost 127.0.0.1
      not host {$LOCAL_PUBLIC_HOST:localhost}
      not host {$LOCAL_LAN_IP:127.0.0.1}
    }
    respond @foreignHost 421
    @aliasHost not host {$LOCAL_PUBLIC_HOST:localhost}
    redir @aliasHost {$WEB_ORIGIN:https://localhost:3445}{uri} 307""", 1)
        source = source.replace("https://streaming:", "https://live:")
        # The SSR web container listens with TLS on 3443 (SPEC-18).
        source = source.replace("{$WEB_UPSTREAM:https://web:3000}", "{$WEB_UPSTREAM:https://web:3443}")
    # The SSR upstream reuses the existing web certificate (SAN web), including P1 web-ssr.
    web_start = source.index("    reverse_proxy @web ")
    trust_start = source.index("        tls_trust_pool", web_start)
    source = source[:trust_start] + "        tls_server_name web\n" + source[trust_start:]
    # Host-only session cookies remain on the public origin; private credentials never enter logs.
    return source


def render_mobile_proxy(gateway_replicas=2):
    """Caddyfile of the mobile entry's reverse proxy (ADR-040): same Gateways, no route to Web SSR."""
    hsts_max_age = os.environ.get("HSTS_MAX_AGE", "300")
    if not hsts_max_age.isdigit():
        raise RuntimeError("HSTS_MAX_AGE must be a whole number of seconds")
    upstreams = ["https://gateway:8097"]
    if gateway_replicas == 2:
        upstreams.append("https://gateway-2:8097")
    template = (ROOT / "infra/local/Caddyfile.mobile").read_text()
    return template.replace("@GATEWAY_UPSTREAMS@", " ".join(upstreams)).replace("@HSTS_MAX_AGE@", str(int(hsts_max_age)))


def local_network():
    """Choose an unused private Docker subnet; allow an explicit subnet/IP pair."""
    configured = os.environ.get("LOCAL_SUBNET")
    occupied = None if configured else occupied_subnets()
    if configured:
        subnet = ipaddress.ip_network(configured)
    else:
        subnet = free_subnet(occupied)
        if subnet is None:
            raise RuntimeError("Choose an unused LOCAL_SUBNET and LOCAL_PROXY_IP before init")
    proxy_ip = ipaddress.ip_address(os.environ.get("LOCAL_PROXY_IP", str(subnet.network_address + 2)))
    if subnet.version != 4 or not subnet.is_private or subnet.prefixlen > 27:
        raise RuntimeError("LOCAL_SUBNET must be a private IPv4 network with room for the local services and test tools")
    dynamic_range = list(subnet.subnets(prefixlen_diff=1))[1]
    if proxy_ip not in subnet or proxy_ip in dynamic_range or proxy_ip in (subnet.network_address, subnet.broadcast_address, subnet.network_address + 1):
        raise RuntimeError("LOCAL_PROXY_IP must be a usable address in the private IPv4 LOCAL_SUBNET")
    edge = edge_network(subnet, occupied)
    return {"LOCAL_SUBNET": str(subnet), "LOCAL_PROXY_IP": str(proxy_ip), "LOCAL_DYNAMIC_RANGE": str(dynamic_range),
            "LOCAL_GATEWAY_IP": gateway_ip(subnet, proxy_ip), **edge,
            **gateway_network(subnet, proxy_ip, edge["LOCAL_EDGE_SUBNET"], occupied)}


def edge_candidates(occupied):
    """Docker networks are inspected only when the edge subnet has to be chosen."""
    if occupied is not None or os.environ.get("LOCAL_EDGE_SUBNET"):
        return occupied or []
    return occupied_subnets()


def occupied_subnets():
    ids = run(["docker", "network", "ls", "-q"]).split()
    networks = json.loads(run(["docker", "network", "inspect", *ids])) if ids else []
    return [ipaddress.ip_network(c["Subnet"]) for n in networks for c in (n.get("IPAM", {}).get("Config") or []) if c.get("Subnet")]


def free_subnet(occupied, exclude=()):
    taken = [n for n in (*occupied, *(ipaddress.ip_network(e) for e in exclude)) if n.version == 4]
    candidates = (ipaddress.ip_network(f"192.168.{octet}.0/24") for octet in range(240, 255))
    return next((c for c in candidates if not any(c.overlaps(n) for n in taken)), None)


def edge_network(subnet, occupied):
    """Edge zone shared only by the WAF and the reverse proxies (ADR-031, ADR-040), with fixed addresses."""
    configured = os.environ.get("LOCAL_EDGE_SUBNET")
    edge = ipaddress.ip_network(configured) if configured else free_subnet(edge_candidates(occupied), exclude=(subnet,))
    if edge is None:
        raise RuntimeError("Choose an unused LOCAL_EDGE_SUBNET before init")
    if edge.version != 4 or not edge.is_private or edge.prefixlen > 29 or edge.overlaps(ipaddress.ip_network(subnet)):
        raise RuntimeError("LOCAL_EDGE_SUBNET must be a private IPv4 network separate from LOCAL_SUBNET")
    return {"LOCAL_EDGE_SUBNET": str(edge), "LOCAL_WAF_IP": str(edge.network_address + 2),
            "LOCAL_EDGE_PROXY_IP": str(edge.network_address + 3),
            "LOCAL_EDGE_MOBILE_PROXY_IP": str(edge.network_address + 4)}


def static_ip(subnet, taken, role):
    subnet = ipaddress.ip_network(subnet)
    taken = {ipaddress.ip_address(address) for address in taken}
    dynamic_range = list(subnet.subnets(prefixlen_diff=1))[1]
    candidate = next(subnet.network_address + offset for offset in range(3, 16) if subnet.network_address + offset not in taken)
    if candidate in dynamic_range:
        raise RuntimeError(f"LOCAL_SUBNET has no static address left for the {role}")
    return str(candidate)


def gateway_ip(subnet, proxy_ip):
    """Fixed Gateway address in the static half: Core trusts it to forward the client address (SPEC-16)."""
    return static_ip(subnet, (proxy_ip,), "Gateway")


def gateway_network(subnet, proxy_ip, edge, occupied, configured=None, primary=None):
    """The API bridge and the WAF bridge each reach a different side of the Gateway entry."""
    configured = configured or os.environ.get("LOCAL_INGRESS_SUBNET")
    ingress = ipaddress.ip_network(configured) if configured else free_subnet(
        occupied if occupied is not None else occupied_subnets(), exclude=(subnet, edge))
    if ingress is None or ingress.version != 4 or not ingress.is_private or ingress.prefixlen > 28 or any(
            ingress.overlaps(ipaddress.ip_network(zone)) for zone in (subnet, edge)):
        raise RuntimeError("Choose a private LOCAL_INGRESS_SUBNET separate from the API and edge networks")
    gateway = primary or gateway_ip(subnet, proxy_ip)
    return {"LOCAL_INGRESS_SUBNET": str(ingress), "LOCAL_INGRESS_PROXY_IP": str(ingress.network_address + 2),
            "LOCAL_INGRESS_MOBILE_PROXY_IP": str(ingress.network_address + 3),
            "LOCAL_INGRESS_DYNAMIC_RANGE": str(list(ingress.subnets(prefixlen_diff=1))[1]),
            "LOCAL_GATEWAY_2_IP": static_ip(subnet, (proxy_ip, gateway), "second Gateway")}


def mobile_entry(env):
    """Mobile entry (ADR-040): port, origin and proxy addresses, kept or derived from the rest of `env`.

    Installations created before the mobile entry have none of these values. They are derived on every
    read and persisted by init, without rotating any secret.
    """
    entry = {}
    if "LOCAL_EDGE_SUBNET" in env:
        entry["LOCAL_EDGE_MOBILE_PROXY_IP"] = env.get("LOCAL_EDGE_MOBILE_PROXY_IP") or str(
            ipaddress.ip_network(env["LOCAL_EDGE_SUBNET"]).network_address + 4)
    if "LOCAL_INGRESS_SUBNET" in env:
        entry["LOCAL_INGRESS_MOBILE_PROXY_IP"] = env.get("LOCAL_INGRESS_MOBILE_PROXY_IP") or str(
            ipaddress.ip_network(env["LOCAL_INGRESS_SUBNET"]).network_address + 3)
    mobile_port = port("P1_MOBILE_HTTPS_PORT", MOBILE_HTTPS_PORT, env)
    if mobile_port in configured_ports(env):
        raise RuntimeError("P1_MOBILE_HTTPS_PORT must differ from the browser HTTPS and RTMPS ports")
    entry["P1_MOBILE_HTTPS_PORT"] = mobile_port
    entry["MOBILE_ORIGIN"] = env.get("MOBILE_ORIGIN") or "https://" + env.get("LOCAL_PUBLIC_HOST", "localhost") + ":" + mobile_port
    return entry


def initialize():
    if STATE.exists():
        env = environment()
        path = STATE / "environment.env"
        stored = path.read_text()
        lines = [line for line in stored.splitlines() if line]
        occupied = None
        if PROFILE == "local" and "LOCAL_SUBNET" in env and "LOCAL_EDGE_SUBNET" not in env:
            # States initialized before ADR-031 get the edge zone (WAF and Caddy) in a new free subnet;
            # a WAF address from the API subnet is replaced.
            occupied = occupied_subnets()
            env.update(edge_network(env["LOCAL_SUBNET"], occupied))
            lines = [line for line in lines if not line.startswith("LOCAL_WAF_IP=")]
        if PROFILE == "local" and "LOCAL_SUBNET" in env and "LOCAL_INGRESS_SUBNET" not in env:
            env.update(gateway_network(env["LOCAL_SUBNET"], env["LOCAL_PROXY_IP"], env["LOCAL_EDGE_SUBNET"],
                                       occupied, primary=env["LOCAL_GATEWAY_IP"]))
        keys = ("LOCAL_GATEWAY_IP", "LOCAL_EDGE_SUBNET", "LOCAL_WAF_IP", "LOCAL_EDGE_PROXY_IP",
                "LOCAL_INGRESS_SUBNET", "LOCAL_INGRESS_PROXY_IP", "LOCAL_INGRESS_DYNAMIC_RANGE", "LOCAL_GATEWAY_2_IP",
                "LOCAL_EDGE_MOBILE_PROXY_IP", "LOCAL_INGRESS_MOBILE_PROXY_IP", "P1_MOBILE_HTTPS_PORT", "MOBILE_ORIGIN")
        if PROFILE == "local" and "LOCAL_SUBNET" in env:
            # States initialized before ADR-040 get the mobile entry's port, origin and addresses.
            env.update(mobile_entry(env))
        missing = [key for key in keys if PROFILE == "local" and key in env
                   and not any(line.startswith(key + "=") for line in lines)]
        if missing:
            # Persist the derived addresses so documented raw Compose commands work after upgrading
            # a state initialized before SPEC-16, ADR-031 or ADR-040, without rotation.
            temporary = path.with_suffix(".network.tmp")
            temporary.write_text("\n".join(lines) + "\n" + "".join(f"{key}={env[key]}\n" for key in missing))
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        if PROFILE == "local" and "LOCAL_SUBNET" in env and not (STATE / "Caddyfile.mobile").exists():
            mobile_caddyfile = STATE / "Caddyfile.mobile"
            mobile_caddyfile.write_text(render_mobile_proxy())
            os.chmod(mobile_caddyfile, 0o600)
        print(f"Existing {PROJECT} state retained: {STATE}")
        return env
    https_port, rtmps_port = configured_ports(os.environ)
    HERE.mkdir(exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".p1-init-", dir=HERE))
    os.chmod(temporary, 0o700)
    try:
        def openssl(*args, **kwargs): return run(["openssl", *args], cwd=temporary, **kwargs)
        openssl("req","-x509","-newkey","rsa:2048","-nodes","-keyout","ca.key","-out","ca.crt","-days","365" if PROFILE == "local" else "30","-sha256","-subj","/CN=STREAMING P1 local CA")
        names = ("core","streaming","chat","mediamtx","postgres","db","chat-redis","web")
        for name in names:
            openssl("req","-newkey","rsa:2048","-nodes","-keyout",name+".key","-out",name+".csr","-subj","/CN="+name)
            extension = temporary / (name+".ext")
            alias = {"streaming": "live", "mediamtx": "media-server", "postgres": "core-db", "db": "live-db", "chat-redis": "chat-db", "web": "proxy"}.get(name)
            extra = ",DNS:" + alias if PROFILE == "local" and alias else ""
            extension.write_text("basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:"+name+extra+",DNS:localhost,IP:127.0.0.1\n")
            openssl("x509","-req","-in",name+".csr","-CA","ca.crt","-CAkey","ca.key","-CAcreateserial","-out",name+".crt","-days","90" if PROFILE == "local" else "14","-sha256","-extfile",str(extension))
        keys = ("CORE_DB_PASSWORD","STREAMING_DB_PASSWORD","CORE_RATE_LIMIT_HMAC_SECRET","CORE_STREAMING_SERVICE_TOKEN",
                "CORE_STREAMING_CATALOG_SERVICE_TOKEN","CORE_STREAMING_CONSUMER_TOKEN","CHAT_CORE_SERVICE_TOKEN",
                "CHAT_SESSION_EVENTS_TOKEN","MEDIA_AUTH_TOKEN","MEDIA_HLS_SECRET","MEDIA_CONTROL_PASSWORD",
                "MEDIA_DATABASE_PASSWORD","STREAMING_MEDIA_ADAPTER_SERVICE_TOKEN","STREAMING_VIEWER_LEASE_HMAC_KEY",
                "CORE_INTERNAL_TLS_KEYSTORE_PASSWORD")
        env = {key: secrets.token_urlsafe(36) for key in keys}
        openssl("pkcs12","-export","-in","core.crt","-inkey","core.key","-certfile","ca.crt","-out","core-internal.p12",
                "-passout","env:P1_KEYSTORE_PASSWORD",env={**os.environ,"P1_KEYSTORE_PASSWORD":env["CORE_INTERNAL_TLS_KEYSTORE_PASSWORD"]})
        # Preserve JDK public roots for HTTPS providers; append our local CA.
        run(["docker","run","--rm","--network","none","--user",f"{os.getuid()}:{os.getgid()}","-v",str(temporary)+":/state","eclipse-temurin:25-jdk",
             "sh","-c",'keytool -importkeystore -noprompt -srckeystore "$JAVA_HOME/lib/security/cacerts" -srcstorepass changeit -destkeystore /state/truststore.p12 -deststoretype PKCS12 -deststorepass changeit'])
        run(["docker","run","--rm","--network","none","--user",f"{os.getuid()}:{os.getgid()}","-v",str(temporary)+":/state","eclipse-temurin:25-jdk",
             "keytool","-importcert","-noprompt","-alias","p1-ca","-file","/state/ca.crt","-keystore","/state/truststore.p12","-storetype","PKCS12","-storepass","changeit"])
        fingerprint = openssl("x509","-in","streaming.crt","-noout","-fingerprint","-sha256").strip().split("=")[-1].replace(":","").lower()
        env.update({"P1_STATE":str(STATE),"P1_HTTPS_PORT":https_port,"P1_RTMPS_PORT":rtmps_port,"WEB_ORIGIN":"https://localhost:"+https_port,"CORE_INTERNAL_TLS_KEYSTORE":str(STATE / "core-internal.p12"),
                    "STREAMING_CERT_FINGERPRINT":fingerprint})
        if PROFILE == "local":
            env.update(local_network())
            # configured_ports validated the browser and RTMPS ports; the mobile entry adds its own (ADR-040).
            env.update(mobile_entry({**os.environ, **env}))
        (temporary / "Caddyfile").write_text(render_proxy())
        if PROFILE == "local":
            (temporary / "Caddyfile.mobile").write_text(render_mobile_proxy())
        (temporary / "environment.env").write_text("".join(f"{key}={value}\n" for key,value in sorted(env.items())))
        (temporary / "owner.json").write_text(json.dumps({"project":PROJECT,"root":str(ROOT)},indent=2)+"\n")
        # Only individual files are bind-mounted. Their host parent stays 0700; runtime UID can read them.
        for path in temporary.iterdir(): os.chmod(path, 0o644 if path.suffix in (".crt",".key",".p12") else 0o600)
        os.chmod(temporary / "ca.key", 0o600) # Never mounted into any runtime.
        temporary.rename(STATE)
        print(f"Created local CA and private configuration: {STATE}; no system trust changed")
        return environment()
    except BaseException:
        # Preserve private diagnostics, never delete an operator's pre-existing state.
        print(f"Incomplete private initialization retained at {temporary}")
        raise


def environment():
    if STATE.is_symlink(): raise RuntimeError("P1 state must not be a symlink")
    owner = json.loads((STATE / "owner.json").read_text())
    if owner != {"project":PROJECT,"root":str(ROOT)}: raise RuntimeError("State belongs to another project/checkout")
    env = dict(os.environ)
    for line in (STATE / "environment.env").read_text().splitlines():
        key, value = line.split("=",1)
        if not re.fullmatch(r"[A-Z_0-9]+",key): raise RuntimeError("Invalid environment key")
        env[key] = value
    if env.get("P1_STATE") != str(STATE): raise RuntimeError("State path differs from the selected profile")
    if "LOCAL_SUBNET" in env and "LOCAL_GATEWAY_IP" not in env:
        # States initialized before SPEC-16 derive the same fixed address instead of re-running init.
        env["LOCAL_GATEWAY_IP"] = gateway_ip(env["LOCAL_SUBNET"], env["LOCAL_PROXY_IP"])
    if "LOCAL_SUBNET" in env and "LOCAL_EDGE_SUBNET" not in env:
        # The edge zone needs a free subnet, chosen and persisted only by init; until then Compose stops
        # with "Run init" instead of trusting a WAF address from the API subnet.
        env.pop("LOCAL_WAF_IP", None)
    https_port, _ = configured_ports(env)
    host = env.get("LOCAL_PUBLIC_HOST", "localhost") if PROFILE == "local" else "localhost"
    if PROFILE == "local":
        import runpy
        network = runpy.run_path(str(ROOT / "infra/local/network_config.py"))
        network["validate"](env)
        env.update(mobile_entry(env))
    if env["WEB_ORIGIN"]!="https://"+host+":"+https_port:raise RuntimeError("Origin and HTTPS port differ; keep the initialized ports")
    if PROFILE == "local" and env["MOBILE_ORIGIN"] != "https://" + host + ":" + env["P1_MOBILE_HTTPS_PORT"]:
        raise RuntimeError("Mobile origin and port differ; keep the initialized ports")
    return env


def port(key,default,env=None):
    value=(os.environ if env is None else env).get(key,default)
    if not value.isascii() or not value.isdecimal() or not 1024<=int(value)<=65535:
        raise RuntimeError(key+" must be an unprivileged TCP port")
    return value


def configured_ports(env):
    https_port = port("P1_HTTPS_PORT", HTTPS_PORT, env)
    rtmps_port = port("P1_RTMPS_PORT", RTMPS_PORT, env)
    if PROFILE == "load" and (https_port, rtmps_port) != (HTTPS_PORT, RTMPS_PORT):
        raise RuntimeError("The isolated load profile requires ports 3444 and 11937")
    return https_port, rtmps_port


def command(env, *args, s3=False, broker=None, discovery=False, timeout=180):
    if env.get("P1_STATE") != str(STATE): raise RuntimeError("Command state differs from the selected profile")
    if PROFILE == "local" and s3:
        raise RuntimeError("The local installation uses filesystem; use the P1 profile for external S3")
    if broker is None:
        broker = PROFILE == "local"
    if discovery and (PROFILE != "local" or not broker):
        raise RuntimeError("Service Discovery requires the integrated local profile")
    compose = ROOT / "compose.yaml" if PROFILE == "local" else HERE / ("compose.s3.yaml" if s3 else "compose.yaml")
    certificate = STATE / "web.crt"
    if PROFILE == "local" and (STATE / "Caddyfile").exists():
        env = {**env, "GATEWAY_EDGE_CONFIG_SHA256": hashlib.sha256((STATE / "Caddyfile").read_bytes()).hexdigest()}
    if PROFILE == "local" and (STATE / "Caddyfile.mobile").exists():
        env = {**env, "MOBILE_EDGE_CONFIG_SHA256": hashlib.sha256((STATE / "Caddyfile.mobile").read_bytes()).hexdigest()}
    if PROFILE == "local" and certificate.exists():
        # Containers keep a replaced web.crt through their bind mount; its fingerprint (a label in
        # compose.yaml) makes Compose recreate web, proxy and waf after lan reissues it.
        env = {**env, "WEB_CERT_SHA256": hashlib.sha256(certificate.read_bytes()).hexdigest()}
    cmd = ["docker","compose","--env-file",str(STATE / "environment.env"),"-p",PROJECT,"-f",str(compose)]
    if broker:
        if PROFILE != "local": raise RuntimeError("The broker overlay currently targets the root local profile")
        if not env.get("BROKER_STREAMING_PASSWORD"): raise RuntimeError("Run python3 infra/local/dev.py init first")
        definitions = STATE / "broker-definitions.json"
        if definitions.is_file():
            env = {**env, "BROKER_DEFINITIONS_SHA256": hashlib.sha256(definitions.read_bytes()).hexdigest()}
        cmd += ["-f",str(ROOT / "infra/broker/compose.yaml"),"-f",str(ROOT / "infra/audit/compose.yaml")]
    if discovery:
        cmd += ["-f", str(ROOT / "infra/local/compose.service-discovery.yaml")]
    if s3 and env.get("CORE_IMAGE_S3_ENDPOINT") and not env["CORE_IMAGE_S3_ENDPOINT"].startswith("https://"):
        raise RuntimeError("The TLS profile requires an HTTPS S3 endpoint")
    return run([*cmd,*args],cwd=ROOT,env=env,timeout=timeout)


# Audit databases created before ADR-032 only accept Core/VOD evidence. The owner widens the CHECK
# once; the runtime roles never get DDL. Until then WAF events wait unacknowledged in audit.waf.
AUDIT_UPGRADE = """DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'audit.events'::regclass
   AND conname = 'events_producer_check' AND pg_get_constraintdef(oid) LIKE '%waf%') THEN
  ALTER TABLE audit.events DROP CONSTRAINT IF EXISTS events_producer_check,
   ADD CONSTRAINT events_producer_check CHECK (producer IN ('core','vod','waf'));
 END IF;
END $$;"""


def upgrade_audit_store(env):
    command(env, "exec", "-T", "audit-db", "psql", "-v", "ON_ERROR_STOP=1", "-q", "-U", "audit_owner", "-d", "audit",
            "-c", AUDIT_UPGRADE, broker=True)


def reconcile_broker_cluster(env, timeout=150, *, runner=None):
    """Wait for three persistent nodes, import the current topology, and heal queue membership."""
    required = ("rabbit@broker", "rabbit@broker-2", "rabbit@broker-3")

    def broker_cli(*args):
        if runner is not None:
            return runner("exec", "-T", "--user", "rabbitmq", "broker-1", *args, timeout=120)
        return command(env, "exec", "-T", "--user", "rabbitmq", "broker-1", *args,
                       broker=True, timeout=120)

    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            last = broker_cli("rabbitmq-diagnostics", "-q", "cluster_status")
            running = last.split("Running Nodes", 1)[1] if "Running Nodes" in last else ""
            running = re.split(r"\n\s*(?:Versions|Maintenance status|Feature flags|Cluster uptime)", running, maxsplit=1)[0]
            if set(required).issubset(re.findall(r"rabbit@[A-Za-z0-9._-]+", running)):
                break
        except RuntimeError:
            pass
        time.sleep(2)
    else:
        raise RuntimeError("RabbitMQ did not form the three-node cluster; inspect private Compose diagnostics")

    # Existing installations keep their original node/volume. Import after the peers have joined so
    # new quorum queues are born with three members, then add replicas to queues created on one node.
    broker_cli("rabbitmqctl", "import_definitions", "/run/secrets/broker-definitions.json")
    for node in required[1:]:
        broker_cli("rabbitmq-queues", "grow", node, "all", "--vhost-pattern", "^streaming-p2$")

    raw = broker_cli("rabbitmqctl", "-q", "list_queues", "-p", "streaming-p2", "name", "type", "leader", "members", "--formatter", "json")
    try:
        queues = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Could not verify RabbitMQ quorum membership") from exc
    if not queues or any(q.get("type") != "quorum" or not q.get("leader") or len(q.get("members", [])) != 3 for q in queues):
        raise RuntimeError("RabbitMQ queues are not all healthy three-member quorum queues")


def wait_local(env, timeout=180):
    """Check TLS and both real public API and the separately built Web image, on both public entries."""
    context = ssl.create_default_context(cafile=str(STATE / "ca.crt"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener.open(env["WEB_ORIGIN"] + "/api/taxonomy", timeout=5) as response:
                assert "categories" in json.load(response)
            request = urllib.request.Request(env["WEB_ORIGIN"] + "/", headers={"Accept": "text/html"})
            with opener.open(request, timeout=5) as response:
                assert '<div id="root">' in response.read().decode()
            # The mobile entry serves the same API through its own reverse proxy (ADR-040).
            with opener.open(env["MOBILE_ORIGIN"] + "/api/taxonomy", timeout=5) as response:
                assert "categories" in json.load(response)
            return
        except (urllib.error.URLError, TimeoutError, ValueError, AssertionError):
            time.sleep(2)
    raise RuntimeError("Local Web/API did not become ready; inspect compose ps/logs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init","build","up","status","down","reset","lan"))
    parser.add_argument("--host", help="LAN DNS name ending in .local, or private IPv4 address (lan action)")
    parser.add_argument("--address", help="Current private IPv4 address of this host (lan action)")
    parser.add_argument("--loopback", action="store_true", help="Disable LAN access and restore localhost (lan action)")
    parser.add_argument("--s3", action="store_true", help="External private S3; configure its environment first")
    parser.add_argument("--broker", action="store_true", default=PROFILE == "local",
                        help="RabbitMQ transport (already included in the local profile)")
    parser.add_argument("--replicas", type=int, choices=(1,2), default=1)
    parser.add_argument("--gateway-replicas", type=int, choices=(1, 2),
                        help="Number of private Gateways for the local up action (default: 2)")
    parser.add_argument("--service-discovery", action="store_true",
                        help="Enable private Consul discovery of Gateways for this local up")
    parser.add_argument("--confirm-disposable", action="store_true", help="Required to remove only this project's volumes")
    args = parser.parse_args()
    if args.gateway_replicas is not None and (PROFILE != "local" or args.action != "up"):
        parser.error("--gateway-replicas requires infra/local/dev.py up")
    if args.service_discovery and (PROFILE != "local" or args.action != "up"):
        parser.error("--service-discovery requires infra/local/dev.py up")
    if args.action == "lan" and PROFILE != "local":
        parser.error("LAN access is only available in infra/local/dev.py")
    if args.action != "lan" and (args.host or args.address or args.loopback):
        parser.error("--host, --address and --loopback require the lan action")
    if args.loopback and (args.host or args.address):
        parser.error("--loopback cannot be combined with --host or --address")
    if PROFILE == "local" and args.replicas != 1:
        raise RuntimeError("The local installation uses one replica per service; use P1 for replica tests")
    # Lock outside .state so initialization is serialized too.
    with open(HERE / LOCK_NAME,"a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        env = initialize() if args.action=="init" else environment()
        compose_options = {"s3": args.s3, "broker": args.broker}
        if args.service_discovery or (PROFILE == "local" and args.action in {"status", "down", "reset"}
                                      and (STATE / "consul.json").is_file()):
            # Include the overlay for cleanup even after returning to the fixed destination.
            compose_options["discovery"] = True
        if args.action == "lan":
            import runpy
            network = runpy.run_path(str(ROOT / "infra/local/network_config.py"))
            network["configure"](env, STATE, run, host=args.host, address=args.address, loopback=args.loopback)
            print("Network configuration saved; run python3 infra/local/dev.py up to apply it")
            return
        if args.broker and args.action=="init":
            if PROFILE != "local": raise RuntimeError("Use infra/local/dev.py init")
            import runpy
            setup = runpy.run_path(str(ROOT / "infra/broker/bootstrap.py"))
            env = setup["initialize"](env, STATE, run)
            print("P2 broker certificates, credentials and topology ready; existing data retained")
            recovery = runpy.run_path(str(ROOT / "infra/local/recovery_config.py"))
            env = recovery["initialize"](env, STATE, run)
            print("Cuentas recovery keys and broker publication configured")
            notifications = runpy.run_path(str(ROOT / "infra/local/notifications_config.py"))
            env = notifications["initialize"](env, STATE, run)
            print("Notifications certificates, database and service credentials ready (emails visible at http://127.0.0.1:8025)")
            vod = runpy.run_path(str(ROOT / "infra/local/vod_config.py"))
            env = vod["initialize"](env, STATE, run)
            print("VOD, MinIO and Gateway private configuration ready")
            chat = runpy.run_path(str(ROOT / "infra/local/chat_config.py"))
            env = chat["initialize"](env, STATE, run)
            print("Chat PostgreSQL certificate and credentials ready")
            cache = runpy.run_path(str(ROOT / "infra/local/catalog_cache_config.py"))
            env = cache["initialize"](env, STATE, run)
            print("Catalog Redis certificate and credentials ready")
            audit = runpy.run_path(str(ROOT / "infra/local/audit_config.py"))
            env = audit["initialize"](env, STATE, run)
            print("Security Logger and Auditor certificates and credentials ready")
        if args.action=="build":
            build_args = ("--profile","tools","build") if args.broker else ("build",)
            command(env,*build_args,s3=args.s3,broker=args.broker,timeout=1800)
            print("Current runtime images built")
        elif args.action=="up":
            if args.service_discovery:
                import runpy
                setup = runpy.run_path(str(ROOT / "infra/local/discovery_config.py"))
                env = setup["initialize"](env, STATE, run)
                model = command(env, "--profile", "tools", "config", "--format", "json", **compose_options)
                runpy.run_path(str(ROOT / "infra/local/network_policy.py"))["validate"](json.loads(model))
            if PROFILE == "local" and args.broker:
                # Dependents need the vhost, accounts, ACLs and three-member quorum queues
                # before their own healthchecks can pass. Form and provision RabbitMQ first.
                command(env, "up", "-d", "--wait", "--wait-timeout", "180",
                        "broker-1", "broker-2", "broker-3", **compose_options, timeout=360)
                reconcile_broker_cluster(env)
            (STATE / "Caddyfile").write_text(render_proxy(args.gateway_replicas or 2))
            if PROFILE == "local":
                # Both entries list the same Gateways (ADR-040); each proxy has its own file and fingerprint.
                (STATE / "Caddyfile.mobile").write_text(render_mobile_proxy(args.gateway_replicas or 2))
            up_args = ("up", "-d", "--remove-orphans", "--wait", "--wait-timeout", "180") if PROFILE == "local" else ("up", "-d")
            if PROFILE == "local":
                up_args += ("--scale", f"gateway-2={(args.gateway_replicas or 2) - 1}")
            command(env,*up_args,"--scale",f"core={args.replicas}","--scale",f"chat={args.replicas}",
                    **compose_options, timeout=360 if PROFILE == "local" else 180)
            if PROFILE == "local":
                if args.broker:
                    upgrade_audit_store(env)
                wait_local(env)
                print(f"Ready {PROJECT}: {env['WEB_ORIGIN']} (local CA required in the browser)")
                print(f"Mobile entry: {env['MOBILE_ORIGIN']} (build the app with -PvaultOrigin={env['MOBILE_ORIGIN']})")
                print("Emails sent by Notifications are caught by Mailpit: http://127.0.0.1:8025")
                return
            web_id = command(env,"ps","-q","web",s3=args.s3,broker=args.broker).strip()
            networks = json.loads(run(["docker","inspect",web_id]))[0]["NetworkSettings"]["Networks"]
            if len(networks)!=1: raise RuntimeError("Review trusted proxy when changing topology")
            env["WEB_PROXY_IP"] = next(iter(networks.values()))["IPAddress"]
            path = STATE / "environment.env"
            lines = [line for line in path.read_text().splitlines() if not line.startswith("WEB_PROXY_IP=")]
            path.write_text("\n".join([*lines,"WEB_PROXY_IP="+env["WEB_PROXY_IP"]])+"\n")
            command(env,"up","-d","--no-deps","--scale",f"core={args.replicas}","core",s3=args.s3,broker=args.broker)
            print(f"Started {PROJECT}: {env['WEB_ORIGIN']}; wait for health/status before use")
        elif args.action=="status": print(command(env,"ps",**compose_options))
        elif args.action=="down":
            down_args = ("down", "--remove-orphans") if PROFILE == "local" else ("down",)
            command(env,*down_args,**compose_options)
            print("Stopped; persistent volumes retained")
        elif args.action=="reset":
            if not args.confirm_disposable: raise RuntimeError(f"Reset requires --confirm-disposable; only {PROJECT} volumes are removed")
            command(env,"down","--volumes","--remove-orphans",**compose_options); print(f"Only {PROJECT} disposable volumes removed; private config retained")


if __name__=="__main__": main()
