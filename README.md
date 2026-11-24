# pzdev — hot-reload для Lua-модов Project Zomboid (B42)

Сохранил `.lua` — файл уехал в `%USERPROFILE%\Zomboid\mods\<id>` и **пере-исполнился в работающей игре**.
Без перезапуска, без выхода в главное меню, без кликов.

Работает через мод-мост `PZDevBridge`: он раз в 250 мс смотрит командный файл в своей папке и,
если номер команды изменился, читает указанные файлы и выполняет их через `loadstring`.

## Установка (один раз)

```bash
python pzdev.py install
```

Копирует мост в `Zomboid\mods\PZDevBridge`, создаёт каналы `media/pzdev.cmd` и добавляет
`PZDevBridge` в `Zomboid\mods\default.txt`. Дальше — включить **PZ Dev Bridge** в списке
модов сейва (Mods → PZ Dev Bridge) и держать его выключенным в обычной игре.

## Работа

```bash
python pzdev.py watch                       # следить за репозиторием KCD и перезагружать на сохранении
python pzdev.py watch --src D:\other\mod    # другой мод
python pzdev.py once common/media/lua/shared/KCD/Convert.lua
python pzdev.py doctor                      # что мост думает о текущей сборке игры
```

`watch` копирует только изменённые файлы (не robocopy /MIR) и отправляет их пачкой,
с debounce 0.35 с — сохранение одним Cmd+S не даёт полудюжины перезагрузок.

## Что реально перезагружается

| Меняется | Результат |
|---|---|
| `.lua` (shared/client/server) | пере-исполняется сразу |
| новый `.lua`-файл | подхватывается (в отличие от `reloadLuaFile`) |
| `.txt` скрипты предметов и рецептов | **нет** — парсятся один раз при загрузке |
| `mod.info`, текстуры, модели, переводы | **нет** |

`doctor` печатает отчёт моста из `console.txt`: какие глобалы есть в текущей сборке,
читается ли мод-файл, отвечает ли канал.

## Что проверено (B42.22.2, dedicated server)

- `media/lua/server/...` и `media/lua/shared/...` перезагружаются на живом сервере: `[PZDev] ok ...`, время от команды до выполнения ~2 мс.
- Новый файл, которого не было при старте, грузится (в отличие от `reloadLuaFile`).
- Синтаксическая ошибка возвращается в терминал строкой Kahlua: `:1: <name> or '...' expected near <eof>`, exit code 2.
- Ошибка выполнения возвращается как `RUNTIME: <текст>`.
- В сборке есть `getModFileReader`, `getFileReader`, `loadstring`, `loadstream`, `reloadLuaFile`.

Не проверено: клиентский tier в живой игре (нужен заход в сейв с включённым мостом) —
на сервере `media/lua/client/` не исполняется вообще.

## Ограничения

- Канал читается через VFS мода (`media/pzdev.cmd`), поэтому на клиенте после reload лучше
  не менять файл дважды в пределах одного тика — debounce в CLI это закрывает.
- Если мод грузит файлы через `require`, кеш `package.loaded` остаётся: пере-исполнение самого
  файла работает, но `require "KCD/X"` вернёт старую версию, пока кеш не сброшен.

## Правила для кода мода

Файл пере-исполняется целиком, поэтому всё, что он регистрирует, надо снимать перед повторной
регистрацией, иначе каждый reload добавляет дубль:

```lua
if KCD._onFill then Events.OnFillInventoryObjectContextMenu.Remove(KCD._onFill) end
KCD._onFill = KCD._onFill or function(...) ... end
Events.OnFillInventoryObjectContextMenu.Add(KCD._onFill)
```

`require` кеширует: файл, загруженный через `require "KCD/Config"`, изменится только если
мост сбросит кеш (`package.loaded["KCD/Config"] = nil`) или если грузить файл напрямую.
