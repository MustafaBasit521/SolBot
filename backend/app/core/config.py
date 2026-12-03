from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Lumen API"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str

    # Kept around, unused, so switching back is just an env-var change --
    # not deleted since it's the user's own key.
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    gemini_api_key: str
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_model: str = "gemini-3.5-flash-lite"

    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7  # 7 days

    # Comma-separated list of origins allowed to call this API from a
    # browser (the frontend's dev server runs on a different port, which
    # makes every request cross-origin).
    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    mail_from: str = ""

    # Counselling-service working hours, used to tell a student in crisis
    # when a counsellor could follow up (out of hours = next working day).
    # Weekdays use Python's numbering: Monday=0 ... Sunday=6.
    counselling_timezone: str = "Asia/Karachi"
    counselling_weekdays: str = "0,1,2,3,4"
    counselling_start_hour: int = 9
    counselling_end_hour: int = 17

    @property
    def counselling_weekdays_set(self) -> set[int]:
        return {int(d) for d in self.counselling_weekdays.split(",") if d.strip()}


settings = Settings()
