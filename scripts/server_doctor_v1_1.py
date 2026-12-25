#!/usr/bin/env python3

import ast
import json
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent.parent

FASTAPI_URL = "http://127.0.0.1:8000"
OLLAMA_URL = "http://127.0.0.1:11434"
TEST_MODEL = "qwen3:1.7b"

PORTS = {
    "FastAPI": 8000,
    "Ollama": 11434,
    "n8n": 5678,
}

RESULTS = []

def print_result(name, status, detail=""):
    RESULTS.append(status)
    print(f"[{status}] {name}: {detail}")

def check_http(name, url):
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            elapsed = time.perf_counter() - start
            print_result(name, "OK", f"HTTP {response.status} / {elapsed:.3f} sec")
            return True
    except Exception as error:
        print_result(name, "FAIL", str(error))
        return False

def check_models():
    try:
        with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=5) as response:
            data = json.loads(response.read().decode())

        models = data.get("models", [])
        names = [model.get("name") for model in models]

        if not models:
            print_result("Ollama Models", "WARN", "설치된 모델 없음")
            return False

        for model in models:
            print_result(
                "AI Model",
                "OK",
                f"{model.get('name')} / {model.get('size', 0) / (1024**3):.2f} GB"
            )

        if TEST_MODEL not in names:
            print_result("Test Model", "WARN", f"{TEST_MODEL} 설치 여부 확인 필요")
            return False

        print_result("Test Model", "OK", TEST_MODEL)
        return True

    except Exception as error:
        print_result("Ollama Models", "FAIL", str(error))
        return False

def check_ai_performance():
    payload = {
        "model": TEST_MODEL,
        "prompt": "한국어로 인공지능 서버의 역할을 한 문장으로 설명하세요.",
        "stream": False,
        "think": False,
        "options": {
            "num_predict": 64,
            "temperature": 0
        },
        "keep_alive": "1m"
    }

    start = time.perf_counter()

    try:
        request = urllib.request.Request(
            OLLAMA_URL + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )

        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read().decode())

        wall_time = time.perf_counter() - start
        load_time = data.get("load_duration", 0) / 1e9
        generate_time = data.get("eval_duration", 0) / 1e9
        tokens = data.get("eval_count", 0)
        speed = tokens / generate_time if generate_time > 0 else 0

        if data.get("done") is not True:
            print_result("AI Inference", "WARN", "응답이 정상적으로 완료되지 않음")
            return

        if not data.get("response", "").strip():
            print_result("AI Response", "WARN", "응답 내용이 비어 있음")
        else:
            print_result("AI Response", "OK", data["response"].strip())

        print_result("AI Tokens", "OK", str(tokens))
        print_result("Model Load Time", "OK", f"{load_time:.2f} sec")
        print_result("Generation Time", "OK", f"{generate_time:.2f} sec")
        print_result("Generation Speed", "OK", f"{speed:.2f} tokens/sec")
        print_result("Total Wall Time", "OK", f"{wall_time:.2f} sec")

        if speed < 0.5:
            print_result("AI Performance", "WARN", "생성 속도가 매우 느림")
        elif speed < 2:
            print_result("AI Performance", "WARN", "생성 속도 개선 권장")
        else:
            print_result("AI Performance", "OK", "생성 속도 양호")

    except Exception as error:
        print_result("AI Inference", "FAIL", str(error))

def check_python():
    files = []
    for folder in ("api", "scripts"):
        files.extend((ROOT / folder).rglob("*.py"))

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
            print_result(f"{name} Port", "OK" if result == 0 else "FAIL", str(port))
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
    print("=" * 60)
    print("MOND SERVER DOCTOR v1.1")
    print("진단 시각:", datetime.now().astimezone().isoformat())
    print("=" * 60)

    print("\n[1] FASTAPI")
    check_http("FastAPI Root", FASTAPI_URL + "/")
    check_http("FastAPI Health", FASTAPI_URL + "/health")
    check_http("FastAPI Models API", FASTAPI_URL + "/api/models")

    print("\n[2] OLLAMA")
    check_http("Ollama API", OLLAMA_URL + "/api/tags")
    model_ready = check_models()

    print("\n[3] AI PERFORMANCE")
    if model_ready:
        check_ai_performance()
    else:
        print_result("AI Inference", "WARN", "모델 확인 실패로 추론 테스트 생략")

    print("\n[4] PYTHON SYNTAX")
    check_python()

    print("\n[5] PORT STATUS")
    check_ports()

    print("\n[6] GIT STATUS")
    check_git()

    print("\n" + "=" * 60)
    print("MOND SERVER DOCTOR v1.1 SUMMARY")
    print("OK:", RESULTS.count("OK"))
    print("WARN:", RESULTS.count("WARN"))
    print("FAIL:", RESULTS.count("FAIL"))

    if "FAIL" in RESULTS:
        print("FINAL STATUS: FAIL")
    elif "WARN" in RESULTS:
        print("FINAL STATUS: WARN")
    else:
        print("FINAL STATUS: OK")

    print("=" * 60)

if __name__ == "__main__":
    main()
