"""Вход в облако Bambu Lab, чтобы загрузить историю печати.

Запускать самому в терминале: .venv\\Scripts\\python.exe cloud_login.py
Пароль вводится скрыто и никуда не сохраняется; в data/config.json пишется только токен
(действует около 3 месяцев). Неофициальный API (OpenBambuAPI) — может измениться.
"""

import getpass
import sys
from dataclasses import replace

from bambu_monitor import config
from bambu_monitor.cloud import API, _request


def main() -> int:
    region = "china" if "--cn" in sys.argv else "global"
    base = API[region]
    account = input("E-mail аккаунта Bambu Lab: ").strip()
    password = getpass.getpass("Пароль (не отображается): ")
    try:
        result = _request(f"{base}/v1/user-service/user/login",
                          body={"account": account, "password": password})
        if result.get("loginType") == "verifyCode":
            _request(f"{base}/v1/user-service/user/sendemail/code",
                     body={"email": account, "type": "codeLogin"})
            code = input("Код из письма Bambu Lab: ").strip()
            result = _request(f"{base}/v1/user-service/user/login",
                              body={"account": account, "code": code})
        elif result.get("loginType") == "tfa":
            print("Включена двухфакторная защита — этот способ входа её пока не поддерживает.")
            return 1
    except (ConnectionError, PermissionError) as exc:
        print(f"Не получилось: {exc}")
        return 1
    token = result.get("accessToken")
    if not token:
        print("Облако не вернуло токен. Проверьте e-mail и пароль.")
        return 1
    cfg = config.load()
    config.save(replace(cfg, cloud_token=token, cloud_region=region))
    print("Готово: токен сохранён. В приложении: «Статистика» → «Загрузить историю из облака».")
    return 0


if __name__ == "__main__":
    sys.exit(main())
