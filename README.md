# ESP32 Flasher

> **Unofficial project.** Not affiliated with, endorsed, sponsored or approved by the manufacturers of the devices, boards and software mentioned here.
> Product and company names belong to their owners; used here only to identify compatibility.
>
> **Неофициальный проект.** Не связан с изготовителями упомянутых здесь приборов, плат и программ и не одобрен, не спонсирован ими.
> Названия принадлежат их владельцам и используются только для указания совместимости.

Простой прошивальщик для ESP32-устройств на базе Python/PySide6.
Автоматически загружает актуальную прошивку с GitHub Releases.

[Скачать прошивальщик 0.8.1 для Windows x64](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32-flasher/releases/download/v0.8.1/atomspectra-waterfall-esp32-flasher-0.8.1.exe) · [Контрольная сумма и описание](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32-flasher/releases/tag/v0.8.1)

## AtomSpectra · Waveshare ESP32-S3-ETH

[Фото, документация и инструкция](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32/blob/boards/waveshare-s3-eth-sd6/docs/WAVESHARE-S3-ETH.md) · [Релиз sd6](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32/releases/tag/waveshare-s3-eth-v1.2.45-sd6)

Для первой установки отключите спектрометр и кабель PoE, затем подключите кабель данных к USB-C под RJ45.
При необходимости удерживайте BOOT, нажмите и отпустите RESET, затем отпустите BOOT.
Выберите **AtomSpectra · Waveshare ESP32-S3-ETH** и порт платы. Профиль загружает только
`waveshare-s3-eth.factory.bin` с проверкой по `SHA256SUMS.txt`. Запись с нулевого
адреса сбросит настройки Wi-Fi. Полный сброс дополнительно стирает записи во Flash.
Для обновления sd5 через веб-интерфейс платы выберите `waveshare-s3-eth.ota.bin`.

## Требования

- Windows 10/11 x64
- Интернет-соединение (прошивка тянется с GitHub при каждом запуске)
- USB-драйвер платы (CH340 / CP2102 / FTDI)

## Использование

1. Запустить `atomspectra-waterfall-esp32-flasher-X.Y.Z.exe` (скачать с
   [Releases](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32-flasher/releases/latest))
2. Выбрать проект из выпадающего списка
3. Выбрать версию прошивки (по умолчанию — последний релиз; можно откатиться на более раннюю)
4. Выбрать COM-порт платы
5. Для AtomSpectra (водопад) — опционально указать IP платы и оставить включённым
   «Перезагрузить плату по сети перед прошивкой»: плата успеет корректно закрыть открытый
   сегмент водопада до аппаратного сброса esptool. У остальных проектов этого шага нет.
6. Нажать «Установить»

Flasher автоматически загрузит выбранную версию прошивки с GitHub и прошьёт плату.

## ⚠ Перед использованием

Flasher **стирает и перезаписывает флэш-память** выбранной платы ESP32. Убедитесь, что:

- выбран правильный COM-порт **именно вашей платы** (посторонние USB-UART-устройства —
  звуковые карты, адаптеры — прошивать нельзя, это выведет их из строя);
- прошивка не прерывается (не отключайте плату во время записи) — прерывание может
  потребовать восстановления платы в режиме загрузчика.

Flasher прошивает только плату ESP32; на подключённый к плате измерительный прибор
он не воздействует.

## Отказ от ответственности

Программа предоставляется «как есть», без каких-либо гарантий. Автор не несёт
ответственности за любой прямой или косвенный ущерб: неработоспособность платы или
подключённого оборудования, потерю данных, ошибочную прошивку не того устройства.
Используя программу, вы действуете на свой страх и риск.

## Поддерживаемые устройства

| Проект | Репо прошивки |
|--------|--------------|
| Radex Gateway, USB-кабель (основной) | VibeEngineering-LLC/radex-esp32 |
| Radex Gateway, Bluetooth и USB (ESP32-S3 N16R8) | VibeEngineering-LLC/radex-esp32 |
| AtomSpectra · Waveshare ESP32-S3-ETH | VibeEngineering-LLC/atomspectra-waterfall-esp32 |
| AtomSpectra (водопад ESP32-S3) | VibeEngineering-LLC/atomspectra-waterfall-esp32 |
| AtomFast BLE Gateway (ESP32) | VibeEngineering-LLC/atomfast-esp32 |
| AtomFast BLE Gateway (ESP32-S3 N16R8) | VibeEngineering-LLC/atomfast-esp32 |
| RadonEye BLE Gateway (ESP32) | VibeEngineering-LLC/radoneye-esp32 |
| ATOMTEX БДКГ-05 USB Gateway (ESP32-S3) | VibeEngineering-LLC/atomtex-esp32 |

