"""Drive `delivery_module` over the logosctl RPC client.

Unlike chat_module, delivery_module's public methods are SYNCHRONOUS: each
returns a StdLogosResult `{success, value, error}` that `client.call` hands back
directly — there are no per-call result events. Only message delivery is async,
surfacing as the typed events messageReceived /
messagePropagated / messageSent / messageError / connectionStateChanged.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import subprocess
import time
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

from logos_integration_test_framework import subscribe as _watch_events

from libs.constants import (
    CLUSTER_ID,
    FLEET_PRESET,
    LEZ_SEQUENCER_URL,
    LIBP2P_TCP_PORT,
    LOGOS_DELIVERY_SERVICE_ID,
    NODE_TCP_PORT,
    NUM_SHARDS_IN_NETWORK,
    RLN_EPOCH_SIZE_SEC,
    RLN_IDENTIFIER,
)

logger = logging.getLogger(__name__)

MODULE = "delivery_module"
RLN_MODULE = "rln_module"
LEZ_RLN_MODULE = "rln_lez_module"
LIBP2P_MODULE = "libp2p_module"
ALLOCATION_CLIENT_MODULE = "membership_allocation_client_module"
# What a node on an RLN preset needs in LOGOS_MODULES_DIR beside delivery_module.
RLN_REQUIRED_MODULES = (RLN_MODULE, LEZ_RLN_MODULE, ALLOCATION_CLIENT_MODULE)

SUBSCRIBE_GRACE_S = 0.5

RLN_PRESETS_ENV = "LOGOS_DELIVERY_RLN_PRESETS"
RLN_PRESETS_FILE = "rln-presets.json"
RLN_READY_TIMEOUT_S = 25.0
NODE_STARTED_TIMEOUT_S = 30.0
NODE_STOPPED_TIMEOUT_S = 30.0
LEZ_SEQUENCER_ENV = "LEZ_RLN_SEQUENCER"
LEZ_RPC_TIMEOUT_S = 5.0
# rln_module error classes that clear up by themselves, e.g. while the LEZ
# wallet syncs or the valid-root window fills.
RLN_RETRY_CLASSES = ("not_ready", "transient")
RLN_PROBE_SIGNAL = "0x" + b"valid-roots-probe".hex()

CONNECTED_STATUSES = ("PartiallyConnected", "Connected")


def make_delivery_config(
    *,
    tcp_port: int = NODE_TCP_PORT,
    static_peers: Optional[list] = None,
    relay: bool = True,
    lightpush: bool = False,
    lightpush_node: Optional[str] = None,
    enable_kad_discovery: bool = False,
    plugin_kad_discovery: bool = False,
    kad_bootstrap_nodes: Optional[list] = None,
    kad_service_lookup_interval_sec: Optional[int] = None,
) -> str:
    """JSON config for `createNode` — relay-only, single-shard, discovery-off,
    matching the two-node relay setup proven by logos-delivery-interop-tests. A node
    without relay sends through `lightpush_node`. `enable_kad_discovery` runs kademlia
    discovery in the node, `plugin_kad_discovery` hosts it on libp2p_module; both
    bootstrap from `kad_bootstrap_nodes` and repeat their lookups every
    `kad_service_lookup_interval_sec`."""
    cfg: dict[str, Any] = {
        "logLevel": "DEBUG",
        "listenAddress": "0.0.0.0",
        "tcpPort": tcp_port,
        "clusterId": CLUSTER_ID,
        "numShardsInNetwork": NUM_SHARDS_IN_NETWORK,
        "relay": relay,
        "store": False,
        "filter": False,
        "lightpush": lightpush,
        "peerExchange": False,
        "discv5Discovery": False,
        "reliabilityEnabled": True,
        "nat": "none",
        "pluginKadDiscovery": plugin_kad_discovery,
    }
    if static_peers:
        cfg["entryNodes"] = static_peers
    if lightpush_node:
        cfg["lightpushnode"] = lightpush_node
    if enable_kad_discovery or plugin_kad_discovery:
        cfg["enableKadDiscovery"] = True
    if kad_bootstrap_nodes:
        cfg["kadBootstrapNodes"] = kad_bootstrap_nodes
    if kad_service_lookup_interval_sec:
        cfg["kadServiceLookupIntervalSec"] = kad_service_lookup_interval_sec
    return json.dumps(cfg)


def make_fleet_config(*, mode: str) -> str:
    """JSON config for `createNode` on the logos.test preset. `mode` is "Core" or "Edge".
    NAT port mapping is off, because a container has no router to map ports on. Reliability
    is on, so `messageSent` waits for a store node to confirm the message."""
    return json.dumps({
        "mode": mode,
        "preset": FLEET_PRESET,
        "messagingOverrides": {"logLevel": "DEBUG", "nat": "none", "reliability": True},
    })


def make_rln_presets(*, enable_validation: bool, registry_id: str, preset: str = "") -> str:
    """Contents of the RLN presets file for a test node. The file's one entry replaces
    the module's built-in RLN settings."""
    return json.dumps({
        preset: {
            "enabled": True,
            "registry-id": registry_id,
            "epoch-size-sec": RLN_EPOCH_SIZE_SEC,
            "enable-validation": enable_validation,
        },
    })


