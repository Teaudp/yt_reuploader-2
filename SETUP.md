# YT Pipeline — Setup Guide

## What this does
Paste up to 10 YouTube URLs → the app downloads each video with yt-dlp,
then re-uploads them straight to **your** YouTube channel via the official
YouTube Data API v3. Everything runs in your browser at `http://localhost:5000`.

---

## Step 1 — Install Python

Download **Python 3.11+** from https://python.org  
✅ Check "Add Python to PATH" during installation (Windows).

---

## Step 2 — Get Google OAuth Credentials

You need a free Google Cloud project to get an API key.

1. Go to https://console.cloud.google.com
2. Click **"Select a project"** → **"New Project"** → give it any name
3. In the left menu → **"APIs & Services"** → **"Enable APIs and Services"**
4. Search for **"YouTube Data API v3"** and click **Enable**
5. Go to **"APIs & Services"** → **"Credentials"**
6. Click **"+ Create Credentials"** → **"OAuth client ID"**
7. If prompted, configure the OAuth consent screen first:
   - User Type: **External**
   - Fill in App name (anything), your email, save
   - Add scope: `https://www.googleapis.com/auth/youtube`
   - Add your Google account email as a **Test User**
8. Back to Create Credentials → OAuth client ID:
   - Application type: **Desktop app**
   - Name: anything (e.g. "YT Pipeline")
   - Click **Create**
9. Click **"Download JSON"** on the new credential
10. **Rename the downloaded file to `client_secrets.json`**
11. **Move it into the `auth/` folder** inside this project

---

## Step 3 — Run the App

### Windows
Double-click `start.bat`

### Mac / Linux
```bash
chmod +x start.sh
./start.sh
```

### Manual
```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# Mac/Linux:
source venv/bin/activate

pip install -r requirements.txt
python server.py
```

---

## Step 4 — Connect Your YouTube Account

1. Open **http://localhost:5000** in your browser
2. Click **"Connect YouTube"** in the top-right
3. A Google sign-in window opens — sign in with the account that owns your channel
4. Grant permissions
5. The badge turns green — you're connected!

Your login is saved in `auth/token.pickle` so you won't need to log in again.

---

## Using the App

1. Paste 1–10 YouTube URLs (one per line) in the left panel
2. Optionally set a **title override**, description, tags, and privacy
3. Select **Private / Unlisted / Public**
4. Click **🚀 Launch Pipeline**
5. Watch the queue — each video downloads then uploads automatically
6. Click the 🔗 link on completed cards to open the video on YouTube

---

## Notes

- **Shorts auto-detection**: videos ≤ 60 seconds automatically get `#Shorts` appended
- **Thumbnails**: the original video thumbnail is automatically uploaded
- **Local files**: downloaded files are deleted after a successful upload
- **Retries**: failed uploads retry up to 3 times
- **Session**: your YouTube login persists in `auth/token.pickle`

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `client_secrets.json not found` | Follow Step 2 above |
| `Access blocked: app not verified` | Add your Google account as a Test User in the OAuth consent screen |
| Upload fails with quota error | YouTube API has daily upload quotas; try again tomorrow |
| yt-dlp download fails | The video may be private, region-locked, or require login |
| Port 5000 already in use | Change `port=5000` in `server.py` line ~180 |

---

## File Structure

```
yt_reuploader/
├── server.py              ← Flask backend
├── start.bat              ← Windows launcher
├── start.sh               ← Mac/Linux launcher
├── requirements.txt
├── SETUP.md               ← This file
├── auth/
│   ├── client_secrets.json  ← YOU place this here (Step 2)
│   └── token.pickle         ← Auto-created after first login
├── downloads/             ← Temp storage (auto-cleaned)
├── logs/
│   └── pipeline.log
└── templates/
    └── index.html
```
