"""Unit tests for Antigravity mcp_config.json discovery in scripts/mcp-registry.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "mcp-registry.py"

spec = importlib.util.spec_from_file_location("mcp_registry", SCRIPT_PATH)
assert spec is not None and spec.loader is not None
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_agy_mcp_config_discovery_and_validation(tmp_path: Path) -> None:
    global_cfg = tmp_path / ".gemini" / "config" / "mcp_config.json"
    global_cfg.parent.mkdir(parents=True)
    global_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "stdio-srv": {"command": "npx", "args": ["-y", "foo"], "env": {"A": "1"}},
                    "http-srv": {"url": "https://example.com/mcp"},
                    "legacy-sse": {"url": "https://example.com/sse"},
                    "invalid-srv": {"args": ["x"]},
                }
            }
        ),
        encoding="utf-8",
    )

    plugin_cfg = tmp_path / ".gemini" / "config" / "plugins" / "demo" / "mcp_config.json"
    plugin_cfg.parent.mkdir(parents=True)
    plugin_cfg.write_text(
        json.dumps({"mcpServers": {"plugin-srv": {"command": "python3", "args": ["srv.py"]}}}),
        encoding="utf-8",
    )

    paths = mod._agy_mcp_config_paths(home=tmp_path)
    assert global_cfg in paths
    assert plugin_cfg in paths

    servers, warnings = mod.validate_agy_mcp_config(global_cfg)
    assert servers == {"stdio-srv", "http-srv", "legacy-sse"}
    assert any("legacy /sse" in w for w in warnings)
    assert any("invalid-srv" in w for w in warnings)

    configured = mod._load_configured_servers(home=tmp_path)
    assert {"stdio-srv", "http-srv", "legacy-sse", "plugin-srv"}.issubset(configured)
