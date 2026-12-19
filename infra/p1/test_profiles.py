"""Profile ownership and destructive-command isolation; no Docker operations."""
import base64
import importlib.util
import json
import os
import re
import runpy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


def module(profile="default"):
    with patch.dict(os.environ, {"P1_PROFILE": profile}):
        spec = importlib.util.spec_from_file_location("p1_profile_test", Path(__file__).with_name("manage.py"))
        value = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(value)
        return value


class Profiles(unittest.TestCase):
    def test_default_and_load_have_distinct_state_ports_project_and_lock(self):
        default, load = module(), module("load")
        self.assertEqual((default.STATE.name, default.PROJECT, default.HTTPS_PORT, default.RTMPS_PORT, default.LOCK_NAME),
                         (".state", "streaming-p1", "3443", "11936", ".manage.lock"))
        self.assertEqual((load.STATE.name, load.PROJECT, load.HTTPS_PORT, load.RTMPS_PORT, load.LOCK_NAME),
                         (".state-load", "streaming-p1-load", "3444", "11937", ".manage-load.lock"))
        self.assertEqual(default.configured_ports({"P1_HTTPS_PORT": "3450"}), ("3450", "11936"))

    def test_unknown_profile_and_load_port_override_fail(self):
        with self.assertRaisesRegex(RuntimeError, "P1_PROFILE"):
            module("other-project")
        load = module("load")
        with self.assertRaisesRegex(RuntimeError, "3444 and 11937"):
            load.configured_ports({"P1_HTTPS_PORT": "3443"})
        with self.assertRaisesRegex(RuntimeError, "unprivileged"):
            load.configured_ports({"P1_HTTPS_PORT": "443"})

    def test_state_owner_and_path_must_match_selected_profile(self):
        load = module("load")
        with tempfile.TemporaryDirectory() as directory:
            load.STATE = Path(directory)
            owner = load.STATE / "owner.json"
            env = load.STATE / "environment.env"
            owner.write_text(json.dumps({"project": load.PROJECT, "root": str(load.ROOT)}))
            env.write_text(f"P1_STATE={load.STATE}\nWEB_ORIGIN=https://localhost:3444\n")
            with patch.dict(os.environ, {"P1_HTTPS_PORT": "3444", "P1_RTMPS_PORT": "11937"}):
                self.assertEqual(load.environment()["P1_STATE"], str(load.STATE))
                env.write_text("P1_STATE=/foreign/state\nWEB_ORIGIN=https://localhost:3444\n")
                with self.assertRaisesRegex(RuntimeError, "State path"):
                    load.environment()
                owner.write_text(json.dumps({"project": "streaming-p1", "root": str(load.ROOT)}))
                with self.assertRaisesRegex(RuntimeError, "another project"):
                    load.environment()

    def test_symlink_state_is_rejected(self):
        load = module("load")
        with tempfile.TemporaryDirectory() as directory:
            load.STATE = Path(directory) / "linked"
            load.STATE.symlink_to(directory, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, "symlink"):
                load.environment()

    def test_init_upgrades_legacy_gateway_address_without_rotating_private_state(self):
        local = module("local")
        with tempfile.TemporaryDirectory() as directory:
            local.STATE = Path(directory)
            (local.STATE / "owner.json").write_text(json.dumps({"project": local.PROJECT, "root": str(local.ROOT)}))
            path = local.STATE / "environment.env"
            original = (f"P1_STATE={local.STATE}\nWEB_ORIGIN=https://localhost:3445\n"
                        "LOCAL_SUBNET=192.168.241.0/24\nLOCAL_PROXY_IP=192.168.241.2\n"
                        "CORE_DB_PASSWORD=fixture-only-preserved\n")
            path.write_text(original)
            # A WAF address from the API subnet (first ADR-031 layout) is replaced by the edge zone.
            original += "LOCAL_WAF_IP=192.168.241.4\n"
            path.write_text(original)
            networks = ["network-id", '[{"IPAM":{"Config":[{"Subnet":"192.168.240.0/24"}]}}]']
            with patch.dict(os.environ, {}, clear=True), patch("builtins.print"), \
                    patch.object(local, "run", side_effect=networks):
                local.initialize()
                upgraded = path.read_text()
                kept = original.replace("LOCAL_WAF_IP=192.168.241.4\n", "")
                self.assertEqual(upgraded, kept + "LOCAL_GATEWAY_IP=192.168.241.3\nLOCAL_EDGE_SUBNET=192.168.242.0/24\n"
                                 "LOCAL_WAF_IP=192.168.242.2\nLOCAL_EDGE_PROXY_IP=192.168.242.3\n"
                                 "LOCAL_INGRESS_SUBNET=192.168.243.0/24\nLOCAL_INGRESS_PROXY_IP=192.168.243.2\n"
                                 "LOCAL_INGRESS_DYNAMIC_RANGE=192.168.243.128/25\nLOCAL_GATEWAY_2_IP=192.168.241.4\n"
                                 "LOCAL_EDGE_MOBILE_PROXY_IP=192.168.242.4\nLOCAL_INGRESS_MOBILE_PROXY_IP=192.168.243.3\n"
                                 "P1_MOBILE_HTTPS_PORT=3446\nMOBILE_ORIGIN=https://localhost:3446\n")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                local.initialize()
                self.assertEqual(path.read_text(), upgraded)

    def test_volume_removal_command_targets_only_selected_project(self):
        for profile in ("default", "load", "local"):
            selected = module(profile)
            env = {"P1_STATE": str(selected.STATE), "BROKER_STREAMING_PASSWORD": "fixture_private_password"}
            with patch.object(selected, "run", return_value="") as run:
                selected.command(env, "down", "--volumes", "--remove-orphans")
                args = run.call_args.args[0]
                self.assertEqual(args[args.index("-p") + 1], selected.PROJECT)
                self.assertEqual(args[args.index("--env-file") + 1], str(selected.STATE / "environment.env"))
                expected = selected.ROOT / "compose.yaml" if profile == "local" else selected.HERE / "compose.yaml"
                self.assertEqual(args[args.index("-f") + 1], str(expected))
                self.assertEqual(args.count("-f"), 3 if profile == "local" else 1)
                # Only the state fingerprints may be added (covered by their own test).
                passed = {k: v for k, v in run.call_args.kwargs["env"].items()
                          if k not in ("WEB_CERT_SHA256", "BROKER_DEFINITIONS_SHA256", "GATEWAY_EDGE_CONFIG_SHA256")}
                self.assertEqual(passed, env)
                with self.assertRaisesRegex(RuntimeError, "Command state"):
                    selected.command({"P1_STATE": "/foreign/state"}, "down", "--volumes")
                self.assertEqual(run.call_count, 1)

    def test_local_profile_has_separate_state_and_verified_web_upstream(self):
        local = module("local")
        self.assertEqual((local.STATE.name, local.PROJECT, local.HTTPS_PORT, local.RTMPS_PORT, local.LOCK_NAME),
                         (".state-local", "streaming-local", "3445", "11938", ".manage-local.lock"))
        proxy = local.render_proxy()
        self.assertIn("reverse_proxy https://gateway:8097 https://gateway-2:8097", proxy)
        self.assertNotIn("https://gateway-2:", local.render_proxy(1))
        self.assertNotIn("https://web:", proxy)
        self.assertNotIn("tls_insecure_skip_verify", proxy)
        self.assertIn("tls_trust_pool file /run/secrets/ca.crt", proxy)
        for profile in ("default", "load"):
            web_proxy = module(profile).render_proxy().split("    reverse_proxy @web ", 1)[1]
            self.assertIn("tls_server_name web", web_proxy)
            self.assertIn("tls_trust_pool file /run/secrets/ca.crt", web_proxy)
        routes = (local.ROOT / "apps/web/src/app/routes.ts").read_text()
        self.assertIn("route('admin', 'routes/admin.tsx')", routes)
        with self.assertRaisesRegex(RuntimeError, "filesystem"):
            local.command({"P1_STATE": str(local.STATE)}, "up", s3=True)

    def test_public_origin_sends_hsts_on_every_profile(self):
        env = {k: v for k, v in os.environ.items() if k != "HSTS_MAX_AGE"}
        for profile in ("default", "load", "local"):
            proxy = module(profile)
            with patch.dict(os.environ, env, clear=True):
                site = proxy.render_proxy().split("  route {", 1)[0]
            self.assertIn("tls /run/secrets/web.crt /run/secrets/web.key", site)
            self.assertIn('header Strict-Transport-Security "max-age=300"', site)
            with patch.dict(os.environ, {"HSTS_MAX_AGE": "31536000"}):
                site = proxy.render_proxy().split("  route {", 1)[0]
            self.assertIn('header Strict-Transport-Security "max-age=31536000"', site)
            with patch.dict(os.environ, {"HSTS_MAX_AGE": "1y"}), self.assertRaisesRegex(RuntimeError, "HSTS_MAX_AGE"):
                proxy.render_proxy()

    def test_local_caddy_takes_the_client_address_only_from_the_waf(self):
        proxy = module("local").render_proxy()
        globals_block = proxy.split("(proxy_headers)", 1)[0]
        self.assertIn("trusted_proxies static {$LOCAL_WAF_IP}", globals_block)
        self.assertIn("trusted_proxies_strict", globals_block)
        self.assertIn("client_ip_headers X-Forwarded-For", globals_block)
        self.assertIn("header_up X-Forwarded-For {client_ip}", proxy)
        self.assertIn("header_up X-Real-IP {client_ip}", proxy)
        self.assertNotIn("{remote_host}", proxy)
        # Profiles without a WAF keep taking the address from the connection.
        for profile in ("default", "load"):
            other = module(profile).render_proxy()
            self.assertNotIn("trusted_proxies", other)
            self.assertIn("header_up X-Forwarded-For {remote_host}", other)

    def test_mobile_reverse_proxy_has_its_own_configuration_and_no_route_to_ssr(self):
        # ADR-040: the mobile entry has a separate Caddy that forwards only the mobile app's paths to the Gateways.
        local = module("local")
        mobile = local.render_mobile_proxy()
        web = local.render_proxy()
        self.assertNotEqual(mobile, web)
        self.assertIn("reverse_proxy https://gateway:8097 https://gateway-2:8097", mobile)
        self.assertNotIn("https://gateway-2:", local.render_mobile_proxy(1))
        for forbidden in ("web:3443", "@web", "WEB_ORIGIN"):
            self.assertNotIn(forbidden, mobile)
        # An alias host is redirected to the mobile origin, never to the browser entry.
        self.assertIn("redir @aliasHost {$MOBILE_ORIGIN", mobile)
        # Same client-address and TLS rules as the browser entry.
        for expected in ("trusted_proxies static {$LOCAL_WAF_IP}", "trusted_proxies_strict",
                         "client_ip_headers X-Forwarded-For", "header_up X-Forwarded-For {client_ip}",
                         "tls_trust_pool file /run/secrets/ca.crt", "header_up -X-Session-Credential",
                         'header Strict-Transport-Security "max-age=300"'):
            self.assertIn(expected, mobile)
        self.assertNotIn("{remote_host}", mobile)
        # Everything the mobile app calls is admitted; pages and administration are not part of this entry.
        allowed = re.search(r"@notMobile not path (.+)", mobile).group(1).split()
        for used in ("/api/taxonomy", "/api/identity/*", "/api/profile/*", "/api/channels/*", "/api/me/*",
                     "/api/chat/*", "/api/notifications", "/api/notifications/*", "/api/vods/*", "/api/streams/*",
                     "/api/screens/*", "/api/discovery/graphql", "/hls/*", "/vod-media/*", "/realtime/chat/sessions/*"):
            self.assertIn(used, allowed)
        for other in ("/api/admin/*", "/api/watch-parties/*", "/internal/*", "/*"):
            self.assertNotIn(other, allowed)
        with patch.dict(os.environ, {"HSTS_MAX_AGE": "1y"}), self.assertRaisesRegex(RuntimeError, "HSTS_MAX_AGE"):
            local.render_mobile_proxy()

    def test_mobile_entry_is_derived_for_states_created_before_it_without_changing_the_browser_entry(self):
        local = module("local")
        env = {"P1_HTTPS_PORT": "3445", "P1_RTMPS_PORT": "11938", "LOCAL_PUBLIC_HOST": "vault.local",
               "LOCAL_EDGE_SUBNET": "192.168.242.0/24", "LOCAL_INGRESS_SUBNET": "192.168.243.0/24"}
        self.assertEqual(local.mobile_entry(env), {
            "LOCAL_EDGE_MOBILE_PROXY_IP": "192.168.242.4", "LOCAL_INGRESS_MOBILE_PROXY_IP": "192.168.243.3",
            "P1_MOBILE_HTTPS_PORT": "3446", "MOBILE_ORIGIN": "https://vault.local:3446"})
        # Values already persisted are kept: init and lan never move an entry that is in use.
        env.update(P1_MOBILE_HTTPS_PORT="3460", MOBILE_ORIGIN="https://vault.local:3460",
                   LOCAL_EDGE_MOBILE_PROXY_IP="192.168.242.5")
        self.assertEqual(local.mobile_entry(env)["P1_MOBILE_HTTPS_PORT"], "3460")
        self.assertEqual(local.mobile_entry(env)["MOBILE_ORIGIN"], "https://vault.local:3460")
        self.assertEqual(local.mobile_entry(env)["LOCAL_EDGE_MOBILE_PROXY_IP"], "192.168.242.5")

    def test_mobile_port_must_differ_from_the_browser_and_rtmps_ports(self):
        local = module("local")
        for port in ("3445", "11938"):
            env = {"P1_HTTPS_PORT": "3445", "P1_RTMPS_PORT": "11938", "P1_MOBILE_HTTPS_PORT": port}
            with self.subTest(port=port), self.assertRaisesRegex(RuntimeError, "P1_MOBILE_HTTPS_PORT"):
                local.mobile_entry(env)
        with self.assertRaisesRegex(RuntimeError, "unprivileged"):
            local.mobile_entry({"P1_MOBILE_HTTPS_PORT": "443"})

    def test_local_subnet_avoids_existing_docker_networks(self):
        local = module("local")
        with patch.dict(os.environ, {}, clear=True), patch.object(local, "run", side_effect=["network-id", '[{"IPAM":{"Config":null}},{"IPAM":{"Config":[{"Subnet":"192.168.240.0/24"}]}}]']):
            self.assertEqual(local.local_network(), {"LOCAL_SUBNET": "192.168.241.0/24", "LOCAL_PROXY_IP": "192.168.241.2", "LOCAL_DYNAMIC_RANGE": "192.168.241.128/25",
                                                     "LOCAL_GATEWAY_IP": "192.168.241.3", "LOCAL_EDGE_SUBNET": "192.168.242.0/24",
                                                     "LOCAL_WAF_IP": "192.168.242.2", "LOCAL_EDGE_PROXY_IP": "192.168.242.3",
                                                     "LOCAL_EDGE_MOBILE_PROXY_IP": "192.168.242.4",
                                                     "LOCAL_INGRESS_SUBNET": "192.168.243.0/24", "LOCAL_INGRESS_PROXY_IP": "192.168.243.2",
                                                     "LOCAL_INGRESS_MOBILE_PROXY_IP": "192.168.243.3",
                                                     "LOCAL_INGRESS_DYNAMIC_RANGE": "192.168.243.128/25", "LOCAL_GATEWAY_2_IP": "192.168.241.4"})
        # SPEC-16: the Gateway gets a static address distinct from the proxy and outside the dynamic range.
        self.assertEqual(local.gateway_ip("192.168.240.0/24", "192.168.240.3"), "192.168.240.4")
        # ADR-031: the edge zone is a separate subnet; an explicit one is validated, never overlapped.
        with patch.dict(os.environ, {"LOCAL_EDGE_SUBNET": "192.168.250.0/28"}):
            self.assertEqual(local.edge_network("192.168.240.0/24", []),
                             {"LOCAL_EDGE_SUBNET": "192.168.250.0/28", "LOCAL_WAF_IP": "192.168.250.2", "LOCAL_EDGE_PROXY_IP": "192.168.250.3",
                              "LOCAL_EDGE_MOBILE_PROXY_IP": "192.168.250.4"})
        for invalid in ("192.168.240.0/25", "8.8.8.0/24", "192.168.250.0/30"):
            with patch.dict(os.environ, {"LOCAL_EDGE_SUBNET": invalid}), self.assertRaisesRegex(RuntimeError, "LOCAL_EDGE_SUBNET"):
                local.edge_network("192.168.240.0/24", [])
        with self.assertRaisesRegex(RuntimeError, "static address"):
            local.gateway_ip("192.168.240.0/30", "192.168.240.1")
        for invalid in ("192.168.240.0", "192.168.240.1", "192.168.240.255", "192.168.241.2", "192.168.240.130"):
            with patch.dict(os.environ, {"LOCAL_SUBNET": "192.168.240.0/24", "LOCAL_PROXY_IP": invalid}):
                with self.assertRaisesRegex(RuntimeError, "usable address"):
                    local.local_network()

    def test_broker_overlay_uses_local_state_and_project(self):
        local = module("local")
        env = {"P1_STATE": str(local.STATE), "BROKER_STREAMING_PASSWORD": "fixture_private_password"}
        with patch.object(local, "run", return_value="") as run:
            local.command(env, "--profile", "tools", "build")
            args = run.call_args.args[0]
            self.assertEqual(args[args.index("-p") + 1], "streaming-local")
            self.assertEqual([args[i + 1] for i, arg in enumerate(args) if arg == "-f"],
                             [str(local.ROOT / "compose.yaml"), str(local.ROOT / "infra/broker/compose.yaml"), str(local.ROOT / "infra/audit/compose.yaml")])
            self.assertEqual(args[-3:], ["--profile", "tools", "build"])

    def test_reissued_web_certificate_changes_compose_configuration(self):
        local = module("local")
        env = {"P1_STATE": str(local.STATE), "BROKER_STREAMING_PASSWORD": "fixture_private_password"}
        seen = []
        with tempfile.TemporaryDirectory() as folder, patch.object(local, "STATE", Path(folder)), \
                patch.object(local, "run", side_effect=lambda *a, **k: seen.append(k["env"].get("WEB_CERT_SHA256")) or ""):
            env["P1_STATE"] = folder
            local.command(env, "up")
            for content in (b"first leaf", b"reissued leaf"):
                (Path(folder) / "web.crt").write_bytes(content)
                local.command(env, "up")
        self.assertIsNone(seen[0])
        self.assertEqual(len({*seen[1:]}), 2)
        self.assertNotIn("WEB_CERT_SHA256", env)
        compose = (local.ROOT / "compose.yaml").read_text()
        for service in ("web", "waf", "proxy"):
            block = compose.split(f"\n  {service}:\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn("streaming.web-certificate: ${WEB_CERT_SHA256:-}", block, service)

    def test_new_broker_definitions_recreate_the_broker(self):
        # RabbitMQ imports users and ACL only at boot (ADR-032 adds the waf producer).
        local = module("local")
        seen = []
        with tempfile.TemporaryDirectory() as folder, patch.object(local, "STATE", Path(folder)), \
                patch.object(local, "run", side_effect=lambda *a, **k: seen.append(k["env"].get("BROKER_DEFINITIONS_SHA256")) or ""):
            env = {"P1_STATE": folder, "BROKER_STREAMING_PASSWORD": "fixture_private_password"}
            for content in ('{"users": []}', '{"users": [{"name": "waf"}]}'):
                (Path(folder) / "broker-definitions.json").write_text(content)
                local.command(env, "up")
        self.assertEqual(len(set(seen)), 2)
        broker = (local.ROOT / "infra/broker/compose.yaml").read_text()
        service = broker.split("\n  broker-1:\n", 1)[1].split("\n  broker-2:\n", 1)[0]
        self.assertIn("streaming.broker-definitions: ${BROKER_DEFINITIONS_SHA256:-}", service)

    def test_audit_store_upgrade_runs_as_owner_and_is_idempotent(self):
        local = module("local")
        env = {"P1_STATE": str(local.STATE), "BROKER_STREAMING_PASSWORD": "fixture_private_password"}
        with patch.object(local, "run", return_value="") as run:
            local.upgrade_audit_store(env)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("exec"):args.index("-c")],
                         ["exec", "-T", "audit-db", "psql", "-v", "ON_ERROR_STOP=1", "-q", "-U", "audit_owner", "-d", "audit"])
        sql = args[-1]
        self.assertIn("IF NOT EXISTS", sql)
        self.assertIn("CHECK (producer IN ('core','vod','waf'))", sql)
        # Fresh databases get the same named constraint from the schema.
        self.assertIn("CONSTRAINT events_producer_check CHECK (producer IN ('core','vod','waf'))",
                      (local.ROOT / "infra/audit/schema.sql").read_text())

    def test_broker_requires_initialized_local_credentials(self):
        for profile in ("default", "load"):
            selected = module(profile)
            with patch.object(selected, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "root local profile"):
                    selected.command({"P1_STATE": str(selected.STATE)}, "up", broker=True)
                run.assert_not_called()
        local = module("local")
        with patch.object(local, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "infra/local/dev.py init"):
                local.command({"P1_STATE": str(local.STATE)}, "up")
            run.assert_not_called()

    def test_local_cli_includes_broker_in_all_actions_without_a_flag(self):
        local = module("local")
        with tempfile.TemporaryDirectory() as directory:
            local.HERE = Path(directory)
            local.STATE = local.HERE / ".state-local"
            local.STATE.mkdir()
            env = {"P1_STATE": str(local.STATE), "WEB_ORIGIN": "https://localhost:3445", "MOBILE_ORIGIN": "https://localhost:3446"}
            bootstrap = Mock(return_value=env)
            with patch.object(local, "initialize", return_value=env) as initialize, \
                    patch.object(local, "environment", return_value=env), \
                    patch.object(local, "render_proxy", return_value="fixture proxy"), \
                    patch.object(local, "wait_local") as ready, \
                    patch.object(local, "reconcile_broker_cluster") as reconcile, \
                    patch.object(local, "upgrade_audit_store") as audit_upgrade, \
                    patch.object(local, "command", return_value="") as command, \
                    patch("runpy.run_path", return_value={"initialize": bootstrap}) as load_initializer, \
                    patch("builtins.print"):
                for action in ("init", "build", "up", "status", "down"):
                    with patch("sys.argv", ["dev.py", action]):
                        local.main()
                initialize.assert_called_once_with()
                # Existing state is preserved, and provisioning also installs dedicated Catalog Redis trust.
                self.assertEqual(bootstrap.call_count, 7)
                load_initializer.assert_any_call(str(local.ROOT / "infra/local/catalog_cache_config.py"))
                bootstrap.assert_called_with(env, local.STATE, local.run)
                ready.assert_called_once_with(env)
                reconcile.assert_called_once_with(env)
                audit_upgrade.assert_called_once_with(env)
                command.assert_any_call(env, "--profile", "tools", "build", s3=False, broker=True, timeout=1800)
                command.assert_any_call(env, "up", "-d", "--remove-orphans", "--wait", "--wait-timeout", "180",
                                        "--scale", "gateway-2=1", "--scale", "core=1", "--scale", "chat=1",
                                        s3=False, broker=True, timeout=360)
                command.assert_any_call(env, "up", "-d", "--wait", "--wait-timeout", "180",
                                        "broker-1", "broker-2", "broker-3",
                                        s3=False, broker=True, timeout=360)
                command.assert_any_call(env, "ps", s3=False, broker=True)
                command.assert_any_call(env, "down", "--remove-orphans", s3=False, broker=True)

    def test_local_up_provisions_broker_cluster_before_dependent_services(self):
        local = module("local")
        events = []
        with tempfile.TemporaryDirectory() as directory:
            local.HERE = Path(directory)
            local.STATE = local.HERE / ".state-local"
            local.STATE.mkdir()
            env = {"P1_STATE": str(local.STATE), "WEB_ORIGIN": "https://localhost:3445", "MOBILE_ORIGIN": "https://localhost:3446"}

            def command(_env, *args, **_kwargs):
                events.append(("command", args))
                return ""

            with patch.object(local, "environment", return_value=env), \
                    patch.object(local, "render_proxy", return_value="fixture proxy"), \
                    patch.object(local, "command", side_effect=command), \
                    patch.object(local, "reconcile_broker_cluster",
                                 side_effect=lambda _env: events.append(("reconcile", None))), \
                    patch.object(local, "upgrade_audit_store",
                                 side_effect=lambda _env: events.append(("audit", None))), \
                    patch.object(local, "wait_local", side_effect=lambda _env: events.append(("wait", None))), \
                    patch("sys.argv", ["dev.py", "up"]), patch("builtins.print"):
                local.main()

        self.assertEqual([kind for kind, _ in events], ["command", "reconcile", "command", "audit", "wait"])
        self.assertEqual(events[0][1], ("up", "-d", "--wait", "--wait-timeout", "180",
                                        "broker-1", "broker-2", "broker-3"))
        self.assertEqual(events[2][1][:5], ("up", "-d", "--remove-orphans", "--wait", "--wait-timeout"))

    def test_local_service_discovery_up_validates_overlay_and_keeps_it_for_cleanup(self):
        local = module("local")
        with tempfile.TemporaryDirectory() as directory:
            local.HERE = local.STATE = Path(directory)
            env = {"P1_STATE": str(local.STATE), "WEB_ORIGIN": "https://localhost:3445", "MOBILE_ORIGIN": "https://localhost:3446"}

            def provision(values, state, _run):
                (state / "consul.json").touch()
                return values

            validate = Mock()
            args = {"s3": False, "broker": True, "discovery": True}
            with patch.object(local, "environment", return_value=env), \
                    patch.object(local, "wait_local"), patch.object(local, "reconcile_broker_cluster"), \
                    patch.object(local, "upgrade_audit_store"), \
                    patch.object(local, "command", return_value="{}") as command, \
                    patch("runpy.run_path", side_effect=[{"initialize": provision}, {"validate": validate}]), \
                    patch("builtins.print"):
                with patch("sys.argv", ["dev.py", "up", "--service-discovery"]):
                    local.main()
                validate.assert_called_once_with({})
                command.assert_any_call(env, "--profile", "tools", "config", "--format", "json", **args)
                self.assertEqual(command.call_args.args[1], "up")
                self.assertTrue(command.call_args.kwargs["discovery"])
                for action, compose_action in (("status", "ps"), ("down", "down")):
                    with patch("sys.argv", ["dev.py", action]):
                        local.main()
                    self.assertEqual(command.call_args.args[1], compose_action)
                    self.assertEqual(command.call_args.kwargs, args)

    def test_service_discovery_manifest_is_added_to_local_compose(self):
        local = module("local")
        env = {"P1_STATE": str(local.STATE), "BROKER_STREAMING_PASSWORD": "fixture_private_password"}
        with patch.object(local, "run", return_value="") as run:
            local.command(env, "config", discovery=True)
        args = run.call_args.args[0]
        self.assertEqual(args[-3:], ["-f", str(local.ROOT / "infra/local/compose.service-discovery.yaml"), "config"])

    def test_p1_cli_keeps_broker_disabled_by_default(self):
        for profile in ("default", "load"):
            selected = module(profile)
            with tempfile.TemporaryDirectory() as directory:
                selected.HERE = Path(directory)
                with patch.object(selected, "environment", return_value={}) as environment, \
                        patch.object(selected, "command", return_value="") as command, \
                        patch("sys.argv", ["manage.py", "status"]), patch("builtins.print"):
                    selected.main()
                    environment.assert_called_once_with()
                    command.assert_called_once_with({}, "ps", s3=False, broker=False)


