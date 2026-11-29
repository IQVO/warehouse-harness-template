#!/usr/bin/env python3
"""Tests for tools/system-assets (the per-release system/<version>/ builder) and the system-assets-release
skill that ships to every service. Run: python3 tools/test_system_assets.py   (needs PyYAML)

Pins:
  * the resolver BITES: a dangling trigger, an unknown use case, a forbidden technology, an unmapped
    published or consumed event type each fail the build (a green-only validator proves nothing);
  * AsyncAPI 2.6 (either verb) and 3.x are indexed; retail-network CloudEvents types are seen;
  * write_folder replaces the version folder whole (a stale file never survives a rebuild);
  * containers (v0.5 D-11): the fixture chart rendered with platform + app values + the Terraform valuesObject
    gives every workload and configured database, mapped to its interfaces (needs the helm binary);
  * the CLAUDE.md rule block in CLAUDE.md.template is the one migrate_v4 upserts;
  * the skill loads (name == dir, description with a trigger, within the OpenCode cap) and is template-managed.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

TPL = Path(__file__).resolve().parent.parent
SA = TPL / "tools" / "system-assets"
sys.path.insert(0, str(SA))


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


B = load("build_system_bundle", SA / "build_system_bundle.py")
V4 = load("migrate_v4_for_sa", TPL / "tools" / "migrate_v4.py")

ETYPE = "com.warehouse.wes.demo.thing.ThingCreated"
CTYPE = "com.warehouse.wms.sibling.item.ItemMoved"
OWN = {
    "warehouse.demo.events": {"ops": {"receiveDemoEvents"}, "types": {ETYPE}},
    "warehouse.sibling.events": {"ops": {"consumeItemMoved"}, "types": {CTYPE}},
}
PINS = {"sibling": {"warehouse.sibling.events": {"ops": {"publishItems"}, "types": {CTYPE}}}}


def overlay() -> dict:
    return {
        "interactions": [{
            "id": "create-thing-publish-thing-created", "technology": "event.publish",
            "operation": {"asset": "demo/asyncapi", "id": "receiveDemoEvents", "effect": "write",
                          "event": {"channel": "warehouse.demo.events", "type": ETYPE}},
            "business": {"capability": "demo.things", "process": "thing-creation", "useCase": "CreateThing",
                         "purpose": "Announce a thing.",
                         "triggers": [{"kind": "api", "via": "rest", "ref": "createThing", "actor": "human:clerk"},
                                      {"kind": "event", "ref": CTYPE, "actor": "system"}]}}],
        "subscriptions": [{
            "id": "consume-sibling-item-moved",
            "operation": {"asset": "sibling/asyncapi", "id": "publishItems", "consumerOperation": "consumeItemMoved",
                          "event": {"channel": "warehouse.sibling.events", "types": [CTYPE]}},
            "business": {"capability": "demo.things", "process": "thing-creation", "useCases": ["CreateThing"],
                         "purpose": "Track item moves."}}],
    }


def resolve(ix: dict, **over) -> list[str]:
    args = dict(app="demo", ix=ix, own=OWN, producers=PINS, rest_ops={"createThing"}, tools=set(), skills=set(),
                use_cases={"CreateThing"}, ports=set(), publishes=["warehouse.demo.events"], outbound=None)
    args.update(over)
    return B.resolve_interactions(**args)


class Resolver(unittest.TestCase):
    def test_a_correct_overlay_resolves(self):
        self.assertEqual(resolve(overlay()), [])

    def test_dangling_trigger_unknown_use_case_and_forbidden_technology_fail(self):
        ix = overlay()
        ix["interactions"][0]["business"]["triggers"][0]["ref"] = "noSuchOperation"
        ix["interactions"][0]["business"]["useCase"] = "NoSuchUseCase"
        ix["interactions"].append({**overlay()["interactions"][0], "id": "second", "technology": "rest"})
        out = "\n".join(resolve(ix))
        self.assertIn("does not resolve", out)
        self.assertIn("NoSuchUseCase", out)
        self.assertIn("rest must target <producer>/openapi", out)

    def test_a_scheduled_job_is_a_valid_named_trigger(self):
        ix = overlay()
        ix["interactions"][0]["business"]["triggers"].append({"kind": "schedule", "ref": "abandon-inactive-sweep", "actor": "system"})
        self.assertEqual(resolve(ix), [])
        ix["interactions"][0]["business"]["triggers"][-1]["ref"] = ""
        self.assertIn("does not resolve", "\n".join(resolve(ix)))

    def test_unmapped_published_and_consumed_events_fail_coverage(self):
        ix = overlay()
        ix["interactions"] = []
        ix["subscriptions"] = []
        out = "\n".join(resolve(ix))
        self.assertIn(f"coverage: {ETYPE}", out)
        self.assertIn(f"coverage: consumed {CTYPE}", out)

    def test_subscription_needs_a_pinned_producer_and_real_ops(self):
        ix = overlay()
        ix["subscriptions"][0]["operation"]["id"] = "ghost"
        self.assertIn("producer op 'ghost'", "\n".join(resolve(ix)))
        self.assertIn("no AsyncAPI contract for producer", "\n".join(resolve(overlay(), producers={})))


class FakeProducers:
    """Stands in for build_system_bundle.Producers: rest / mcp / a2a contracts of the sibling `shop`."""
    offline = False

    def rest(self, p):
        return {"getItem": ("GET", "/items/{id}"), "reserve": ("POST", "/reservations")} if p == "shop" else None

    def mcp(self, p):
        return {"get_item": True, "reserve_item": False} if p == "shop" else None

    def a2a(self, p):
        return {"availability"} if p == "shop" else None


def call(tech: str, asset: str, op_id: str, effect: str, **extra) -> dict:
    return {"id": f"c-{op_id}", "technology": tech,
            "operation": {"asset": asset, "id": op_id, "effect": effect, **extra},
            "business": {"capability": "demo.things", "process": "thing-creation", "useCase": "CreateThing",
                         "purpose": "Ask the shop.", "triggers": [{"kind": "api", "via": "rest", "ref": "createThing", "actor": "system"}]}}


class OutboundCalls(unittest.TestCase):
    def run_one(self, interaction: dict) -> str:
        ix = overlay()
        ix["interactions"].append(interaction)
        return "\n".join(resolve(ix, outbound=FakeProducers()))

    def test_correct_calls_resolve(self):
        self.assertEqual(self.run_one(call("rest", "shop/openapi", "getItem", "read", rest={"method": "GET", "path": "/items/{id}"})), "")
        self.assertEqual(self.run_one(call("rest", "shop/openapi", "reserve", "write", rest={"method": "POST", "path": "/reservations"})), "")
        self.assertEqual(self.run_one(call("mcp", "shop/mcp", "get_item", "read", mcp={"primitive": "tool"})), "")
        self.assertEqual(self.run_one(call("a2a", "shop/a2a", "availability", "read")), "")

    def test_wrong_operation_locator_or_effect_fails(self):
        self.assertIn("is not in the shop OpenAPI", self.run_one(call("rest", "shop/openapi", "ghost", "read", rest={"method": "GET", "path": "/x"})))
        self.assertIn("rest locator", self.run_one(call("rest", "shop/openapi", "getItem", "read", rest={"method": "GET", "path": "/wrong"})))
        self.assertIn("does not match HTTP POST", self.run_one(call("rest", "shop/openapi", "reserve", "read", rest={"method": "POST", "path": "/reservations"})))
        self.assertIn("readOnlyHint", self.run_one(call("mcp", "shop/mcp", "reserve_item", "read", mcp={"primitive": "tool"})))
        self.assertIn("is not served by shop-mcp", self.run_one(call("mcp", "shop/mcp", "ghost", "read")))
        self.assertIn("not in the shop agent card", self.run_one(call("a2a", "shop/a2a", "ghost", "read")))

    def test_unknown_producer_or_wrong_asset_kind_fails(self):
        self.assertIn("no OpenAPI contract for 'other'", self.run_one(call("rest", "other/openapi", "getItem", "read")))
        self.assertIn("must target <producer>/openapi", self.run_one(call("rest", "shop/asyncapi", "getItem", "read")))
        self.assertIn("no producer index", "\n".join(resolve({**overlay(), "interactions": overlay()["interactions"] + [call("rest", "shop/openapi", "getItem", "read")]})))

    def test_rest_ops_of_ignores_path_level_parameters(self):
        doc = {"paths": {"/a/{id}": {"parameters": [{"name": "id"}], "get": {"operationId": "getA"}, "post": {"summary": "no id"}}}}
        self.assertEqual(B.rest_ops_of(doc), {"getA": ("GET", "/a/{id}")})


class FakeMCP(BaseHTTPRequestHandler):
    """/mcp of a stateless (2026-07-28) or a stateful server, picked by the class attribute `stateless`."""
    stateless = True
    discover_versions = ["2026-07-28", "2025-11-25"]
    seen: list = []

    def log_message(self, *a):
        pass

    def reply(self, code, obj, sse=False):
        raw = ("event: message\ndata: " + json.dumps(obj) + "\n\n") if sse else json.dumps(obj)
        self.send_response(code)
        self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
        self.end_headers()
        self.wfile.write(raw.encode())

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method, meta = msg["method"], (msg.get("params") or {}).get("_meta") or {}
        type(self).seen.append((method, self.headers.get("Mcp-Method"), meta))
        if "id" not in msg:
            return self.reply(202, {})
        ok = lambda res: self.reply(200, {"jsonrpc": "2.0", "id": msg["id"], "result": res}, sse=self.stateless)
        err = lambda code, text: self.reply(200, {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": code, "message": text}})
        if self.stateless:
            if self.headers.get("Mcp-Method") != method or "io.modelcontextprotocol/protocolVersion" not in meta \
                    or "io.modelcontextprotocol/clientCapabilities" not in meta:
                return self.reply(400, {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32602, "message": "missing _meta"}})
            if method == "server/discover":
                return ok({"supportedVersions": self.discover_versions, "capabilities": {"tools": {}},
                           "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "demo-mcp", "version": "1.0.0"}}})
        elif method == "server/discover":
            if self.discover_versions == ["2025-11-25"]:  # answers discover but only speaks the stateful generation
                return ok({"supportedVersions": ["2025-11-25"], "capabilities": {"tools": {}},
                           "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "demo-mcp", "version": "1.0.0"}}})
            return err(-32601, "method not found")
        elif method == "initialize":
            return ok({"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                       "serverInfo": {"name": "demo-mcp", "version": "1.0.0"}})
        if method == "tools/list":
            return ok({"tools": [{"name": "get_thing", "annotations": {"readOnlyHint": True}}]})
        return err(-32601, "method not found")


class MCPGenerations(unittest.TestCase):
    def serve(self, stateless: bool, discover_versions=None) -> str:
        handler = type("H", (FakeMCP,), {"stateless": stateless, "seen": [],
                                         "discover_versions": discover_versions or ["2026-07-28", "2025-11-25"]})
        srv = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.handler = handler
        return f"http://127.0.0.1:{srv.server_port}"

    def test_stateless_server_is_read_with_discover_and_meta(self):
        init, prims = B.fetch_mcp(self.serve(True), "com.warehouse.wes/demo")
        self.assertEqual(init["protocolVersion"], "2026-07-28")
        self.assertEqual(init["serverInfo"], {"name": "demo-mcp", "version": "1.0.0"})
        self.assertEqual([t["name"] for t in prims["tools"]], ["get_thing"])
        self.assertNotIn("initialize", [m for m, _, _ in self.handler.seen], "stateless servers have no initialize")

    def test_server_that_answers_discover_with_old_versions_is_read_statefully(self):
        init, prims = B.fetch_mcp(self.serve(False, ["2025-11-25"]), "com.warehouse.wes/demo")
        self.assertEqual(init["protocolVersion"], "2025-11-25")
        self.assertIn("initialize", [m for m, _, _ in self.handler.seen])
        self.assertEqual([t["name"] for t in prims["tools"]], ["get_thing"])

    def test_stateful_server_falls_back_to_initialize(self):
        init, prims = B.fetch_mcp(self.serve(False), "com.warehouse.wes/demo")
        self.assertEqual(init["protocolVersion"], "2025-11-25")
        self.assertEqual([t["name"] for t in prims["tools"]], ["get_thing"])
        self.assertIn("initialize", [m for m, _, _ in self.handler.seen])


class TypeExtraction(unittest.TestCase):
    """A message's own CloudEvents type, not the types quoted in its examples or prose."""

    def test_example_payload_type_beats_quoted_source_types(self):
        quoted = "com.warehouse.wes.fulfillment-execution.task.TaskCPTMissed"
        msg = {"description": f"opened by a {quoted} fact", "examples": [{"payload": {"type": ETYPE, "data": {"source_type": quoted}}}]}
        self.assertEqual(B.message_types(msg, {}), {ETYPE})

    def test_payload_schema_type_const_then_prose_without_examples(self):
        schemas = {"E": {"properties": {"type": {"const": ETYPE}}}}
        self.assertEqual(B.message_types({"payload": {"$ref": "#/components/schemas/E"}}, schemas), {ETYPE})
        self.assertEqual(B.message_types({"description": f"`type` = `{ETYPE}`", "examples": [{"payload": {"data": {"x": CTYPE}}}]}, {}), {ETYPE})

    def test_channel_types_ignore_examples_of_inline_messages(self):
        doc = {"asyncapi": "2.6.0", "channels": {"c": {"publish": {"operationId": "pubC", "message": {
            "name": "M", "x-type": ETYPE, "examples": [{"payload": {"data": {"source_type": CTYPE}}}]}}}}}
        self.assertEqual(B.async_channels(doc)["c"]["types"], {ETYPE})


