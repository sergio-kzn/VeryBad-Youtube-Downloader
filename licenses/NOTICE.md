# Third-party software

- Release builds bundle **FFmpeg 9.1** and **ffprobe** as separate LGPL-2.1-or-later executables.
  The release also includes an `*-ffmpeg-source.zip` attachment with the exact
  FFmpeg and dav1d source archives, build script, configuration and SHA-256 manifest.
  The bundled AV1 decoder is dav1d 1.5.3, under the BSD-2-Clause license.
  [FFmpeg 9.1 source](https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz) ·
  [dav1d 1.5.3 source](https://download.videolan.org/pub/videolan/dav1d/1.5.3/).
- Local builds can use `build/local-ffmpeg/ffmpeg.exe`; its accompanying
  `FFmpeg-GPL-3.0.txt` is packaged with the application.
- **Lucide / Feather**. [ISC and MIT license texts](Lucide.txt) ·
  [Lucide](https://lucide.dev/license).

- **yt-dlp and EJS**. [yt-dlp license](https://github.com/yt-dlp/yt-dlp/blob/2026.11.23/LICENSE) ·
  [EJS license](https://github.com/yt-dlp/ejs/blob/main/LICENSE).
- **vot.js**. The Yandex VOT subtitles client reproduces the protocol of vot.js (MIT).
  [vot.js license](https://github.com/FOSWLY/vot.js/blob/main/LICENSE) ·
  [vot.js](https://github.com/FOSWLY/vot.js).
- **Node.js**. Packaged builds include the upstream notice in the `licenses/node`
  folder alongside the application notices. [Node.js](https://nodejs.org/).
