"""
Ultimate Media Downloader - Web Server Backend
Flask + Flask-SocketIO for real-time progress updates
Converted from Tkinter desktop app to web application
"""

from flask import Flask, request, jsonify, send_from_directory, send_file
from flask_socketio import SocketIO, emit
from flask_cors import CORS
import yt_dlp
import os
import re
import json
import requests
import threading
import logging
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse, unquote

# ============================================================================
# APP SETUP
# ============================================================================

app = Flask(__name__, static_folder='static', static_url_path='')
app.config['SECRET_KEY'] = 'ultramediadownloader2024'
CORS(app, origins="*")
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# Paths
BASE_PATH = Path("downloads")
FOLDERS = {
    'videos':     BASE_PATH / 'videos',
    'music':      BASE_PATH / 'music',
    'audio':      BASE_PATH / 'audio',
    'playlists':  BASE_PATH / 'playlists',
    'thumbnails': BASE_PATH / 'thumbnails',
    'subtitles':  BASE_PATH / 'subtitles',
    'pinterest':  BASE_PATH / 'pinterest',
}
for folder in FOLDERS.values():
    folder.mkdir(parents=True, exist_ok=True)

# History file
HISTORY_FILE = BASE_PATH / 'download_history.json'

# Active downloads { sid: {'cancel': False} }
active_downloads = {}

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ============================================================================
# HELPERS
# ============================================================================

def load_history():
    try:
        if HISTORY_FILE.exists():
            with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return []


def save_history(entry: dict):
    history = load_history()
    history.insert(0, entry)
    history = history[:500]          # keep last 500
    with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
        json.dump(history, f, indent=2, ensure_ascii=False)


def is_pinterest_url(url: str) -> bool:
    return bool(re.search(r'pinterest\.|pin\.it', url, re.IGNORECASE))


def find_media_in_json(obj, depth=0, max_depth=10):
    if depth > max_depth:
        return None
    if isinstance(obj, dict):
        for key in ['url', 'src', 'image_url', 'original', 'originals', 'images']:
            if key in obj:
                v = obj[key]
                if isinstance(v, str) and is_valid_pinimg(v):
                    return v
                elif isinstance(v, dict):
                    r = find_media_in_json(v, depth+1, max_depth)
                    if r: return r
        for v in obj.values():
            r = find_media_in_json(v, depth+1, max_depth)
            if r: return r
    elif isinstance(obj, list):
        for item in obj:
            r = find_media_in_json(item, depth+1, max_depth)
            if r: return r
    return None


