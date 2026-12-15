# Исходники графики и звука футбола

В `Assets/` лежат готовые модели, текстуры и звуки. Здесь — скрипты, которыми они сделаны, чтобы их можно было пересобрать и поправить. Blender 5.x, Python 3 (`numpy`, `Pillow`, `scipy`), для звуков нужен `ffmpeg` в PATH.

| Папка | Что делает | Запуск |
|---|---|---|
| `Football/build_football.py` | Мяч, тренировочный конус, мини-ворота (рама и сетка); экспорт FBX. Манекен-вратарь — плоский щит в Unity (`FootballKeeper`), его картинку делает `make_keeper.py` | `NT_OUT=<папка> NT_TEX=<папка текстур> NT_PH=<папка Poly Haven> blender -b --python build_football.py` |
| `Football/make_textures.py` | Текстуры конуса, мяча и сетки ворот; перекрашенная трава и полосы покоса | `uv run --with pillow --with numpy --with scipy python -I make_textures.py <папка вывода> [<папка Poly Haven>]` |
| `Football/patch_stadium_sky.py` | Закрашивает чужую надпись «STADIUM MANAGEMENT SA» на трибуне в панораме `orlando_stadium_2k.hdr`; остальные пиксели не меняются. Запускать после замены панорамы скачанной с Poly Haven | `uv run --with numpy python -I patch_stadium_sky.py <файл.hdr> [<выходной.hdr>]` |
| `Football/make_keeper.py` | Манекен-вратарь: вымышленный футболист на щите, вырезанном по силуэту из `FootballKeeperShape.cs` (тот же силуэт, обо что бьётся мяч) | `uv run --with pillow --with numpy python -I make_keeper.py <файл.png>` (`keeper.png`) |
| `Audio/prepare_sounds.py` | Звуки: нога, касание конуса, итоги попыток, метроном, щит манекена, сетка, земля, свисток | `python -I prepare_sounds.py <папка Kenney> <папка вывода>` |

Результат (FBX, PNG, WAV) копируется в `Assets/Art/Football/` и `Assets/Audio/`. Сцену из них собирает пункт меню `Neurotlon → Build Football Scene`.

## Происхождение и лицензии

| Что | Откуда | Лицензия |
|---|---|---|
| Трава (основа текстуры `leafy_grass`) | Poly Haven | CC0 |
| Небо и трибуны стадиона (`orlando_stadium_2k.hdr`) | Poly Haven; надпись на трибуне закрашена `patch_stadium_sky.py` | CC0 |
| Звуки ударов (нога, конус, итоги, щит манекена, сетка, земля) | Kenney «Impact Sounds», https://kenney.nl/assets/impact-sounds; исходники переработаны скриптом (высота, срез верха, слои) | CC0 |
| Свисток судьи (`Audio/source/referee_whistle.wav`) | SpliceSound, файл `218318_splicesound_referee-whistle-blow-gymnasium.wav` на Wikimedia Commons | CC0 |
| Логотип на щитках | логотип проекта из `web/src/station/assets/logo.png`, копия в `Assets/Art/Football/logo.png` | свой |
| Модели (мяч, конус, ворота) | моделируются `build_football.py` по настоящим размерам | своё |
| Текстуры конуса, мяча, сетки | рисуются `make_textures.py` | своё |

Чужих моделей и изображений, кроме перечисленных CC0-материалов, нет. Исходники Kenney в репозиторий не входят: скачайте набор «Impact Sounds» и укажите папку при запуске `prepare_sounds.py`.

Интернет для сборки нужен только один раз, чтобы скачать эти наборы; во время игры сеть не используется.
