# Сторонние проекты и лицензии

Zapret Desk — самостоятельная неофициальная оболочка. Лицензия собственного
кода находится в LICENSE. Она не заменяет лицензии перечисленных компонентов.

## Инструменты, загружаемые пользователем

- Flowseal/zapret-discord-youtube — MIT, Copyright 2024–2026 Flowseal и
  2016–2026 bol-van: https://github.com/Flowseal/zapret-discord-youtube/blob/main/LICENSE.txt
- zapret, bol-van — MIT: https://github.com/bol-van/zapret
- TgWsProxy — MIT, Copyright 2026 Flowseal:
  https://github.com/Flowseal/tg-ws-proxy/blob/main/LICENSE
- WinDivert — LGPLv3 или GPLv2 по выбору получателя:
  https://github.com/basil00/WinDivert

Оригинальные инструменты не включены в исходный архив Zapret Desk. Их релизы
скачиваются из репозиториев Flowseal или импортируются пользователем. Оболочка
не удаляет лицензии из наборов zapret. Если издатель решит вложить инструменты
в установщик, он должен добавить их лицензии, notices и соответствующие исходники
или предложение исходников в форме, требуемой выбранными лицензиями.

## GUI и Python-зависимости

Python: PSF License и включённые уведомления, https://docs.python.org/3/license.html .
Сборщик копирует LICENSE.txt установленного Python в licenses/Python-LICENSE.txt,
если он доступен. Проверьте его наличие и соответствие включённому интерпретатору.

Qt for Python / PySide6 и Shiboken: https://doc.qt.io/qtforpython-6/licenses.html
Условия открытой и коммерческой поставки:
https://doc.qt.io/qtforpython-6/commercial/index.html
Исходники соответствующего выпуска:
https://code.qt.io/cgit/pyside/pyside-setup.git/
https://code.qt.io/cgit/qt/

Приложение собирается в onedir; Qt DLL не статически слинкованы с собственным
кодом. Получателю не запрещены замена LGPL-компонентов и отладка их модификаций
в пределах прав, предоставленных LGPL. Перед публичным релизом издатель должен
обеспечить доступ к соответствующим исходникам поставленных LGPL-компонентов
и проверить лицензии фактически включённых Qt-модулей и сторонних библиотек.

В каталоге licenses находятся тексты лицензий, собранные из установленных
дистрибутивов Python скриптом scripts/collect_licenses.py, а также manifest.json
с версиями и источниками. Скрипт запускается перед каждой EXE-сборкой, чтобы
уведомления соответствовали установленным зависимостям. Исходники самого
Zapret Desk следует публиковать рядом с релизом. Не удаляйте этот каталог.

Основные зависимости: requests, urllib3, certifi, idna, charset-normalizer,
websocket-client, psutil, cryptography, cffi, pycparser, pywin32, PySide6, shiboken6.
Полный точный список релизной среды — requirements-lock.txt и licenses/manifest.json.
PyInstaller используется только для сборки; его условия и исключение для
созданных программ: https://pyinstaller.org/en/stable/license.html
