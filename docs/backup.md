# Резервное копирование и восстановление MusicHub

Команда `python -m hub.backup` создаёт согласованный снимок SQLite через API онлайн-бэкапа. Сервер продолжает принимать запросы. Снимок включает настройки MusicHub, оценки, историю, импортированные коллекции, плейлисты и активную модель. В каталоге снимка управляемое аудио лежит отдельно в `managed/`. Аудиофайлы из собственной коллекции можно явно включить через `--original-dir`, они попадут в `original/`. На время копирования исходной медиатеки отложите изменение её содержимого.

## Создать и проверить снимок

Укажите каталог на отдельном диске, подключённой флешке или смонтированном сетевом ресурсе. Linux может использовать точку монтирования, Windows — доступный учётной записи сетевой UNC-путь. Доступ к снимкам должен быть ограничен домашним администратором, в них есть личная история и метаданные коллекции.

```powershell
python -m hub.backup create --data-dir C:\MusicHub\data --destination E:\MusicHubBackup --keep 7
python -m hub.backup verify E:\MusicHubBackup\musichub-YYYYMMDDTHHMMSSZ-ID
```

При раздельных каталогах передайте `--managed-dir` с тем же значением, с которым запущен Hub. Для копирования собственной музыки добавьте `--original-dir` с её путём. Для Linux замените `python` на `python3` и укажите Linux-пути. `--keep` сохраняет заданное число завершённых поколений в указанном каталоге. Снимок публикуется после копирования файлов и проверки SQLite. `verify` перепроверяет SHA‑256 файлов и целостность SQLite. Манифест предназначен для обнаружения повреждений.

`--secrets-file` позволяет дополнительно сохранить операторский файл окружения. Установите `cryptography` в среду Python и задайте `MUSICHUB_BACKUP_KEY` отдельно от резервного носителя. Ключ Fernet можно сгенерировать командой `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Оператору нужно хранить этот ключ отдельно, например в менеджере паролей или в защищённом файле окружения учётной записи бэкапа. В снимок попадёт только зашифрованная версия файла. При автоматическом запуске передайте ключ через окружение службы, чтобы он не оказался в аргументах команды. Снимок SQLite и аудио лучше хранить на носителе с шифрованием тома, если носитель переносной.

## Расписание

Чтобы делать периодические снимки в отдельном процессе, добавьте к `create` параметр `--interval-hours 24`. Процесс делает первый снимок сразу, затем ждёт заданный интервал между попытками. Для автозапуска после перезагрузки используйте один из планировщиков ниже.

На Linux запланируйте ежедневный запуск через systemd. Пример предполагает, что `musichub` имеет доступ к каталогу данных и отдельной точке монтирования. Для шифрования окружения добавьте `EnvironmentFile=/etc/musichub/backup-key.env` в секцию `Service` и `--secrets-file /etc/musichub/hub.env` в команду. Файл ключа следует читать только оператору службы. [Руководство systemd.timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html).

```ini
# /etc/systemd/system/musichub-backup.service
[Unit]
Description=Backup MusicHub
RequiresMountsFor=/mnt/musichub-backup
ConditionPathIsMountPoint=/mnt/musichub-backup

[Service]
Type=oneshot
User=musichub
WorkingDirectory=/opt/musichub/current
ExecStart=/usr/bin/python3 -m hub.backup create --data-dir /var/lib/musichub --destination /mnt/musichub-backup --keep 7
```

```ini
# /etc/systemd/system/musichub-backup.timer
[Unit]
Description=Daily MusicHub backup

[Timer]
OnCalendar=*-*-* 03:15:00
Persistent=true

[Install]
WantedBy=timers.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now musichub-backup.timer
sudo systemctl start musichub-backup.service
journalctl -u musichub-backup.service -n 20
```

На Windows создайте ежедневную задачу в Планировщике заданий под учётной записью, которая читает данные Hub и пишет в каталог резервных копий. Укажите полный путь к `python.exe`, аргументы `-m hub.backup create ...` и путь к исходникам в поле «Рабочая папка». Для флешки проверьте постоянную букву диска. Если предыдущий запуск ещё выполняется, настройте правило «Не запускать новый экземпляр». Запустите задачу вручную один раз и проверьте созданный снимок. [Руководство по триггерам Windows](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasktrigger).

## Восстановить на чистой установке

```sh
python3 -m hub.backup verify /mnt/musichub-backup/musichub-YYYYMMDDTHHMMSSZ-ID
python3 -m hub.backup restore /mnt/musichub-backup/musichub-YYYYMMDDTHHMMSSZ-ID --data-dir /srv/musichub-restored
```

Восстановление требует нового или пустого каталога и проверяет файлы перед публикацией. Управляемые пути в БД переназначаются в восстановленный `managed/`. Если в снимке были секреты, перед запуском восстановления задайте исходный `MUSICHUB_BACKUP_KEY`. Восстановленный `server.env` содержит исходные значения. Проверьте путь к данным, адреса и токены перед загрузкой конфигурации. В Windows ограничьте ACL восстановленного каталога. Незавершённые загрузки нужно повторить, а незавершённые фоновые задания отмечаются для проверки.

При отдельной потере Navidrome восстановите его серверный каталог данных и конфигурацию из его резервной копии. Если Navidrome устанавливается заново, создайте персональный ключ, подключите `original/` и `managed/` к нему и проведите синхронизацию. Если новые Navidrome ID отличаются, проверьте связи с локальными треками перед переходом на новый сервер.
