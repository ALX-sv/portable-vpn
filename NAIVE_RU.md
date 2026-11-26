# NaiveProxy: требования и ограничения

На VPS поднимаются ТРИ независимых протокола: VLESS + REALITY (TCP 443), Mieru TCP (10443), NaiveProxy HTTPS через Caddy с klzgrad/forwardproxy@naive (TCP 8443). Порт TCP 80 используется для ACME HTTP-01.

## Что нужно для третьего протокола

1. Домен или поддомен `vpn.example.com`, его **DNS A record должен указывать на публичный IPv4 нового VPS** (без проксирования CDN).
2. Входящие TCP **80, 443, 8443, 10443** разрешены в firewall VPS-провайдера.
3. Домен должен быть доступен из интернета по TCP 80 для первоначального выпуска и продления TLS-сертификата. Сертификат выпускает Caddy по Let's Encrypt/ACME. Проверка по 443 (TLS-ALPN) отключена, поскольку этот порт занят Xray.
4. Для сборки Caddy + Mieru рекомендуем **4 GB RAM** на VPS либо проверенный swap на меньшем тарифе.
5. Клиент NaiveProxy должен поддерживать Naive. Обычный VLESS-клиент необязательно поддерживает его: официальный NaiveProxy использует отдельный локальный SOCKS5-клиент.

## Первый запуск всех трёх

```bash
sudo bash install.sh --host YOUR_NEW_VPS_IPV4 --naive-domain vpn.yourdomain.tld --yes
sudo bash vpn.sh doctor
sudo bash vpn.sh user add mother
sudo bash vpn.sh user show mother
```

Клиентские файлы расположены в `state/clients/NAME/`: `vless.txt`, `mieru-client.json`, `naive-client.json`, `naive-url.txt`. Доступ к ним только у администратора сервера; не отправляй содержимое третьим лицам.

Если домена пока нет, проект развернёт только Xray + Mieru, без фиктивного Naive-сервиса:

```bash
sudo bash install.sh --yes
# Позже настроить DNS A и открыть TCP 80 + TCP 8443
sudo bash vpn.sh naive enable vpn.yourdomain.tld
```

## Перенос на новый VPS

VLESS/Mieru подключаются к адресу `--host`, который можно менять с сохранением UUID и паролей. Для NaiveProxy **домен должен остаться тем же и указывать A-записью на новый VPS**. На новой площадке Caddy заново выпускает сертификат, поэтому одновременно на двух VPS лучше не пытаться многократно выпускать сертификат.

## Учёт трафика

- Xray: накопительная статистика пользователя с SQLite; неполная при аварийных остановках.
- Mieru: отчёт за 1 и 30 дней; историческая статистика не переносится.
- **NaiveProxy: отдельный пароль на пользователя есть, но точного per-user accounting в этой версии НЕТ.** Не используй NaiveProxy для строгого учёта трафика / выставления счетов.

## Безопасность

В .gitignore исключены `state/`, `backups/`, `.env`, сертификаты и другие секреты. При публикации используй только исходники, не загружай рабочие секреты. Внешняя админ-панель не публикуется, Caddy admin API отключён. Для лицензирования/поддержки третьих лиц тестируй всю цепочку отдельно в клиентской сети.

## Источники

- https://github.com/klzgrad/naiveproxy
- https://github.com/caddyserver/forwardproxy
- https://caddyserver.com/docs/caddyfile/directives/tls
