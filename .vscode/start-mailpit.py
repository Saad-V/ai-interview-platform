import json
import shutil
import subprocess
from http.client import HTTPConnection, HTTPException
from pathlib import Path


def inbox_is_running():
    connection = HTTPConnection("127.0.0.1", 8025, timeout=1)
    try:
        connection.request("GET", "/api/v1/messages?limit=1")
        response = connection.getresponse()
        if response.status != 200:
            return False
        return "messages_count" in json.loads(response.read())
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()


if __name__ == "__main__":
    if inbox_is_running():
        print("Mailpit is already running at http://127.0.0.1:8025.")
        raise SystemExit(0)

    config = Path(__file__).resolve().parent
    installed = config.parent / ".tools" / "mailpit" / "mailpit.exe"
    executable = str(installed) if installed.is_file() else shutil.which("mailpit")
    if not executable:
        raise SystemExit("Install Mailpit on PATH or place mailpit.exe in .tools/mailpit/. See README.md.")
    result = subprocess.run([
        executable, "--listen", "127.0.0.1:8025", "--smtp", "127.0.0.1:1025",
        "--database", str(config / ".mailpit.db"), "--allowed-hosts", "localhost,127.0.0.1",
        "--ignore-duplicate-ids", "--disable-version-check",
    ])
    raise SystemExit(result.returncode)
