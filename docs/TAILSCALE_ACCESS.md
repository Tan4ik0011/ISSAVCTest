# Доступ к ISAC с ноутбука через Tailscale

Домашний ПК: `DESKTOP-MKJIDRC`, Windows. Ноутбук: Ubuntu.

Адрес приложения с ноутбука:

**http://100.120.143.88:8002/**

На домашнем ПК приложение продолжает работать через Docker по адресу
`http://localhost:8002/`. Tailscale Serve постоянно перенаправляет TCP-порт
8002 частной сети на `127.0.0.1:8002`. API использует относительные адреса.

## Подключить Ubuntu

В терминале ноутбука выполнить официальную установку Tailscale:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Открыть ссылку, которую выдаст последняя команда, и войти в тот же аккаунт
Tailscale, что и на домашнем ПК. Затем открыть адрес приложения выше.
`localhost` на ноутбуке указывает на сам ноутбук.

Проверка с Ubuntu:

```bash
tailscale ping 100.120.143.88
curl --noproxy '*' http://100.120.143.88:8002/api/health
```

Домашний ПК должен быть включён, подключён к интернету и не находиться в сне.
Docker Desktop и контейнер приложения должны работать.

## Управление доступом на Windows

Проверить настройку:

```powershell
& 'C:\Program Files\Tailscale\tailscale.exe' status
& 'C:\Program Files\Tailscale\tailscale.exe' serve status
```

Включить перенаправление повторно, если оно было отключено:

```powershell
& 'C:\Program Files\Tailscale\tailscale.exe' serve --bg --tcp=8002 --yes tcp://127.0.0.1:8002
```

Отключить только доступ к этому приложению:

```powershell
& 'C:\Program Files\Tailscale\tailscale.exe' serve --tcp=8002 off
```

Проверено 13 октября 2026 года: главная страница и `/api/health` отвечают
HTTP 200 через Tailscale IP с домашнего ПК. Проверка с самого ноутбука
требует подключения Ubuntu к тому же аккаунту.

Документация: [установка на Linux](https://tailscale.com/docs/install/linux),
[Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve).
