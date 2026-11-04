"""
Тесты для модуля camera.py.
Используют поддельный сокет — не ходят в сеть.
"""

import pytest
import struct
import socket
from unittest.mock import Mock, patch

from bambu_monitor import camera


class FakeSocket:
    """
    Поддельный сокет для тестов.
    recv отдаёт не больше n и не больше 1000 байт за раз.
    sendall копит отправленное.
    close ставит флаг.
    """
    
    def __init__(self, response_data: bytes = b''):
        self.response_data = response_data
        self.response_offset = 0
        self.sent_data = b''
        self.closed = False
        self.recv_calls = 0
    
    def recv(self, n: int) -> bytes:
        """Отдаёт данные кусками, макс. 1000 байт за вызов."""
        self.recv_calls += 1
        
        if self.response_offset >= len(self.response_data):
            return b''
        
        # Ограничение на 1000 байт за раз для проверки склейки
        chunk_size = min(n, 1000, len(self.response_data) - self.response_offset)
        chunk = self.response_data[self.response_offset:self.response_offset + chunk_size]
        self.response_offset += len(chunk)
        
        return chunk
    
    def sendall(self, data: bytes):
        """Копит отправленные данные."""
        self.sent_data += data
    
    def close(self):
        """Помечает сокет как закрытый."""
        self.closed = True


def create_valid_jpeg(size: int = 5000) -> bytes:
    """Создаёт валидный JPEG заданного размера."""
    if size < 4:
        size = 4
    # FF D8 ... FF D9
    header = b'\xFF\xD8'
    footer = b'\xFF\xD9'
    middle = b'\x00' * (size - 4)
    return header + middle + footer


def create_frame_packet(jpeg_data: bytes) -> bytes:
    """Создаёт полный пакет кадра: заголовок 16 байт + JPEG."""
    size = len(jpeg_data)
    header = struct.pack("<IIII", size, 0, 1, 0)
    return header + jpeg_data


class TestAuthPacket:
    """Тесты функции auth_packet."""
    
    def test_auth_packet_length_and_structure(self):
        """Тест 1: длина 80, первые 16 байт = pack, имя и код на смещениях 16 и 48."""
        access_code = "12345678"
        username = "bblp"
        
        packet = camera.auth_packet(access_code, username)
        
        # Длина должна быть 80
        assert len(packet) == 80
        
        # Первые 16 байт: struct.pack("<IIII", 0x40, 0x3000, 0, 0)
        expected_header = struct.pack("<IIII", 0x40, 0x3000, 0, 0)
        assert packet[0:16] == expected_header
        
        # Имя на смещении 16, дополнено нулями до 32 байт
        expected_username = b'bblp' + b'\x00' * 28
        assert packet[16:48] == expected_username
        
        # Код на смещении 48, дополнено нулями до 32 байт
        expected_code = b'12345678' + b'\x00' * 24
        assert packet[48:80] == expected_code
    
    def test_auth_packet_code_too_long(self):
        """Тест 2: код длиннее 32 -> ValueError."""
        long_code = "A" * 33
        
        with pytest.raises(ValueError) as exc_info:
            camera.auth_packet(long_code)
        
        assert "32" in str(exc_info.value)
    
    def test_auth_packet_username_too_long(self):
        """Дополнительный тест: имя длиннее 32 -> ValueError."""
        long_username = "A" * 33
        
        with pytest.raises(ValueError) as exc_info:
            camera.auth_packet("12345678", long_username)
        
        assert "32" in str(exc_info.value)


class TestParseFrameHeader:
    """Тесты функции parse_frame_header."""
    
    def test_parse_frame_header_valid(self):
        """Тест 3a: правильный заголовок."""
        size = 5000
        header = struct.pack("<IIII", size, 0, 1, 0)
        
        result = camera.parse_frame_header(header)
        
        assert result == size
    
    def test_parse_frame_header_short(self):
        """Тест 3b: короткий заголовок -> ValueError."""
        header = b'\x00' * 15
        
        with pytest.raises(ValueError) as exc_info:
            camera.parse_frame_header(header)
        
        assert "16" in str(exc_info.value)
    
    def test_parse_frame_header_size_zero(self):
        """Тест 3c: размер 0 -> ValueError."""
        header = struct.pack("<IIII", 0, 0, 1, 0)
        
        with pytest.raises(ValueError) as exc_info:
            camera.parse_frame_header(header)
        
        assert "0" in str(exc_info.value) or "больше" in str(exc_info.value)
    
    def test_parse_frame_header_size_too_large(self):
        """Тест 3d: размер больше MAX_FRAME -> ValueError."""
        size = camera.MAX_FRAME + 1
        header = struct.pack("<IIII", size, 0, 1, 0)
        
        with pytest.raises(ValueError) as exc_info:
            camera.parse_frame_header(header)
        
        assert "MAX_FRAME" in str(exc_info.value) or "превышает" in str(exc_info.value)


