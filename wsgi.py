from app import app, db, User
from mt_drive_backup import register as register_google_drive_backup

register_google_drive_backup(app, db, User)

if __name__ == "__main__":
    app.run()
