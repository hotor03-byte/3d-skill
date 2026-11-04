"""Один JPEG-кадр с камеры принтера Bambu Lab A1/P1 по локальной сети (TLS, порт 6000).

Протокол — OpenBambuAPI video.md. На принтере должен быть включён «LAN Mode Liveview»;
режим «только LAN» не нужен. Только чтение: принтером ничего не управляется.
"""

import logging
import socket
import ssl
import struct

logger = logging.getLogger(__name__)

PORT = 6000
USERNAME = "bblp"
MAX_FRAME = 4 * 1024 * 1024


def auth_packet(access_code: str, username: str = USERNAME) -> bytes:
    """
    Создаёт пакет авторизации 80 байт.
    
    :param access_code: код доступа (ASCII, макс. 32 байта)
    :param username: имя пользователя (ASCII, макс. 32 байта, по умолчанию 'bblp')
    :return: 80 байт пакета авторизации
    :raises ValueError: если имя или код длиннее 32 байт или не ASCII
    """
    # Проверка кодировки ASCII
    try:
        username_bytes = username.encode('ascii')
        access_code_bytes = access_code.encode('ascii')
    except UnicodeEncodeError:
        raise ValueError("Имя пользователя или код доступа должны быть ASCII")
    
    # Проверка длины
    if len(username_bytes) > 32:
        raise ValueError("Имя пользователя не должно превышать 32 байта")
    if len(access_code_bytes) > 32:
        raise ValueError("Код доступа не должен превышать 32 байта")
    
    # Заголовок: 4 x uint32 little-endian
    header = struct.pack("<IIII", 0x40, 0x3000, 0, 0)
    
    # Имя пользователя дополнено нулями до 32 байт
    username_padded = username_bytes.ljust(32, b'\x00')
    
    # Код доступа дополнен нулями до 32 байт
    access_code_padded = access_code_bytes.ljust(32, b'\x00')
    
    return header + username_padded + access_code_padded


def parse_frame_header(header: bytes) -> int:
    """
    Парсит заголовок кадра 16 байт и возвращает размер JPEG.
    
    :param header: 16 байт заголовка
    :return: размер кадра в байтах
    :raises ValueError: если длина != 16, размер <= 0 или > MAX_FRAME
    """
    if len(header) != 16:
        raise ValueError("Длина заголовка должна быть 16 байт")
    
    # Распаковка: размер, itrack, flags, reserved
    size, itrack, flags, reserved = struct.unpack("<IIII", header)
    
    if size <= 0:
        raise ValueError("Размер кадра должен быть больше 0")
    
    if size > MAX_FRAME:
        raise ValueError(f"Размер кадра превышает максимум {MAX_FRAME} байт")
    
    return size


def read_exact(sock, size: int) -> bytes:
    """
    Читает ровно size байт из сокета.
    
    :param sock: сокет с методом recv
    :param size: количество байт для чтения
    :return: прочитанные байты
    :raises ConnectionError: если соединение закрылось раньше
    """
    data = bytearray()
    remaining = size
    
    while remaining > 0:
        chunk_size = min(4096, remaining)
        chunk = sock.recv(chunk_size)
        
        if not chunk:  # b""
            raise ConnectionError("камера закрыла соединение")
        
        data.extend(chunk)
        remaining -= len(chunk)
    
    return bytes(data)


def read_frame(sock) -> bytes:
    """
    Читает один кадр с сокета: заголовок + данные JPEG.
    
    :param sock: сокет с методом recv
    :return: данные JPEG
    :raises ValueError: если данные не являются корректным JPEG
    :raises ConnectionError: если соединение закрылось
    """
    # Чтение заголовка 16 байт
    header = read_exact(sock, 16)
    
    # Парсинг размера
    size = parse_frame_header(header)
    
    # Чтение данных кадра
    frame_data = read_exact(sock, size)
    
    # Проверка JPEG: должен начинаться с FF D8 и заканчиваться FF D9
    if len(frame_data) < 2:
        raise ValueError("не JPEG")
    
    if frame_data[0:2] != b'\xFF\xD8':
        raise ValueError("не JPEG")
    
    if frame_data[-2:] != b'\xFF\xD9':
        raise ValueError("не JPEG")
    
    return frame_data


def _tls_connect(host: str, port: int, timeout: float) -> socket.socket:
    """
    Создаёт TLS-соединение с принтером.
    
    :param host: хост принтера
    :param port: порт
    :param timeout: таймаут подключения
    :return: TLS-сокет
    """
    sock = socket.create_connection((host, port), timeout)
    # у принтера самоподписанный сертификат: шифрование есть, подлинность не проверяется
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        return context.wrap_socket(sock, server_hostname=host)
    except OSError:
        sock.close()
        raise


def capture(host: str, access_code: str, port: int = PORT, timeout: float = 10.0, connect=None) -> bytes:
    """
    Получает один JPEG-кадр с камеры принтера.
    
    :param host: IP-адрес или hostname принтера
    :param access_code: код доступа (не попадает в логи и исключения)
    :param port: порт (по умолчанию 6000)
    :param timeout: таймаут подключения в секундах
    :param connect: функция подключения (host, port, timeout) -> сокет
    :return: данные JPEG кадра
    :raises ConnectionError: если камера не отвечает
    :raises ValueError: если данные не являются корректным JPEG
    """
    if connect is None:
        connect = _tls_connect
    
    sock = None
    try:
        # Подключение
        sock = connect(host, port, timeout)
        
        # Отправка пакета авторизации
        auth = auth_packet(access_code)
        sock.sendall(auth)
        
        # Чтение кадра
        frame = read_frame(sock)
        
        return frame
        
    except ConnectionError as exc:  # принтер закрыл соединение — чаще всего неверный код
        raise ConnectionError(f"камера {host}:{port} закрыла соединение — проверьте код доступа "
                              f"и «LAN Mode Liveview» на принтере") from exc
    except OSError as exc:  # таймаут, отказ, ошибка TLS
        raise ConnectionError(
            f"камера {host}:{port} не отвечает — включите на принтере «LAN Mode Liveview»") from exc
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                logger.debug("камера %s: ошибка при закрытии", host, exc_info=True)
