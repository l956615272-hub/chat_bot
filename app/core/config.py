from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    PROJECT_NAME: str = "ChatBackend"
    API_V1_STR: str = "/api/v1"
    SECRET_KEY: str = "supersecretkey"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # Database
    # DATABASE_URL: str = "sqlite+aiosqlite:///./chat.db"
    DATABASE_URL: str = "mysql+aiomysql://root:520549@localhost:3306/chat_db"

    # AI service
    ZHIPU_API_KEY: str = "18ae8e7679964a7c9e2f58218d016e74.SnyisxeIHO03adtu"
    AI_MAX_RETRIES: int = 2
    AI_RETRY_BASE_DELAY_SECONDS: float = 0.8

    # 对话上下文窗口（传递给模型的最近消息数量）
    CHAT_HISTORY_LIMIT: int = 40

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FILE: str = "logs/app.log"

    class Config:
        env_file = ".env"


settings = Settings()
