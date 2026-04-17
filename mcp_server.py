"""
mcp_server.py
-------------
MCP (Modular Control Protocol) server for the Momentum Flip agent.

Provides a TCP socket server that accepts JSON commands to control
the trading agent at runtime without restarting it.

Supported Commands:
  start_flip      → Start the Momentum Flip strategy loop.
  stop_trading    → Halt all trading (sets risk halt flag).
  resume_trading  → Resume trading after a halt.
  status          → Return current agent status as JSON.
  close_trade     → Manually close a specific trade by ID.
  daily_stats     → Return today's performance stats.
  ping            → Health check.

Protocol:
  - Each message is a JSON object terminated by newline.
  - Authentication via token in every request.
  - Response is always a JSON object with "ok" bool and "data" or "error".

Example:
  {"token": "secret", "cmd": "status"}
  {"token": "secret", "cmd": "stop_trading"}
  {"token": "secret", "cmd": "close_trade", "trade_id": "MF-ABCD1234", "exit_price": 50000.0}
"""

import json
import socket
import threading
import logging
import time
from datetime import datetime, timezone
from typing import Optional

from config import Config

logger = logging.getLogger(__name__)


class MCPServer:
    """
    Lightweight TCP-based MCP control server.
    Runs in a background thread alongside the trading agent.
    """

    def __init__(self, config: Config, controller=None):
        self.config = config
        self.controller = controller  # Set after controller is initialized
        self.host = config.MCP_HOST
        self.port = config.MCP_PORT
        self.auth_token = config.MCP_AUTH_TOKEN

        self._server_socket: Optional[socket.socket] = None
        self._running = False
        self._server_thread: Optional[threading.Thread] = None
        self._command_log: list[dict] = []  # In-memory command history

    # ------------------------------------------------------------------
    # Server Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the MCP server in a background thread."""
        self._running = True
        self._server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_socket.bind((self.host, self.port))
        self._server_socket.listen(5)
        self._server_socket.settimeout(1.0)  # Allow periodic shutdown checks

        self._server_thread = threading.Thread(
            target=self._accept_loop,
            daemon=True,
            name="mcp-server"
        )
        self._server_thread.start()
        logger.info(f"[MCP] Server listening on {self.host}:{self.port}")

    def stop(self) -> None:
        """Stop the MCP server."""
        self._running = False
        if self._server_socket:
            self._server_socket.close()
        logger.info("[MCP] Server stopped.")

    def _accept_loop(self) -> None:
        """Accept incoming client connections."""
        while self._running:
            try:
                client_sock, addr = self._server_socket.accept()
                logger.debug(f"[MCP] Connection from {addr}")
                client_thread = threading.Thread(
                    target=self._handle_client,
                    args=(client_sock, addr),
                    daemon=True,
                )
                client_thread.start()
            except socket.timeout:
                continue
            except OSError:
                break

    def _handle_client(self, sock: socket.socket, addr: tuple) -> None:
        """Handle a single client connection."""
        try:
            sock.settimeout(10.0)
            data = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
                if b"\n" in data:
                    break

            if not data:
                return

            try:
                request = json.loads(data.decode("utf-8").strip())
            except json.JSONDecodeError as e:
                self._send_response(sock, False, error=f"Invalid JSON: {e}")
                return

            response = self._dispatch(request, addr)
            self._send_response(sock, **response)

        except Exception as e:
            logger.error(f"[MCP] Client handler error: {e}")
            try:
                self._send_response(sock, False, error=str(e))
            except Exception:
                pass
        finally:
            sock.close()

    def _send_response(self, sock: socket.socket, ok: bool, data=None, error: str = None) -> None:
        """Send a JSON response to the client."""
        response = {"ok": ok, "ts": datetime.now(timezone.utc).isoformat()}
        if data is not None:
            response["data"] = data
        if error:
            response["error"] = error
        try:
            sock.sendall((json.dumps(response) + "\n").encode("utf-8"))
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Command Dispatch
    # ------------------------------------------------------------------

    def _dispatch(self, request: dict, addr: tuple) -> dict:
        """Route a command to its handler."""
        # Authentication
        if request.get("token") != self.auth_token:
            logger.warning(f"[MCP] Auth failure from {addr}")
            return {"ok": False, "error": "Authentication failed."}

        cmd = request.get("cmd", "").strip().lower()
        ts = datetime.now(timezone.utc).isoformat()

        # Log command
        self._command_log.append({
            "ts": ts,
            "cmd": cmd,
            "addr": str(addr),
        })
        logger.info(f"[MCP] Command received: '{cmd}' from {addr}")

        # Route
        handlers = {
            "ping":           self._cmd_ping,
            "start_flip":     self._cmd_start_flip,
            "stop_trading":   self._cmd_stop_trading,
            "resume_trading": self._cmd_resume_trading,
            "status":         self._cmd_status,
            "close_trade":    self._cmd_close_trade,
            "daily_stats":    self._cmd_daily_stats,
            "command_log":    self._cmd_command_log,
        }

        handler = handlers.get(cmd)
        if not handler:
            return {"ok": False, "error": f"Unknown command: '{cmd}'. Available: {list(handlers.keys())}"}

        try:
            return handler(request)
        except Exception as e:
            logger.error(f"[MCP] Command '{cmd}' raised exception: {e}")
            return {"ok": False, "error": str(e)}

    # ------------------------------------------------------------------
    # Command Handlers
    # ------------------------------------------------------------------

    def _cmd_ping(self, _: dict) -> dict:
        return {"ok": True, "data": {"pong": True, "ts": datetime.now(timezone.utc).isoformat()}}

    def _cmd_start_flip(self, _: dict) -> dict:
        """Start the Momentum Flip strategy."""
        if self.controller is None:
            return {"ok": False, "error": "Controller not attached to MCP server."}
        if self.controller._running:
            return {"ok": True, "data": {"message": "Strategy already running.", "status": "running"}}

        # Start controller in a background thread
        t = threading.Thread(target=self.controller.start, daemon=True, name="flip-controller")
        t.start()
        time.sleep(0.5)  # Brief wait to confirm start

        logger.info("[MCP] start_flip command executed.")
        return {"ok": True, "data": {
            "message": "Momentum Flip strategy started.",
            "strategy": "momentum_flip",
            "symbol": self.config.SYMBOL,
            "ts": datetime.now(timezone.utc).isoformat(),
        }}

    def _cmd_stop_trading(self, _: dict) -> dict:
        """Halt all trading immediately."""
        if self.controller is None:
            return {"ok": False, "error": "Controller not attached."}

        self.controller.risk.resume_trading()  # Clear any existing halt first
        self.controller.risk._trading_halted = True
        self.controller.risk._halt_reason = "Manual halt via MCP command."
        logger.warning("[MCP] stop_trading command — trading halted.")
        return {"ok": True, "data": {
            "message": "Trading halted via MCP.",
            "ts": datetime.now(timezone.utc).isoformat(),
        }}

    def _cmd_resume_trading(self, _: dict) -> dict:
        """Resume trading after a halt."""
        if self.controller is None:
            return {"ok": False, "error": "Controller not attached."}

        self.controller.risk.resume_trading()
        logger.info("[MCP] resume_trading command — trading resumed.")
        return {"ok": True, "data": {
            "message": "Trading resumed via MCP.",
            "ts": datetime.now(timezone.utc).isoformat(),
        }}

    def _cmd_status(self, _: dict) -> dict:
        """Return full agent status."""
        if self.controller is None:
            return {"ok": True, "data": {"status": "controller_not_attached"}}
        return {"ok": True, "data": self.controller.get_status()}

    def _cmd_close_trade(self, request: dict) -> dict:
        """Manually close a specific trade."""
        if self.controller is None:
            return {"ok": False, "error": "Controller not attached."}

        trade_id = request.get("trade_id")
        exit_price = request.get("exit_price")

        if not trade_id:
            return {"ok": False, "error": "Missing 'trade_id' parameter."}
        if not exit_price:
            return {"ok": False, "error": "Missing 'exit_price' parameter."}

        self.controller.close_trade(trade_id, float(exit_price), reason="MCP manual close")
        return {"ok": True, "data": {
            "message": f"Trade {trade_id} closed at ${exit_price}.",
            "trade_id": trade_id,
        }}

    def _cmd_daily_stats(self, _: dict) -> dict:
        """Return today's performance stats."""
        if self.controller is None:
            return {"ok": False, "error": "Controller not attached."}
        return {"ok": True, "data": self.controller.risk.get_status()}

    def _cmd_command_log(self, _: dict) -> dict:
        """Return recent MCP command history."""
        return {"ok": True, "data": {"commands": self._command_log[-50:]}}


# ------------------------------------------------------------------
# Standalone MCP Server Entry Point
# ------------------------------------------------------------------

if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)

    config = Config.from_env()

    # Import controller here to avoid circular imports
    from controller import MomentumFlipController

    controller = MomentumFlipController(config)
    mcp = MCPServer(config, controller=controller)

    mcp.start()
    logger.info(f"[MCP] Server running on {config.MCP_HOST}:{config.MCP_PORT}")
    logger.info("[MCP] Send commands via mcp_client.py or netcat:")
    logger.info(f'  echo \'{{"token":"{config.MCP_AUTH_TOKEN}","cmd":"status"}}\' | nc {config.MCP_HOST} {config.MCP_PORT}')

    try:
        # Start controller in background
        import threading
        t = threading.Thread(target=controller.start, daemon=False, name="flip-controller")
        t.start()
        t.join()
    except KeyboardInterrupt:
        mcp.stop()
        controller.stop()
