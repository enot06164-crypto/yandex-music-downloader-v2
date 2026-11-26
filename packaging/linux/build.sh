#!/usr/bin/env bash
# Build runnable Linux artifacts for YM Downloader.
#
# Usage:
#   packaging/linux/build.sh all
#   packaging/linux/build.sh portable onefile appimage deb arch
#   YMD_USE_EXISTING=1 packaging/linux/build.sh appimage deb arch
#
# Tools:
#   - PyInstaller in .venv (pip install -e ".[dev]")
#   - appimagetool + mksquashfs for AppImage
#   - ar + tar + xz for .deb (dpkg-deb is used when available)
#   - makepkg for Arch Linux package
#   - rpmbuild for .rpm (optional)
#   - flatpak-builder / snapcraft for those formats (optional)

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
DIST="${YMD_DIST:-$ROOT/dist}"
BUILD="${YMD_BUILD:-$ROOT/build/packaging}"
APP_NAME="YM-Downloader"
VERSION="$("$PY" -c 'from ymdownloader import __version__; print(__version__)')"
RAW_ARCH="$(uname -m)"
case "$RAW_ARCH" in
    x86_64|amd64) APPIMAGE_ARCH=x86_64; DEB_ARCH=amd64; RPM_ARCH=x86_64 ;;
    aarch64|arm64) APPIMAGE_ARCH=aarch64; DEB_ARCH=arm64; RPM_ARCH=aarch64 ;;
    *) APPIMAGE_ARCH="$RAW_ARCH"; DEB_ARCH="$RAW_ARCH"; RPM_ARCH="$RAW_ARCH" ;;
esac
BUNDLE="$DIST/ymdownloader"
ONEFILE="$DIST/${APP_NAME}-${VERSION}-linux-${APPIMAGE_ARCH}-portable"
TARBALL="$DIST/${APP_NAME}-${VERSION}-linux-${APPIMAGE_ARCH}.tar.gz"
APPIMAGE="$DIST/${APP_NAME}-${VERSION}-linux-${APPIMAGE_ARCH}.AppImage"
DEB="$DIST/${APP_NAME}-${VERSION}-${DEB_ARCH}.deb"
RPM="$DIST/${APP_NAME}-${VERSION}-${RPM_ARCH}.rpm"

log() { printf '\033[1;34m[build]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[skip]\033[0m %s\n' "$*" >&2; }
have() { command -v "$1" >/dev/null 2>&1; }

ensure_pyinstaller() {
    if "$PY" -c 'import PyInstaller' >/dev/null 2>&1; then
        return
    fi
    log "PyInstaller не установлен: устанавливаю в .venv"
    if have uv; then
        uv pip install --python "$PY" pyinstaller
    else
        "$PY" -m pip install pyinstaller
    fi
}

pyinstaller_build() {
    local onefile="$1" name="$2" work="$3" out="$4"
    mkdir -p "$out"
    YMD_ONEFILE="$onefile" YMD_NAME="$name" "$PY" -m PyInstaller \
        --clean --noconfirm \
        --distpath "$out" \
        --workpath "$work" \
        "$ROOT/ymdownloader.spec"
}

build_bundle() {
    if [[ "${YMD_USE_EXISTING:-0}" == "1" && -x "$BUNDLE/ymdownloader" ]]; then
        log "Использую готовый onedir: $BUNDLE"
        return
    fi
    ensure_pyinstaller
    log "PyInstaller onedir"
    pyinstaller_build 0 ymdownloader "$BUILD/pyinstaller" "$DIST"
}

build_onefile() {
    ensure_pyinstaller
    log "PyInstaller onefile"
    pyinstaller_build 1 "$APP_NAME" "$BUILD/pyinstaller-onefile" "$BUILD/onefile"
    install -m 755 "$BUILD/onefile/$APP_NAME" "$ONEFILE"
    log "Готово: $ONEFILE"
}

build_portable() {
    build_bundle
    log "Portable tar.gz"
    tar -C "$DIST" -czf "$TARBALL" ymdownloader
    log "Готово: $TARBALL"
}