def call_result(
    client, method: str, *args: Any, timeout: Optional[float] = None, module: str = MODULE
) -> dict:
    """Call a method of `module` and return its StdLogosResult dict. No assertion."""
    result = client.call(module, method, *args, timeout=timeout)
    if not isinstance(result, dict):
        raise AssertionError(f"{module} {method} returned non-dict result: {result!r}")
    return result


def call_ok(
    client, method: str, *args: Any, timeout: Optional[float] = None, module: str = MODULE
) -> Any:
    """Call a method of `module`, assert StdLogosResult.success, return its value."""
    result = call_result(client, method, *args, timeout=timeout, module=module)
    if not result.get("success"):
        raise AssertionError(f"{module} {method}({args!r}) failed: {result.get('error')!r}")
    return result.get("value")


class LogosDelivery:
    """RPC-facing interface to delivery_module on one logosctl client."""

    def __init__(self, client):
        self.client = client

    def load(self):
        return self.client.load_module(MODULE)

    def create_node(self, config_json: str, *, timeout: Optional[float] = 40.0):
        return call_ok(self.client, "createNode", config_json, timeout=timeout)

    def create_node_result(self, config_json: str, *, timeout: Optional[float] = 40.0) -> dict:
        return call_result(self.client, "createNode", config_json, timeout=timeout)

    def start(self, *, timeout: Optional[float] = 30.0):
        return call_ok(self.client, "start", timeout=timeout)

    def stop(self, *, timeout: Optional[float] = 30.0):
        return call_ok(self.client, "stop", timeout=timeout)

    def subscribe(self, content_topic: str, *, timeout: Optional[float] = None):
        return call_ok(self.client, "subscribe", content_topic, timeout=timeout)

    def unsubscribe(self, content_topic: str, *, timeout: Optional[float] = None):
        return call_ok(self.client, "unsubscribe", content_topic, timeout=timeout)

    def send(self, content_topic: str, payload: str, *, timeout: Optional[float] = None):
        return call_ok(self.client, "send", content_topic, payload, timeout=timeout)

    def send_result(self, content_topic: str, payload: str, *, timeout: Optional[float] = None) -> dict:
        return call_result(self.client, "send", content_topic, payload, timeout=timeout)

    def get_available_configs(self, *, timeout: Optional[float] = None):
        return call_ok(self.client, "getAvailableConfigs", timeout=timeout)

    def get_available_node_info_ids(self, *, timeout: Optional[float] = None):
        return call_ok(self.client, "getAvailableNodeInfoIDs", timeout=timeout)

    def get_node_info(self, info_id: str, *, timeout: Optional[float] = None):
        return call_ok(self.client, "getNodeInfo", info_id, timeout=timeout)

    def rln_state(self, *, timeout: Optional[float] = None) -> dict:
        return call_ok(self.client, "rlnState", timeout=timeout)

    def connection_status(self, *, timeout: Optional[float] = None) -> str:
        return call_ok(self.client, "getConnectionStatus", timeout=timeout)

    def connection_state(self, *, timeout: Optional[float] = None) -> dict:
        return call_ok(self.client, "getConnectionState", timeout=timeout)

    def metric(self, name: str, **labels: str) -> float:
        """Value of `name` with `labels` in the node's Prometheus text, 0 if absent."""
        label_text = ",".join(f'{key}="{value}"' for key, value in labels.items())
        series = f"{name}{{{label_text}}}" if labels else name
        for line in (self.get_node_info("Metrics") or "").splitlines():
            metric_name, _, value = line.partition(" ")
            if metric_name == series:
                return float(value)
        return 0.0

    def watch(self, event_name: Optional[str] = None):
        return _watch_events(self.client, MODULE, event_name)


class DeliveryNode(LogosDelivery):
    def __init__(self, client, daemon, label: str, registry_id: Optional[str] = None):
        super().__init__(client)
        self.daemon = daemon
        self.label = label
        self.registry_id = registry_id