def is_valid_pinimg(url: str) -> bool:
    if not isinstance(url, str) or not url.startswith('http'):
        return False
    if 'pinimg.com' not in url:
        return False
    return any(ext in url.lower() for ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4', '.webm'])


def extract_pinterest_media_url(html: str):
    # JSON in script tags
    for pattern in [
        r'<script\s+id="__PWS_DATA__"[^>]*>(.*?)</script>',
        r'<script[^>]*>\s*window\.__PWS_DATA__\s*=\s*(.*?)</script>',
    ]:
        for match in re.findall(pattern, html, re.DOTALL | re.IGNORECASE):
            try:
                s = match.strip().rstrip(';')
                data = json.loads(s)
                url = find_media_in_json(data)
                if url:
                    return url.replace('\\/', '/'), 'image'
            except Exception:
                pass

    # og:image
    for pattern in [
        r'<meta\s+property="og:image"\s+content="([^"]+)"',
        r'<meta\s+content="([^"]+)"\s+property="og:image"',
    ]:
        m = re.findall(pattern, html, re.IGNORECASE)
        if m:
            url = m[0].replace('\\/', '/')
            if is_valid_pinimg(url):
                return url, 'image'

    # Direct originals
    priority = [
        (r'"(https://i\.pinimg\.com/originals/[^"\\]+\.(?:jpg|jpeg|png|gif|webp))"', 'image'),
        (r'(https://i\.pinimg\.com/originals/[^\s"<>]+\.(?:jpg|jpeg|png|gif|webp))',  'image'),
        (r'"(https://i\.pinimg\.com/736x/[^"\\]+\.(?:jpg|jpeg|png|gif|webp))"',       'image'),
        (r'"(https://[^"]*pinimg\.com/[^"]*\.(?:mp4|webm))"',                         'video'),
    ]
    for pattern, mtype in priority:
        m = re.findall(pattern, html, re.IGNORECASE)
        if m:
            url = m[0].replace('\\/', '/')
            if is_valid_pinimg(url):
                return url, mtype

    # Fallback: any pinimg
    all_imgs = re.findall(
        r'(https://i\.pinimg\.com/[^\s"<>]+\.(?:jpg|jpeg|png|gif|webp))',
        html, re.IGNORECASE
    )
    if all_imgs:
        for img in all_imgs:
            if 'originals' in img.lower():
                return img, 'image'
        return all_imgs[0], 'image'

    return None, None


def expand_pinterest_url(url: str) -> str:
    if 'pin.it' not in url:
        return url
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    resp = requests.head(url, headers=headers, allow_redirects=True, timeout=15)
    full = resp.url
    if 'pinterest.com/pin/' in full:
        return full
    resp = requests.get(url, headers=headers, allow_redirects=True, timeout=15)
    full = resp.url
    if 'pinterest.com/pin/' in full:
        return full
    raise Exception("Could not expand Pinterest short URL")


def make_progress_hook(sid: str):
    def hook(d):
        if active_downloads.get(sid, {}).get('cancel'):
            raise Exception("Download cancelled by user")
        if d['status'] == 'downloading':
            percent_raw = d.get('_percent_str', '0%').strip().replace('%', '')
            try:
                percent = float(percent_raw)
            except ValueError:
                percent = 0
            # downloaded_bytes for fallback
            downloaded = d.get('downloaded_bytes', 0)
            total      = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
            if total and percent == 0:
                percent = round((downloaded / total) * 100, 1)
            speed = d.get('_speed_str', '') or ''
            eta   = d.get('_eta_str',   '') or ''
            socketio.emit('progress', {
                'percent': round(percent, 1),
                'speed':   speed.strip(),
                'eta':     eta.strip(),
                'status':  'downloading'
            }, room=sid, namespace='/')
        elif d['status'] == 'finished':
            socketio.emit('progress', {
                'percent': 99, 'status': 'processing',
                'message': 'Merging & processing file...'
            }, room=sid, namespace='/')
    return hook


# ============================================================================
# SOCKET.IO EVENTS
# ============================================================================

@socketio.on('connect')
def on_connect():
    active_downloads[request.sid] = {'cancel': False}
    emit('connected', {'sid': request.sid})


@socketio.on('disconnect')
def on_disconnect():
    active_downloads.pop(request.sid, None)


@socketio.on('cancel')
def on_cancel():
    if request.sid in active_downloads:
        active_downloads[request.sid]['cancel'] = True
        socketio.emit('log', {'msg': '⏹️ Cancelling download...', 'type': 'warning'}, room=request.sid)


@socketio.on('download')
def on_download(data):
    sid = request.sid
    active_downloads[sid] = {'cancel': False}

    url          = data.get('url', '').strip()
    dl_type      = data.get('type', 'video')         # video|music|audio|playlist|pinterest
    quality      = data.get('quality', 'best')        # best|1080|720|480|360
    fmt          = data.get('format', 'mp4').lower()  # mp4|mkv|mp3|m4a|…
    audio_kbps   = data.get('audio_kbps', '320')

    if not url:
        emit('error', {'msg': 'No URL provided'}); return
    if not url.startswith(('http://', 'https://')):
        emit('error', {'msg': 'URL must start with http:// or https://'}); return

    def worker():
        try:
            socketio.emit('log', {'msg': f'🚀 Starting download: {url[:60]}...', 'type': 'info'}, room=sid)

            if is_pinterest_url(url) or dl_type == 'pinterest':
                _download_pinterest(url, sid)
            elif dl_type == 'video':
                _download_video(url, sid, quality, fmt)
            elif dl_type == 'music':
                _download_music(url, sid, fmt, audio_kbps)
            elif dl_type == 'audio':
                _extract_audio(url, sid, fmt, audio_kbps)
            elif dl_type == 'playlist':
                _download_playlist(url, sid, fmt)

        except Exception as e:
            msg = str(e)
            socketio.emit('error', {'msg': msg}, room=sid)
            socketio.emit('log',   {'msg': f'❌ {msg}', 'type': 'error'}, room=sid)
        finally:
            socketio.emit('done', {}, room=sid)

    threading.Thread(target=worker, daemon=True).start()


@socketio.on('get_info')
def on_get_info(data):
    sid = request.sid
    url = data.get('url', '').strip()
    if not url:
        emit('info_result', {'error': 'No URL'}); return

    def worker():
        try:
            if is_pinterest_url(url):
                socketio.emit('info_result', {
                    'title':    'Pinterest Pin',
                    'platform': 'Pinterest',
                    'note':     'Pinterest URLs are detected automatically. Click Download!'
                }, room=sid)
                return
            ydl_opts = {'quiet': True, 'no_warnings': True}
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                secs = info.get('duration', 0) or 0
                h, r = divmod(int(secs), 3600)
                m, s = divmod(r, 60)
                duration = (f"{h}h {m}m {s}s" if h else f"{m}m {s}s" if m else f"{s}s") if secs else 'N/A'
                formats  = info.get('formats', [])
                qualities = sorted({
                    str(f.get('height')) + 'p'
                    for f in formats if f.get('height') and f.get('vcodec') != 'none'
                }, key=lambda x: int(x[:-1]), reverse=True)
                socketio.emit('info_result', {
                    'title':     info.get('title', 'Unknown'),
                    'uploader':  info.get('uploader', 'N/A'),
                    'duration':  duration,
                    'views':     info.get('view_count', 0),
                    'likes':     info.get('like_count', 0),
                    'thumbnail': info.get('thumbnail', ''),
                    'qualities': qualities[:6],
                    'platform':  info.get('extractor_key', 'Unknown'),
                }, room=sid)
        except Exception as e:
            socketio.emit('info_result', {'error': str(e)}, room=sid)

    threading.Thread(target=worker, daemon=True).start()


# ============================================================================
# DOWNLOAD WORKERS
# ============================================================================

def _download_video(url, sid, quality, fmt):
    out = FOLDERS['videos'] / '%(title)s.%(ext)s'
    q_map = {'best': 'best', '1080': '1080', '720': '720', '480': '480', '360': '360'}
    q = q_map.get(quality, 'best')

    ydl_opts = {
        'outtmpl': str(out),
        'merge_output_format': fmt,
        'progress_hooks': [make_progress_hook(sid)],
        'quiet': True, 'no_warnings': True,
    }
    if q == 'best':
        ydl_opts['format'] = f'bestvideo[ext={fmt}]+bestaudio/best'
    else:
        ydl_opts['format'] = f'bestvideo[height<={q}]+bestaudio/best'

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filename = ydl.prepare_filename(info)
        if not os.path.exists(filename):
            base = filename.rsplit('.', 1)[0]
            filename = f"{base}.{fmt}"
        size_mb = os.path.getsize(filename) / 1e6
        save_history({'type': 'video', 'title': info['title'], 'file': filename,
                      'timestamp': datetime.now().isoformat()})
        socketio.emit('log', {'msg': f'✅ Video saved: {Path(filename).name} ({size_mb:.1f} MB)', 'type': 'success'}, room=sid)
        socketio.emit('success', {'title': info['title'], 'size_mb': round(size_mb, 2), 'file': Path(filename).name, 'folder': 'videos'}, room=sid)


def _download_music(url, sid, fmt, kbps):
    out = FOLDERS['music'] / '%(title)s.%(ext)s'
    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': str(out),
        'progress_hooks': [make_progress_hook(sid)],
        'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': fmt, 'preferredquality': kbps}],
        'quiet': True, 'no_warnings': True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        base = ydl.prepare_filename(info).rsplit('.', 1)[0]
        filename = f"{base}.{fmt}"
        size_mb = os.path.getsize(filename) / 1e6
        save_history({'type': 'music', 'title': info['title'], 'file': filename,
                      'timestamp': datetime.now().isoformat()})
        socketio.emit('log', {'msg': f'✅ Music saved: {Path(filename).name} ({size_mb:.1f} MB)', 'type': 'success'}, room=sid)
        socketio.emit('success', {'title': info['title'], 'size_mb': round(size_mb, 2), 'file': Path(filename).name, 'folder': 'music'}, room=sid)


