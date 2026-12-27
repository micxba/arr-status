"""Settings, read from the environment or a local .env file."""

from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

APPS = {
    "seerr": "Seerr",
    "radarr": "Radarr",
    "sonarr": "Sonarr",
    "sabnzbd": "SABnzbd",
    "bazarr": "Bazarr",
    "jellyfin": "Jellyfin",
    "shelfmark": "Shelfmark",
    "audiobookshelf": "Audiobookshelf",
}


class AppConfig(BaseModel):
    url: str
    public_url: str
    api_key: str = ""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    seerr_url: str = ""
    seerr_public_url: str = ""
    seerr_api_key: SecretStr = SecretStr("")
    radarr_url: str = ""
    radarr_public_url: str = ""
    radarr_api_key: SecretStr = SecretStr("")
    sonarr_url: str = ""
    sonarr_public_url: str = ""
    sonarr_api_key: SecretStr = SecretStr("")
    sabnzbd_url: str = ""
    sabnzbd_public_url: str = ""
    sabnzbd_api_key: SecretStr = SecretStr("")
    bazarr_url: str = ""
    bazarr_public_url: str = ""
    bazarr_api_key: SecretStr = SecretStr("")
    jellyfin_url: str = ""
    jellyfin_public_url: str = ""
    jellyfin_api_key: SecretStr = SecretStr("")
    audiobookshelf_url: str = ""
    audiobookshelf_public_url: str = ""
    audiobookshelf_api_key: SecretStr = SecretStr("")
    shelfmark_url: str = ""
    shelfmark_public_url: str = ""
    shelfmark_api_key: SecretStr = SecretStr("")
    shelfmark_username: str = ""
    shelfmark_password: SecretStr = SecretStr("")

    arr_status_host: str = "127.0.0.1"
    arr_status_port: int = 8787
    arr_status_refresh_seconds: int = 30
    arr_status_stall_hours: float = 24
    arr_status_demo: bool = False

    def app(self, key: str) -> AppConfig | None:
        url = getattr(self, f"{key}_url").strip().rstrip("/")
        if not url:
            return None
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
        public = getattr(self, f"{key}_public_url").strip().rstrip("/") or url
        if not public.startswith(("http://", "https://")):
            public = "http://" + public
        secret = getattr(self, f"{key}_api_key").get_secret_value().strip()
        return AppConfig(url=url, public_url=public, api_key=secret)