def setup_delivery_node(
    daemon, config_json: str, label: str, *, registry_id: Optional[str] = None
) -> DeliveryNode:
    """load_module → createNode → start. Returns a started node. Loading
    delivery_module also loads the installed modules it can use, the RLN ones
    included. With `registry_id`, for a node whose presets file turns RLN on for that
    registry, RLN is `Ready` before start.

    createNode waits longer than the module's own 30 s FFI timeout, so the module
    reports the error.
    """
    node = DeliveryNode(daemon.client(), daemon, label, registry_id)
    node.load()
    node.create_node(config_json)
    if registry_id:
        wait_for_rln_ready(node, timeout=RLN_READY_TIMEOUT_S)
    start_node(node)
    return node


def setup_libp2p_bootstrap(daemon) -> str:
    """load_module → createNode → start of libp2p_module alone, as the DHT bootstrap
    serving kademlia service discovery. Returns its multiaddr on the daemon's docker
    network."""
    client = daemon.client()
    client.load_module(LIBP2P_MODULE)
    config = {"addrs": [f"/ip4/0.0.0.0/tcp/{LIBP2P_TCP_PORT}"], "mountServiceDiscovery": True}
    call_ok(client, "createNode", json.dumps(config), module=LIBP2P_MODULE)
    call_ok(client, "start", module=LIBP2P_MODULE)
    peer_id = call_ok(client, "getNodeInfo", "PeerId", module=LIBP2P_MODULE)
    return f"/ip4/{container_ip(daemon)}/tcp/{LIBP2P_TCP_PORT}/p2p/{peer_id}"


def wait_for_advert(client, service_id: str, peer_id: str, *, timeout: float) -> dict:
    """Poll libp2p_module's `discoLookup` for `service_id` until it returns
    `peer_id`'s record, and return the record."""
    def found():
        records = call_ok(client, "discoLookup", service_id, "", module=LIBP2P_MODULE)
        return next((record for record in records if record["peerId"] == peer_id), None)

    return wait_until(found, timeout=timeout, message=f"no {service_id} advert of {peer_id}")


