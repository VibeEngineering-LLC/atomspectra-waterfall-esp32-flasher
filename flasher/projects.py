from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class FlashSegment:
    offset: int
    path: Path
    # secret=True: файл — временная копия/образ с паролем Wi-Fi; flash() удаляет
    # его (с затиранием) в finally, при любом исходе записи.
    secret: bool = False
    expected_size: int | None = None
    expected_sha256: str | None = None


@dataclass(frozen=True)
class Project:
    key: str
    title: str
    chip: str
    flash_mode: str
    flash_freq: str
    flash_size: str
    before: str
    after: str
    stub: bool
    segments: tuple[FlashSegment, ...]
    next_steps: str = ""
    required_flash: int = 0
    storage_start: int = 0

    # Новые поля
    github_repo: str = ""
    factory_asset_name: str = "firmware.factory.bin"
    segments_from_factory: bool = False

    # Опциональный шаг: грациозный ребут платы по сети (HTTP) ПЕРЕД
    # аппаратным сбросом esptool — плата успевает дописать/закрыть открытый
    # сегмент водопада. Есть только у прошивки atomspectra-waterfall-esp32
    # (эндпоинты /api/csrf-token + /api/reboot-esp), у ESPHome-шлюзов нет.
    pre_flash_http_reboot: bool = False

    # #RADEX-186: смещение раздела NVS, куда флешер может заранее записать
    # учётные данные Wi-Fi, чтобы плата поднялась в домашней сети сразу и
    # captive-портал был не нужен. None — проект так не умеет (у ESPHome-
    # прошивок своя схема хранения, этот формат туда не подходит).
    wifi_nvs_offset: int | None = None
    # Размер раздела nvs и дополнительные u8-ключи namespace wifi (T-33/AtomFast
    # IDF: unver=1 - сеть «не проверена», при опечатке в пароле плата вернётся в
    # портал настройки). У Radex пусто.
    wifi_nvs_size: int = 0x6000
    wifi_nvs_extra_u8: tuple[tuple[str, int], ...] = ()
    # Ассет со списком SHA-256 релиза (формат sha256sum). Непусто - SHA берётся
    # оттуда, релиз без записи об образе в список не попадает.
    sums_asset_name: str = ""

    # #RADEX-186 шаг Б: ассет ТОЛЬКО приложения и его смещение. Полный образ
    # непрерывен от 0x0, и в его диапазон попадает раздел nvs — заливка на уже
    # настроенную плату стирает сохранённую сеть, привязку прибора и параметры
    # критерия (проверено на живой плате 05.09, audit/work-incidents.md W-065).
    # Пустое имя означает, что проект так не умеет: у ESPHome-прошивок нет
    # отдельного ассета приложения, там только factory.
    app_asset_name: str = ""
    app_offset: int = 0x20000
    app_capacity: int = 0
    otadata_capacity: int = 0
    # Подтипы последовательных слотов приложения, начиная с app_offset.
    ota_slot_subtypes: tuple[int, ...] = ()

    # Wi-Fi для ESPHome-прошивок: имя ассета релиза с ключом
    # {"esphome_wifi_pref_key": N}, смещение и размер раздела nvs. Пустое имя
    # или offset None - проект так не умеет. Отдельно от wifi_nvs_offset
    # (формат Radex: namespace wifi), смешивать нельзя.
    esphome_wifi_key_asset: str = ""
    esphome_nvs_offset: int | None = None
    esphome_nvs_size: int = 0x70000
    # Ключ NVS глобала с MAC BLE-прибора (зависит только от id глобала в
    # прошивке, не от релиза). None - проект запись MAC не умеет.
    esphome_mac_pref_key: int | None = None

    update_extra_assets: tuple[tuple[int, str], ...] = ()  # дополнительные файлы режима «Обновление»: пары (смещение, имя файла релиза), пишутся после приложения
    factory_warning: str = ""
    erase_warning: str = ""  # непустое — «Полный сброс» требует подтверждения с этим текстом

    def resolve(self, bin_path: Path) -> tuple[FlashSegment, ...]:
        if self.segments_from_factory:
            return (FlashSegment(0x0, bin_path),)
        else:
            return self.segments

    def resolve_app(self, bin_path: Path, extra_paths: tuple[Path, ...] = ()) -> tuple[FlashSegment, ...]:
        """Сегменты обновления: приложение, затем update_extra_assets; разделы данных не тронуты."""
        if len(extra_paths) != len(self.update_extra_assets):
            raise ValueError("число файлов обновления не совпадает с update_extra_assets")
        return (
            FlashSegment(self.app_offset, bin_path),
            *(FlashSegment(offset, path) for (offset, _), path in zip(self.update_extra_assets, extra_paths)),
        )

    @property
    def supports_update(self) -> bool:
        return bool(self.app_asset_name)

    @property
    def supports_esphome_wifi(self) -> bool:
        return bool(self.esphome_wifi_key_asset) and self.esphome_nvs_offset is not None

    @property
    def supports_esphome_mac(self) -> bool:
        return self.esphome_mac_pref_key is not None and self.esphome_nvs_offset is not None


