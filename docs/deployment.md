# Развёртывание MusicHub дома

Этот пример рассчитан на Linux с systemd и отдельной учётной записью `musichub`. Установите Python 3.11+, FFmpeg, Navidrome и Caddy. Используйте занятый только этими службами приватный хост. Пути ниже можно заменить своими. Свежую версию MusicHub распаковывайте в отдельный каталог `/opt/musichub/releases/<версия>`. Ссылка `/opt/musichub/current` указывает на выбранную версию. Данные хранятся в `/var/lib/musichub`.

## Доступ и секреты

1. Настройте Navidrome на `127.0.0.1:4533`. Добавьте оригинальную медиатеку с правами чтения и каталог `/var/lib/musichub/managed`. Выдайте службе Navidrome чтение управляемых файлов и проход к их каталогам, например через членство её системного пользователя в группе `musichub`. Создайте обычного пользователя Navidrome и отдельный отзываемый API-ключ.
2. В `/etc/musichub/hub.env` задайте `HUB_TOKEN`, `NAVIDROME_URL=http://127.0.0.1:4533`, `NAVIDROME_API_KEY`, `NAVIDROME_OWNER` и `MUSICHUB_ALLOW_HTTP=1`. Генерируйте токен Hub независимо от ключа Navidrome. Ограничьте файл конфигурации правами владельца (`0600`). При запуске через systemd системный менеджер читает файл перед запуском процесса. Укажите приватные имена и выданный для них сертификат, который доверен телефону и браузеру.
3. Откройте на брандмауэре только `443/TCP` для вашей подсети или VPN. Оставьте порты Hub `8080` и Navidrome `4533` на loopback. Проверьте доступ с разрешённого устройства и отказ с сети, которой доступ не дали. Не настраивайте перенаправление портов с внешней стороны роутера.

```caddyfile
{
    auto_https disable_redirects
}

https://hub.home.example.com {
    bind 192.168.1.10
    tls /etc/caddy/hub.fullchain.pem /etc/caddy/hub.key.pem
    reverse_proxy 127.0.0.1:8080
}

https://nav.home.example.com {
    bind 192.168.1.10
    tls /etc/caddy/nav.fullchain.pem /etc/caddy/nav.key.pem
    reverse_proxy 127.0.0.1:4533
}
```

Замените IP и имена на свои. DNS внутри домашней сети должен возвращать приватный адрес. Для сертификатов укажите полную цепочку и ключи, доступные службе Caddy. Выполните `caddy validate --config /etc/caddy/Caddyfile`. Оставьте access-лог прокси выключенным либо исключите из него query-строки Navidrome. Ключи приложения не следует помещать в URL, скрипты запуска или Git. [Caddy bind](https://caddyserver.com/docs/caddyfile/directives/bind), [Caddy TLS](https://caddyserver.com/docs/caddyfile/directives/tls).

## Автозапуск и обновление

```ini
# /etc/systemd/system/musichub.service
[Unit]
Description=MusicHub
After=network-online.target navidrome.service
Wants=network-online.target

[Service]
Type=simple
User=musichub
Group=musichub
EnvironmentFile=/etc/musichub/hub.env
Environment=PYTHONDONTWRITEBYTECODE=1
WorkingDirectory=/opt/musichub/current
StateDirectory=musichub
StateDirectoryMode=0750
ExecStart=/usr/bin/python3 -m hub --host 127.0.0.1 --port 8080 --data-dir /var/lib/musichub
Restart=on-failure
RestartSec=5s
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full

[Install]
WantedBy=multi-user.target
```

Включите автозапуск `sudo systemctl enable --now musichub.service`. Автозапуск Navidrome и Caddy включайте согласно способу их установки. Проверьте `curl --fail https://hub.home.example.com/v1/health`, затем подключение клиентов и воспроизведение разрешённого тестового файла. После согласованной перезагрузки повторите проверки и посмотрите `systemctl status musichub` и журнал. Android использует два HTTPS-адреса и отдельные ключи, мастер проверяет каждый сервер. [Инструкция Android](../android/README.md).

Перед обновлением создайте и проверьте [резервную копию](backup.md). Проверьте контрольную сумму новой версии, распакуйте её в новый каталог, остановите Hub, переключите `/opt/musichub/current` и запустите службу. Повторите запуск, синхронизацию, загрузку и воспроизведение синтетического файла. Для отката при несовместимой миграции используйте предыдущую версию с восстановленной копией БД в отдельном каталоге. Сохраните исходный каталог данных для разбора.

## Windows

Держите данные отдельно от распакованной версии. Создайте `C:\MusicHub\private\hub.env` с отдельными строками `KEY=VALUE` без кавычек, ограничьте ACL учётной записью службы. Пример `C:\MusicHub\Start-Hub.ps1`.

```powershell
$ErrorActionPreference = 'Stop'
$allowed = 'HUB_TOKEN','NAVIDROME_URL','NAVIDROME_API_KEY','NAVIDROME_OWNER','MUSICHUB_ALLOW_HTTP','MUSICHUB_MUSICBRAINZ_CONTACT'
foreach ($line in Get-Content -LiteralPath 'C:\MusicHub\private\hub.env' -Encoding utf8) {
    if ($line -match '^([A-Z_]+)=(.*)$' -and $Matches[1] -in $allowed) {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process')
    }
}
Set-Location -LiteralPath 'C:\MusicHub\current'
& 'C:\Path\To\Python311\python.exe' -B -m hub --host 127.0.0.1 --port 8080 --data-dir 'C:\MusicHub\data'
exit $LASTEXITCODE
```

Замените путь к Python. Зарегистрируйте задачу запуска при старте ПК, которая вызывает `powershell.exe -NoProfile -File C:\MusicHub\Start-Hub.ps1` от имени отдельной учётной записи. В свойствах задачи включите повторный запуск при ошибке. Запустите Navidrome и Caddy под выделенными учётными записями. Для Caddy смените пути TLS на Windows и ограничьте порт `443` в Windows Firewall домашней подсетью. Проверьте открытие по HTTPS и повторите проверку после согласованной перезагрузки. При обновлении остановите задачу, переключите `current` и запустите её со старым путём к данным согласно общему сценарию выше. [Руководство по триггерам Windows](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasktrigger).
