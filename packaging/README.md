# Сборки и установщики

Здесь лежат файлы для запуска и упаковки YM Downloader. Готовые артефакты
складываются в `dist/` (Linux) и `dist-windows/` (Windows).

## Что уже собрано

В каталоге `dist/`:

| Файл | Что это |
| --- | --- |
| `YM-Downloader-1.1.0-linux-x86_64.AppImage` | Один исполняемый файл для Linux, не требует установки |
| `YM-Downloader-1.1.0-linux-x86_64-portable` | Один ELF-бинарник, запускается напрямую |
| `YM-Downloader-1.1.0-linux-x86_64.tar.gz` | Портативная папка приложения в архиве |
| `ymdownloader/` | Распакованная портативная папка (запуск `ymdownloader/ymdownloader`) |
| `YM-Downloader-1.1.0-amd64.deb` | Debian/Ubuntu-пакет |
| `YM-Downloader-1.1.0-x86_64.rpm` | Fedora/RHEL/openSUSE-пакет |
| `ymdownloader-bin-1.1.0-1-x86_64.pkg.tar.zst` | Arch Linux-пакет |
| `YM-Downloader-1.1.0-windows-x64.exe` | Windows: самораспаковывающийся portable-запуск (внутри настоящий `YM-Downloader.exe`) |
| `YM-Downloader-1.1.0-windows-x64-portable.zip` | Windows: портативная папка с `YM-Downloader.exe` и встроенным Python |

Linux-артефакты собраны на x86_64. Для ARM нужно пересобрать на ARM-машине
(или в ARM CI) — Qt/PyInstaller не кросс-компилируются.

## Windows

### Готовый portable-запуск

Распакуйте zip или запустите `.exe`:

```text
YM-Downloader-1.1.0-windows-x64.exe
```

Это SFX-архив: он распаковывается во временную папку и запускает
`YM-Downloader.exe`. Внутри уже есть Python 3.12, PySide6 и все зависимости.
Устанавливать Python не нужно. Для диагностики в архиве есть
`Запуск с консолью.bat`.

В zip-варианте лежит папка:

```text
YM-Downloader-1.1.0-windows-x64/
  YM-Downloader.exe
  runtime/
  README.txt
```

### Нативная сборка на Windows

Для получения обычного PyInstaller `.exe` и установщика Inno Setup:

```powershell
# из корня проекта, в PowerShell
powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
```

или:

```bat
packaging\windows\build.bat
```

Скрипт:

1. создаёт `.venv`, если его нет;
2. устанавливает `.[dev]` (PyInstaller);
3. собирает `dist-windows\YM-Downloader\`;
4. делает portable zip;
5. если найден `ISCC.exe` — собирает установщик Inno Setup.

Артефакты:

```text
dist-windows/YM-Downloader-<version>-windows-x64-portable.zip
dist-windows/YM-Downloader-<version>-windows-x64-setup.exe
```

Только один файл `.exe`:

```powershell
packaging\windows\build.ps1 -OneFile
```

Установщик Inno Setup описан в `packaging/windows/ymdownloader.iss`.
Inno Setup 6 можно поставить через `choco install innosetup -y` или вручную.

> PyInstaller не умеет кросс-компилировать Windows-бинарники из Linux.
> Поэтому Windows `.exe` нужно собирать на Windows или через GitHub Actions
> (workflow уже добавлен в `.github/workflows/build.yml`). Портативный
> `.exe` в `dist/` — это SFX-обёртка с встроенным Python, а не PyInstaller.

## Linux

### Быстрый запуск без установки

```bash
chmod +x dist/YM-Downloader-1.1.0-linux-x86_64.AppImage
./dist/YM-Downloader-1.1.0-linux-x86_64.AppImage
```

Если AppImage не запускается из-за FUSE:

```bash
APPIMAGE_EXTRACT_AND_RUN=1 ./dist/YM-Downloader-1.1.0-linux-x86_64.AppImage
```

Или один бинарник:

```bash
chmod +x dist/YM-Downloader-1.1.0-linux-x86_64-portable
./dist/YM-Downloader-1.1.0-linux-x86_64-portable
```

### Сборка всех вариантов

```bash
chmod +x packaging/linux/build.sh
./packaging/linux/build.sh all
```

Будут собраны доступные форматы:

```bash
./packaging/linux/build.sh bundle     # PyInstaller onedir
./packaging/linux/build.sh onefile    # один ELF-бинарник
./packaging/linux/build.sh portable   # tar.gz
./packaging/linux/build.sh appimage   # AppImage
./packaging/linux/build.sh deb        # .deb
./packaging/linux/build.sh rpm        # .rpm
./packaging/linux/build.sh arch       # Arch Linux
./packaging/linux/build.sh flatpak    # Flatpak (если есть flatpak-builder)
./packaging/linux/build.sh snap       # Snap (если есть snapcraft)
```

Можно не пересобирать PyInstaller-бандл, если он уже есть:

```bash
YMD_USE_EXISTING=1 ./packaging/linux/build.sh appimage deb rpm
```

Зависимости инструментов:

```text
AppImage: appimagetool + mksquashfs (squashfs-tools)
DEB:     dpkg-deb или ar + tar + xz
RPM:     rpmbuild (Fedora: sudo dnf install rpm-build)
Arch:    makepkg (Arch: base-devel)
Flatpak: flatpak-builder + runtime/SDK
Snap:    snapcraft
```

### Установка пакетов

Debian/Ubuntu:

```bash
sudo apt install ./dist/YM-Downloader-1.1.0-amd64.deb
```

Fedora:

```bash
sudo dnf install ./dist/YM-Downloader-1.1.0-x86_64.rpm
```

Arch Linux:

```bash
sudo pacman -U ./dist/ymdownloader-bin-1.1.0-1-x86_64.pkg.tar.zst
```

После установки приложение доступно как `ymdownloader`, а также в меню
приложений. Данные пользователя остаются в XDG-каталогах.

## GitHub Actions

Workflow `.github/workflows/build.yml`:

- на `workflow_dispatch` и тег `v*` собирает Linux-пакеты и Windows `.exe`;
- Linux: AppImage, deb, rpm, tar.gz, onefile;
- Windows: portable zip + Inno Setup installer;
- на тег дополнительно прикрепляет артефакты к GitHub Release.

## Важные ограничения

- Linux-пакеты собраны на текущей системе; для старых дистрибутивов
  (например, Debian 11 / Ubuntu 20.04) лучше пересобрать в их окружении.
- Windows SFX/zip не подписаны. SmartScreen может показать предупреждение —
  это нормально для неподписанной portable-сборки.
- Flatpak/Snap-манифесты добавлены как шаблоны; для их сборки нужны
  соответствующие toolchain и runtime.
