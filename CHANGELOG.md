# Changelog

## v1.0.0

### Added
- Release preflight validator (`scripts/release_preflight.sh`) — checks required env vars and optional cloud resource validation
- Runtime smoke tooling: `scripts/smoke_ws.py` for WebSocket auth/setup/crisis/payload/summary checks; `scripts/release_smoke.sh` health + WebSocket smoke wrapper
- Make targets: `make release-preflight`, `make release-preflight-cloud`, `make release-smoke`
- Release documentation: `docs/release_runbook.md`, deployment guide updates

### Notes
- No protocol-breaking changes. Existing WebSocket extensions (`text.source`, `text.is_final`) remain backward compatible.
- Backend lint: pass
- Backend tests: 16 passed
- Frontend build: pass