class TestReadFrame:
    """Тесты функции read_frame."""
    
    def test_read_frame_complete(self):
        """Тест 4: кадр 5000 байт (FF D8 ... FF D9), приходящий кусками."""
        jpeg_data = create_valid_jpeg(5000)
        frame_packet = create_frame_packet(jpeg_data)
        
        sock = FakeSocket(frame_packet)
        
        result = camera.read_frame(sock)
        
        assert result == jpeg_data
        assert len(result) == 5000
        assert result[0:2] == b'\xFF\xD8'
        assert result[-2:] == b'\xFF\xD9'
    
    def test_read_frame_invalid_jpeg_start(self):
        """Тест 5a: данные не JPEG (неверное начало) -> ValueError."""
        # Создаём данные с неверным началом
        invalid_jpeg = b'\x00\x00' + b'\x00' * 100 + b'\xFF\xD9'
        frame_packet = create_frame_packet(invalid_jpeg)
        
        sock = FakeSocket(frame_packet)
        
        with pytest.raises(ValueError) as exc_info:
            camera.read_frame(sock)
        
        assert "JPEG" in str(exc_info.value)
    
    def test_read_frame_invalid_jpeg_end(self):
        """Тест 5b: данные не JPEG (неверный конец) -> ValueError."""
        # Создаём данные с неверным концом
        invalid_jpeg = b'\xFF\xD8' + b'\x00' * 100 + b'\x00\x00'
        frame_packet = create_frame_packet(invalid_jpeg)
        
        sock = FakeSocket(frame_packet)
        
        with pytest.raises(ValueError) as exc_info:
            camera.read_frame(sock)
        
        assert "JPEG" in str(exc_info.value)


class TestReadExact:
    """Тесты функции read_exact."""
    
    def test_read_exact_connection_closed(self):
        """Тест 6: соединение закрылось раньше -> ConnectionError."""
        # Сокет с пустыми данными (сразу закрывается)
        sock = FakeSocket(b'')
        
        with pytest.raises(ConnectionError) as exc_info:
            camera.read_exact(sock, 100)
        
        assert "закрыла" in str(exc_info.value)
    
    def test_read_exact_partial_data(self):
        """Дополнительный тест: частичные данные."""
        # Данные меньше запрошенных
        sock = FakeSocket(b'12345')
        
        with pytest.raises(ConnectionError):
            camera.read_exact(sock, 100)


class TestCapture:
    """Тесты функции capture."""
    
    def test_capture_success(self):
        """Тест 7: capture с connect-подделкой возвращает JPEG, auth_packet отправлен, сокет закрыт."""
        jpeg_data = create_valid_jpeg(5000)
        frame_packet = create_frame_packet(jpeg_data)
        
        fake_sock = FakeSocket(frame_packet)
        
        def fake_connect(host, port, timeout):
            return fake_sock
        
        result = camera.capture("192.168.1.100", "12345678", connect=fake_connect)
        
        # Проверка возвращённых данных
        assert result == jpeg_data
        
        # Проверка что auth_packet был отправлен
        expected_auth = camera.auth_packet("12345678")
        assert fake_sock.sent_data == expected_auth
        
        # Проверка что сокет закрыт
        assert fake_sock.closed
    
    def test_capture_connect_timeout(self):
        """Тест 8: connect бросает socket.timeout -> ConnectionError, текст не содержит код доступа."""
        access_code = "SECRET123"
        
        def fake_connect_timeout(host, port, timeout):
            raise socket.timeout()
        
        with pytest.raises(ConnectionError) as exc_info:
            camera.capture("192.168.1.100", access_code, connect=fake_connect_timeout)
        
        # Проверка что код доступа НЕ в тексте исключения
        error_text = str(exc_info.value)
        assert access_code not in error_text
        assert "не отвечает" in error_text
    
    def test_capture_read_frame_error_socket_closed(self):
        """Тест 9: read_frame упал с ValueError -> сокет всё равно закрыт."""
        # Создаём невалидный JPEG
        invalid_jpeg = b'\x00\x00' + b'\x00' * 100 + b'\xFF\xD9'
        frame_packet = create_frame_packet(invalid_jpeg)
        
        fake_sock = FakeSocket(frame_packet)
        
        def fake_connect(host, port, timeout):
            return fake_sock
        
        with pytest.raises(ValueError):
            camera.capture("192.168.1.100", "12345678", connect=fake_connect)
        
        # Проверка что сокет закрыт даже при ошибке
        assert fake_sock.closed
    
    def test_capture_os_error(self):
        """Дополнительный тест: OSError -> ConnectionError."""
        def fake_connect_oserror(host, port, timeout):
            raise OSError("network error")
        
        with pytest.raises(ConnectionError) as exc_info:
            camera.capture("192.168.1.100", "12345678", connect=fake_connect_oserror)
        
        assert "не отвечает" in str(exc_info.value)
    
    def test_capture_connection_error_passthrough(self):
        """ConnectionError заменяется понятным текстом с подсказкой, исходная — в __cause__."""
        def fake_connect_connerror(host, port, timeout):
            raise ConnectionError("custom connection error")
        
        with pytest.raises(ConnectionError) as exc_info:
            camera.capture("192.168.1.100", "12345678", connect=fake_connect_connerror)
        
        assert "проверьте код доступа" in str(exc_info.value)
        assert "custom connection error" in str(exc_info.value.__cause__)
