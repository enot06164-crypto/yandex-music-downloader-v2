# Arch Linux

`packaging/linux/build.sh arch` generates a ready PKGBUILD from the current
PyInstaller bundle and runs `makepkg -f --nodeps --noconfirm`.

The resulting package is `ymdownloader-bin-<version>-1-x86_64.pkg.tar.zst`.
It installs to `/opt/ymdownloader`, with `/usr/bin/ymdownloader` as a symlink.

There is also a static `PKGBUILD` in this directory. It expects
`dist/ymdownloader` to exist and can be built manually:

```bash
cd packaging/linux/arch
makepkg -f
```