class AllOfSchemas(unittest.TestCase):
    def test_type_pinned_in_an_allof_branch_of_a_referenced_schema_is_found(self):
        schemas = {"Env": {"type": "object", "properties": {"specversion": {"const": "1.0"}}},
                   "Evt": {"allOf": [{"$ref": "#/components/schemas/Env"}, {"properties": {"type": {"const": ETYPE}}}]}}
        doc = {"asyncapi": "3.0.0", "components": {"schemas": schemas, "messages": {"M": {"payload": {"$ref": "#/components/schemas/Evt"}}}},
               "channels": {"c1": {"address": "warehouse.demo.events", "messages": {"m": {"$ref": "#/components/messages/M"}}}},
               "operations": {"sendDemo": {"action": "send", "channel": {"$ref": "#/channels/c1"}}}}
        self.assertEqual(B.async_channels(doc)["warehouse.demo.events"], {"ops": {"sendDemo"}, "types": {ETYPE}})


class ChannelWithoutOperations(unittest.TestCase):
    def test_id_may_be_omitted_only_when_the_channel_declares_no_operation(self):
        own = {"warehouse.demo.events": {"ops": {"receiveDemoEvents"}, "types": {ETYPE}},
               "warehouse.demo.analytics": {"ops": set(), "types": {ETYPE}}, **{k: v for k, v in OWN.items() if "sibling" in k}}
        ix = overlay()
        ix["interactions"].append({**overlay()["interactions"][0], "id": "analytics-copy",
                                   "operation": {"asset": "demo/asyncapi", "id": None, "effect": "write",
                                                 "event": {"channel": "warehouse.demo.analytics", "type": ETYPE}}})
        self.assertEqual(resolve(ix, own=own, publishes=["warehouse.demo.events", "warehouse.demo.analytics"]), [])
        ix["interactions"][0]["operation"]["id"] = None  # channel HAS an operation: omitting is not allowed
        self.assertIn("omit `id` only when", "\n".join(resolve(ix, own=own, publishes=["warehouse.demo.events", "warehouse.demo.analytics"])))


