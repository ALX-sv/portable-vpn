# Резервная копия и восстановление

```bash
sudo bash vpn.sh backup
```

Создаётся `backups/credentials-...tgz.age` с шифрованием паролем age. Внутри — `settings.json` (ключи REALITY, UUID, пароли Mieru всех пользователей) и, если имеется, `usage.sqlite3` (накопленная история VLESS). Храни резервную копию вне VPS и пароль отдельно.

На новом VPS скопируй **код без state/** из Git, перенеси зашифрованный архив, выполни:

```bash
sudo bash install.sh --restore ./credentials-....tgz.age --host NEW_IP --yes
sudo bash vpn.sh doctor
sudo bash vpn.sh user list
sudo bash vpn.sh usage
```

После изменения IP сохранились ключи и учёт трафика Xray. История Mieru `metrics.pb` остаётся в Docker volume прежнего VPS и не переносится (на новом VPS статистика Mieru начинается заново).

**Осторожно:** при расшифровке паролем будет создан временный plaintext-архив, удаляемый после установки. Не добавляй файлы `state/`, `.age`, `.env` в git. Для проверки восстановления сначала используй тестовый сервер, но не затрагивай рабочий VPS.

См. также [NAIVE_RU.md](NAIVE_RU.md): третий протокол (домен + TLS через Caddy), Naive не включён без `--naive-domain`.