RADEX_ERASE_WARNING = (
    "Полный сброс сотрёт всю flash-память: историю измерений, журнал и снимки, "
    "а также сохранённую сеть и настройки. Восстановить их будет нельзя.\n\nПродолжить?")


# Реестр проектов
W38 = "atomfast-f1-w38"
PROJECT_REGISTRY = {
    # Radex MR107ion (радон), ESP-IDF, плата ESP32-S3-DevKitC-1 N16R8. Две сборки
    # прошивки в одном релизе: USB (основная, без Bluetooth) и прежняя универсальная
    # (Bluetooth и USB). Вариант определяется ТОЛЬКО именами файлов релиза:
    # внутреннее имя проекта в образах прошивальщик не читает.
    # Обновление пишет приложение в ota_0 (0x20000) и ota_data_initial.bin в
    # otadata (0xf000): без этого плата, обновлявшаяся по сети, осталась бы на ota_1.
    "radex-usb": Project(
        key="radex-usb",
        ota_slot_subtypes=(0x10, 0x11),
        storage_start=0x620000,
        required_flash=16 << 20,
        title="Radex Gateway, USB-кабель (основной)",
        chip="esp32s3",
        flash_mode="dio",
        flash_freq="80m",
        flash_size="detect",
        before="default_reset",
        after="hard_reset",
        stub=True,
        segments=(),
        github_repo="VibeEngineering-LLC/radex-esp32",
        factory_asset_name="firmware-usb.factory.bin",
        segments_from_factory=True,
        wifi_nvs_offset=0x9000,
        sums_asset_name="sha256sums.txt",
        app_asset_name="radex-gw-idf-usb.bin",
        app_capacity=0x300000, otadata_capacity=0x2000,
        app_offset=0x20000,
        update_extra_assets=((0xf000, "ota_data_initial.bin"),),
        erase_warning=RADEX_ERASE_WARNING,
        next_steps=(
            "Если вы заполнили поля Wi-Fi перед прошивкой, плата уже знает вашу сеть: "
            "включите её и через несколько секунд откройте Web UI - http://radex-gw.local/ "
            "(логин и пароль по умолчанию: radex / radex)."
            "\n"
            "Если сеть НЕ задавалась, плата поднимет свою точку доступа RadexGW-Setup "
            "(без пароля): подключитесь к ней с телефона, откроется страница настройки "
            "(если нет - зайдите на http://192.168.4.1), выберите домашнюю сеть и введите пароль."
            "\n"
            "Подключите Radex MR107ion USB-кабелем в порт USB платы (не UART). "
            "Для питания прибора по USB на плате должна быть замкнута перемычка USB-OTG "
            "(на оригинальной плате Espressif её нет) - подробности в README прошивки. "
            "Bluetooth в этом варианте нет."
            "\n"
            "Выгрузка на Народмон выключена и включается только вручную."
        ),
    ),
    "radex-gateway": Project(
        key="radex-gateway",
        ota_slot_subtypes=(0x10, 0x11),
        storage_start=0x620000,
        required_flash=16 << 20,
        title="Radex Gateway, Bluetooth и USB (ESP32-S3 N16R8)",
        chip="esp32s3",
        flash_mode="dio",
        flash_freq="80m",
        flash_size="detect",
        before="default_reset",
        after="hard_reset",
        stub=True,
        segments=(),
        github_repo="VibeEngineering-LLC/radex-esp32",
        factory_asset_name="firmware.factory.bin",
        segments_from_factory=True,
        wifi_nvs_offset=0x9000,
        sums_asset_name="sha256sums.txt",
        app_asset_name="radex-gw-idf.bin",
        app_capacity=0x300000, otadata_capacity=0x2000,
        app_offset=0x20000,
        update_extra_assets=((0xf000, "ota_data_initial.bin"),),
        erase_warning=RADEX_ERASE_WARNING,
        next_steps=(
            "Если вы заполнили поля Wi-Fi перед прошивкой, плата уже знает вашу сеть: "
            "включите её и через несколько секунд откройте Web UI - http://radex-gw.local/ "
            "(логин и пароль по умолчанию: radex / radex)."
            "\n"
            "Если сеть НЕ задавалась, плата поднимет свою точку доступа RadexGW-Setup "
            "(без пароля): подключитесь к ней с телефона, откроется страница настройки "
            "(если нет - зайдите на http://192.168.4.1), выберите домашнюю сеть и введите пароль."
            "\n"
            "Затем включите Radex MR107ion рядом с платой. Прибор находится в эфире сам - "
            "следите за полем 'Найденный прибор Radex' в Web UI. "
            "Если приборов несколько, впишите нужный адрес в поле 'MAC Radex (AA:BB:CC:DD:EE:FF)' "
            "и нажмите 'Применить MAC и перезагрузить'."
            "\n"
            "Если прибор подключён USB-кабелем (в порт USB платы, не UART): "
            "плата сама переключится на USB, в Web UI поле 'transport' покажет usb, "
            "журнал прибора грузится целиком. "
            "Для питания прибора по USB на плате должна быть замкнута перемычка USB-OTG "
            "(на оригинальной плате Espressif её нет) - подробности в README прошивки."
            "\n"
            "Выгрузка на Народмон выключена и включается только вручную."
        ),
    ),
    "atomspectra-waterfall-esp32": Project(
        key="atomspectra-waterfall-esp32",
        title="AtomSpectra (водопад) — Espressif ESP32-S3-DevKitC-1 N16R8",
        chip="esp32s3",
        flash_mode="dio",
        flash_freq="80m",
        flash_size="detect",
        before="default_reset",
        after="hard_reset",
        stub=True,
        segments=(),  # Будет заменён в resolve
        github_repo="VibeEngineering-LLC/atomspectra-waterfall-esp32",
        factory_asset_name="firmware.factory.bin",
        segments_from_factory=True,
        pre_flash_http_reboot=True,
        wifi_nvs_offset=0x9000,
        wifi_nvs_size=0x6000,
        wifi_nvs_extra_u8=(("unver", 1),),
    ),
    "atomspectra-waveshare-s3-eth": Project(
        key="atomspectra-waveshare-s3-eth",
        required_flash=16 << 20,
        title="AtomSpectra · Waveshare ESP32-S3-ETH",
        chip="esp32s3", flash_mode="dio", flash_freq="80m", flash_size="16MB",
        before="default_reset", after="hard_reset", stub=False, segments=(),
        github_repo="VibeEngineering-LLC/atomspectra-waterfall-esp32",
        factory_asset_name="waveshare-s3-eth.factory.bin",
        sums_asset_name="SHA256SUMS.txt",
        segments_from_factory=True,
        pre_flash_http_reboot=True,
        factory_warning=(
            "Только Waveshare ESP32-S3-ETH с RJ45 и 16 МБ Flash. "
            "Отключите спектрометр и кабель PoE. Подключите ПК к USB-C под RJ45.\n\n"
            "Полный образ сбросит настройки, включая Wi-Fi. Для обновления "
            "с сохранением настроек используйте OTA в веб-интерфейсе платы.\n\n"
            "Установить полный образ?"
        ),
        erase_warning=(
            "Waveshare ESP32-S3-ETH, 16 МиБ. Отключите спектрометр и кабель PoE. "
            "Подключите ПК к USB-C под RJ45. Полный сброс удалит настройки и все записи "
            "во внутренней Flash. Продолжить?"
        ),
        next_steps=(
            "Отключите ПК. Подключите LAN, спектрометр и питание. "
            "Сначала подключитесь к сети AtomSpectra-Setup и откройте "
            "http://192.168.4.1/. Настройте домашний Wi-Fi. После перезагрузки найдите адрес LAN в DHCP роутера. "
            "Проверьте сеть и microSD на вкладке «Система»."
        ),
    ),
    "atomfast-gateway": Project(
        key="atomfast-gateway",
        title="AtomFast BLE Gateway (ESP32)",
        chip="esp32",
        flash_mode="dio",
        flash_freq="40m",
        flash_size="detect",
        before="default_reset",
        after="hard_reset",
        stub=True,
        segments=(),  # Будет заменён в resolve
        github_repo="VibeEngineering-LLC/atomfast-esp32",
        factory_asset_name="firmware.factory.bin",
        segments_from_factory=True,
    ),
    # AtomFast на ESP32-S3-DevKitC-1 N16R8 (ESPHome). Тот же репо, что и классическая
    # ESP32, поэтому образ лежит под своим именем ассета: список релизов каждого
    # проекта фильтруется по имени, и релиз S3 не попадает в список классической.
    "atomfast-gateway-s3": Project(
        key="atomfast-gateway-s3",
        required_flash=16 << 20,
        title="AtomFast BLE Gateway (ESP32-S3 N16R8)",
        chip="esp32s3",
        flash_mode="dio",
        flash_freq="80m",
        flash_size="detect",
        before="default_reset",
        after="hard_reset",
        stub=True,
        segments=(),  # Будет заменён в resolve
        github_repo="VibeEngineering-LLC/atomfast-esp32",
        factory_asset_name="atomfast-gw-s3.factory.bin",
        segments_from_factory=True,
        # Wi-Fi в NVS для ESPHome: ключ у каждого релиза свой, лежит отдельным
        # ассетом. Смещение/размер - из таблицы разделов сборки (раздел nvs в
        # образе по 0x8080: 0x390000 / 0x70000). НЕ 0x9000 - там otadata.
        esphome_wifi_key_asset="atomfast-gw-s3.wifi-key.json",
        esphome_nvs_offset=0x390000,
        esphome_nvs_size=0x70000,
        esphome_mac_pref_key=2763962759,
        next_steps="Если вы заполнили поля Wi-Fi перед прошивкой, плата уже знает вашу сеть: включите её и через несколько секунд откройте Web UI - http://atomfast-gw-s3.local/.\nЕсли сеть НЕ задавалась (или полей Wi-Fi не было), настройка Wi-Fi: после включения плата поднимет свою точку доступа AtomFast-S3 Fallback (пароль 12345678). Подключитесь к ней с телефона, откроется страница настройки (если нет - зайдите на http://192.168.4.1), выберите домашнюю сеть 2.4 ГГц и введите пароль.\nПосле подключения к домашней сети точка доступа гаснет. Web UI: http://atomfast-gw-s3.local/ (или IP платы из списка клиентов роутера).\nУчётные данные по умолчанию - смените после настройки: Web UI admin / admin, OTA-пароль esphome_ota; ключ шифрования API в образе нулевой, для домашней сети это допустимо.\nПрибор: если MAC AtomFast был задан во флешере, плата подключится к прибору сама (включите прибор рядом с платой). Если нет - введите MAC в Web UI платы (поле \"MAC прибора AtomFast\"), плата перезагрузится и подключится.",
    ),
    # AtomFast на ESP32-S3 (ESP-IDF, не ESPHome): factory.bin собирается merge_bin
    # и кладётся в релиз вместе с SHA256SUMS.txt. Wi-Fi - namespace wifi (ssid,
    # pass, unver), раздел nvs 0x9000/0x6000 (partitions.csv прошивки).
    "atomfast-gateway-idf": Project(
        key="atomfast-gateway-idf",
        required_flash=16 << 20,
        title="AtomFast Gateway, ESP-IDF (ESP32-S3 N16R8)",
        chip="esp32s3",
        flash_mode="dio",
        flash_freq="80m",
        flash_size="detect",
        before="default_reset",
        after="hard_reset",
        stub=True,
        segments=(),  # Будет заменён в resolve
        github_repo="VibeEngineering-LLC/atomfast-esp32",
        factory_asset_name="atomfast_gw.factory.bin",
        segments_from_factory=True,
        wifi_nvs_offset=0x9000,
        wifi_nvs_size=0x6000,
        wifi_nvs_extra_u8=(("unver", 1),),
        sums_asset_name="SHA256SUMS.txt",
        # Режим «Обновление: сохранить настройки»: только приложение (ota_0 @0x20000,
        # раздел 0x200000), nvs с сетью и параметрами не затирается (T-1 п.2, W-065).
        app_asset_name="atomfast_gw.bin",
        app_capacity=0x200000,
        app_offset=0x20000,
        next_steps="Если вы заполнили поля Wi-Fi перед прошивкой, плата уже знает вашу сеть: включите её и откройте Web UI платы (адрес покажет роутер в списке клиентов). Web UI открывается без пароля - держите плату только в доверенной домашней сети.\nЕсли сеть НЕ задавалась, плата поднимет точку доступа atomfast-gw-setup: подключитесь к ней с телефоном, откроется страница настройки, выберите домашнюю сеть 2.4 ГГц и введите пароль.\nЕсли пароль введён с опечаткой, плата сама вернётся в режим настройки через пару минут.",
    ),
    # Записи Radex ("radex-usb", "radex-gateway") - в начале реестра.
    "radon-gateway": Project(
        key="radon-gateway",
        title="RadonEye BLE Gateway (ESP32)",
        chip="esp32",
        flash_mode="dio",
        flash_freq="40m",
        flash_size="detect",
        before="default_reset",
        after="hard_reset",
        stub=True,
        segments=(),  # Будет заменён в resolve
        github_repo="VibeEngineering-LLC/radoneye-esp32",
        factory_asset_name="firmware.factory.bin",
        segments_from_factory=True,
    ),
    "bdkg05-gateway": Project(
        key="bdkg05-gateway", title="ATOMTEX БДКГ-05 USB Gateway (ESP32-S3)",
        chip="esp32s3", flash_mode="dio", flash_freq="80m", flash_size="detect",
        before="default_reset", after="hard_reset", stub=True, segments=(),
        github_repo="VibeEngineering-LLC/atomtex-esp32",
        factory_asset_name="firmware.factory.bin", segments_from_factory=True,
    ),
    W38: Project(
        key=W38, title="AtomFast Gateway (Espressif ESP32-S3-DevKitC-1-N32R16V v1.1)",
        chip="esp32s3", flash_mode="keep", flash_freq="keep", flash_size="32MB",
        required_flash=32 << 20, before="default_reset", after="hard_reset", stub=True,
        segments=(), segments_from_factory=True, factory_asset_name="atomfast-f1-w38.factory.bin",
        github_repo="VibeEngineering-LLC/atomfast-esp32", sums_asset_name="SHA256SUMS.txt",
        wifi_nvs_offset=0x9000, wifi_nvs_size=0x6000,
        app_offset=0x40000, app_capacity=0x500000, ota_slot_subtypes=(16, 17),
        otadata_capacity=0x2000,
        erase_warning=(
            "Первая установка AtomFast F1 W38. Сверьте маркировку платы "
            "Espressif ESP32-S3-DevKitC-1-N32R16V v1.1. Будут удалены прошивка, "
            "все настройки и история измерений. Восстановить их из комплекта нельзя.\n\n"
            "Стереть всю память и установить W38?"
        ),
    ),
}


def all_projects() -> list[Project]:
    return list(PROJECT_REGISTRY.values())