build_appimage() {
    build_bundle
    if ! have appimagetool; then
        warn "appimagetool не найден — AppImage пропущен"
        return
    fi
    if ! have mksquashfs; then
        warn "mksquashfs не найден — AppImage пропущен (установите squashfs-tools)"
        return
    fi
    local appdir="$BUILD/appimage/${APP_NAME}.AppDir"
    log "AppDir"
    rm -rf "$appdir"
    mkdir -p \
        "$appdir/usr/bin" \
        "$appdir/usr/share/applications" \
        "$appdir/usr/share/icons/hicolor/256x256/apps" \
        "$appdir/usr/share/icons/hicolor/512x512/apps"
    cp -a "$BUNDLE" "$appdir/usr/bin/ymdownloader"
    cp "$ROOT/packaging/common/ymdownloader.desktop" "$appdir/ymdownloader.desktop"
    cp "$ROOT/packaging/common/ymdownloader.desktop" "$appdir/usr/share/applications/ymdownloader.desktop"
    cp "$ROOT/ymdownloader/assets/icon-256.png" "$appdir/usr/share/icons/hicolor/256x256/apps/ymdownloader.png"
    cp "$ROOT/ymdownloader/assets/icon-512.png" "$appdir/usr/share/icons/hicolor/512x512/apps/ymdownloader.png"
    cp "$ROOT/ymdownloader/assets/icon-256.png" "$appdir/ymdownloader.png"
    cp "$ROOT/ymdownloader/assets/icon-256.png" "$appdir/.DirIcon"
    cp "$ROOT/packaging/common/AppRun" "$appdir/AppRun"
    chmod +x "$appdir/AppRun"
    rm -f "$APPIMAGE"
    log "AppImage"
    ARCH="$APPIMAGE_ARCH" appimagetool --no-appstream "$appdir" "$APPIMAGE"
    log "Готово: $APPIMAGE"
}