class OwnChannels(unittest.TestCase):
    def test_analytics_twin_missing_from_the_catalogue_is_still_published(self):
        own = {"warehouse.x.events": {}, "warehouse.x.analytics": {}, "warehouse.sibling.events": {}}
        self.assertEqual(B.own_channels(["warehouse.x.events"], own), ["warehouse.x.analytics", "warehouse.x.events"])


class NotRaised(unittest.TestCase):
    def test_declared_not_raised_covers_a_spec_only_event_but_needs_a_reason(self):
        own = {**OWN, "warehouse.demo.events": {"ops": {"receiveDemoEvents"}, "types": {ETYPE, "com.warehouse.wes.demo.thing.ThingGhost"}}}
        ix = overlay()
        self.assertIn("coverage: com.warehouse.wes.demo.thing.ThingGhost", "\n".join(resolve(ix, own=own)))
        ix["declaredNotRaised"] = [{"channel": "warehouse.demo.events", "type": "com.warehouse.wes.demo.thing.ThingGhost",
                                    "reason": "declared in the spec, raised by no code path at this release"}]
        self.assertEqual(resolve(ix, own=own), [])
        ix["declaredNotRaised"][0]["reason"] = ""
        self.assertIn("carry a reason", "\n".join(resolve(ix, own=own)))

    def test_offline_check_leaves_mcp_and_a2a_references_unchecked(self):
        ix = overlay()
        ix["interactions"][0]["business"]["triggers"].append({"kind": "api", "via": "mcp", "ref": "any_tool", "actor": "agent:x"})
        self.assertIn("does not resolve", "\n".join(resolve(ix, tools=set())))
        self.assertEqual(resolve(ix, tools=None), [])


