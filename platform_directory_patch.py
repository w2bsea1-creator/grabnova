from pathlib import Path
import re
p=Path('templates/index.html'); s=p.read_text()
# Keep the homepage uncluttered and platform-neutral while preserving a clear disclosure link.
s=re.sub(r'  <!-- ==================== SUPPORTED PLATFORMS ==================== -->.*?  </section>\s*(?=  <!-- ==================== HOW TO USE)', '', s, count=1, flags=re.S)
s=s.replace('Download videos from popular platforms including YouTube, Instagram, TikTok, Facebook, Twitter/X and <strong id="site_count">1,800+</strong> websites in HD quality, 4K or MP3 audio.','Download videos from <strong id="site_count">1,800+</strong> supported websites in HD quality, 4K or MP3 audio.')
s=s.replace('''        <div class="footer-col">
          <h5>Platforms</h5>
          <ul>
            <li><a href="#downloader">YouTube Downloader</a></li>
            <li><a href="#downloader">TikTok Downloader</a></li>
            <li><a href="#downloader">Instagram Reels</a></li>
            <li><a href="#downloader">Facebook Videos</a></li>
          </ul>
        </div>''','''        <div class="footer-col">
          <h5>Supported sources</h5>
          <ul>
            <li><a href="/platforms" target="_blank" rel="noopener">View supported platforms &amp; icons ↗</a></li>
            <li><a href="#downloader">Paste a link to check availability</a></li>
          </ul>
        </div>''')
s=s.replace('Download videos from YouTube, Instagram, Facebook, TikTok, and 1800+ websites with GrabNova. Fast, free, and in HD quality.','Download videos from 1,800+ supported websites with GrabNova. Fast, free, and in HD quality.')
s=s.replace('''        <li><a href="#downloader" onclick="document.getElementById('sf_url').placeholder='Paste YouTube video link here...'; document.getElementById('sf_url').focus();">YouTube</a></li>
        <li><a href="#downloader" onclick="document.getElementById('sf_url').placeholder='Paste Instagram reel/video link here...'; document.getElementById('sf_url').focus();">Instagram</a></li>
        <li><a href="#downloader" onclick="document.getElementById('sf_url').placeholder='Paste TikTok video link here...'; document.getElementById('sf_url').focus();">TikTok</a></li>
        <li><a href="#downloader" onclick="document.getElementById('sf_url').placeholder='Paste Facebook video link here...'; document.getElementById('sf_url').focus();">Facebook</a></li>''','''        <li><a href="#how-to">How to use</a></li>
        <li><a href="#faq">FAQ</a></li>''')
s=s.replace('''            Open YouTube, TikTok, Facebook, or Instagram and copy the URL link of the video you want to download.''','''            Open a supported website or app and copy the link of the video you want to download.''')
s=s.replace('''YouTube, TikTok, Instagram, Facebook, X, Reddit, Vimeo, SoundCloud and 1,800+ more — all through one simple interface.''','''1,800+ supported websites — all through one simple interface.''')
p.write_text(s)

p=Path('templates/platforms.html')
p.write_text('''<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Supported platforms | GrabNova</title><link rel="icon" href="/static/img/grabnova-logo.svg"><link rel="stylesheet" href="/static/css/style.css"></head><body class="auth-body"><main class="platform-directory"><a href="/" class="auth-logo"><img src="/static/img/grabnova-logo.svg" alt="GrabNova"><span class="logo-text">Grab<span>Nova</span></span></a><p class="directory-kicker">SUPPORTED SOURCES</p><h1>Supported platforms</h1><p class="directory-lead">GrabNova supports links from 1,800+ websites. Here are some popular sources; availability can vary by video and source settings.</p><div class="directory-grid">
<a class="directory-item" href="https://youtube.com" rel="nofollow noopener" target="_blank"><img src="/static/img/youtube.svg" alt=""><span>YouTube</span></a>
<a class="directory-item" href="https://instagram.com" rel="nofollow noopener" target="_blank"><img src="/static/img/instagram.svg" alt=""><span>Instagram</span></a>
<a class="directory-item" href="https://tiktok.com" rel="nofollow noopener" target="_blank"><img src="/static/img/tiktok.svg" alt=""><span>TikTok</span></a>
<a class="directory-item" href="https://facebook.com" rel="nofollow noopener" target="_blank"><img src="/static/img/facebook.svg" alt=""><span>Facebook</span></a>
<a class="directory-item" href="https://x.com" rel="nofollow noopener" target="_blank"><img src="/static/img/twitter.svg" alt=""><span>X / Twitter</span></a>
<a class="directory-item" href="https://vimeo.com" rel="nofollow noopener" target="_blank"><img src="/static/img/vimeo.svg" alt=""><span>Vimeo</span></a>
<a class="directory-item" href="https://reddit.com" rel="nofollow noopener" target="_blank"><img src="/static/img/reddit.svg" alt=""><span>Reddit</span></a>
<a class="directory-item" href="https://dailymotion.com" rel="nofollow noopener" target="_blank"><img src="/static/img/dailymotion.svg" alt=""><span>Dailymotion</span></a>
<a class="directory-item" href="https://soundcloud.com" rel="nofollow noopener" target="_blank"><img src="/static/img/soundcloud.svg" alt=""><span>SoundCloud</span></a>
<a class="directory-item" href="https://threads.net" rel="nofollow noopener" target="_blank"><img src="/static/img/threads.svg" alt=""><span>Threads</span></a>
</div><p class="directory-note">Only download content you own or are authorized to save, and follow each source's terms.</p><a class="directory-back" href="/">← Back to GrabNova</a></main><style>.platform-directory{max-width:900px;margin:7vh auto;padding:40px;background:linear-gradient(145deg,#062018,#03100c);border:1px solid rgba(0,255,155,.35);border-radius:28px;box-shadow:0 0 40px rgba(0,255,140,.12);color:#effff8}.platform-directory .auth-logo{justify-content:flex-start}.platform-directory .logo-text{color:#fff}.directory-kicker{color:#42f7d5;letter-spacing:.18em;font-size:12px;font-weight:800;margin-top:32px}.platform-directory h1{font-size:clamp(30px,5vw,46px);margin:6px 0;color:#fff}.directory-lead,.directory-note{color:#b4ccc1;line-height:1.7;max-width:680px}.directory-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:14px;margin:30px 0}.directory-item{display:flex;align-items:center;gap:12px;padding:16px;background:rgba(0,255,150,.055);border:1px solid rgba(0,255,150,.23);border-radius:16px;color:#f4fff9;font-weight:700}.directory-item:hover{border-color:#00ff9d;box-shadow:0 0 18px rgba(0,255,140,.23);color:#fff}.directory-item img{width:28px;height:28px;object-fit:contain}.directory-note{font-size:13px}.directory-back{display:inline-block;margin-top:24px;font-weight:700}@media(max-width:600px){.platform-directory{margin:18px 12px;padding:25px 20px;border-radius:20px}}</style></body></html>''')

p=Path('app_real.py'); s=p.read_text()
route='''@app.get("/platforms", response_class=HTMLResponse)
async def page_platforms():
    return HTMLResponse((TEMPLATES_DIR / "platforms.html").read_text(encoding="utf-8"))

'''
if 'async def page_platforms()' not in s:
 anchor='@app.get("/profile", response_class=HTMLResponse)'
 assert anchor in s
 s=s.replace(anchor,route+anchor,1)
compile(s,str(p),'exec'); p.write_text(s)
print('Homepage source pills removed; transparent footer directory added')
