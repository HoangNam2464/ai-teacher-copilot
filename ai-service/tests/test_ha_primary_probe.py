"""
Regression tests for Fail-Closed PostgreSQL Primary Role Probe (HA-FIX-01).
Verifies:
  1. Single writable primary routes exclusively to that node.
  2. Promoted standby routes exclusively to standby when old primary is DOWN.
  3. Dual-primary split-brain FAILS CLOSED (503 for BOTH nodes, routing_target=None).
  4. Ambiguous/UNKNOWN peer state FAILS CLOSED.
  5. Both nodes DOWN denies writes to both nodes.
  6. Timeouts and Postgres/network errors classify cleanly as DOWN.
"""

import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

PROBE_PATH = Path(__file__).resolve().parents[2] / "infrastructure" / "ha" / "pg-router" / "pg_primary_probe.py"
spec = importlib.util.spec_from_file_location("pg_primary_probe", PROBE_PATH)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class TestFailClosedPrimaryProbe:
    def test_single_primary_routes_only_to_primary(self):
        roles = {"pg-primary": "PRIMARY", "pg-standby": "STANDBY"}
        assert probe.evaluate_routing("pg-primary", roles) == (True, "SINGLE_WRITABLE_PRIMARY")
        allowed_sb, reason_sb = probe.evaluate_routing("pg-standby", roles)
        assert allowed_sb is False
        assert "NOT_PRIMARY" in reason_sb
        status = probe.build_status_payload(roles)
        assert status["split_brain"] is False
        assert status["routing_target"] == "pg-primary"

    def test_promoted_standby_routes_only_to_standby_when_primary_down(self):
        roles = {"pg-primary": "DOWN", "pg-standby": "PRIMARY"}
        assert probe.evaluate_routing("pg-standby", roles) == (True, "SINGLE_WRITABLE_PRIMARY")
        allowed_p, _ = probe.evaluate_routing("pg-primary", roles)
        assert allowed_p is False
        status = probe.build_status_payload(roles)
        assert status["split_brain"] is False
        assert status["routing_target"] == "pg-standby"

    def test_dual_primary_split_brain_fails_closed_for_both_nodes(self):
        """HA-FIX-01 Regression: Both nodes reporting PRIMARY MUST fail-closed (no write routing)."""
        roles = {"pg-primary": "PRIMARY", "pg-standby": "PRIMARY"}
        assert probe.evaluate_routing("pg-primary", roles) == (False, "SPLIT_BRAIN_DUAL_PRIMARY")
        assert probe.evaluate_routing("pg-standby", roles) == (False, "SPLIT_BRAIN_DUAL_PRIMARY")
        status = probe.build_status_payload(roles)
        assert status["split_brain"] is True
        assert status["routing_target"] is None
        assert sorted(status["writable_primaries"]) == ["pg-primary", "pg-standby"]

    def test_unknown_peer_state_fails_closed(self):
        roles = {"pg-primary": "PRIMARY", "pg-standby": "UNKNOWN"}
        assert probe.evaluate_routing("pg-primary", roles) == (False, "AMBIGUOUS_NODE_STATE")
        assert probe.evaluate_routing("pg-standby", roles) == (False, "AMBIGUOUS_NODE_STATE")
        status = probe.build_status_payload(roles)
        assert status["routing_target"] is None

    def test_both_nodes_down_denies_routing(self):
        roles = {"pg-primary": "DOWN", "pg-standby": "DOWN"}
        assert probe.evaluate_routing("pg-primary", roles)[0] is False
        assert probe.evaluate_routing("pg-standby", roles)[0] is False
        assert probe.build_status_payload(roles)["routing_target"] is None

    @pytest.mark.asyncio
    async def test_check_node_role_timeout_returns_down(self):
        with patch.object(probe.asyncpg, "connect", new=AsyncMock(side_effect=asyncio.TimeoutError)):
            assert await probe.check_node_role("pg-primary") == "DOWN"

    @pytest.mark.asyncio
    async def test_check_node_role_connection_refused_returns_down(self):
        with patch.object(probe.asyncpg, "connect", new=AsyncMock(side_effect=OSError("Connection refused"))):
            assert await probe.check_node_role("pg-standby") == "DOWN"

    @pytest.mark.asyncio
    async def test_check_node_role_unexpected_exception_returns_unknown(self):
        with patch.object(probe.asyncpg, "connect", new=AsyncMock(side_effect=RuntimeError("boom"))):
            assert await probe.check_node_role("pg-standby") == "UNKNOWN"
