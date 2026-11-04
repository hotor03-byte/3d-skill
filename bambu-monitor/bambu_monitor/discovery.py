"""Поиск принтеров Bambu Lab в локальной сети (SSDP).

Принтер раз в несколько секунд рассылает NOTIFY на 239.255.255.250:2021 с серийным номером (USN),
IP (Location) и кодом модели. Код доступа так не узнать — его вводит пользователь.
"""

import select
import socket
import struct
import time

GROUP = "239.255.255.250"
PORTS = (2021, 1990)
SEARCH = (
    "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nMAN: \"ssdp:discover\"\r\n"
    "MX: 3\r\nST: urn:bambulab-com:device:3dprinter:1\r\n\r\n"
).encode()
MODEL_CODES = {
    "N2S": "A1", "N1": "A1 mini", "C12": "P1S", "C11": "P1P",
    "BL-P001": "X1C", "3DPrinter-X1-Carbon": "X1C", "BL-P002": "X1C",
}


def parse_notify(text: str, sender_ip: str) -> dict | None:
    """Разобрать SSDP-сообщение принтера; None, если это не принтер Bambu."""
    headers: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    if "bambulab" not in headers.get("nt", "") + headers.get("st", ""):
        return None
    serial = headers.get("usn", "").strip()
    if not serial.isalnum():
        return None
    code = headers.get("devmodel.bambu.com", "")
    return {
        "serial": serial.upper(),
        "host": headers.get("location", sender_ip) or sender_ip,
        "model": MODEL_CODES.get(code, ""),
        "model_code": code,
        "name": headers.get("devname.bambu.com", ""),
        "connect": headers.get("devconnect.bambu.com", ""),  # lan / cloud
    }


def _open_sockets() -> list[socket.socket]:
    sockets = []
    for port in PORTS:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", port))
            membership = struct.pack("4sl", socket.inet_aton(GROUP), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
        except OSError:
            sock.close()
            continue
        sockets.append(sock)
    return sockets


def discover(seconds: float = 6.0) -> list[dict]:
    """Слушать сеть seconds секунд и вернуть найденные принтеры (без повторов)."""
    sockets = _open_sockets()
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    found: dict[str, dict] = {}
    try:
        for port in PORTS:
            try:
                probe.sendto(SEARCH, (GROUP, port))
            except OSError:
                pass
        sockets.append(probe)
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            ready, _, _ = select.select(sockets, [], [], min(left, 1.0))
            for sock in ready:
                try:
                    data, (ip, _) = sock.recvfrom(4096)
                except OSError:
                    continue
                printer = parse_notify(data.decode("utf-8", errors="replace"), ip)
                if printer:
                    found[printer["serial"]] = printer
    finally:
        for sock in sockets:
            sock.close()
    return sorted(found.values(), key=lambda p: p["host"])
