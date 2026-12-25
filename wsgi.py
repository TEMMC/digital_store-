from app import app, db, User, MTGroupMember, DirectMessage, MTGroupMessage
from mt_drive_backup import register as register_google_drive_backup
from mt_ephemeral_messaging import register as register_ephemeral_messaging

register_google_drive_backup(app, db, User)
register_ephemeral_messaging(app, db, User, MTGroupMember, DirectMessage, MTGroupMessage)

if __name__ == "__main__":
    app.run()
