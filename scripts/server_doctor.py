#!/usr/bin/env python3

import ast
import json
import socket
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent.parent

FASTAPI_URL = "http://127.0.0.1:8000"
OLLAMA_URL = "http://127.0.0.1:11434"

PORTS = {
    "FastAPI": 8000,
    "Ollama": 11434,
    "n8n": 5678,
}

def print_result(name, status, detail=""):
    print(f"[{status}] {name}: {detail}")

def check_http(name, url):
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            print_result(name, "OK", f"HTTP {response.status}")
            return True
    except Exception as error:
        print_result(name, "FAIL", str(error))
        return False

def check_models():
    url = f"{OLLAMA_URL}/api/tags"

    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            data = json.loads(response.read().decode())

        models = data.get("models", [])

        if not models:
            print_result("Ollama Models", "WARN", "설치된 모델 없음")
            return

        for model in models:
            print_result(
                "AI Model",
                "OK",
                f"{model.get('name')} / {model.get('size', 0) / (1024**3):.2f} GB"
            )

    except Exception as error:
        print_result("Ollama Models", "FAIL", str(error))

def check_python():
    files = list((ROOT / "api").rglob("*.py"))

    for file in files:
        try:
            ast.parse(file.read_text(encoding="utf-8"))
            print_result("Python Syntax", "OK", str(file.relative_to(ROOT)))
        except Exception as error:
            print_result("Python Syntax", "FAIL", f"{file.name}: {error}")

def check_ports():
    for name, port in PORTS.items():
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1)

        try:
            result = sock.connect_ex(("127.0.0.1", port))
            status = "OPEN" if result == 0 else "CLOSED"
            print_result(f"{name} Port", status, str(port))
        finally:
            sock.close()

def check_git():
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--short"],
            capture_output=True,
            text=True,
            timeout=5,
        )

        if result.returncode != 0:
            print_result("Git", "FAIL", "Git 상태 확인 실패")
        elif result.stdout.strip():
            print_result("Git", "WARN", "변경사항 있음")
            print(result.stdout.strip())
        else:
            print_result("Git", "OK", "Working tree clean")

    except Exception as error:
        print_result("Git", "FAIL", str(error))

def main():
    print("=" * 55)
    print("MOND SERVER DOCTOR v1.0")
    print("진단 시각:", datetime.now().astimezone().isoformat())
    print("=" * 55)

    print("\n[1] FASTAPI")
    check_http("FastAPI Root", FASTAPI_URL + "/")
    check_http("FastAPI Health", FASTAPI_URL + "/health")
    check_http("FastAPI Models API", FASTAPI_URL + "/api/models")

    print("\n[2] OLLAMA")
    check_http("Ollama API", OLLAMA_URL + "/api/tags")
    check_models()

    print("\n[3] PYTHON SYNTAX")
    check_python()

    print("\n[4] PORT STATUS")
    check_ports()

    print("\n[5] GIT STATUS")
    check_git()

    print("\n" + "=" * 55)
    print("MOND SERVER DOCTOR 진단 완료")
    print("=" * 55)

if __name__ == "__main__":
    main()