class AsyncIndex(unittest.TestCase):
    def test_2x_accepts_either_verb_and_reads_message_refs(self):
        doc = {"asyncapi": "2.6.0", "components": {"messages": {"M": {"x-type": "com.retailnetwork.commerce.o.order.OrderPlaced"}}},
               "channels": {"a": {"publish": {"operationId": "pubA", "message": {"$ref": "#/components/messages/M"}}},
                            "b": {"subscribe": {"operationId": "subB", "message": {"$ref": "#/components/messages/M"}}}}}
        got = B.async_channels(doc)
        self.assertEqual(got["a"]["ops"], {"pubA"})
        self.assertEqual(got["b"]["ops"], {"subB"})
        self.assertEqual(got["a"]["types"], {"com.retailnetwork.commerce.o.order.OrderPlaced"})

    def test_3x_operations_map_to_channel_addresses(self):
        doc = {"asyncapi": "3.0.0", "channels": {"c1": {"address": "warehouse.x.events", "messages": {"m": {"name": ETYPE}}}},
               "operations": {"sendX": {"action": "send", "channel": {"$ref": "#/channels/c1"}}}}
        got = B.async_channels(doc)
        self.assertEqual(got["warehouse.x.events"]["ops"], {"sendX"})
        self.assertEqual(got["warehouse.x.events"]["types"], {ETYPE})