class RecoveryConfiguration(unittest.TestCase):
    def test_recovery_setup_only_provisions_core_keys_and_retains_existing_state(self):
        setup = runpy.run_path(str(Path(__file__).resolve().parents[1] / "local/recovery_config.py"))
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / "environment.env"
            path.write_text("EXISTING_KEY=fixture\n")
            env = {"UNRELATED_SECRET": "must-not-be-copied"}
            run = Mock()
            setup["initialize"](env, state, run)
            first = path.read_text()
            self.assertEqual(env["CORE_RECOVERY_ENABLED"], "true")
            self.assertEqual(len(base64.b64decode(env["CORE_RECOVERY_ENCRYPTION_KEY"], validate=True)), 32)
            keys = set(line.split("=", 1)[0] for line in first.splitlines())
            self.assertEqual(keys, {"EXISTING_KEY", "CORE_RECOVERY_ENABLED", "CORE_RECOVERY_ENCRYPTION_KEY", "CORE_RECOVERY_SERVICE_TOKEN"})
            self.assertNotIn("must-not-be-copied", first)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            setup["initialize"](env, state, run)
            self.assertEqual(path.read_text(), first)
            run.assert_not_called()

    def test_recovery_setup_rejects_invalid_keys_before_writing(self):
        setup = runpy.run_path(str(Path(__file__).resolve().parents[1] / "local/recovery_config.py"))
        valid = {"CORE_RECOVERY_ENABLED": "true", "CORE_RECOVERY_ENCRYPTION_KEY": base64.b64encode(b"x" * 32).decode(),
                 "CORE_RECOVERY_SERVICE_TOKEN": "x" * 48}
        for key, value in (("CORE_RECOVERY_ENABLED", "invalid"), ("CORE_RECOVERY_ENCRYPTION_KEY", "invalid"),
                           ("CORE_RECOVERY_SERVICE_TOKEN", "short")):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                state = Path(directory)
                path = state / "environment.env"
                path.write_text("EXISTING_KEY=fixture\n")
                with self.assertRaises(RuntimeError):
                    setup["initialize"]({**valid, key: value}, state, Mock())
                self.assertEqual(path.read_text(), "EXISTING_KEY=fixture\n")


if __name__ == "__main__":
    unittest.main()
