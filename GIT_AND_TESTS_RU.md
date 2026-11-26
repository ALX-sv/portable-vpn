# Публикация в GitHub и проверка

1. Создай пустой приватный репозиторий `portable-vpn` без README/лицензии.
2. Распакуй ZIP на своём ПК, открой папку с `compose.yaml` и `install.sh`.
3. Отправь исходники в репозиторий:

```bash
git init
git add .
git status
git commit -m "Portable VPN v5: three protocols, users and traffic"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/portable-vpn.git
git push -u origin main
```

**Перед push:** проверь `git status` — `state/`, `.env`, `backups/` и *.age не должны находиться в списке.

В `Actions` у workflow две части:
- Основная: Python tests, Xray config, сборка Mieru, контейнеры и Stats API.
- Naive: отдельная сборка Caddy с `forwardproxy@naive`, проверка `Caddyfile`. Автоматическое получение сертификата в CI намеренно НЕ тестируется — для этого требуется реальный домен и IP.

После зелёного CI выбери версию кода (tag/commit), на VPS используй Git clone, запусти preflight/install/doctor.

**Сетевая проверка с Windows (без стороннего VPN):**

```powershell
Test-NetConnection YOUR_NEW_VPS_IPV4 -Port 443
Test-NetConnection YOUR_NEW_VPS_IPV4 -Port 10443
Test-NetConnection vpn.yourdomain.tld -Port 8443
.\scripts\check-vpn.ps1 -Server YOUR_NEW_VPS_IPV4 -NaiveDomain vpn.yourdomain.tld
```

TCP-подключение само по себе не проверяет реальный прокси-handshake и выход в интернет: подключись VLESS, Mieru и Naive по очереди, проверь HTTPS, DNS, время ответа и скорость. Для Naive потребуется совместимый клиент.
