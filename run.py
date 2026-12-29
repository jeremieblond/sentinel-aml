"""Start Sentinel AML V2:  python run.py"""
import sys

if sys.version_info < (3, 10):
    sys.exit("Sentinel AML V2 needs Python 3.10 or later.")

import uvicorn

from app.main import create_app
from app.settings import load_settings


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    service = app.state.service
    try:
        generated = service.start()
    except ValueError as exc:
        sys.exit(f"Configuration problem: {exc}")
    saved = settings.db_path.parent / "demo_password.txt"
    print("\n  SENTINEL AML V2 (demonstration, synthetic data only)")
    print(f"  Open      http://localhost:{settings.port}")
    print("  Accounts  viewer, analyst, officer, admin")
    if settings.demo_password:
        print("  Password  the SENTINEL_DEMO_PASSWORD value from your .env file")
    elif generated:
        print(f"  Password  {generated}   (also saved in {saved})")
    else:
        print(f"  Password  see {saved}")
    problem = settings.ai_problem()
    if not settings.uses_llm:
        print("  AI        off: briefings are written from templates (see .env.example)")
    else:
        print(f"  AI        {settings.ai_provider} / {settings.ai_model}" + (f"  PROBLEM: {problem}" if problem else ""))
    print("  Stop      Ctrl+C\n")
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
