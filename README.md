# AtomSpectra Flasher для Windows

**[Скачать 0.8.1 для Windows x64](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32-flasher/releases/download/v0.8.1/atomspectra-waterfall-esp32-flasher-0.8.1.exe)** · [Описание выпуска](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32-flasher/releases/tag/v0.8.1) · [SHA-256](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32-flasher/releases/download/v0.8.1/SHA256SUMS.txt) · [Изменения](CHANGELOG.md)

Программа устанавливает прошивки на платы ESP32 через USB. Вы выбираете проект, версию и COM-порт. Прошивальщик находит подходящий образ в GitHub Releases и записывает его на плату. Для готового EXE устанавливать Python не требуется.

## Быстрый старт

Понадобятся Windows 10 или 11 x64, доступ к GitHub и USB-кабель с передачей данных. Перед установкой сохраните важные записи и настройки.

1. Подключите плату к ПК и запустите скачанный EXE.
2. В поле **Проект** выберите точную модель и вариант подключения прибора. При запуске выбран Radex USB. Для «Водопада» на плате с RJ45 выберите **AtomSpectra · Waveshare ESP32-S3-ETH**.
3. Дождитесь списка **Версия**. Выберите нужный выпуск прошивки. Номер версии прошивальщика и версия прошивки платы различаются.
4. В поле **COM-порт** выберите порт подключённой платы. Кнопка **Обновить** перечитывает список портов.
5. Проверьте режим записи и нажмите **Установить**. Оставьте плату подключённой до сообщения о завершении.

> **Полный сброс перед прошивкой** стирает всю внутреннюю Flash, включая историю и настройки. Даже без полного сброса заводской образ может перезаписать настройки сети. Доступность режима **Обновление: сохранить настройки** зависит от проекта.

## «Водопад» на Waveshare ESP32-S3-ETH

[Пошаговая инструкция с фото](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32/blob/boards/waveshare-s3-eth-sd6/docs/WAVESHARE-S3-ETH.md) · [Прошивка sd6](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32/releases/tag/waveshare-s3-eth-v1.2.45-sd6) · [Документация Waveshare](https://www.waveshare.com/wiki/ESP32-S3-ETH)

| Задача | Как действовать |
|---|---|
| Первая установка | Отключите спектрометр и кабель PoE. Подключите ПК к **USB-C под RJ45**. Выберите **AtomSpectra · Waveshare ESP32-S3-ETH** → **sd6** → COM-порт → **Установить**. |
| Порт не появился | Удерживайте BOOT, нажмите и отпустите RESET, затем отпустите BOOT. Нажмите **Обновить** рядом с COM-портом. |
| Первый запуск | Отсоедините ПК. Подключите спектрометр, сеть и питание. Подключитесь к **AtomSpectra-Setup**, откройте [портал](http://192.168.4.1/) и настройте домашний Wi-Fi. После перезагрузки найдите адрес LAN в списке DHCP роутера. |
| Переход с sd5 с сохранением настроек | Откройте на плате **Система → Прошивка** и загрузите [образ OTA](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32/releases/tag/waveshare-s3-eth-v1.2.45-sd6) с именем `waveshare-s3-eth.ota.bin`. |

Профиль Waveshare загружает только `waveshare-s3-eth.factory.bin` и сверяет SHA-256 по `SHA256SUMS.txt`. При установке этого образа настройки Wi-Fi сбрасываются. Общий профиль «AtomSpectra (водопад ESP32-S3)» предназначен для другой платы.

Оба профиля «Водопада» предлагают **Перезагрузить плату по сети перед прошивкой**. Если плата уже работает и доступна по сети, укажите её IP, чтобы она успела закрыть текущий сегмент. При первой установке IP не требуется.

## Поддерживаемые проекты

| Название в программе | Выпуски прошивки |
|---|---|
| Radex Gateway, USB-кабель (основной) | [radex-esp32](https://github.com/VibeEngineering-LLC/radex-esp32/releases) |
| Radex Gateway, Bluetooth и USB (ESP32-S3 N16R8) | [radex-esp32](https://github.com/VibeEngineering-LLC/radex-esp32/releases) |
| AtomSpectra (водопад ESP32-S3) | [atomspectra-waterfall-esp32](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32/releases) |
| AtomSpectra · Waveshare ESP32-S3-ETH | [atomspectra-waterfall-esp32](https://github.com/VibeEngineering-LLC/atomspectra-waterfall-esp32/releases) |
| AtomFast BLE Gateway (ESP32) | [atomfast-esp32](https://github.com/VibeEngineering-LLC/atomfast-esp32/releases) |
| AtomFast BLE Gateway (ESP32-S3 N16R8) | [atomfast-esp32](https://github.com/VibeEngineering-LLC/atomfast-esp32/releases) |
| AtomFast Gateway, ESP-IDF (ESP32-S3 N16R8) | [atomfast-esp32](https://github.com/VibeEngineering-LLC/atomfast-esp32/releases) |
| RadonEye BLE Gateway (ESP32) | [radoneye-esp32](https://github.com/VibeEngineering-LLC/radoneye-esp32/releases) |
| ATOMTEX БДКГ-05 USB Gateway (ESP32-S3) | [atomtex-esp32](https://github.com/VibeEngineering-LLC/atomtex-esp32/releases) |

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

## Если установка не начинается

- **Нет COM-порта.** Проверьте кабель, разъём и драйвер USB вашей платы. Отключите и подключите плату, чтобы определить её порт. Закройте другие программы, которые могут его занимать.
- **Нет нужной версии.** Проверьте выбранный проект. Программа запрашивает до 30 последних релизов репозитория и оставляет выпуски с подходящим именем файла. Для профилей с обязательными контрольными суммами нужен также список с суммой образа.
- **Нет соединения.** Проверьте доступ к GitHub и повторите попытку позже. При превышении лимита запросов GitHub список может быть недоступен. Даже при наличии кэша для выбора версии нужен интернет.

Кэш загрузок хранится в `%LOCALAPPDATA%\atomspectra-flasher\cache`. Прошивальщик записывает только плату ESP32.

## Сборка из исходников

Для сборки 0.8.1 использовался Python 3.12.3 x64. Выполните команды в PowerShell из корня репозитория.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build-0.8.1.txt
python -m flasher
# Закройте окно программы перед сборкой EXE.
python -m PyInstaller --noconfirm --clean atomspectra-waterfall-esp32-flasher.spec
```

Готовый файл появится в `dist`. Версия берётся из [flasher/__init__.py](flasher/__init__.py).

> **Unofficial project.** Not affiliated with, endorsed, sponsored or approved by the manufacturers of the devices, boards and software mentioned here.
> Product and company names belong to their owners; used here only to identify compatibility.
>
> **Неофициальный проект.** Не связан с изготовителями упомянутых здесь приборов, плат и программ и не одобрен, не спонсирован ими.
> Названия принадлежат их владельцам и используются только для указания совместимости.

## Отказ от ответственности

Программа предоставляется «как есть», без каких-либо гарантий. Автор не несёт
ответственности за любой прямой или косвенный ущерб: неработоспособность платы или
подключённого оборудования, потерю данных, ошибочную прошивку не того устройства.
Используя программу, вы действуете на свой страх и риск.

## Лицензия

Исходный код проекта — [MIT](LICENSE). Сборка EXE — [GPL-3.0-or-later](LICENSES/GPL-3.0.txt). [Сторонние компоненты](THIRD_PARTY_NOTICES.md).
