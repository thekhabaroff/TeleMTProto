#!/usr/bin/env python3
"""Start or stop Telemt without stopping the web panel."""
from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path("/opt/mtproto")
WEB_DIR = BASE_DIR / "web"
sys.path.insert(0, str(WEB_DIR))

try:
    import control
    sys.modules["mtproto_control"] = control
    import server
    from telemt import set_proxy_pause, pause_state
except Exception as exc:
    print(f"Не удалось загрузить контроллер панели: {exc}", file=sys.stderr)
    raise SystemExit(1)


ACTIONS = {"start", "stop", "restart"}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ACTIONS:
        print("Использование: proxy-control.py {start|stop|restart}", file=sys.stderr)
        return 2
    action = sys.argv[1]
    try:
        server.init_db()
        if action in ("stop", "start"):
            if action == "start" and not server.proxy_container_state()[0]:
                ok, error = server.start_proxy(recreate=True, apply_rules=False)
                if not ok:
                    print(error, file=sys.stderr)
                    return 1
            result = set_proxy_pause(action == "stop", pause_state()["revision"])
            if not result["ok"]:
                print(result["error"], file=sys.stderr)
                return 1
            print("Пауза для новых подключений. Открытые сеансы могут продолжаться." if result["paused"]
                  else "Пауза снята. Индивидуальные состояния ключей сохранены.")
            return 0

        ok, error = server.start_proxy(recreate=True)
        if not ok:
            print(f"Не удалось запустить прокси: {error or 'ошибка запуска Telemt'}", file=sys.stderr)
            return 1
        print("Прокси запущен. Панель продолжает работать отдельно.")
        return 0
    except Exception as exc:
        print(f"Ошибка управления прокси: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
