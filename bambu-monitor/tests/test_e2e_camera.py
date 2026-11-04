"""Сквозная проверка камеры: поддельная камера A1 на TLS-сокете (порт 6000-протокол) -> camera.capture."""
import os
import socket
import ssl
import struct
import subprocess
import threading

import pytest

from bambu_monitor import camera

JPEG = b"\xff\xd8" + bytes(range(256)) * 40 + b"\xff\xd9"
CODE = "12345678"


@pytest.fixture(scope="module")
def tls_context(tmp_path_factory):
    folder = tmp_path_factory.mktemp("camtls")
    key, cert = folder / "key.pem", folder / "cert.pem"
    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
                        "-out", str(cert), "-days", "1", "-subj", "/CN=BBLcam"],
                       check=True, capture_output=True, env={"MSYS_NO_PATHCONV": "1", **os.environ})
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("нет openssl для тестового сертификата")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


def fake_camera(context: ssl.SSLContext, received: list) -> int:
    """Принимает одно подключение: читает пакет авторизации, при верном коде шлёт кадр."""
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]

    def serve() -> None:
        with server:
            raw, _ = server.accept()
            with context.wrap_socket(raw, server_side=True) as conn:
                auth = camera.read_exact(conn, 80)
                received.append(auth)
                if auth[48:56] == CODE.encode():
                    conn.sendall(struct.pack("<IIII", len(JPEG), 0, 1, 0))
                    for i in range(0, len(JPEG), 4096):  # кусками, как принтер
                        conn.sendall(JPEG[i:i + 4096])

    threading.Thread(target=serve, daemon=True).start()
    return port


def test_capture_over_real_tls(tls_context):
    received: list = []
    port = fake_camera(tls_context, received)
    assert camera.capture("127.0.0.1", CODE, port=port, timeout=5) == JPEG
    assert received[0] == camera.auth_packet(CODE)


def test_wrong_code_gives_connection_error_without_code(tls_context):
    port = fake_camera(tls_context, [])
    with pytest.raises(ConnectionError) as err:
        camera.capture("127.0.0.1", "87654321", port=port, timeout=5)
    assert "87654321" not in str(err.value)


def test_nothing_listening():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(ConnectionError, match="LAN Mode Liveview"):
        camera.capture("127.0.0.1", CODE, port=port, timeout=2)