def self_advertisement_data(record: dict) -> dict:
    """The `/logos/delivery` service data of a lookup record, laid out as logos-delivery's
    `selfAdvertisementData` writes it."""
    service, = (service for service in record["services"] if service["id"] == LOGOS_DELIVERY_SERVICE_ID)
    # `data` is base64 of the advertised bytes, which are base64 text themselves.
    raw = base64.b64decode(base64.b64decode(service["data"]))
    bitmap = raw[4:]
    return {
        "version": raw[0],
        "clusterId": int.from_bytes(raw[1:3], "big"),
        "capabilities": raw[3],
        "shards": [shard for shard in range(len(bitmap) * 8) if bitmap[shard // 8] >> (shard % 8) & 1],
    }


def start_node(node: DeliveryNode) -> None:
    """Start the node and wait until it reports `IsRunning`, since `start` returns before
    the node is up."""
    node.start()
    wait_until(
        lambda: node.get_node_info("IsRunning") == "true",
        timeout=NODE_STARTED_TIMEOUT_S,
        message=f"{node.label}: node not running",
    )


def stop_node(node: DeliveryNode) -> None:
    """`stop` returns once the request is dispatched; wait for its `nodeStopped`.
    Raises unless the node stopped."""
    with node.watch() as events:
        time.sleep(SUBSCRIBE_GRACE_S)
        node.stop()
        event = wait_for_event(events, "nodeStopped", timeout=NODE_STOPPED_TIMEOUT_S)
    if event_arg(event, 0) is not True:
        raise AssertionError(f"{node.label}: stop failed: {event_arg(event, 1)!r}")


def in_parallel(*calls: Callable[[], Any]) -> list:
    """Run `calls` in threads and return their results in order. If calls fail, the
    exception of the first failed call in `calls` is raised once all calls have ended."""
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(call) for call in calls]
        return [future.result() for future in futures]


def wait_until(condition, *, timeout: float, interval: float = 0.5, message: str = "") -> Any:
    """Call `condition` until it returns a truthy value, and return that value.
    Raises AssertionError with `message` after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise AssertionError(message or f"condition not met within {timeout}s")
        time.sleep(interval)


def wait_for_rln_ready(node: DeliveryNode, *, timeout: float) -> None:
    """Poll `rlnState` until it leaves `Initializing`; RLN comes up after
    createNode returns. Raises unless the state is `Ready`."""
    def settled():
        state = node.rln_state()
        return state if state.get("state") != "Initializing" else None

    state = wait_until(settled, timeout=timeout, message=f"{node.label}: RLN still Initializing")
    if state.get("state") != "Ready":
        raise AssertionError(f"{node.label}: rlnState: {state!r}")


def wait_for_lez_wallet(node: DeliveryNode, *, timeout: float) -> dict:
    """Poll the node's LEZ wallet until its first sync is over, and return its
    `wallet_status`. Until then, the RLN modules' chain reads block or answer empty.
    Raises unless the wallet is `ready`."""
    def settled():
        status = _from_json_text(node.client.call(LEZ_RLN_MODULE, "wallet_status"))
        return status if status.get("state") != "pending" else None

    status = wait_until(settled, timeout=timeout, message=f"{node.label}: LEZ wallet still pending")
    if status.get("state") != "ready":
        raise AssertionError(f"{node.label}: LEZ wallet: {status!r}")
    return status


def wait_for_valid_roots(node: DeliveryNode, prover: DeliveryNode, *, timeout: float) -> str:
    """Poll `node`'s `validate_proof` with a proof from `prover` until the verdict is not
    `invalid`, and return it. Nothing else reports when `node`'s valid-root window holds
    the proof's root. The proof spends one of `prover`'s messages in the current epoch."""
    timestamp = str(int(time.time()))
    proof = wait_until(
        lambda: _rln_answer(prover, "generate_proof", RLN_PROBE_SIGNAL, timestamp),
        timeout=timeout,
        message=f"{prover.label}: no RLN proof",
    )
    proof_json = json.dumps({"proof": proof["proof_canonical"]})

    def settled():
        answer = _rln_answer(node, "validate_proof", RLN_PROBE_SIGNAL, timestamp, proof_json)
        return answer if answer and answer["verdict"] != "invalid" else None

    answer = wait_until(
        settled,
        timeout=timeout,
        message=f"{node.label}: validate_proof not ready, or answers invalid",
    )
    return answer["verdict"]


def current_epoch() -> int:
    return int(time.time() // RLN_EPOCH_SIZE_SEC)


def seconds_until_epoch(epoch: int) -> float:
    """Seconds until RLN epoch `epoch` starts, or 0 if it has started."""
    return max(0.0, epoch * RLN_EPOCH_SIZE_SEC - time.time())


def wait_for_connected(node: DeliveryNode, *, timeout: float) -> None:
    """Poll `getConnectionStatus` rather than wait for `connectionStateChanged`, because
    a node can connect during `start`, before a test can watch its events."""
    wait_until(
        lambda: node.connection_status() in CONNECTED_STATUSES,
        timeout=timeout,
        message=f"{node.label}: not connected",
    )


def wait_for_can_send(node: DeliveryNode, *, timeout: float) -> None:
    """Wait until `getConnectionState` says the node can send. The module learns that its
    membership is usable a moment after the chain shows it, and `send` fails until then."""
    wait_until(
        lambda: node.connection_state()["send"]["available"],
        timeout=timeout,
        message=f"{node.label}: cannot send",
    )


def rln_membership_state(node: DeliveryNode) -> dict:
    """The node's `get_membership_state` (`active`, `pending`, `failed`, `unknown`, …),
    read live from the chain. While the module registers, `unknown` carries
    `provisioning.step`."""
    return _from_json_text(_rln_call(node, "get_membership_state"))


def register_membership(node: DeliveryNode, fund: Callable[[str], None], *, timeout: float) -> None:
    """Fund the node's LEZ payer and wait for its RLN module to register an `active`
    membership."""
    fund(wait_for_lez_wallet(node, timeout=timeout)["payer_public_key"])

    def settled():
        state = rln_membership_state(node)
        step = state.get("provisioning", {}).get("step")
        return state if state.get("state") in ("active", "failed") or step == "refused" else None

    state = wait_until(settled, timeout=timeout, interval=1.0, message=f"{node.label}: membership not registered")
    if state.get("state") != "active":
        raise AssertionError(f"{node.label}: membership: {state!r}")


def _rln_call(node: DeliveryNode, method: str, *args: str) -> Any:
    """Call an rln_module method on the node's registry and the RLN
    identifier, with the CLI's `str:` prefix on every argument so a digit-only
    timestamp stays a string."""
    texts = [f"str:{arg}" for arg in (node.registry_id, RLN_IDENTIFIER, *args)]
    return node.client.call(RLN_MODULE, method, *texts)


def _rln_answer(node: DeliveryNode, method: str, *args: str) -> Optional[dict]:
    """The value of an rln_module result call, or None on an error class in
    RLN_RETRY_CLASSES. `error` arrives as JSON text, and `value` can too."""
    result = _rln_call(node, method, *args)
    if result.get("success"):
        return _from_json_text(result["value"])
    error = _from_json_text(result["error"])
    if error.get("class") not in RLN_RETRY_CLASSES:
        raise AssertionError(f"{node.label}: {method} failed: {error!r}")
    return None


def _from_json_text(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def lez_rpc(sequencer_url: str, method: str, *params: Any) -> Any:
    """The result of a LEZ sequencer JSON-RPC call."""
    request = urllib.request.Request(
        sequencer_url,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=LEZ_RPC_TIMEOUT_S) as response:
            reply = json.load(response)
    except OSError as e:
        raise AssertionError(f"{method} at {sequencer_url}: {e}") from e
    if "result" not in reply:
        raise AssertionError(f"{method} returned no result: {reply!r}")
    return reply["result"]


def lez_last_block_id() -> int:
    """The LEZ testnet sequencer's `getLastBlockId`."""
    return lez_rpc(LEZ_SEQUENCER_URL, "getLastBlockId")


def is_connected(event: dict) -> bool:
    """A connectionStateChanged event reporting at least one mesh peer on every subscribed shard."""
    return event_arg(event, 0) in CONNECTED_STATUSES


def node_multiaddr(node: DeliveryNode) -> str:
    """The node's libp2p multiaddr with the container IP substituted in.

    Multiaddrs advertises the configured listen address (0.0.0.0), which a
    peer can't dial; rewrite the /ip4/ segment to the container's address on the
    shared docker network so the peer reaches it container-to-container.
    """
    raw = node.get_node_info("Multiaddrs")
    addr = _first_multiaddr(raw)
    ip = container_ip(node.daemon)
    routable = re.sub(r"/ip4/[^/]+/", f"/ip4/{ip}/", addr, count=1)
    if "/ip4/" not in routable:
        raise AssertionError(f"multiaddr has no /ip4/ segment to rewrite: {addr!r}")
    return routable


def _first_multiaddr(raw: str) -> str:
    addr = (raw or "").strip().strip("@[]")
    for part in re.split(r"[,\n]", addr):
        part = part.strip()
        if part.startswith("/"):
            return part
    raise AssertionError(f"no multiaddr in Multiaddrs: {raw!r}")


def container_ip(daemon) -> str:
    fmt = '{{(index .NetworkSettings.Networks "' + str(daemon.network) + '").IPAddress}}'
    r = subprocess.run(
        ["docker", "inspect", "-f", fmt, daemon.container_id],
        capture_output=True, text=True,
    )
    ip = r.stdout.strip()
    if r.returncode != 0 or not ip:
        raise AssertionError(
            f"could not resolve container IP for {daemon.container_name}: {r.stderr.strip()!r}"
        )
    return ip


def wait_for_event(waiter, event_name: str, *, timeout: float, predicate=None):
    """Return the next event named `event_name` (subscribe() doesn't filter by
    event name, only by module, so re-filter here). Raises on timeout."""
    def _match(e):
        if e.get("event") != event_name:
            return False
        return predicate(e) if predicate else True

    return waiter.next(predicate=_match, timeout=timeout)


def parse_event(event: dict) -> dict:
    """The event's positional args as a dict {arg0, arg1, ...}.

    `logosctl watch` serializes a typed event as
    {"event": <name>, "data": {"arg0": <1st arg>, "arg1": <2nd arg>, ...}},
    so each codegen event arg lands at argN by position.
    """
    data = event.get("data", {})
    return data if isinstance(data, dict) else {}


def event_arg(event: dict, index: int) -> Any:
    """Value of positional arg `index`, or None if absent."""
    return parse_event(event).get(f"arg{index}")


def event_message_hash(event: dict) -> Optional[str]:
    """messageHash of a messageSent/messagePropagated/messageError event (arg 0)."""
    msg_hash = event_arg(event, 0)
    return str(msg_hash) if msg_hash is not None else None


def event_content_topic(event: dict) -> Optional[str]:
    """contentTopic of a messageReceived event (arg 1)."""
    ct = event_arg(event, 1)
    return str(ct) if ct is not None else None


def event_payload(event: dict) -> Any:
    """payload of a messageReceived event (arg 2)."""
    return event_arg(event, 2)


def event_source(event: dict) -> Optional[str]:
    """source of a messageReceived event (arg 3): "live" or "history"."""
    src = event_arg(event, 3)
    return str(src) if src is not None else None
