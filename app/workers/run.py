from app.ai.llm import close_provider, validate_provider_configuration
from app.workers.evaluation_worker import run_worker_forever


def main() -> None:
    validate_provider_configuration()
    try:
        run_worker_forever()
    finally:
        close_provider()


if __name__ == "__main__":
    main()
