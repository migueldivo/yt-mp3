#!/bin/bash
# Puts ffmpeg, ffprobe and deno for this Mac's CPU into vendor/bin.
# ffmpeg is built from source so it is static, LGPL-only and runs on macOS 13+.
set -euo pipefail
cd "$(dirname "$0")/.."
export MACOSX_DEPLOYMENT_TARGET=13.0
ROOT="$PWD/vendor"
mkdir -p "$ROOT/bin" "$ROOT/src"
cd "$ROOT/src"

fetch() { # url sha256 file
  [ -f "$3" ] || curl -fL --retry 3 -o "$3" "$1"
  echo "$2  $3" | shasum -a 256 -c -
}

case "$(uname -m)" in
  x86_64) DENO=x86_64  DENO_SHA=23cf3f22b41bed39eb3b417f75420125241a6813f82d2e13c582b3d7da54f26c ;;
  arm64)  DENO=aarch64 DENO_SHA=ca251cc3a3e5372d6e3e45fe897f618b85b810996d23397d5c07c2581e7d0b85 ;;
esac

if [ ! -x "$ROOT/bin/deno" ]; then
  fetch "https://github.com/denoland/deno/releases/download/v2.9.10/deno-$DENO-apple-darwin.zip" "$DENO_SHA" deno.zip
  unzip -oq deno.zip -d "$ROOT/bin"
fi

if [ ! -x "$ROOT/bin/ffmpeg" ]; then
  fetch https://downloads.sourceforge.net/project/lame/lame/4.1/lame-4.1.tar.gz \
    9e429838b6f7d222c1c8b13aba22adf51a3dbb5e85ef835a1a9dc3d17967bb11 lame.tar.gz
  fetch https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz \
    1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433 ffmpeg.tar.xz
  rm -rf lame-4.1 ffmpeg-9.1
  tar xf lame.tar.gz
  tar xf ffmpeg.tar.xz
  (cd lame-4.1 && ./configure --prefix="$ROOT/lame" --disable-shared --disable-frontend --disable-decoder --disable-dependency-tracking \
    && make -j"$(sysctl -n hw.ncpu)" && make install)
  # x86asm is off so nasm is not needed; it only speeds up video work
  (cd ffmpeg-9.1 && ./configure --prefix="$ROOT/ffmpeg" --disable-doc --disable-ffplay --disable-network \
      --disable-autodetect --enable-zlib --disable-x86asm --enable-libmp3lame \
      --extra-cflags="-I$ROOT/lame/include" --extra-ldflags="-L$ROOT/lame/lib" \
    && make -j"$(sysctl -n hw.ncpu)" && make install)
  cp "$ROOT/ffmpeg/bin/ffmpeg" "$ROOT/ffmpeg/bin/ffprobe" "$ROOT/bin/"
fi

"$ROOT/bin/ffmpeg" -hide_banner -L | head -5
"$ROOT/bin/deno" --version | head -1