def _extract_audio(url, sid, fmt, kbps):
    out = FOLDERS['audio'] / '%(title)s.%(ext)s'
    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': str(out),
        'progress_hooks': [make_progress_hook(sid)],
        'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': fmt, 'preferredquality': kbps}],
        'quiet': True, 'no_warnings': True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        base = ydl.prepare_filename(info).rsplit('.', 1)[0]
        filename = f"{base}.{fmt}"
        size_mb = os.path.getsize(filename) / 1e6
        save_history({'type': 'audio', 'title': info['title'], 'file': filename,
                      'timestamp': datetime.now().isoformat()})
        socketio.emit('log', {'msg': f'✅ Audio saved: {Path(filename).name} ({size_mb:.1f} MB)', 'type': 'success'}, room=sid)
        socketio.emit('success', {'title': info['title'], 'size_mb': round(size_mb, 2), 'file': Path(filename).name, 'folder': 'audio'}, room=sid)


def _download_playlist(url, sid, fmt):
    out = FOLDERS['playlists'] / '%(playlist_title)s' / '%(playlist_index)s - %(title)s.%(ext)s'
    ydl_opts = {
        'outtmpl': str(out),
        'progress_hooks': [make_progress_hook(sid)],
        'quiet': True, 'no_warnings': True,
    }
    if fmt in ('mp3', 'aac', 'm4a'):
        ydl_opts['format'] = 'bestaudio/best'
        ydl_opts['postprocessors'] = [{'key': 'FFmpegExtractAudio', 'preferredcodec': fmt, 'preferredquality': '192'}]
    else:
        ydl_opts['format'] = 'bestvideo+bestaudio/best'
        ydl_opts['merge_output_format'] = fmt

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        total = len(info.get('entries', []))
        title = info.get('title', 'Playlist')
        save_history({'type': 'playlist', 'title': title, 'file': str(FOLDERS['playlists']),
                      'timestamp': datetime.now().isoformat()})
        socketio.emit('log', {'msg': f'✅ Playlist "{title}" – {total} items', 'type': 'success'}, room=sid)
        socketio.emit('success', {'title': title, 'items': total, 'file': f'playlists/{title}/'}, room=sid)


