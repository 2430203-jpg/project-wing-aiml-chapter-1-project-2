import assert from "node:assert/strict";
import test from "node:test";
import { alertsWebSocketUrl, getApiKey, withApiKeyHeaders } from "../src/apiAuth.ts";

test("withApiKeyHeaders is a no-op when no API key is configured", () => {
  assert.equal(getApiKey(), "");
  assert.equal(withApiKeyHeaders(undefined, ""), undefined);
  const existing = { "Content-Type": "application/json" };
  assert.equal(withApiKeyHeaders(existing, ""), existing);
});

test("withApiKeyHeaders attaches X-API-Key without dropping existing headers", () => {
  const headers = new Headers(withApiKeyHeaders({ "Content-Type": "application/json" }, "secret-123"));
  assert.equal(headers.get("Content-Type"), "application/json");
  assert.equal(headers.get("X-API-Key"), "secret-123");

  const preserved = new Headers(withApiKeyHeaders({ "X-API-Key": "custom" }, "secret-123"));
  assert.equal(preserved.get("X-API-Key"), "custom");
});

test("alertsWebSocketUrl appends api_key only when configured", () => {
  assert.equal(
    alertsWebSocketUrl("ws://localhost:5173", "/api", "region-001", ""),
    "ws://localhost:5173/api/ws/alerts?region_id=region-001",
  );
  assert.equal(
    alertsWebSocketUrl("wss://example.com", "/api", "region 001", "k+1=2"),
    "wss://example.com/api/ws/alerts?region_id=region+001&api_key=k%2B1%3D2",
  );
});
