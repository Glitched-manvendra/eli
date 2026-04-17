"""
mcp_client.py
-------------
Simple CLI client for the MCP server.

Usage:
  python mcp_client.py <command> [options]

Commands:
  ping
  start_flip
  stop_trading
  resume_trading
  status
  daily_stats
  command_log
  close_trade --trade-id MF-ABCD1234 --exit-price 50000

Examples:
  python mcp_client.py status
  python mcp_client.py stop_trading
  python mcp_client.py close_trade --trade-id MF-ABCD1234 --exit-price 50000.0
"""

import argparse
import json
import socket
import sys
import os
from dotenv import load_dotenv

load_dotenv()

HOST  = os.getenv("MCP_HOST", "127.0.0.1")
PORT  = int(os.getenv("MCP_PORT", "9000"))
TOKEN = os.getenv("MCP_AUTH_TOKEN", "changeme")


def send_command(cmd: str, extra: dict = None) -> dict:
    """Send a command to the MCP server and return the response."""
    payload = {"token": TOKEN, "cmd": cmd}
    if extra:
        payload.update(extra)

    try:
        with socket.create_connection((HOST, PORT), timeout=5) as sock:
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            response = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                response += chunk
                if b"\n" in response:
                    break
        return json.loads(response.decode("utf-8").strip())
    except ConnectionRefusedError:
        return {"ok": False, "error": f"Connection refused — is the MCP server running on {HOST}:{PORT}?"}
    except socket.timeout:
        return {"ok": False, "error": "Connection timed out."}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def pretty_print(response: dict) -> None:
    """Print response in a readable format."""
    if response.get("ok"):
        print("✅ OK")
    else:
        print("❌ ERROR")
    print(json.dumps(response, indent=2))


def main():
    parser = argparse.ArgumentParser(
        description="MCP Client — Control the Momentum Flip trading agent.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "command",
        choices=["ping", "start_flip", "stop_trading", "resume_trading",
                 "status", "daily_stats", "command_log", "close_trade"],
        help="Command to send to the MCP server.",
    )
    parser.add_argument("--trade-id", help="Trade ID for close_trade command.")
    parser.add_argument("--exit-price", type=float, help="Exit price for close_trade command.")

    args = parser.parse_args()

    extra = {}
    if args.command == "close_trade":
        if not args.trade_id or not args.exit_price:
            print("❌ close_trade requires --trade-id and --exit-price")
            sys.exit(1)
        extra = {"trade_id": args.trade_id, "exit_price": args.exit_price}

    response = send_command(args.command, extra)
    pretty_print(response)

    sys.exit(0 if response.get("ok") else 1)


if __name__ == "__main__":
    main()
