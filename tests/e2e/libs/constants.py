"""Networking + waku-cluster constants for the two-daemon e2e fixtures."""

from __future__ import annotations

import os

NETWORK_SUBNET = os.environ.get("E2E_NETWORK_SUBNET", "172.31.0.0/16")

CLUSTER_ID = "198"
NUM_SHARDS_IN_NETWORK = 1

NODE_TCP_PORT = 60000
LIBP2P_TCP_PORT = 60001

# The service every delivery service node advertises on kademlia service discovery.
LOGOS_DELIVERY_SERVICE_ID = "/logos/delivery"

CONTENT_TOPIC = "/test/1/logos-delivery-e2e/proto"
# The network's only shard, so every content topic maps to it.
PUBSUB_TOPIC = f"/waku/2/rs/{CLUSTER_ID}/0"
SHARD = "0"

# The local LEZ sequencer's JSON-RPC port.
LEZ_SEQUENCER_PORT = 3040
# The LEZ testnet's sequencer.
LEZ_SEQUENCER_URL = "https://testnet.lez.logos.co/"

RLN_EPOCH_SIZE_SEC = 600
# delivery_module's RLN identifier, sha256("rln/logos-delivery/v0.0.1").
RLN_IDENTIFIER = "5e269b6a19fce081f5808b13442dcbc3522197638dd38df5a28bc4e55236b977"
RLN_VALID_MESSAGES = "logos_delivery_rln_valid_messages_total_total"

FLEET_PRESET = "logos.test"
# The `logos.test` preset's registry on the LEZ testnet (docs/pages/rln.md).
FLEET_REGISTRY_ID = "logos:testnet:e72240617cdefc92c4f7ec302bbc0127e74ea426ec5680fcea4ba3058071c834"
FLEET_CONTENT_TOPIC_PREFIX = "/fleet-test/1/"
# Autosharding maps FLEET_CONTENT_TOPIC_PREFIX to shard 6.
FLEET_PUBSUB_TOPIC = "/waku/2/rs/2/6"
