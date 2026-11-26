# Начало работы (v5)

В этой версии нет 3x-ui и браузерной панели. Устанавливаются Xray, Mieru и локальный администратор через SSH.

1. Создай новый VPS с Ubuntu 24.04, подключись по SSH. Убедись, что с VPS доступны GitHub/Docker и REALITY-сайт по TLS 1.3. Старый польский VPS для этой инструкции не нужен.
2. Клонируй **свой** проверенный Git-репозиторий (URL появится только после публикации):

   ```bash
   git clone https://github.com/USERNAME/portable-vpn.git
   cd portable-vpn
   sudo bash install.sh
   ```

3. Убедись, что firewall VPS пропускает TCP 443 и TCP 10443. Скрипт **не изменяет** firewall/SSH, чтобы не отрезать доступ к серверу.
4. Добавь отдельных пользователей:

   ```bash
   sudo bash vpn.sh user add mother
   sudo bash vpn.sh user add father
   sudo bash vpn.sh user add friend1
   sudo bash vpn.sh user list
   sudo bash vpn.sh user show mother
   ```

5. На устройствах передай **только личную** VLESS-ссылку (или файл клиента Mieru). Для проверки работы со своей сети используй `scripts/check-vpn.ps1` и затем настоящий VPN-клиент. TCP open — ещё не доказательство рабочего VPN.
6. Проверь счётчики:

   ```bash
   sudo bash vpn.sh doctor
   sudo bash vpn.sh collect
   sudo bash vpn.sh usage
   sudo bash vpn.sh usage-month 2026-11
   systemctl status portable-vpn-usage.timer --no-pager
   ```

7. Создай зашифрованный бэкап, скачай его себе и держи отдельно от VPS:

   ```bash
   sudo bash vpn.sh backup
   ```

Для смены VPS восстанови бэкап **на новом сервере**: `sudo bash install.sh --restore ./backup.tgz.age --host NEW_IP --yes`.

При обновлении v3 установщик сохраняет учётные данные `owner`. За прошлые периоды (до включения Xray Stats API) счётчики получить нельзя. Переход на v5 следует делать после сохранения полного бэкапа v3.

См. также [NAIVE_RU.md](NAIVE_RU.md): третий протокол (домен + TLS через Caddy), Naive не включён без `--naive-domain`.
