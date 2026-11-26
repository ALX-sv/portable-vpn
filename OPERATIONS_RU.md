# Команды администратора

```bash
sudo bash vpn.sh status
sudo bash vpn.sh logs
sudo bash vpn.sh doctor
sudo bash vpn.sh user list
sudo bash vpn.sh user add ivan
sudo bash vpn.sh user show ivan
sudo bash vpn.sh user disable ivan
sudo bash vpn.sh user enable ivan
sudo bash vpn.sh usage
sudo bash vpn.sh usage-day 2026-11-07
sudo bash vpn.sh usage-month 2026-11
sudo bash vpn.sh collect
sudo bash vpn.sh backup
sudo bash vpn.sh migrate NEW_IP
```

Скрипт не предоставляет веб-панель. Права доступа — root через SSH. Не передавай клиентам пароль/SSH-ключ от сервера.

### Как устроен учёт

`Xray -> локальный Stats API -> host systemd timer -> SQLite (state/usage.sqlite3) -> vpn.sh usage`.

Счётчики Xray хранятся только в оперативной памяти процесса, поэтому таймер сохраняет их на диск приблизительно раз в минуту. Скрипт вычисляет разницу между снимками, определяя новый процесс по идентификатору запуска контейнера. После аварийного падения часть трафика до очередного снимка не учитывается. Время в ежедневных/месячных отчётах — UTC.

`Mieru -> mita get users` показывает скользящие 1/30-дневные окна и не смешивается с накопительной статистикой Xray. Статистика Mieru не включена в переносимый backup.

### Важные ограничения

- После `user add/disable/enable` контейнеры пересоздаются — **существующие соединения прервутся на короткое время**.
- Закрытый или заблокированный IP ни Docker, ни новая учётная запись не исправляют: требуется новый VPS/адрес и повторная проверка из сети клиента.
- Не публикуй порт API Xray, папку `state/`, резервные копии или содержимое `user show` в Git.
- Нет автоматического ограничения квот по VLESS; это только статистика. При превышении тарифного лимита VPS ограничит сам провайдер согласно его условиям.

См. также [NAIVE_RU.md](NAIVE_RU.md): третий протокол (домен + TLS через Caddy), Naive не включён без `--naive-domain`.
