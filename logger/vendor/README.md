# Vendored driver packages

Place the Pico armhf `.deb` that provides `libusbtc08` here, e.g.:

```
logger/vendor/libusbtc08_2.1.x-xrZ_armhf.deb
```

The Dockerfile installs any `*.deb` found in this directory (it expects the
library to land under `/opt/picoscope/lib`). If no `.deb` is present the image
still builds but only the fake driver will work (real hardware needs the lib).

This directory is intentionally kept under version control via `.gitkeep`; the
`.deb` itself is typically large and may be gitignored depending on your policy.
