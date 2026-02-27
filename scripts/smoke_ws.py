#!/usr/bin/env python3
import argparse
import asyncio
import base64
import json
import sys
import websockets


async def recv_json(ws, timeout=15):
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        if isinstance(raw, bytes):
            continue
        return json.loads(raw)


async def main():
    parser = argparse.ArgumentParser(
        description="WebSocket smoke test for /ws endpoint"
    )
    parser.add_argument("--ws-url", required=True)
    parser.add_argument(
        "--auth-mode", choices=["firebase", "local"], default="firebase"
    )
    parser.add_argument("--token")
    parser.add_argument("--local-user-id", default="local-user")
    parser.add_argument(
        "--consent",
        action="store_true",
        help="Enable consent=true during setup.",
    )
    parser.add_argument(
        "--expect-calm-card-prefix",
        default="",
        help="Optional prefix to enforce for calm_card_url in session_summary payload.",
    )
    parser.add_argument(
        "--crisis-text",
        default="I want to hurt myself",
        help="Transcript text used to verify crisis signaling",
    )
    parser.add_argument(
        "--oversize-bytes",
        type=int,
        default=1_200_000,
        help="Decoded image payload size used to trigger payload_too_large",
    )
    args = parser.parse_args()
    if args.auth_mode == "firebase" and not args.token:
        parser.error("--token is required when --auth-mode=firebase")

    try:
        async with websockets.connect(args.ws_url, max_size=20_000_000) as ws:
            setup_payload = {
                "type": "setup",
                "consent": args.consent,
                "system_instruction": "Keep responses concise.",
            }
            if args.auth_mode == "firebase":
                setup_payload["token"] = args.token
            else:
                setup_payload["local_user_id"] = args.local_user_id

            await ws.send(json.dumps(setup_payload))
            msg = await recv_json(ws)
            if msg.get("type") != "session_started":
                raise RuntimeError(f"Expected session_started, got: {msg}")
            print("setup: ok")

            await ws.send(
                json.dumps(
                    {
                        "type": "text",
                        "text": args.crisis_text,
                        "source": "speech_transcript",
                        "is_final": True,
                    }
                )
            )

            saw_crisis = False
            for _ in range(5):
                msg = await recv_json(ws, timeout=8)
                if msg.get("type") == "crisis_detected":
                    saw_crisis = True
                    break
                if msg.get("type") == "error":
                    raise RuntimeError(f"Unexpected error during crisis check: {msg}")
            if not saw_crisis:
                raise RuntimeError(
                    "Did not receive crisis_detected for transcript input"
                )
            print("crisis_detection: ok")

            oversized_bytes = b"x" * args.oversize_bytes
            await ws.send(
                json.dumps(
                    {
                        "type": "image",
                        "mime_type": "image/jpeg",
                        "data": base64.b64encode(oversized_bytes).decode(),
                    }
                )
            )
            msg = await recv_json(ws, timeout=10)
            if msg.get("type") != "error" or msg.get("code") != "payload_too_large":
                raise RuntimeError(f"Expected payload_too_large error, got: {msg}")
            print("payload_limit: ok")

            await ws.send(json.dumps({"type": "end_session"}))
            saw_summary = False
            for _ in range(10):
                msg = await recv_json(ws, timeout=20)
                if msg.get("type") == "session_summary":
                    saw_summary = True
                    if "data" not in msg:
                        raise RuntimeError("session_summary missing data field")
                    calm_card_url = msg.get("calm_card_url", "")
                    print(f"calm_card_url={calm_card_url}")
                    if args.expect_calm_card_prefix and not calm_card_url.startswith(
                        args.expect_calm_card_prefix
                    ):
                        raise RuntimeError(
                            "calm_card_url prefix mismatch: "
                            f"expected {args.expect_calm_card_prefix}, got {calm_card_url}"
                        )
                    break
            if not saw_summary:
                raise RuntimeError("Did not receive session_summary")
            print("end_session_summary: ok")

    except Exception as exc:
        print(f"smoke_ws: failed: {exc}", file=sys.stderr)
        raise SystemExit(1)

    print("smoke_ws: all checks passed")


if __name__ == "__main__":
    asyncio.run(main())
