"""Trả lời câu hỏi "server của tôi ở đâu?" trong mạng nhà (UDP). Chỉ là gợi ý địa chỉ; bên hỏi tự kiểm TLS."""
import logging
import socket
import threading

from ogk.common.pairing import DISCOVERY_PORT, discovery_reply

log = logging.getLogger(__name__)


class DiscoveryResponder:
    def __init__(self, pin: str, https_port: int, *, host: str = "0.0.0.0", port: int = DISCOVERY_PORT):
        self._pin, self._https_port, self._host = pin, https_port, host
        self.port = port  # truyền 0 thì sau start() là cổng thật
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        """OSError nếu cổng bận."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
            sock.bind((self._host, self.port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.5)  # để stop() có hiệu lực dù không ai hỏi
        self.port = sock.getsockname()[1]
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(sock,), name="ogk-discovery", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def _run(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(256)
                reply = discovery_reply(data, self._pin, self._https_port)
                if reply:
                    sock.sendto(reply, addr)
            except TimeoutError:
                continue
            except OSError as exc:  # gói quá dài hoặc người hỏi đã đóng cổng: bỏ qua, chờ gói sau
                log.debug("Bỏ qua gói tìm server lỗi: %s", exc)
                self._stop.wait(0.05)