### Radex Gateway (ESP32-S3 N16R8)

Для прибора Radex MR107ion в списке две записи. Обе требуют платы **N16R8** (16 МБ флеша, 8 МБ PSRAM).

| Запись в списке | Прибор подключается | Полный образ | Обновление |
|---|---|---|---|
| Radex Gateway, USB-кабель (основной) | только USB-кабелем | `firmware-usb.factory.bin` | `radex-gw-idf-usb.bin` |
| Radex Gateway, Bluetooth и USB | по Bluetooth или USB-кабелем (USB, если прибор воткнут) | `firmware.factory.bin` | `radex-gw-idf.bin` |

Вариант прошивки определяется только выбранной записью, то есть именами файлов релиза. Список версий каждой
записи содержит релизы, где есть её полный образ; релизы без вариантов (v1.14.5) видны только в записи
«Bluetooth и USB». Файлы проверяются по контрольным суммам из `sha256sums.txt` того же релиза: релиз без суммы
на полный образ в список не попадает, файл без суммы не записывается.

- **Обычная прошивка** пишет полный образ со смещения 0x0. Сохранённая сеть и настройки платы теряются,
  история измерений, журнал и снимки не затрагиваются.
- **«Обновление: сохранить настройки»** пишет приложение (смещение 0x20000) и `ota_data_initial.bin`
  (смещение 0xf000, выбор загружаемого раздела), чтобы плата после обновления по сети загрузилась именно с
  записанного приложения. Сеть, настройки и история не изменяются. Если в релизе нет одного из этих файлов,
  обновление не выполняется.
- **«Полный сброс»** стирает всю flash-память: историю измерений, журнал, снимки и настройки. Для Radex
  программа перед этим спрашивает подтверждение.

Образы идут без пароля Wi-Fi и без MAC прибора. Если сеть не задана перед прошивкой, плата поднимает свою
точку доступа, и сеть выбирается с телефона. Для питания прибора по USB на плате нужна замкнутая перемычка
USB-OTG (подробности — в README прошивки). Порядок шагов программа печатает после успешной прошивки.

### AtomFast Gateway, ESP-IDF (ESP32-S3 N16R8)

Проект «AtomFast Gateway, ESP-IDF» относится к прошивке на ESP-IDF (не ESPHome). Из репозитория
`VibeEngineering-LLC/atomfast-esp32` берутся релизы, содержащие asset `atomfast_gw.factory.bin`;
список показывается в окне, по умолчанию выбран первый (новейший) релиз. Загруженные файлы проверяются по
контрольным суммам из `SHA256SUMS.txt` того же релиза; при несовпадении запись не выполняется.
Образ `atomfast_gw.factory.bin` записывается со смещения 0x0 (загрузчик, таблица разделов, данные OTA и приложение).
Если перед прошивкой заполнены поля Wi-Fi, имя и пароль сети записываются в раздел NVS (смещение 0x9000,
размер 0x6000), и плата подключается к сети сама; без них плата поднимает точку доступа для настройки.
Режим «Обновление: сохранить настройки» записывает только приложение (`atomfast_gw.bin`, смещение 0x20000);
сохранённые сеть и параметры не изменяются. Переключатель «Полный сброс» по умолчанию выключен.
Ограничение: графическое окно с реальной платой вручную не проверялось; та же последовательность
(список релизов, загрузка, проверка суммы, запись NVS, esptool) выполнена из скрипта без окна на плате
с релизом v0.1.0-e16g.

## Обновление прошивки

Flasher при каждом запуске запрашивает `latest release` с GitHub API и кэширует файлы
в `%LOCALAPPDATA%\atomspectra-flasher\cache\<repo>\<tag>\`.
Для принудительного обновления нажать «Обновить прошивку» в UI.

При отсутствии интернета или превышении rate limit GitHub API — flasher показывает
fatal-сообщение. Offline-режим не поддерживается.

## Сборка из исходников

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/make_icon.py       # если ассетов ещё нет
python -m flasher                 # запуск без сборки .exe
```

Сборка `.exe`:

```powershell
python -m PyInstaller --noconfirm --clean atomspectra-waterfall-esp32-flasher.spec
# → dist/atomspectra-waterfall-esp32-flasher-X.Y.Z.exe (версия — из flasher/__init__.py)
```

## Лицензия

Исходный код проекта — [MIT](LICENSE). Сборка EXE — [GPL-3.0-or-later](LICENSES/GPL-3.0.txt). [Сторонние компоненты](THIRD_PARTY_NOTICES.md).