build_deb() {
    build_bundle
    local pkg="$BUILD/deb/ymdownloader_${VERSION}_${DEB_ARCH}"
    local out="$BUILD/deb"
    log "DEB staging"
    rm -rf "$pkg" "$out"/*.tar* "$out"/debian-binary
    mkdir -p \
        "$pkg/DEBIAN" \
        "$pkg/opt" \
        "$pkg/usr/bin" \
        "$pkg/usr/share/applications" \
        "$pkg/usr/share/icons/hicolor/256x256/apps" \
        "$pkg/usr/share/icons/hicolor/512x512/apps" \
        "$pkg/usr/share/doc/ymdownloader"
    cp -a "$BUNDLE" "$pkg/opt/ymdownloader"
    ln -s /opt/ymdownloader/ymdownloader "$pkg/usr/bin/ymdownloader"
    cp "$ROOT/packaging/common/ymdownloader.desktop" "$pkg/usr/share/applications/ymdownloader.desktop"
    cp "$ROOT/ymdownloader/assets/icon-256.png" "$pkg/usr/share/icons/hicolor/256x256/apps/ymdownloader.png"
    cp "$ROOT/ymdownloader/assets/icon-512.png" "$pkg/usr/share/icons/hicolor/512x512/apps/ymdownloader.png"
    cp "$ROOT/README.md" "$ROOT/DESIGN.md" "$pkg/usr/share/doc/ymdownloader/"
    local size
    size="$(du -sk "$pkg" | cut -f1)"
    cat > "$pkg/DEBIAN/control" <<CONTROL
Package: ymdownloader
Version: ${VERSION}
Architecture: ${DEB_ARCH}
Maintainer: YM Downloader Team
Installed-Size: ${size}
Section: sound
Priority: optional
Depends: libc6, libgl1, libegl1, libxkbcommon0, libfontconfig1, libdbus-1-3, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0
Description: Yandex Music downloader and local archive
 Desktop client for downloading tracks, albums, podcasts and audiobooks
 from Yandex Music in MP3/FLAC with tags, covers and lyrics.
CONTROL
    ( cd "$pkg" && find . -type f ! -path './DEBIAN/*' -print0 | xargs -0 md5sum > DEBIAN/md5sums )
    if have dpkg-deb; then
        dpkg-deb --root-owner-group --build "$pkg" "$DEB"
    else
        ( cd "$pkg/DEBIAN" && tar --owner=0 --group=0 -cf "$out/control.tar" control md5sums )
        xz -9 "$out/control.tar"
        ( cd "$pkg" && tar --owner=0 --group=0 --exclude='./DEBIAN' -cf "$out/data.tar" . )
        xz -9 "$out/data.tar"
        printf '2.0\n' > "$out/debian-binary"
        ( cd "$out" && ar rcs "$DEB" debian-binary control.tar.xz data.tar.xz )
    fi
    log "Готово: $DEB"
}

build_rpm() {
    if ! have rpmbuild; then
        warn "rpmbuild не найден — .rpm пропущен (Fedora: dnf install rpm-build)"
        return
    fi
    build_bundle
    local top="$BUILD/rpm"
    log "RPM staging"
    rm -rf "$top"
    mkdir -p "$top"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}
    cp -a "$BUNDLE" "$top/SOURCES/ymdownloader"
    cp "$ROOT/packaging/common/ymdownloader.desktop" "$top/SOURCES/"
    cp "$ROOT/ymdownloader/assets/icon-256.png" "$top/SOURCES/"
    cp "$ROOT/ymdownloader/assets/icon-512.png" "$top/SOURCES/"
    sed -e "s/@VERSION@/$VERSION/g" -e "s/@ARCH@/$RPM_ARCH/g" \
        "$ROOT/packaging/linux/rpm/ymdownloader.spec" > "$top/SPECS/ymdownloader.spec"
    rpmbuild -bb --define "_topdir $top" "$top/SPECS/ymdownloader.spec"
    find "$top/RPMS" -name '*.rpm' -exec cp {} "$RPM" \;
    log "Готово: $RPM"
}

build_arch() {
    if ! have makepkg; then
        warn "makepkg не найден — Arch-пакет пропущен"
        return
    fi
    build_bundle
    local dir="$BUILD/arch"
    log "Arch Linux package"
    rm -rf "$dir"
    mkdir -p "$dir"
    cat > "$dir/PKGBUILD" <<PKGBUILD
pkgname=ymdownloader-bin
pkgver=${VERSION}
pkgrel=1
pkgdesc="Yandex Music downloader and local archive"
arch=('${RPM_ARCH}')
url="https://github.com/"
license=('custom')
depends=('glibc' 'libglvnd' 'libxkbcommon' 'fontconfig' 'dbus' 'libxcb' 'xcb-util-cursor' 'xcb-util-wm' 'xcb-util-image' 'xcb-util-keysyms' 'xcb-util-renderutil' 'libxrender' 'libxi' 'libsm')
provides=('ymdownloader')
conflicts=('ymdownloader')
options=('!strip')
source=()
sha256sums=()

package() {
    install -d "\$pkgdir/opt" "\$pkgdir/usr/bin" "\$pkgdir/usr/share/applications"
    install -d "\$pkgdir/usr/share/icons/hicolor/256x256/apps" "\$pkgdir/usr/share/icons/hicolor/512x512/apps"
    install -d "\$pkgdir/usr/share/doc/ymdownloader"
    cp -a "${BUNDLE}" "\$pkgdir/opt/ymdownloader"
    ln -s /opt/ymdownloader/ymdownloader "\$pkgdir/usr/bin/ymdownloader"
    install -Dm644 "${ROOT}/packaging/common/ymdownloader.desktop" "\$pkgdir/usr/share/applications/ymdownloader.desktop"
    install -Dm644 "${ROOT}/ymdownloader/assets/icon-256.png" "\$pkgdir/usr/share/icons/hicolor/256x256/apps/ymdownloader.png"
    install -Dm644 "${ROOT}/ymdownloader/assets/icon-512.png" "\$pkgdir/usr/share/icons/hicolor/512x512/apps/ymdownloader.png"
    install -Dm644 "${ROOT}/README.md" "\$pkgdir/usr/share/doc/ymdownloader/README.md"
    install -Dm644 "${ROOT}/DESIGN.md" "\$pkgdir/usr/share/doc/ymdownloader/DESIGN.md"
}
PKGBUILD
    ( cd "$dir" && makepkg -f --nodeps --noconfirm )
    find "$dir" -name '*.pkg.tar.*' -exec cp {} "$DIST/" \;
    log "Готово: $(find "$DIST" -maxdepth 1 -name 'ymdownloader-bin-*.pkg.tar.*' -printf '%f ' 2>/dev/null)"
}

build_flatpak() {
    if ! have flatpak-builder; then
        warn "flatpak-builder не найден — Flatpak пропущен"
        return
    fi
    warn "Flatpak-манифест есть в packaging/linux/flatpak; сборка зависит от установленных runtime/SDK"
    flatpak-builder --force-clean --user --install-deps-from=flathub \
        "$BUILD/flatpak-build" "$ROOT/packaging/linux/flatpak/org.ymdownloader.YMDownloader.yml"
}

build_snap() {
    if ! have snapcraft; then
        warn "snapcraft не найден — Snap пропущен"
        return
    fi
    warn "Snap-манифест есть в packaging/linux/snap/snapcraft.yaml"
    ( cd "$ROOT/packaging/linux/snap" && snapcraft )
}

main() {
    mkdir -p "$DIST" "$BUILD"
    local commands=("$@")
    if [[ ${#commands[@]} -eq 0 ]]; then
        commands=(all)
    fi
    if [[ " ${commands[*]} " == *" all "* ]]; then
        commands=(bundle onefile portable appimage deb arch rpm flatpak snap)
    fi
    for command in "${commands[@]}"; do
        case "$command" in
            bundle|build) build_bundle ;;
            onefile|exe) build_onefile ;;
            portable|tar) build_portable ;;
            appimage|app) build_appimage ;;
            deb|debian) build_deb ;;
            rpm|fedora) build_rpm ;;
            arch|pkgbuild) build_arch ;;
            flatpak) build_flatpak ;;
            snap) build_snap ;;
            *) warn "Неизвестная цель: $command" ;;
        esac
    done
    log "Артефакты в $DIST:"
    find "$DIST" -maxdepth 1 -type f \( -name '*.AppImage' -o -name '*.deb' -o -name '*.rpm' -o -name '*.tar.gz' -o -name '*.pkg.tar.*' -o -name '*portable' \) -printf '  %f\n' 2>/dev/null | sort
}

main "$@"
