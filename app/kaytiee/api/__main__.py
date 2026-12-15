"""Run the local Kaytiee dashboard."""

import uvicorn

from kaytiee.config.settings import load_settings

if __name__ == "__main__":
    settings = load_settings()
    uvicorn.run(
        "kaytiee.api.app:create_app",
        factory=True,
        host="127.0.0.1",
        port=8000,
        reload=False,
        log_level=settings.log_level.lower(),
    )
