import pytest
import urllib.error
import urllib.request
import json
import io
import time
import threading

from bambu_monitor import notify

TOKEN = "1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij"


class FakeResponse:
    def __init__(self, data):
        self.data = data.encode() if isinstance(data, str) else data

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class FakeOpener:
    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if request.get_full_url().endswith("/sendMessage"):
            data = request.data.decode()
            payload = json.loads(data)
            if payload.get("text") == "error":
                return FakeResponse(json.dumps({"ok": False, "description": "chat not found"}))
            return FakeResponse(json.dumps({"ok": True}))
        elif request.get_full_url().endswith("/sendPhoto"):
            return FakeResponse(json.dumps({"ok": True}))
        else:
            return FakeResponse(json.dumps({"ok": True}))


def test_valid_token():
    assert notify.valid_token("1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij")
    assert not notify.valid_token("invalid_token")
    assert not notify.valid_token("12345:short_key")
    assert not notify.valid_token("")


def test_valid_chat_id():
    assert notify.valid_chat_id("123456789")
    assert notify.valid_chat_id("-123456789")
    assert notify.valid_chat_id("@channel_name")
    assert not notify.valid_chat_id("invalid")
    assert not notify.valid_chat_id("@ch")
    assert not notify.valid_chat_id("")
    assert not notify.valid_chat_id("@invalid-name")


def test_send_message():
    opener = FakeOpener()
    notify.send_message(TOKEN, "123456789", "Hello, world!", opener=opener)
    req = opener.requests[0]
    assert req.get_full_url().endswith("/sendMessage")
    # Проверяем заголовки через req.headers
    headers_dict = dict(req.header_items())
    assert req.get_header('Content-type') == "application/json"
    data = json.loads(req.data.decode())
    assert data["chat_id"] == "123456789"
    assert data["text"] == "Hello, world!"
    assert data["disable_web_page_preview"] is True


def test_send_message_truncates_text():
    opener = FakeOpener()
    long_text = "x" * 5000
    notify.send_message(TOKEN, "123456789", long_text, opener=opener)
    req = opener.requests[0]
    data = json.loads(req.data.decode())
    assert len(data["text"]) == 4000


def test_send_photo():
    opener = FakeOpener()
    jpeg_data = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xdb\x00C\x00..."
    notify.send_photo(TOKEN, "123456789", jpeg_data, "Caption", opener=opener)
    req = opener.requests[0]
    assert req.get_full_url().endswith("/sendPhoto")
    # Проверяем заголовки через req.headers
    headers_dict = dict(req.header_items())
    content_type = req.get_header('Content-type')
    assert content_type is not None
    assert "multipart/form-data" in content_type
    body = req.data
    assert b'name="chat_id"' in body
    assert b'123456789' in body
    assert b'name="caption"' in body
    assert b'Caption' in body
    assert b'name="photo"' in body
    assert b'filename="photo.jpg"' in body
    assert jpeg_data in body


def test_send_message_error_response():
    opener = FakeOpener()
    with pytest.raises(ConnectionError, match="chat not found"):
        notify.send_message(TOKEN, "123456789", "error", opener=opener)


def test_http_error_with_description():
    def fake_opener(request, timeout=None):
        raise urllib.error.HTTPError(
            url="https://api.telegram.org/bot***/sendMessage",
            code=401,
            msg="Unauthorized",
            hdrs={},
            fp=io.BytesIO(b'{"description": "Invalid token"}')
        )

    with pytest.raises(ConnectionError, match="Invalid token") as err:
        notify.send_message(TOKEN, "123456789", "test", opener=fake_opener)
    assert TOKEN not in str(err.value)


def test_url_error():
    def fake_opener(request, timeout=None):
        raise urllib.error.URLError("Network error")

    with pytest.raises(ConnectionError, match="Telegram недоступен") as err:
        notify.send_message(TOKEN, "123456789", "test", opener=fake_opener)
    assert TOKEN not in str(err.value)


def test_error_text_never_contains_token():
    def fake_opener(request, timeout=None):
        raise urllib.error.URLError(f"bad url {request.full_url}")

    with pytest.raises(ConnectionError) as err:
        notify.send_message(TOKEN, "1", "x", opener=fake_opener)
    assert TOKEN not in str(err.value) and "***" in str(err.value)


def test_ok_false_message_not_rewrapped():
    with pytest.raises(ConnectionError) as err:
        notify.send_message(TOKEN, "1", "error", opener=FakeOpener())
    assert str(err.value) == "Telegram: chat not found"


def test_build_multipart_with_custom_boundary():
    fields = {"field1": "value1"}
    body, content_type = notify.build_multipart(
        fields, "file", "test.jpg", b"content", boundary="myboundary"
    )
    assert "boundary=myboundary" in content_type
    assert b"--myboundary\r\n" in body
    assert b'name="field1"' in body
    assert b'value1' in body
    assert b'name="file"' in body
    assert b'filename="test.jpg"' in body
    assert b"content" in body


def test_outbox_sends_messages_in_order():
    sent_items = []
    def fake_send(text, photo):
        sent_items.append((text, photo))

    outbox = notify.Outbox(fake_send, max_queue=10, min_interval=0)
    outbox.start()
    outbox.put("msg1")
    outbox.put("msg2")
    outbox.put("msg3")
    assert outbox.drain()
    outbox.stop()
    assert sent_items == [("msg1", None), ("msg2", None), ("msg3", None)]


def test_outbox_continues_after_send_exception():
    call_count = 0
    def fake_send(text, photo):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise Exception("Send failed")
        # Второй вызов успешен

    outbox = notify.Outbox(fake_send, max_queue=10, min_interval=0)
    outbox.start()
    outbox.put("fail")
    outbox.put("success")
    outbox.drain()
    outbox.stop()
    assert call_count == 2


def test_outbox_put_returns_false_when_full():
    def fake_send(text, photo):
        time.sleep(0.1)

    outbox = notify.Outbox(fake_send, max_queue=1, min_interval=0)
    # Не запускаем start, поэтому очередь не обрабатывается
    assert outbox.put("first") is True
    assert outbox.put("second") is False


def test_outbox_stop_works_with_long_interval():
    def fake_send(text, photo):
        pass  # Быстрая отправка

    outbox = notify.Outbox(fake_send, max_queue=10, min_interval=30)
    outbox.start()
    outbox.put("test")
    # stop должен сработать немедленно, не дожидаясь min_interval
    start_time = time.monotonic()
    outbox.stop(timeout=1.0)
    elapsed = time.monotonic() - start_time
    assert elapsed < 2.0
    assert not outbox._thread.is_alive() if outbox._thread else True