class Folder(unittest.TestCase):
    def test_rebuild_replaces_the_folder_whole(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "system" / "1.2.3"
            B.write_folder(dest, {"a.yaml": "1", "mcp/x.json": "2", "old.yaml": "3"})
            B.write_folder(dest, {"a.yaml": "1b", "mcp/x.json": "2"})
            self.assertEqual(sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()),
                             ["a.yaml", "mcp/x.json"])
            self.assertEqual((dest / "a.yaml").read_text(), "1b")
            self.assertFalse((dest.parent / ".1.2.3.tmp").exists())

    def test_server_card_names_follow_the_cloudevents_org(self):
        self.assertEqual(B.server_card_name("x", "wes", {}), "com.warehouse.wes/x")
        self.assertEqual(B.server_card_name("x", "retail-network", {"ceSegment": "commerce"}), "com.retailnetwork.commerce/x")
        self.assertEqual(B.server_card_name("x", "storefront", {}), "com.retailnetwork.storefront/x")


DEMO_CHART = TPL / "tools" / "testdata" / "system-assets" / "demo"
PLATFORM = """gatewayApi:
  parentRefs: [{name: warehouse-gateway, namespace: kong, sectionName: http}]
mcp:
  route:
    parentRefs: [{name: agent-router, namespace: envoy-gateway-system, sectionName: http}]
"""
APP_VALUES = """image: {repository: warehouse/demo}
database: {existingSecret: demo-db}
analytics: {enabled: true, database: {existingSecret: demo-analytics-db}}
frontend: {enabled: true}
gatewayApi: {enabled: true}
mcp: {enabled: true}
a2a: {enabled: true}
relay: {enabled: true}
sweeps: {enabled: true}
"""
TECH = {"application": "Go", "worker": "Go", "agent": "Go", "frontend": "React", "database": "PostgreSQL", "cache": "Redis"}
REG = "ghcr.io/iqvo/warehouse-infra"


