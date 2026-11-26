Name:           ymdownloader
Version:        @VERSION@
Release:        1%{?dist}
Summary:        Yandex Music downloader and local archive
License:        Proprietary
URL:            https://github.com/
BuildArch:      @ARCH@
AutoReqProv:    no
Requires:       glibc, libglvnd-glx, libxkbcommon, fontconfig, dbus-libs
Requires:       libX11, libXext, libXrender, libXi, libSM
Requires:       xcb-util-cursor, xcb-util-wm, xcb-util-image, xcb-util-keysyms, xcb-util-renderutil

%global debug_package %{nil}

%description
Desktop client for downloading tracks, albums, podcasts and audiobooks
from Yandex Music in MP3/FLAC with tags, covers and lyrics.

%prep

%build

%install
install -d %{buildroot}/opt %{buildroot}/usr/bin
install -d %{buildroot}/usr/share/applications
install -d %{buildroot}/usr/share/icons/hicolor/256x256/apps
install -d %{buildroot}/usr/share/icons/hicolor/512x512/apps
cp -a %{_sourcedir}/ymdownloader %{buildroot}/opt/ymdownloader
ln -s /opt/ymdownloader/ymdownloader %{buildroot}/usr/bin/ymdownloader
install -Dm644 %{_sourcedir}/ymdownloader.desktop %{buildroot}/usr/share/applications/ymdownloader.desktop
install -Dm644 %{_sourcedir}/icon-256.png %{buildroot}/usr/share/icons/hicolor/256x256/apps/ymdownloader.png
install -Dm644 %{_sourcedir}/icon-512.png %{buildroot}/usr/share/icons/hicolor/512x512/apps/ymdownloader.png

%files
/opt/ymdownloader
/usr/bin/ymdownloader
/usr/share/applications/ymdownloader.desktop
/usr/share/icons/hicolor/256x256/apps/ymdownloader.png
/usr/share/icons/hicolor/512x512/apps/ymdownloader.png

%changelog
* Thu Nov 26 2026 YM Downloader Team - @VERSION@-1
- Initial package.