def _download_pinterest(url, sid):
    socketio.emit('log', {'msg': '📌 Pinterest URL detected…', 'type': 'info'}, room=sid)
    url = expand_pinterest_url(url)

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'text/html,*/*',
        'Accept-Language': 'en-US,en;q=0.9',
    }
    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()

    media_url, media_type = extract_pinterest_media_url(resp.text)
    if not media_url:
        raise Exception("Could not find media in Pinterest page. Try using a direct pin URL.")

    media_url = media_url.split('?')[0]
    socketio.emit('log', {'msg': f'🔍 Found {media_type}: {media_url[:60]}…', 'type': 'info'}, room=sid)
    socketio.emit('progress', {'percent': 30, 'status': 'downloading'}, room=sid)

    img_resp = requests.get(media_url, headers=headers, timeout=30, stream=True)
    img_resp.raise_for_status()

    total_size = int(img_resp.headers.get('content-length', 0))
    downloaded = 0

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    try:
        parsed = urlparse(media_url)
        fname = unquote(parsed.path.split('/')[-1])
        fname = re.sub(r'[<>:"/\\|?*]', '_', fname) if '.' in fname else None
    except Exception:
        fname = None
    if not fname:
        ext = media_url.split('.')[-1].lower()
        ext = ext if ext in ('jpg','jpeg','png','gif','webp','mp4','webm') else 'jpg'
        fname = f'pinterest_{ts}.{ext}'

    out_path = FOLDERS['pinterest'] / fname
    with open(out_path, 'wb') as f:
        for chunk in img_resp.iter_content(8192):
            if active_downloads.get(sid, {}).get('cancel'):
                raise Exception("Download cancelled")
            if chunk:
                f.write(chunk)
                downloaded += len(chunk)
                if total_size:
                    pct = 30 + (downloaded / total_size) * 70
                    socketio.emit('progress', {'percent': pct, 'status': 'downloading',
                                               'speed': f'{downloaded//1024} KB'}, room=sid)

    size_kb = os.path.getsize(out_path) / 1024
    save_history({'type': 'pinterest', 'title': fname, 'file': str(out_path),
                  'timestamp': datetime.now().isoformat()})
    socketio.emit('log', {'msg': f'✅ Pinterest {media_type} saved: {fname} ({size_kb:.1f} KB)', 'type': 'success'}, room=sid)
    socketio.emit('success', {'title': fname, 'size_kb': round(size_kb, 1), 'file': fname, 'type': media_type, 'folder': 'pinterest'}, room=sid)


# ============================================================================
# REST ENDPOINTS
# ============================================================================

@app.route('/')
def index():
    return send_from_directory('static', 'index.html')


@app.route('/api/history')
def get_history():
    return jsonify(load_history())


@app.route('/api/history', methods=['DELETE'])
def clear_history():
    HISTORY_FILE.write_text('[]', encoding='utf-8')
    return jsonify({'ok': True})


@app.route('/api/files/<folder>/<filename>')
def serve_file(folder, filename):
    if folder not in FOLDERS:
        return jsonify({'error': 'Invalid folder'}), 400
    filename = Path(filename).name   # prevent path traversal
    path = FOLDERS[folder] / filename
    if not path.exists():
        return jsonify({'error': 'File not found'}), 404
    response = send_file(path, as_attachment=True, download_name=filename)
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['Access-Control-Expose-Headers'] = 'Content-Disposition'
    return response


@app.route('/api/download-to-browser', methods=['POST'])
def download_to_browser():
    data = request.get_json()
    folder   = data.get('folder')
    filename = data.get('filename')
    if not folder or not filename:
        return jsonify({'error': 'Missing params'}), 400
    if folder not in FOLDERS:
        return jsonify({'error': 'Invalid folder'}), 400
    filename = __import__('pathlib').Path(filename).name
    path = FOLDERS[folder] / filename
    if not path.exists():
        return jsonify({'error': 'File not found'}), 404
    return send_file(path, as_attachment=True, download_name=filename)


# ============================================================================
# ENTRY POINT
# ============================================================================

if __name__ == '__main__':
    print("🚀 Ultimate Media Downloader Web Server")
    print("=" * 50)
    print("📡 Starting on http://localhost:5000")
    print("📁 Downloads will be saved to:", BASE_PATH.absolute())
    print("=" * 50)
    socketio.run(app, host='0.0.0.0', port=5000, debug=False, use_reloader=False)