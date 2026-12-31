from dataclasses import replace

from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import upstox
from app.database import Base
from app.models import AppSetting


def test_daily_token_is_stored_encrypted_and_old_plaintext_still_works(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(upstox, "settings", replace(upstox.settings, encryption_key=key, upstox_analytics_token=""))
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        upstox.save_access_token(db, "secret-token")
        assert "secret-token" not in db.get(AppSetting, upstox.TOKEN_KEY).value
        assert upstox.get_active_token(db)["token"] == "secret-token"
    assert upstox._open_daily_token("old-plain", key) == "old-plain"
