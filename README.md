# newkinobot

Telegram "Kino Bot" (aiogram v3 + SQLite).

## Ishga tushirish (Windows/Linux)

1) Python 3.10+ o'rnating  
2) Kutubxonalarni o'rnating:

```bash
pip install -r requirements.txt
```

3) `.env.example` faylidan nusxa oling va `.env` qiling, keyin to'ldiring:

```env
BOT_TOKEN=...
OWNER_ID=...
```

4) Botni ishga tushiring:

```bash
python main.py
```

`kinobot.db` fayli avtomatik yaratiladi (GitHub'ga chiqmaydi — `.gitignore` bor).

## Deploy (VPS / Ubuntu) tavsiya

Bot doimiy ishlab turishi uchun `systemd` ishlating.

1) Repo'ni serverga klon qiling va `.env` yarating.  
2) `venv` yarating va `pip install -r requirements.txt` qiling.  
3) `systemd` servis yarating, so'ng `enable` + `start`.

Minimal `systemd` namunasi:

```ini
[Unit]
Description=KinoBot
After=network.target

[Service]
WorkingDirectory=/opt/newkinobot
ExecStart=/opt/newkinobot/.venv/bin/python /opt/newkinobot/main.py
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Kod yangilash: serverda `git pull` va `systemctl restart kinobot`.
