<div align="center">
  <img src="assets/app.png" width="82" alt="">
  <h1>Zapret Desk</h1>
  <p>Управление <strong>zapret</strong> для Discord и YouTube и <strong>TgWsProxy</strong> для Telegram в одном окне.</p>
  <a href="https://github.com/DaniilBan/ZapretDesk/releases/download/v1.6.2/ZapretDesk-Setup-1.6.2-x64.exe"><img src="assets/download.svg" width="370" alt="Скачать Zapret Desk 1.6.2 для Windows 10 и 11 x64 (.exe)"></a>
  <p><a href="https://github.com/DaniilBan/ZapretDesk/releases/download/v1.6.2/ZapretDesk-Setup-1.6.2-x64.exe"><strong>Скачать установщик 1.6.2 (.exe)</strong></a> &nbsp;·&nbsp; <a href="https://github.com/DaniilBan/ZapretDesk/releases/latest">Последний релиз</a> &nbsp;·&nbsp; <a href="https://github.com/DaniilBan/ZapretDesk/releases/download/v1.6.2/SHA256SUMS.txt">SHA-256</a></p>
</div>

**Для установки нужен только один EXE.** Python и архивы Source code не нужны. При первом запуске выбери, какие инструменты скачать. Для установки и работы с драйвером нужны права администратора. Установщик не подписан: Windows может показать «Неизвестный издатель».

## Первый запуск

1. Запусти установщик и открой **Zapret Desk** через меню «Пуск».
2. Выбери сверху **zapret** или **TgWsProxy**. Слева открой **Установка → Проверить обновление / установить** и подтверди загрузку.
3. Вернись в **Подключение** и выполни шаги для выбранного инструмента:

| Discord и YouTube · zapret | Telegram Desktop · TgWsProxy |
| :--- | :--- |
| [![Вкладка zapret](screenshots/zapret.png)](screenshots/zapret.png) | [![Вкладка TgWsProxy](screenshots/telegram.png)](screenshots/telegram.png) |
| Нажми **Включить обход**. Если Discord недоступен, нажми **Подобрать стратегию**. | Нажми **Включить TgWsProxy** → **Подключить Telegram** и подтверди подключение в Telegram Desktop. |
| [Стратегии, проверка и восстановление](GUIDE.md) | [Настройка прокси и подбор профиля](TELEGRAM.md) |

Оба инструмента можно использовать одновременно. Переключение вкладок не останавливает соединение.

## Что нового в 1.6.2

- **Поддержка zapret 2.0.0.** Исправлена ошибка «В архиве не найден единственный полный набор zapret». Старые наборы 1.x тоже работают.
- **Пауза из трея** на 5, 15 или 30 минут для каждого инструмента отдельно.
- **Восстановление связи** после сна и повторных сетевых сбоев. Приложение сначала проверяет соединение, затем при необходимости перезапускает выбранную стратегию или профиль.

[История изменений](CHANGELOG.md) · [Все версии](https://github.com/DaniilBan/ZapretDesk/releases)

## Частые вопросы

<details>
<summary><strong>Как обновиться с предыдущей версии?</strong></summary>

Открой **Помощь → Обновления → Проверить обновление Zapret Desk**. Можно также закрыть приложение через трей и установить новый EXE поверх старой версии. Настройки сохранятся. Сами инструменты обновляются отдельно в разделе **Установка** на соответствующей вкладке.

</details>

<details>
<summary><strong>Что делать, если подключение не работает?</strong></summary>

Открой **Помощь → Диагностика → Проверить приложение и сеть**. Для Discord проверяются API и Gateway. Голосовой канал и YouTube проверь отдельно. Если не работает Telegram, убедись, что локальный прокси включён и выбран в самом Telegram.

Если ошибка повторяется, [создай обращение](https://github.com/DaniilBan/ZapretDesk/issues/new). Укажи версию Windows, версию приложения и текст ошибки. Перед публикацией проверь отчёт и убери личные данные и ссылку на прокси.

</details>

<details>
<summary><strong>Как оставить приложение в фоне или полностью выключить?</strong></summary>

Крестик сворачивает окно в системный трей. Двойной щелчок по значку открывает окно. Для полного завершения выбери **Выход и остановка обхода** в меню значка. Автозапуск приложения и автоматическое включение инструментов настраиваются отдельно.

</details>

<details>
<summary><strong>Запуск из исходников и сборка для Windows</strong></summary>

Установи Python 3.12 x64 и запусти `Setup.bat`. Для следующих запусков используй `Start.bat`. Для сборки установщика нужны Inno Setup и `Build-Installer.bat`.

[Сборка установщика](BUILD-INSTALLER.md) · [Проверки](VALIDATION.md) · [Подготовка релиза](PUBLIC-RELEASE.md)

</details>

---

Zapret Desk — неофициальный клиент. [zapret-discord-youtube](https://github.com/Flowseal/zapret-discord-youtube) и [tg-ws-proxy](https://github.com/Flowseal/tg-ws-proxy) скачиваются из репозиториев Flowseal и распространяются по своим лицензиям.

[Конфиденциальность](PRIVACY.md) · [Лицензия](LICENSE) · [Компоненты](THIRD-PARTY-NOTICES.md) · [Сообщить об ошибке](https://github.com/DaniilBan/ZapretDesk/issues)
