# 🚀 MediaDrop — Ultimate Media Downloader (Web Version)

A full-stack web application converted from the Tkinter desktop app.
Download YouTube videos, music, audio, playlists, and Pinterest media — from any browser!

---

## 📦 Requirements

- Python 3.8+
- FFmpeg (for audio extraction & format conversion)

---

## ⚡ Quick Start

### 1. Install Python dependencies

```bash
pip install -r requirements.txt
```

### 2. Install FFmpeg

**Windows:**
```
winget install ffmpeg
# or download from https://ffmpeg.org/download.html
```

**macOS:**
```bash
brew install ffmpeg
```

**Linux (Ubuntu/Debian):**
```bash
sudo apt install ffmpeg
```

### 3. Run the server

```bash
python server.py
```

### 4. Open in browser

Navigate to: **http://localhost:5000**

---

## 🌐 Deploy to the Internet (share with anyone)

### Option A: ngrok (instant public URL)

```bash
pip install ngrok
ngrok http 5000
```

Share the `https://xxxx.ngrok.io` URL with anyone!

### Option B: Fly.io (free cloud hosting)

```bash
pip install flyctl
fly launch
fly deploy
```

### Option C: Railway / Render

- Push this folder to a GitHub repo
- Connect to Railway.app or Render.com
- Set start command: `python server.py`
- Done!

---

## 📁 Project Structure

```
media-downloader/
├── server.py          ← Flask + SocketIO backend
├── requirements.txt   ← Python dependencies
├── README.md          ← This file
├── static/
│   └── index.html     ← Full frontend (single file)
└── downloads/         ← Auto-created, stores all downloads
    ├── videos/
    ├── music/
    ├── audio/
    ├── playlists/
    ├── thumbnails/
    ├── subtitles/
    └── pinterest/
```

---

## ✅ Features

| Feature | Status |
|---------|--------|
| YouTube video download | ✅ |
| Audio extraction (MP3/AAC/M4A) | ✅ |
| Playlist download | ✅ |
| Pinterest image/video | ✅ |
| Real-time progress (WebSocket) | ✅ |
| Download history | ✅ |
| Media info preview | ✅ |
| Cancel download | ✅ |
| Auto URL type detection | ✅ |
| 1000+ platform support (via yt-dlp) | ✅ |

---

## 🔒 Notes

- Files are saved **on the server** (not downloaded to the browser directly)
- The server must have enough disk space for downloads
- Pinterest may require a direct pin URL (not short URLs) for best results