def render_demo(*value_texts: str) -> tuple[list[dict], dict]:
    import yaml
    vobj = B.terraform_values_object("demo", {"kind": "service", "frontend_remote": "demo_mfe"}, REG)
    return B.render_chart(DEMO_CHART, "demo", "warehouse-systems", [*value_texts, yaml.safe_dump(vobj)])


class Containers(unittest.TestCase):
    """v0.5 D-11: application.yaml `containers:` from the released chart rendered with the deploy values."""

    def test_every_workload_and_configured_database_is_a_container_mapped_to_its_interfaces(self):
        docs, values = render_demo(PLATFORM, APP_VALUES)
        got = B.containers_from_manifests("demo", docs, values, True, TECH)
        img = f"{REG}/demo"
        self.assertEqual(got, [
            {"id": "demo", "name": "Demo", "kind": "application", "runtime": "deployment", "image": img,
             "technology": "Go", "ports": [8080], "serves": ["demo", "demo-api"]},
            {"id": "demo-agents", "name": "Demo Agents", "kind": "agent", "runtime": "deployment", "image": img,
             "technology": "Go", "ports": [8090, 8093], "serves": ["demo-a2a", "demo-mcp"]},
            {"id": "demo-analytics-db", "name": "Demo Analytics Database", "kind": "database", "runtime": "managed",
             "technology": "PostgreSQL", "ports": [], "serves": []},
            {"id": "demo-db", "name": "Demo Database", "kind": "database", "runtime": "managed",
             "technology": "PostgreSQL", "ports": [], "serves": []},
            {"id": "demo-frontend", "name": "Demo Frontend", "kind": "frontend", "runtime": "deployment",
             "image": f"{REG}/demo-frontend", "technology": "React", "ports": [8080], "serves": []},
            {"id": "demo-projector", "name": "Demo Projector", "kind": "worker", "runtime": "deployment", "image": img,
             "technology": "Go", "ports": [8091], "serves": []},
            {"id": "demo-relay", "name": "Demo Relay", "kind": "worker", "runtime": "deployment", "image": img,
             "technology": "Go", "ports": [], "serves": ["demo"]},
            {"id": "demo-sweeps", "name": "Demo Sweeps", "kind": "worker", "runtime": "cronjob", "image": img,
             "technology": "Go", "ports": [], "serves": []},
        ])

    def test_chart_defaults_alone_give_the_api_only_and_events_need_published_channels(self):
        docs, values = render_demo()
        self.assertEqual([(c["id"], c["serves"]) for c in B.containers_from_manifests("demo", docs, values, True, TECH)],
                         [("demo", ["demo", "demo-api"])])
        self.assertEqual([(c["id"], c["serves"]) for c in B.containers_from_manifests("demo", docs, values, False, TECH)],
                         [("demo", ["demo-api"])])

    def test_values_are_helms_own_merge_in_argocd_order(self):
        _, values = render_demo(PLATFORM, APP_VALUES, "database: {existingSecret: overridden}\n")
        self.assertEqual(values["database"], {"url": "", "existingSecret": "overridden"})  # chart default kept
        self.assertEqual(values["image"]["repository"], f"{REG}/demo", "the valuesObject wins over the app file")
        self.assertEqual(values["mcp"]["route"]["parentRefs"][0]["name"], "agent-router")

    def test_a_service_that_selects_no_pod_serves_nothing_and_routes_decide_renamed_services(self):
        def dep(name, comp):
            return {"kind": "Deployment", "metadata": {"name": name}, "spec": {"template": {
                "metadata": {"labels": {"app.kubernetes.io/component": comp}},
                "spec": {"containers": [{"image": "reg:5000/x/y:1@sha256:ab", "ports": [{"containerPort": 9}]}]}}}}
        docs = [dep("demo", "api"), dep("demo-tools", "tools"),
                {"kind": "Service", "metadata": {"name": "demo"}, "spec": {"selector": {"app.kubernetes.io/component": "nope"}}},
                {"kind": "Service", "metadata": {"name": "demo-tools"}, "spec": {"selector": {"app.kubernetes.io/component": "tools"}}},
                {"kind": "HTTPRoute", "metadata": {"name": "r"}, "spec": {
                    "parentRefs": [{"name": "agent-router"}],
                    "rules": [{"matches": [{"path": {"value": "/api/mcp/demo"}}], "backendRefs": [{"name": "demo-tools"}]}]}}]
        got = {c["id"]: c for c in B.containers_from_manifests("demo", docs, {}, False, TECH)}
        self.assertEqual(got["demo"]["serves"], [])
        self.assertEqual(got["demo"]["kind"], "worker")
        self.assertEqual((got["demo-tools"]["kind"], got["demo-tools"]["serves"]), ("agent", ["demo-mcp"]))
        self.assertEqual(got["demo"]["image"], "reg:5000/x/y")

    def test_image_repository_strips_tag_and_digest_only(self):
        self.assertEqual(B.image_repository("ghcr.io/iqvo/warehouse-infra/x:273283a-arm64"), "ghcr.io/iqvo/warehouse-infra/x")
        self.assertEqual(B.image_repository("localhost:5000/x@sha256:00"), "localhost:5000/x")
        self.assertEqual(B.image_repository("nginx"), "nginx")

    def test_values_object_mirrors_terraform_image_keys(self):
        tv = B.terraform_values_object
        self.assertEqual(tv("a", {}, REG), {"image": {"repository": f"{REG}/a", "tag": B.RENDER_TAG}})
        self.assertEqual(tv("a", {"frontend_remote": "a_mfe"}, REG)["frontend"]["image"]["repository"], f"{REG}/a-frontend")
        self.assertEqual(tv("a", {"web_path": "/a/"}, REG)["web"]["image"]["repository"], f"{REG}/a-frontend")
        self.assertEqual(tv("a", {"site": True, "build_image": False}, REG), {"image": {"repository": f"{REG}/a-frontend", "tag": B.RENDER_TAG}})
        self.assertEqual(tv("a", {"build_image": False}, REG), {})

    def test_infra_value_files_follow_the_argocd_order_and_the_app_file_is_mandatory(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "helm-values" / "kind-resources").mkdir(parents=True)
            (root / "terraform" / "20-apps").mkdir(parents=True)
            (root / "helm-values" / "_platform.yaml").write_text("p: 1\n")
            (root / "helm-values" / "demo.yaml").write_text("a: 1\n")
            (root / "terraform" / "apps.yaml").write_text("applications:\n  demo:\n    kind: service\n    frontend_remote: d\n")
            (root / "terraform" / "20-apps" / "variables.tf").write_text(
                'variable "image_registry" {\n  type    = string\n  default = "ghcr.io/acme/infra"\n}\n')
            for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"]):
                subprocess.run(["git", "-C", d, *cmd], check=True)
            iv = B.InfraValues(root, "demo", "HEAD", fetch=False)
            self.assertEqual([p for p, _, _ in iv.value_files()], ["helm-values/_platform.yaml", "helm-values/demo.yaml"])
            self.assertEqual(iv.values_object()["frontend"]["image"]["repository"], "ghcr.io/acme/infra/demo-frontend")
            with self.assertRaises(B.BuildError):
                B.InfraValues(root, "ghost", "HEAD", fetch=False).value_files()

    def test_application_descriptor_carries_containers_and_the_standard_version_matches(self):
        app = B.build_application("demo", "1.2.3", {"classification": "Core", "tier": "WES", "purpose": "p", "topics": []},
                                  {"id": "wes", "name": "WES", "summary": "s"}, [], {}, {}, [{"id": "demo"}])
        self.assertEqual(list(app)[-3:], ["containers", "assets", "interactions"])
        self.assertEqual(app["containers"], [{"id": "demo"}])
        self.assertIn(f"Standard — {B.STANDARD_VERSION} ", (SA / "STANDARD.md").read_text().splitlines()[0])


