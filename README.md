# Portable VPN v5 — GitHub-ready

Три протокола: **VLESS + REALITY**, **Mieru TCP** и **NaiveProxy/Caddy**. Независимые пользователи, резервное копирование и тесты. В панели 3x-ui нет необходимости.

**Важный статус:** локальные unit-тесты не подтверждают работу Docker или доступность из России. GitHub Actions должен впервые собрать и проверить образы; затем обязательно нужен живой тест с клиента.

## Установить на Ubuntu 22.04 / 24.04

```bash
git clone https://github.com/YOUR_USERNAME/portable-vpn.git
cd portable-vpn
sudo bash install.sh --host YOUR_NEW_VPS_IPV4 --naive-domain vpn.yourdomain.tld --yes
sudo bash vpn.sh doctor
sudo bash vpn.sh user add mother
sudo bash vpn.sh user show mother
sudo bash vpn.sh usage
sudo bash vpn.sh backup
```

NaiveProxy нужен реальный домен с A-записью на VPS и открытый **TCP 80** для ACME; остальное: **443** (REALITY), **10443** (Mieru), **8443** (Naive). Если нет домена, убери `--naive-domain`: установятся два первых протокола; Naive можно включить позже командой `sudo bash vpn.sh naive enable vpn.example.com`.

- [NAIVE_RU.md](NAIVE_RU.md) — третий протокол, DNS/ACME, ограничения учёта трафика.
- [START_RU.md](START_RU.md) — установка.
- [GIT_AND_TESTS_RU.md](GIT_AND_TESTS_RU.md) — репозиторий и тестирование.
- [BACKUP_RU.md](BACKUP_RU.md) — восстановление.
- [OPERATIONS_RU.md](OPERATIONS_RU.md) — управление.

Секреты лежат **в gitignored state/**. Файл `.env` тоже исключён, туда попадут только порты и COMPOSE_PROFILES. На одном VPS допускается несколько пользователей; для разных владельцев разворачивай отдельные VPS и генерируй новые ключи.

**Трафик:** Xray/REALITY — локальная SQLite статистика; Mieru — скользящее окно; Naive пока без достоверного учёта по пользователям. Это не полноценный billing.
