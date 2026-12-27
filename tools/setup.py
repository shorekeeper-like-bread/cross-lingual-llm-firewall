"""Các bước cài đặt, do setup.bat gọi bằng Python của máy. Chỉ dùng thư viện chuẩn.

setup.bat        cài thư viện và tải gói nhẹ (khoảng 220 MB model)
setup.bat gpu    cài thêm thư viện chạy máy dịch trên card NVIDIA
"""
import re
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
READY = ROOT / ".venv" / "da-cai-xong"
CUBLAS = "nvidia-cublas-cu12==12.9.2.10"


def run(*args: str) -> int:
    return subprocess.call([str(PYTHON), "-X", "utf8", *args], cwd=ROOT)


def pip(*args: str) -> int:
    return run("-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", *args)


def gpu_memory_mb() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0
    return max((int(x) for x in re.findall(r"^\s*(\d+)\s*$", out, re.M)), default=0)


def main() -> int:
    if not ((3, 12) <= sys.version_info[:2] <= (3, 14) and sys.maxsize > 2**32):
        print("Cần Python 64-bit từ 3.12 đến 3.14.")
        return 1
    print("[1/4] Tạo môi trường Python riêng cho phần mềm")
    READY.unlink(missing_ok=True)
    if not PYTHON.exists():
        venv.create(ROOT / ".venv", with_pip=True)

    print("\n[2/4] Cài thư viện, tải khoảng 240 MB nếu máy chưa có")
    if pip("-r", "requirements.txt"):
        print("\nCài thư viện không xong. Kiểm tra mạng rồi chạy lại setup.bat, phần đã tải được giữ lại.")
        return 1

    print("\n[3/4] Xem card đồ hoạ")
    memory = gpu_memory_mb()
    if "gpu" in sys.argv[1:] or memory >= 12_000:
        print("Cài thêm thư viện chạy trên card NVIDIA, khoảng 530 MB")
        if pip(CUBLAS):
            print("Không cài được, phần mềm sẽ chạy bằng CPU.")
    elif memory:
        print(f"Card có {memory / 1024:.0f} GB bộ nhớ. Tường lửa chạy bằng CPU để nhường card cho LLM.")
    else:
        print("Không thấy card NVIDIA. Tường lửa chạy bằng CPU.")

    print("\n[4/4] Tải model kiểm tra, khoảng 220 MB")
    if run("-m", "app.models_mgr", "light"):
        print("\nChưa tải xong model. Chạy lại setup.bat để tải tiếp, hoặc tải trong giao diện ở Cấu hình, Model cục bộ.")
        return 1
    READY.touch()
    print("\nĐã cài xong. Bấm đúp run.bat để mở phần mềm.")
    print("Model dịch (344 MB) tải trong giao diện: Cấu hình, Model cục bộ, SMaLL-100.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