class SkillAndRule(unittest.TestCase):
    skill = TPL / ".claude" / "skills" / "system-assets-release" / "SKILL.md"

    def test_skill_loads_and_is_template_managed(self):
        text = self.skill.read_text()
        m = re.match(r"^---\nname: ([a-z0-9-]+)\ndescription: (.+)\n---\n", text)
        self.assertTrue(m, "frontmatter must be name then description")
        self.assertEqual(m.group(1), "system-assets-release")
        self.assertIn("Use when", m.group(2))
        self.assertLessEqual(len(m.group(2)), 1024, "OpenCode description cap")
        self.assertIn(".claude/skills/system-assets-release/SKILL.md", V4.V4_MANAGED)

    def test_skill_states_the_rule(self):
        text = self.skill.read_text()
        self.assertIn("Every contract change produces a new asset", text)
        self.assertIn("system/<version>/", text)

    def test_skill_and_block_pass_guide_lint_in_a_service_shaped_repo(self):
        """The shipped guide text must pass guide-lint in the barest repo (no scripts/harness-health.py, no tools/, no
        fleet rules: warehouse-console has none): it may cite no path that exists only somewhere else."""
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".claude" / "skills" / "system-assets-release").mkdir(parents=True)
            (root / ".claude" / "skills" / "system-assets-release" / "SKILL.md").write_text(self.skill.read_text())
            (root / "CLAUDE.md").write_text("# svc\n\n" + V4.SYSTEM_ASSETS_BLOCK)
            r = subprocess.run([sys.executable, str(TPL / "scripts" / "harness" / "guide_lint.py"), "--root", str(root)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_claude_template_carries_the_exact_block_migrate_upserts(self):
        for name in ("CLAUDE.md.template", "CLAUDE.md"):
            self.assertIn(V4.SYSTEM_ASSETS_BLOCK, (TPL / name).read_text(), f"{name} lacks the system-assets block")


if __name__ == "__main__":
    unittest.main()
